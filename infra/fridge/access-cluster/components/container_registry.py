from pathlib import Path
from string import Template

import pulumi
from pulumi import ComponentResource, Input, Output, ResourceOptions
from pulumi_kubernetes.apiextensions import CustomResource
from pulumi_kubernetes.batch.v1 import (
    Job,
    JobSpecArgs,
)
from pulumi_kubernetes.core.v1 import (
    ConfigMap,
    ContainerArgs,
    EnvVarArgs,
    Namespace,
    PodSpecArgs,
    PodTemplateSpecArgs,
    Secret,
    SecurityContextArgs,
    Service,
    ServicePortArgs,
    ServiceSpecArgs,
    VolumeArgs,
    VolumeMountArgs,
)
from pulumi_kubernetes.helm.v3 import Release, ReleaseArgs, RepositoryOptsArgs
from pulumi_kubernetes.meta.v1 import ObjectMetaArgs
from pulumi_kubernetes.networking.v1 import (
    HTTPIngressPathArgs,
    HTTPIngressRuleValueArgs,
    Ingress,
    IngressBackendArgs,
    IngressRuleArgs,
    IngressServiceBackendArgs,
    IngressSpecArgs,
    IngressTLSArgs,
    ServiceBackendPortArgs,
)
from pulumi_kubernetes.yaml import ConfigGroup

from .storage_classes import StorageClasses

from enums import (
    K8sEnvironment,
    PodSecurityStandard,
    SoftwareVersion,
    TlsEnvironment,
    tls_issuer_names,
)


class ContainerRegistryArgs:
    def __init__(
        self,
        config: pulumi.config.Config,
        storage_classes: StorageClasses,
        tls_environment: TlsEnvironment,
        dev_ca_cert: Input[str] | None = None,
    ) -> None:
        self.config = config
        self.dev_ca_cert = dev_ca_cert
        self.storage_classes = storage_classes
        self.tls_environment = tls_environment


