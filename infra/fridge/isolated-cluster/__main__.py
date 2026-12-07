import pulumi

from pulumi import ResourceOptions
from pulumi_kubernetes.core.v1 import Namespace, NamespacePatch
from pulumi_kubernetes.meta.v1 import ObjectMetaArgs, ObjectMetaPatchArgs
from pulumi_kubernetes.yaml import ConfigFile

import components
from enums import K8sEnvironment, PodSecurityStandard


def patch_namespace(name: str, pss: PodSecurityStandard) -> NamespacePatch:
    """
    Apply a PodSecurityStandard label to a namespace
    """
    return NamespacePatch(
        f"{name}-ns-pod-security",
        metadata=ObjectMetaPatchArgs(name=name, labels={} | pss.value),
    )


config = pulumi.Config()
stack_name = pulumi.get_stack()
organization = config.require("organization_name")
project_name = config.require("project_name")
access_stack_name = config.require("access_cluster_stack")
access_stack = pulumi.StackReference(
    f"{organization}/{project_name}/{access_stack_name}"
)

try:
    k8s_environment = K8sEnvironment(config.get("k8s_env"))
except ValueError:
    raise ValueError(
        f"Invalid k8s environment: {config.get('k8s_env')}. "
        f"Supported values are {', '.join([item.value for item in K8sEnvironment])}."
    )

# Hubble UI
# Interface for Cilium
if k8s_environment == K8sEnvironment.AKS:
    hubble_ui = ConfigFile(
        "hubble-ui",
        file="./k8s/hubble/hubble_ui.yaml",
    )

cert_manager = components.CertManager(
    "cert-manager",
    args=components.CertManagerArgs(
        config=config,
    ),
)

if k8s_environment == K8sEnvironment.DAWN:
    dawn_managed_namespaces = ["cert-manager", "ingress-nginx"]
    for namespace in dawn_managed_namespaces:
        patch_namespace(namespace, PodSecurityStandard.RESTRICTED)

# Storage classes
storage_classes = components.StorageClasses(
    "storage_classes",
    components.StorageClassesArgs(
        k8s_environment=k8s_environment,
        azure_disk_encryption_set=(
            config.require("azure_disk_encryption_set")
            if k8s_environment is K8sEnvironment.AKS
            else None
        ),
        azure_resource_group=(
            config.require("azure_resource_group")
            if k8s_environment is K8sEnvironment.AKS
            else None
        ),
        azure_subscription_id=(
            config.require("azure_subscription_id")
            if k8s_environment is K8sEnvironment.AKS
            else None
        ),
    ),
)

# Use patches for standard namespaces rather then trying to create them, so Pulumi does not try to delete them on teardown
standard_namespaces = ["default", "kube-node-lease", "kube-public"]
for namespace in standard_namespaces:
    patch_namespace(namespace, PodSecurityStandard.RESTRICTED)

# SeaweedFS object storage
seaweedfs = components.ObjectStorage(
    "seaweedfs",
    args=components.ObjectStorageArgs(
        config=config,
        cluster_issuer=cert_manager.cert_manager_dev_issuer,
        storage_classes=storage_classes,
    ),
    opts=ResourceOptions(
        depends_on=[
            cert_manager,
            storage_classes,
        ]
    ),
)

seaweedfs_config = components.SeaweedConfigJob(
    "seaweedfs-config",
    args=components.SeaweedConfigArgs(
        config=config,
        seaweedfs=seaweedfs,
    ),
    opts=ResourceOptions(
        depends_on=[
            seaweedfs,
        ]
    ),
)


# Argo Workflows
argo_workflows = components.WorkflowServer(
    "argo-workflows",
    args=components.WorkflowServerArgs(
        config=config,
        s3_credentials=seaweedfs.argo_s3_credentials,
    ),
    opts=ResourceOptions(
        depends_on=[
            cert_manager,
        ]
    ),
)

# Block storage for Argo Workflow jobs
block_storage = components.BlockStorage(
    "block-storage",
    components.BlockStorageArgs(
        config=config,
        storage_classes=storage_classes,
        storage_volume_claim_ns=argo_workflows.argo_workflows_ns,
    ),
    opts=ResourceOptions(
        depends_on=[storage_classes],
    ),
)

