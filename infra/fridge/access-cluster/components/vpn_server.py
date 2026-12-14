from string import Template

import pulumi
from pulumi import ComponentResource, ResourceOptions
from pulumi_kubernetes.apps.v1 import (
    Deployment,
    DeploymentSpecArgs,
    DeploymentStrategyArgs,
)
from pulumi_kubernetes.core.v1 import (
    CapabilitiesArgs,
    ConfigMap,
    ConfigMapVolumeSourceArgs,
    ContainerArgs,
    ContainerPortArgs,
    EnvVarArgs,
    EnvVarSourceArgs,
    Namespace,
    ObjectFieldSelectorArgs,
    PersistentVolumeClaim,
    PersistentVolumeClaimSpecArgs,
    PersistentVolumeClaimVolumeSourceArgs,
    PodSpecArgs,
    PodTemplateSpecArgs,
    Secret,
    SecretKeySelectorArgs,
    SecurityContextArgs,
    VolumeArgs,
    VolumeMountArgs,
    VolumeResourceRequirementsArgs,
)
from pulumi_kubernetes.meta.v1 import LabelSelectorArgs, ObjectMetaArgs

from config_helpers import NETBIRD_CLOUD_MANAGEMENT_URL, parse_host, require_fields
from enums import K8sEnvironment, PodSecurityStandard, SoftwareVersion


class VpnServerArgs:
    def __init__(self, config: pulumi.config.Config) -> None:
        self.config = config