class ContainerRegistry(ComponentResource):
    def __init__(
        self,
        name: str,
        args: ContainerRegistryArgs,
        opts: ResourceOptions | None = None,
    ):
        super().__init__("fridge:ContainerRegistry", name, {}, opts)
        child_opts = ResourceOptions.merge(opts, ResourceOptions(parent=self))

        k8s_environment = K8sEnvironment(args.config.get("k8s_env"))

        self.harbor_ns = Namespace(
            "harbor-ns",
            metadata=ObjectMetaArgs(
                name="harbor",
                labels={} | PodSecurityStandard.RESTRICTED.value,
            ),
            opts=child_opts,
        )

        self.harbor_fqdn = ".".join(
            (
                args.config.require("harbor_fqdn_prefix"),
                args.config.require("base_fqdn"),
            )
        )

        self.harbor_external_url = f"https://{self.harbor_fqdn}"

        self.harbor_certificate = CustomResource(
            "harbor-certificate",
            api_version="cert-manager.io/v1",
            kind="Certificate",
            metadata=ObjectMetaArgs(
                name="harbor-certificate",
                namespace=self.harbor_ns.metadata.name,
            ),
            spec={
                "secretName": "harbor-tls-secret",
                "issuerRef": {
                    "name": tls_issuer_names[args.tls_environment],
                    "kind": "ClusterIssuer",
                },
                "commonName": self.harbor_fqdn,
                "dnsNames": [self.harbor_fqdn],
            },
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(depends_on=[self.harbor_ns]),
            ),
        )

        # Harbor runs a single registry and jobservice pod, so ReadWriteOnce volumes
        # are sufficient. ReadWriteMany would also stop Kubernetes applying the
        # pods' fsGroup to some volumes (e.g. Cinder), leaving them unwritable.
        match k8s_environment:
            case K8sEnvironment.DAWN | K8sEnvironment.ZENITH:
                registry_storage_class = args.storage_classes.cinder_storage_class_name
            case _:
                registry_storage_class = args.storage_classes.standard_storage_name

        self.harbor = Release(
            "harbor",
            ReleaseArgs(
                chart="harbor",
                namespace="harbor",
                version=SoftwareVersion.HARBOR.value,
                repository_opts=RepositoryOptsArgs(
                    repo="https://helm.goharbor.io",
                ),
                values={
                    "expose": {
                        "type": "clusterIP",
                        "tls": {
                            "enabled": False,
                            "certSource": "none",
                        },
                        "labels": "fridge=harbor",
                    },
                    "externalURL": self.harbor_external_url,
                    "harborAdminPassword": args.config.require_secret(
                        "harbor_admin_password"
                    ),
                    "persistence": {
                        "persistentVolumeClaim": {
                            "registry": {
                                "storageClass": registry_storage_class,
                                "accessMode": "ReadWriteOnce",
                                "size": args.config.get("harbor_registry_size")
                                or "20Gi",
                            },
                            "jobservice": {
                                "jobLog": {
                                    "storageClass": args.storage_classes.standard_storage_name,
                                    "accessMode": "ReadWriteOnce",
                                },
                            },
                        },
                    },
                    # A ReadWriteOnce volume can't be attached to the old and new
                    # pods at once during a rolling update
                    "updateStrategy": {"type": "Recreate"},
                },
            ),
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(depends_on=[self.harbor_ns, self.harbor_certificate]),
            ),
        )

        self.harbor_ingress = Ingress(
            "harbor-ingress",
            metadata=ObjectMetaArgs(
                name="harbor-ingress",
                namespace=self.harbor_ns.metadata.name,
                annotations={
                    "nginx.ingress.kubernetes.io/force-ssl-redirect": "true",
                    "nginx.ingress.kubernetes.io/proxy-body-size": "0",
                    "nginx.ingress.kubernetes.io/proxy-buffering": "off",
                    "nginx.ingress.kubernetes.io/proxy-max-temp-file-size": "0",
                    "nginx.ingress.kubernetes.io/proxy-request-buffering": "off",
                },
            ),
            spec=IngressSpecArgs(
                ingress_class_name="nginx",
                tls=[
                    IngressTLSArgs(
                        hosts=[self.harbor_fqdn],
                        secret_name="harbor-tls-secret",
                    )
                ],
                rules=[
                    IngressRuleArgs(
                        host=self.harbor_fqdn,
                        http=HTTPIngressRuleValueArgs(
                            paths=[
                                HTTPIngressPathArgs(
                                    path="/",
                                    path_type="Prefix",
                                    backend=IngressBackendArgs(
                                        service=IngressServiceBackendArgs(
                                            name="harbor",
                                            port=ServiceBackendPortArgs(
                                                number=80,
                                            ),
                                        )
                                    ),
                                )
                            ]
                        ),
                    )
                ],
            ),
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(
                    depends_on=[
                        self.harbor,
                        self.harbor_certificate,
                    ]
                ),
            ),
        )

        # CA bundle that clients (e.g. containerd on the isolated cluster) need in
        # order to verify Harbor's certificate. None means the system trust store
        # is sufficient.
        self.harbor_ca_bundle: Output[str] | None = None
        match args.tls_environment:
            case TlsEnvironment.DEVELOPMENT:
                self.harbor_ca_bundle = Output.from_input(args.dev_ca_cert)
            case TlsEnvironment.STAGING:
                # cert-manager does not populate ca.crt for ACME certificates, so
                # use the published Let's Encrypt staging roots instead
                self.harbor_ca_bundle = Output.from_input(
                    "".join(
                        Path(path).read_text()
                        for path in sorted(
                            Path("certs/letsencrypt-staging").glob("*.pem")
                        )
                    )
                )
        match k8s_environment:
            case K8sEnvironment.AKS:
                self.harbor_internal_loadbalancer = Service(
                    "harbor-internal-lb",
                    metadata=ObjectMetaArgs(
                        name="harbor-lb",
                        namespace=self.harbor_ns.metadata.name,
                        annotations={
                            "service.beta.kubernetes.io/azure-load-balancer-internal": "true",
                            "service.beta.kubernetes.io/azure-load-balancer-internal-subnet": "networking-access-nodes",
                        },
                    ),
                    spec=ServiceSpecArgs(
                        type="LoadBalancer",
                        selector={"app": "harbor", "component": "nginx"},
                        ports=[ServicePortArgs(port=80, target_port=8080)],
                    ),
                    opts=ResourceOptions.merge(
                        child_opts,
                        ResourceOptions(
                            depends_on=[
                                self.harbor,
                            ]
                        ),
                    ),
                )
                # Extract the dynamically assigned LoadBalancer IP address
                self.harbor_ip = self.harbor_internal_loadbalancer.status.apply(
                    lambda status: status.load_balancer.ingress[0].ip
                    if status and status.load_balancer and status.load_balancer.ingress
                    else None
                )
            case K8sEnvironment.DAWN | K8sEnvironment.ZENITH:
                # Extract the ClusterIP for DAWN and ZENITH environments
                self.harbor_ip = args.config.require("dawn_load_balancer_ip")

        # Create a daemonset to skip TLS verification for the harbor registry
        # This is needed while using staging/self-signed certificates for Harbor
        # A daemonset is used to run the configuration on all nodes in the cluster

        self.containerd_config_ns = Namespace(
            "containerd-config-ns",
            metadata=ObjectMetaArgs(
                name="containerd-config",
                labels={} | PodSecurityStandard.PRIVILEGED.value,
            ),
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(
                    depends_on=[self.harbor],
                ),
            ),
        )

        with open("k8s/harbor/skip_harbor_tls_verification.yaml", "r") as f:
            self.skip_harbor_tls = Template(f.read()).substitute(
                namespace="containerd-config",
                harbor_fqdn=self.harbor_fqdn,
                harbor_url=self.harbor_external_url,
                harbor_ip=args.config.require("harbor_ip"),
                harbor_internal_url="http://" + args.config.require("harbor_ip"),
            )

        self.configure_containerd_daemonset = ConfigGroup(
            "configure-containerd-daemon",
            yaml=[self.skip_harbor_tls],
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(
                    depends_on=[self.harbor],
                ),
            ),
        )

        with open("components/scripts/harbor_config.sh", "r") as f:
            config_script = f.read()

        harbor_config_script = ConfigMap(
            "harbor-config-script",
            metadata=ObjectMetaArgs(
                name="harbor-config-script",
                namespace=self.harbor_ns.metadata.name,
            ),
            data={"configure_harbor.sh": config_script},
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(depends_on=[self.harbor]),
            ),
        )

        harbor_admin_secret = Secret(
            "harbor-admin-secret",
            metadata=ObjectMetaArgs(
                name="harbor-admin-credentials",
                namespace=self.harbor_ns.metadata.name,
            ),
            type="Opaque",
            string_data={
                "username": "admin",
                "password": args.config.require_secret("harbor_admin_password"),
            },
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(depends_on=[self.harbor]),
            ),
        )

        self.configure_harbor = Job(
            "configure-harbor",
            metadata=ObjectMetaArgs(
                name="harbor-config-job",
                namespace=self.harbor_ns.metadata.name,
                labels={"app": "harbor-config-job"},
            ),
            spec=JobSpecArgs(
                backoff_limit=2,
                template=PodTemplateSpecArgs(
                    spec=PodSpecArgs(
                        containers=[
                            ContainerArgs(
                                name="harbor-config-job",
                                image=f"badouralix/curl-jq@sha256:{SoftwareVersion.CURL_JQ.value}",
                                env=[
                                    EnvVarArgs(
                                        name="HARBOR_URL",
                                        value="harbor.harbor.svc.cluster.local",
                                    ),
                                ],
                                command=["/bin/sh", "/scripts/configure_harbor.sh"],
                                volume_mounts=[
                                    VolumeMountArgs(
                                        name="harbor-credentials",
                                        mount_path="/run/secrets/harbor",
                                        read_only=True,
                                    ),
                                    VolumeMountArgs(
                                        name="harbor-config-script-volume",
                                        mount_path="/scripts",
                                        read_only=True,
                                    ),
                                ],
                                security_context=SecurityContextArgs(
                                    allow_privilege_escalation=False,
                                    capabilities={"drop": ["ALL"]},
                                    run_as_group=1000,
                                    run_as_non_root=True,
                                    run_as_user=1000,
                                    seccomp_profile={"type": "RuntimeDefault"},
                                ),
                            ),
                        ],
                        volumes=[
                            VolumeArgs(
                                name="harbor-credentials",
                                secret={
                                    "secret_name": harbor_admin_secret.metadata.name,
                                },
                            ),
                            VolumeArgs(
                                name="harbor-config-script-volume",
                                config_map={
                                    "name": harbor_config_script.metadata.name,
                                },
                            ),
                        ],
                        restart_policy="Never",
                    )
                ),
            ),
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(depends_on=[self.harbor_ns, harbor_config_script]),
            ),
        )

        outputs = {
            "configure_containerd_daemonset": self.configure_containerd_daemonset,
            "containerd_config_ns": self.containerd_config_ns,
            "harbor": self.harbor,
            "harbor_ingress": self.harbor_ingress,
            "harbor_ns": self.harbor_ns,
        }
        if self.harbor_ca_bundle is not None:
            outputs["harbor_ca_bundle"] = self.harbor_ca_bundle

        self.register_outputs(outputs)