argo_workflow_templates = ConfigFile(
    "argo-workflow-templates",
    file="./k8s/argo_workflows/templates.yaml",
    transformations=[
        lambda obj, opts: (
            obj["spec"]["templates"][0]["volumes"][0].update(
                {
                    "persistentVolumeClaim": {
                        "claimName": block_storage.block_storage_pvc
                    }
                }
            )
            if obj["spec"]["templates"][0]["volumes"][0].get("name")
            == "workflow-data-ingress"
            else None
        ),
    ],
    opts=ResourceOptions(
        depends_on=[argo_workflows, block_storage],
    ),
)

# API Server
api_server = components.ApiServer(
    name=f"{stack_name}-api-server",
    args=components.ApiServerArgs(
        argo_server_ns=argo_workflows.argo_server_ns,
        argo_workflows_ns=argo_workflows.argo_workflows_ns,
        cluster_issuer=cert_manager.cert_manager_dev_issuer,
        config=config,
        fridge_api_ip=access_stack.get_output("fridge_api_ip_address"),
        k8s_environment=k8s_environment,
        s3_url=seaweedfs.seaweedfs_s3_endpoint,
        verify_tls=False,  # This is only relevant for Argo Workflows, which uses a self-signed certificate in the isolated cluster. The API server will use the MinIO trust bundle to verify MinIO's certificate.
    ),
    opts=ResourceOptions(
        depends_on=[argo_workflows],
    ),
)

# Create a namespace shared between the DNS and containerd configuration components.
# Not used on K3s, which has no Harbor and does not need to configure containerd.
if k8s_environment != K8sEnvironment.K3S:
    containerd_config_ns = Namespace(
        "containerd-config-ns",
        metadata=ObjectMetaArgs(
            name="containerd-config",
            labels={} | PodSecurityStandard.PRIVILEGED.value,
        ),
    )

# DNS configuration: writes harbor FQDN -> internal IP into /etc/hosts on each node
# so that containerd can resolve harbor for image pulls.
match k8s_environment:
    case K8sEnvironment.DAWN | K8sEnvironment.ZENITH:
        dns_config = components.DNSConfig(
            "dns-config",
            args=components.DNSConfigArgs(
                config_ns=containerd_config_ns,
                harbor_fqdn=access_stack.get_output("harbor_fqdn"),
                harbor_ip=config.require("access_cluster_load_balancer_ip"),
            ),
            opts=ResourceOptions(
                depends_on=[api_server],
            ),
        )


gpu_operator = components.GPUOperator(
    "gpu-operator",
    args=components.GPUOperatorArgs(
        config=config,
        k8s_environment=k8s_environment,
    ),
    opts=ResourceOptions(
        depends_on=[cert_manager],
    ),
)

# Network policy (through Cilium)
# Network policies should be deployed last to ensure that none of them interfere with the deployment process
resources = [
    api_server,
    argo_workflows,
    block_storage,
    storage_classes,
]

network_policies = components.NetworkPolicies(
    name=f"{stack_name}-network-policies",
    args=components.NetworkPoliciesArgs(
        config=config,
        k8s_environment=k8s_environment,
    ),
    opts=ResourceOptions(
        depends_on=resources,
    ),
)

# Container runtime configuration (containerd)
# Local K3s has no Harbor: images are pulled straight from the public registries
if k8s_environment != K8sEnvironment.K3S:
    container_runtime_config = components.ContainerRuntimeConfig(
        "container-runtime-config",
        args=components.ContainerRuntimeConfigArgs(
            config=config,
            config_ns=containerd_config_ns.metadata.name
            if k8s_environment in [K8sEnvironment.DAWN, K8sEnvironment.ZENITH]
            else None,
            harbor_ca_bundle=access_stack.get_output("harbor_ca_bundle"),
            harbor_fqdn=access_stack.get_output("harbor_fqdn"),
            k8s_environment=k8s_environment,
        ),
        opts=ResourceOptions(
            depends_on=resources,
        ),
    )

# Deploy Argo Workflow templates to validate GPU operator and other components are working correctly
test_workflows = components.TestWorkflows(
    "test-workflows",
    args=components.TestWorkflowsArgs(
        k8s_environment=k8s_environment,
        run_tests=config.get_bool("run_tests") or False,
    ),
    opts=ResourceOptions(
        depends_on=[gpu_operator, argo_workflows],
    ),
)

# Pulumi stack outputs
if k8s_environment == K8sEnvironment.AKS:
    pulumi.export("fridge_api_ip", config.require("fridge_api_ip"))
