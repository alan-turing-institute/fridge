import pulumi
from pulumi_azure_native.containerservice import (
    LocalDNSMode,
    LocalDNSProfileArgs,
    ManagedClusterAgentPoolProfileArgs,
)

# Node pools are fixed when a cluster is created: there is no autoscaling, and
# changing any of these settings replaces the cluster (see replace_on_changes on
# the clusters).
#
# Microsoft does not support B-series VMs for system pools, and asks for at least
# 4 vCPUs per system node. The B-series defaults below keep dev costs low.
# https://learn.microsoft.com/en-us/azure/aks/use-system-pools


def _pool(
    config: pulumi.Config,
    *,
    name: str,
    mode: str,
    count_key: str,
    default_count: int,
    vm_size_key: str,
    default_vm_size: str,
    nodes_subnet_id: pulumi.Input[str],
    node_taints: list[str] | None = None,
) -> ManagedClusterAgentPoolProfileArgs:
    vm_size = config.get(vm_size_key) or default_vm_size
    return ManagedClusterAgentPoolProfileArgs(
        name=name,
        mode=mode,
        count=config.get_int(count_key) or default_count,
        enable_auto_scaling=False,
        # AKS can turn on LocalDNS, a DNS cache on each node, for new pools. Pods
        # then send DNS to the node (169.254.10.11) instead of the CoreDNS pods,
        # which the Cilium policies only allow DNS to, so lookups fail. Keep it off
        # so DNS works as on the other platforms.
        local_dns_profile=LocalDNSProfileArgs(mode=LocalDNSMode.DISABLED),
        max_pods=100,
        node_labels={
            "context": "fridge",
            "size": vm_size.removeprefix("Standard_"),
            "arch": "x86_64",
        },
        node_taints=node_taints,
        os_disk_size_gb=0,  # when == 0 sets default size
        os_type="Linux",
        os_sku="Ubuntu",
        type="VirtualMachineScaleSets",
        vm_size=vm_size,
        vnet_subnet_id=nodes_subnet_id,
    )


def access_node_pools(
    config: pulumi.Config, nodes_subnet_id: pulumi.Input[str]
) -> list[ManagedClusterAgentPoolProfileArgs]:
    """A single untainted system pool that runs everything.

    No user jobs run on the access cluster, so there is no separate worker pool.
    """
    return [
        _pool(
            config,
            name="systempool",
            mode="System",
            count_key="access_node_count",
            default_count=2,
            vm_size_key="access_node_vm_size",
            default_vm_size="Standard_B2as_v2",
            nodes_subnet_id=nodes_subnet_id,
        ),
    ]


def isolated_node_pools(
    config: pulumi.Config, nodes_subnet_id: pulumi.Input[str]
) -> list[ManagedClusterAgentPoolProfileArgs]:
    """A tainted system pool for AKS add-ons, and a worker pool for everything else.

    Argo jobs cannot run on the system pool, as on Zenith, where they only run on
    the worker nodes.
    """
    return [
        _pool(
            config,
            name="gppool",
            mode="User",
            count_key="isolated_worker_node_count",
            default_count=2,
            vm_size_key="isolated_worker_node_vm_size",
            default_vm_size="Standard_B4as_v2",
            nodes_subnet_id=nodes_subnet_id,
        ),
        _pool(
            config,
            name="systempool",
            mode="System",
            count_key="isolated_system_node_count",
            default_count=2,
            vm_size_key="isolated_system_node_vm_size",
            default_vm_size="Standard_B2als_v2",
            nodes_subnet_id=nodes_subnet_id,
            # allow only system pods
            node_taints=["CriticalAddonsOnly=true:NoSchedule"],
        ),
    ]
