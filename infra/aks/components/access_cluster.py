import pulumi
import pulumi_tls as tls

from pulumi import ComponentResource, ResourceOptions
from pulumi_azure_native import (
    managedidentity,
)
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
    ManagedClusterAPIServerAccessProfileArgs,
    ManagedClusterIdentityArgs,
    NetworkDataplane,
    NetworkPlugin,
    NetworkPluginMode,
    NetworkPolicy,
    ResourceIdentityType,
)

from .node_pools import access_node_pools


class AccessClusterArgs:
    def __init__(
        self,
        cluster_name: str,
        config: pulumi.config.Config,
        identity: managedidentity.UserAssignedIdentity,
        nodes_subnet_id: str,
        resource_group_name: str,
        ssh_key: tls.PrivateKey,
    ) -> None:
        self.cluster_name = cluster_name
        self.config = config
        self.identity = identity
        self.nodes_subnet_id = nodes_subnet_id
        self.resource_group_name = resource_group_name
        self.ssh_key = ssh_key


class AccessCluster(ComponentResource):
    def __init__(
        self, name: str, args: AccessClusterArgs, opts: ResourceOptions = None
    ):
        super().__init__("fridge_aks:AccessCluster", name, {}, opts)
        child_opts = ResourceOptions.merge(opts, ResourceOptions(parent=self))

        # Only admin IPs may reach the public API server. AKS adds the cluster's
        # own outbound IP automatically. Bare IPs are converted to /32 ranges.
        authorized_ip_ranges = [
            ip if "/" in ip else f"{ip}/32"
            for ip in args.config.require_object("admin_ip_allowlist")
        ]

        access_cluster = ManagedCluster(
            args.cluster_name,
            resource_name_=args.cluster_name,
            resource_group_name=args.resource_group_name,
            api_server_access_profile=ManagedClusterAPIServerAccessProfileArgs(
                authorized_ip_ranges=authorized_ip_ranges,
            ),
            agent_pool_profiles=access_node_pools(args.config, args.nodes_subnet_id),
            dns_prefix="fridge",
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

        self.name = access_cluster.name
        self.register_outputs({"access_cluster": access_cluster})