class VpnServer(ComponentResource):
    def __init__(
        self, name: str, args: VpnServerArgs, opts: ResourceOptions | None = None
    ) -> None:
        super().__init__("fridge:fridge-access-cluster:VpnServer", name, {}, opts)
        child_opts = ResourceOptions.merge(opts, ResourceOptions(parent=self))

        k8s_environment = K8sEnvironment(args.config.require("k8s_env"))

        self.vpn_ns = Namespace(
            "vpn-ns",
            metadata=ObjectMetaArgs(
                name="vpn-server",
                labels={} | PodSecurityStandard.PRIVILEGED.value,
            ),
            opts=child_opts,
        )

        fridge_api_ip_raw = args.config.require("fridge_api_ip_address").strip()
        fridge_api_ip = fridge_api_ip_raw.split("/", 1)[0]
        isolated_k8s_api_server_options = ""
        match k8s_environment:
            case K8sEnvironment.AKS:
                fridge_api_endpoint = f"{fridge_api_ip}:443"
                isolated_api_host, isolated_api_is_ip = parse_host(
                    args.config.require("isolated_cluster_api_endpoint")
                )
                isolated_k8s_api_endpoint = f"{isolated_api_host}:443"
                if not isolated_api_is_ip:
                    # Look the name up again regularly, and start even if it
                    # cannot be resolved yet (the network policy may not exist)
                    isolated_k8s_api_server_options = (
                        " resolvers cluster_dns resolve-prefer ipv4"
                        " init-addr libc,none"
                    )
            case K8sEnvironment.DAWN | K8sEnvironment.ZENITH:
                fridge_api_endpoint = f"{fridge_api_ip}:30180"
                isolated_k8s_api_endpoint_raw = args.config.require(
                    "isolated_cluster_api_endpoint"
                ).strip()
                isolated_k8s_api_endpoint = (
                    f"{isolated_k8s_api_endpoint_raw.split('/', 1)[0]}:6443"
                )

        with open("./k8s/haproxy/haproxy.cfg", "r") as f:
            haproxy_cfg_file = Template(f.read()).substitute(
                fridge_api_endpoint=fridge_api_endpoint,
                isolated_k8s_api_endpoint=isolated_k8s_api_endpoint,
                isolated_k8s_api_server_options=isolated_k8s_api_server_options,
            )

        self.haproxy_config = ConfigMap(
            "haproxy-config",
            metadata=ObjectMetaArgs(
                namespace=self.vpn_ns.metadata.name,
                name="vpn-proxy-config",
            ),
            data={"haproxy.cfg": haproxy_cfg_file},
            opts=child_opts,
        )

        require_fields(
            args.config,
            "netbird",
            ["hostname", "setup_key"],
            secret_fields=["setup_key"],
        )
        netbird_config = args.config.require_secret_object("netbird")

        setup_key_secret = Secret(
            "netbird-setup-key",
            metadata=ObjectMetaArgs(
                namespace=self.vpn_ns.metadata.name,
                name="netbird-setup-key",
            ),
            string_data=netbird_config.apply(
                lambda config: {"setup_key": config["setup_key"]}
            ),
            opts=child_opts,
        )

        # Use a PersistentVolumeClaim to store Netbird data, so that it persists across pod restarts
        self.netbird_data_volume = PersistentVolumeClaim(
            "netbird-data",
            metadata=ObjectMetaArgs(
                namespace=self.vpn_ns.metadata.name,
                name="netbird-data",
            ),
            spec=PersistentVolumeClaimSpecArgs(
                access_modes=["ReadWriteOnce"],
                resources=VolumeResourceRequirementsArgs(requests={"storage": "100Mi"}),
            ),
            opts=child_opts,
        )

        self.vpn_deployment = Deployment(
            "netbird-proxy",
            metadata=ObjectMetaArgs(
                namespace=self.vpn_ns.metadata.name,
            ),
            spec=DeploymentSpecArgs(
                selector=LabelSelectorArgs(match_labels={"app": "netbird-proxy"}),
                strategy=DeploymentStrategyArgs(type="Recreate"),
                replicas=1,
                template=PodTemplateSpecArgs(
                    metadata=ObjectMetaArgs(
                        labels={"app": "netbird-proxy"},
                    ),
                    spec=PodSpecArgs(
                        containers=[
                            ContainerArgs(
                                name="netbird-proxy",
                                image=f"netbirdio/netbird:{SoftwareVersion.NETBIRD.value}",
                                env=[
                                    EnvVarArgs(
                                        name="NB_SETUP_KEY",
                                        value_from=EnvVarSourceArgs(
                                            secret_key_ref=SecretKeySelectorArgs(
                                                name="netbird-setup-key",
                                                key="setup_key",
                                            )
                                        ),
                                    ),
                                    EnvVarArgs(
                                        name="NB_MANAGEMENT_URL",
                                        value=netbird_config.apply(
                                            lambda config: config.get("management_url")
                                            or NETBIRD_CLOUD_MANAGEMENT_URL
                                        ),
                                    ),
                                    EnvVarArgs(
                                        name="NB_HOSTNAME",
                                        value=netbird_config.apply(
                                            lambda config: config["hostname"]
                                        ),
                                    ),
                                ],
                                volume_mounts=[
                                    VolumeMountArgs(
                                        name="netbird-data",
                                        mount_path="/var/lib/netbird",
                                    ),
                                ],
                                security_context=SecurityContextArgs(
                                    capabilities=CapabilitiesArgs(
                                        add=[
                                            "NET_ADMIN",
                                            "SYS_RESOURCE",
                                            "SYS_ADMIN",
                                        ]
                                    ),
                                ),
                            ),
                            ContainerArgs(
                                name="haproxy",
                                image=f"haproxy:{SoftwareVersion.HAPROXY.value}",
                                # The metrics frontend binds to this address
                                env=[
                                    EnvVarArgs(
                                        name="POD_IP",
                                        value_from=EnvVarSourceArgs(
                                            field_ref=ObjectFieldSelectorArgs(
                                                field_path="status.podIP"
                                            )
                                        ),
                                    ),
                                ],
                                ports=[
                                    ContainerPortArgs(
                                        container_port=8000, protocol="TCP"
                                    ),
                                    ContainerPortArgs(
                                        container_port=6443, protocol="TCP"
                                    ),
                                    ContainerPortArgs(
                                        name="metrics",
                                        container_port=8404,
                                        protocol="TCP",
                                    ),
                                ],
                                volume_mounts=[
                                    VolumeMountArgs(
                                        name="haproxy-config",
                                        mount_path="/usr/local/etc/haproxy/haproxy.cfg",
                                        sub_path="haproxy.cfg",
                                    ),
                                ],
                            ),
                        ],
                        volumes=[
                            VolumeArgs(
                                name="netbird-data",
                                persistent_volume_claim=PersistentVolumeClaimVolumeSourceArgs(
                                    claim_name=self.netbird_data_volume.metadata.name
                                ),
                            ),
                            VolumeArgs(
                                name="haproxy-config",
                                config_map=ConfigMapVolumeSourceArgs(
                                    name=self.haproxy_config.metadata.name
                                ),
                            ),
                        ],
                    ),
                ),
            ),
            opts=ResourceOptions.merge(
                child_opts,
                ResourceOptions(
                    depends_on=[
                        self.haproxy_config,
                        self.netbird_data_volume,
                        setup_key_secret,
                        self.vpn_ns,
                    ]
                ),
            ),
        )
