from pulumi import ComponentResource, Output, ResourceOptions
from pulumi_kubernetes.core.v1 import Namespace
from pulumi_kubernetes.yaml import ConfigGroup
from string import Template

from enums import SoftwareVersion


class DNSConfigArgs:
    def __init__(
        self,
        config_ns: Namespace,
        harbor_fqdn: Output[str],
        harbor_ip: Output[str],
    ) -> None:
        self.config_ns = config_ns
        self.harbor_fqdn = harbor_fqdn
        self.harbor_ip = harbor_ip


class DNSConfig(ComponentResource):
    def __init__(
        self,
        name: str,
        args: DNSConfigArgs,
        opts: ResourceOptions | None = None,
    ):
        super().__init__("fridge:DNSConfig", name, {}, opts)
        child_opts = ResourceOptions.merge(opts, ResourceOptions(parent=self))

        yaml_template = open("k8s/dnsconfig/node_hosts.yaml", "r").read()

        # Render the DaemonSet template with the harbor FQDN and IP, then deploy it.
        # The DaemonSet writes the harbor entry into /etc/hosts on every node so
        # that containerd (which uses the OS resolver via systemd-resolved) can
        # resolve the harbor FQDN to the internal IP address for image pulls.
        node_hosts_config = Output.all(
            namespace=args.config_ns.metadata.name,
            harbor_fqdn=args.harbor_fqdn,
            harbor_ip=args.harbor_ip,
        ).apply(
            lambda args: Template(yaml_template).substitute(
                namespace=args["namespace"],
                harbor_fqdn=args["harbor_fqdn"],
                harbor_ip=args["harbor_ip"],
                busybox_image=f"busybox@{SoftwareVersion.BUSYBOX.value}",
                pause_image=f"registry.k8s.io/pause@{SoftwareVersion.PAUSE.value}",
            )
        )

        self.configure_node_hosts = node_hosts_config.apply(
            lambda yaml_content: ConfigGroup(
                "configure-node-hosts",
                yaml=[yaml_content],
                opts=ResourceOptions.merge(
                    child_opts,
                    ResourceOptions(
                        depends_on=[args.config_ns],
                    ),
                ),
            )
        )

        self.register_outputs({})
