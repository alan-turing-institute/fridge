import pulumi
import components

config = pulumi.Config()
azure_config = pulumi.Config("azure-native")

stack_outputs = components.StackOutputs(
    "stack-outputs",
    args=components.StackOutputsArgs(config=config),
)

dns_zone = components.PrivateDNSZone(
    "private-dns-zone",
    args=components.PrivateDNSZoneArgs(
        resource_group_name=config.require("azure_resource_group"),
        zone_name="aks-dual.fridge.develop.turingsafehaven.ac.uk",
        stack_outputs=stack_outputs,
    ),
)

# The firewall restricts isolated cluster egress on port 443 to the FQDNs needed
# for node bootstrapping. Without it, isolated nodes can reach any Internet
# destination on port 443, so only disable it on dev clusters.
if config.get_bool("enable_firewall", True):
    firewall = components.Firewall(
        "firewall",
        args=components.FirewallArgs(
            config=config,
            location=azure_config.require("location"),
            resource_group_name=config.require("azure_resource_group"),
            stack_outputs=stack_outputs,
        ),
    )
else:
    pulumi.log.warn(
        "enable_firewall is false: isolated cluster nodes can reach any Internet host on port 443"
    )

nsg_rules = components.NetworkSecurityRules(
    "network-security-rules",
    args=components.NetworkSecurityRulesArgs(
        config=config,
        location=azure_config.require("location"),
        resource_group_name=config.require("azure_resource_group"),
        stack_outputs=stack_outputs,
    ),
)
