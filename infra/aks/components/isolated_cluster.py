import pulumi
import pulumi_tls as tls

from pulumi import ComponentResource, ResourceOptions
from pulumi_azure_native import compute, managedidentity, network
from pulumi_azure_native.containerservice import (
    AdvancedNetworkingArgs,
    AdvancedNetworkingObservabilityArgs,
    AdvancedNetworkingSecurityArgs,
    AdvancedNetworkPolicies,
    ContainerServiceLinuxProfileArgs,
    ContainerServiceSshConfigurationArgs,
    ContainerServiceSshPublicKeyArgs,
    ContainerServiceNetworkProfileArgs,
    ManagedCluster,
    ManagedClusterAgentPoolProfileArgs,
    ManagedClusterAPIServerAccessProfileArgs,
    ManagedClusterIdentityArgs,
    NetworkDataplane,
    NetworkPlugin,
    NetworkPluginMode,
    NetworkPolicy,
    ResourceIdentityType,
)


class IsolatedClusterArgs:
    def __init__(
        self,
        cluster_name: str,
        config: pulumi.config.Config,
        disk_encryption_set: compute.DiskEncryptionSet,
        identity: managedidentity.UserAssignedIdentity,
        nodes_subnet_id: str,
        resource_group_name: str,
        ssh_key: tls.PrivateKey,
    ) -> None:
        self.cluster_name = cluster_name
        self.config = config
        self.disk_encryption_set = disk_encryption_set
        self.identity = identity
        self.nodes_subnet_id = nodes_subnet_id
        self.resource_group_name = resource_group_name
        self.ssh_key = ssh_key


class IsolatedCluster(ComponentResource):
    def __init__(
        self, name: str, args: IsolatedClusterArgs, opts: ResourceOptions | None = None
    ):
        super().__init__("fridge_aks:IsolatedCluster", name, {}, opts)
        child_opts = ResourceOptions.merge(opts, ResourceOptions(parent=self))

        self.isolated_cluster = ManagedCluster(
            args.cluster_name,
            resource_name_=args.cluster_name,
            resource_group_name=args.resource_group_name,
            api_server_access_profile=ManagedClusterAPIServerAccessProfileArgs(
                enable_private_cluster=True,
            ),
            agent_pool_profiles=[
                ManagedClusterAgentPoolProfileArgs(
                    enable_auto_scaling=True,
                    max_count=5,
                    max_pods=100,
                    min_count=2,
                    mode="User",
                    name="gppool",
                    node_labels={
                        "context": "fridge",
                        "size": "B4als_v2",
                        "arch": "x86_64",
                    },
                    os_disk_size_gb=0,  # when == 0 sets default size
                    os_type="Linux",
                    os_sku="Ubuntu",
                    type="VirtualMachineScaleSets",
                    vm_size="Standard_B4als_v2",
                    vnet_subnet_id=args.nodes_subnet_id,
                ),
                ManagedClusterAgentPoolProfileArgs(
                    enable_auto_scaling=True,
                    max_count=5,
                    max_pods=100,
                    min_count=2,
                    mode="System",
                    name="systempool",
                    node_labels={
                        "context": "fridge",
                        "size": "B2als_v2",
                        "arch": "x86_64",
                    },
                    node_taints=[
                        # allow only system pods
                        # https://learn.microsoft.com/en-us/azure/aks/use-system-pools?tabs=azure-cli#system-and-user-node-pools
                        "CriticalAddonsOnly=true:NoSchedule",
                    ],
                    os_disk_size_gb=0,  # when == 0 sets default size
                    os_type="Linux",
                    os_sku="Ubuntu",
                    type="VirtualMachineScaleSets",
                    vm_size="Standard_B2als_v2",
                    vnet_subnet_id=args.nodes_subnet_id,
                ),
            ],
            # disk_encryption_set_id=args.disk_encryption_set.id,
            dns_prefix="fridge-private",
            identity=ManagedClusterIdentityArgs(
                type=ResourceIdentityType.USER_ASSIGNED,
                user_assigned_identities=[args.identity.id],
            ),
            kubernetes_version=args.config.get("kubernetes_version") or "1.37",
            linux_profile=ContainerServiceLinuxProfileArgs(
                admin_username="fridgeadmin",
                ssh=ContainerServiceSshConfigurationArgs(
                    public_keys=[
                        ContainerServiceSshPublicKeyArgs(
                            key_data=args.ssh_key.public_key_openssh,
                        )
                    ],
                ),
            ),
            network_profile=ContainerServiceNetworkProfileArgs(
                advanced_networking=AdvancedNetworkingArgs(
                    enabled=True,
                    observability=AdvancedNetworkingObservabilityArgs(
                        enabled=True,
                    ),
                    security=AdvancedNetworkingSecurityArgs(
                        advanced_network_policies=AdvancedNetworkPolicies.L7,
                        enabled=True,
                    ),
                ),
                network_dataplane=NetworkDataplane.CILIUM,
                network_plugin=NetworkPlugin.AZURE,
                network_plugin_mode=NetworkPluginMode.OVERLAY,
                network_policy=NetworkPolicy.CILIUM,
            ),
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(replace_on_changes=["agent_pool_profiles"]),
            ),
        )

        private_endpoint = network.get_private_endpoint_output(
            resource_group_name=self.isolated_cluster.node_resource_group,
            private_endpoint_name="kube-apiserver",
        )

        network_interface_id = private_endpoint.network_interfaces[0].id

        self.fqdn = self.isolated_cluster.fqdn
        self.isolated_cluster_ip = (
            network.get_network_interface_output(
                resource_group_name=self.isolated_cluster.node_resource_group,
                network_interface_name=network_interface_id.apply(
                    lambda id: id.split("/")[-1]
                ),
            )
            .ip_configurations[0]
            .private_ip_address
        )
        self.name = self.isolated_cluster.name
        self.private_fqdn = self.isolated_cluster.private_fqdn
        self.register_outputs({"isolated_cluster": self.isolated_cluster})
