from enum import Enum, unique


@unique
class K8sEnvironment(Enum):
    AKS = "AKS"
    DAWN = "Dawn"
    K3S = "K3s"
    ZENITH = "Zenith"


@unique
class PodSecurityStandard(Enum):
    RESTRICTED = {"pod-security.kubernetes.io/enforce": "restricted"}
    PRIVILEGED = {"pod-security.kubernetes.io/enforce": "privileged"}


@unique
class TlsEnvironment(Enum):
    STAGING = "staging"
    PRODUCTION = "production"
    DEVELOPMENT = "development"


tls_issuer_names = {
    TlsEnvironment.STAGING: "letsencrypt-staging",
    TlsEnvironment.PRODUCTION: "letsencrypt-prod",
    TlsEnvironment.DEVELOPMENT: "dev-issuer",
}


class SoftwareVersion(Enum):
    # renovate: datasource=helm depName=gpu-operator-charts registryUrl=https://rocm.github.io/gpu-operator
    AMD_GPU_OPERATOR = "1.5.1"

    # renovate: datasource=helm depName=argo-workflows registryUrl=https://argoproj.github.io/argo-helm
    ARGO_WORKFLOWS = "2.0.6"  # Corresponds to Argo Workflows v4.1.3

    # Image for the init container that writes containerd's registry config onto AKS nodes
    # renovate: datasource=docker depName=mcr.microsoft.com/azurelinux/base/core tag=3.0
    AZURELINUX_CORE = (
        "sha256:3d80808f5246bec33b0ba1c13c11ae5639fb322520b4781a8ca8e061e3817cf9"
    )

    # Image for the init containers that write registry and /etc/hosts config onto k3s nodes
    # renovate: datasource=docker depName=busybox tag=1.38.0
    BUSYBOX = "sha256:a46257e06c82ad85242d0d38077d0a52d9896389ca60a1a59d3463db586e5fa4"

    # renovate: datasource=helm depName=cert-manager registryUrl=https://charts.jetstack.io
    CERT_MANAGER = "v1.21.3"

    # renovate: datasource=docker depName=curlimages/curl
    CURL = "8.23.0"

    # renovate: datasource=docker depName=ghcr.io/alan-turing-institute/fridge
    FRIDGE_API = "0.9.0"

    # renovate: datasource=docker depName=haproxy
    HAPROXY = "3.5.0"

    # renovate: datasource=helm depName=intel-device-plugins-operator registryUrl=https://intel.github.io/helm-charts
    INTEL_GPU_OPERATOR = "0.37.1"

    # renovate: datasource=helm depName=longhorn registryUrl=https://charts.longhorn.io
    LONGHORN = "1.9.0"

    # renovate: datasource=helm depName=node-feature-discovery registryUrl=https://kubernetes-sigs.github.io/node-feature-discovery/charts
    NODE_FEATURE_DISCOVERY = "0.18.3"

    # Pause images for the node configuration DaemonSets (registry.k8s.io on k3s, MCR on AKS)
    # renovate: datasource=docker depName=registry.k8s.io/pause tag=3.8
    PAUSE = "sha256:9001185023633d17a2f98ff69b6ff2615b8ea02a825adffa40422f51dfdcde9d"

    # renovate: datasource=docker depName=mcr.microsoft.com/oss/kubernetes/pause tag=3.9
    PAUSE_MCR = (
        "sha256:a67d781a5a51290a56f6fb603b8ac9509abce8948d5a52ff3e02e8669a83180d"
    )

    # renovate: datasource=helm depName=seaweedfs registryUrl=https://seaweedfs.github.io/seaweedfs/helm
    SEAWEEDFS = "4.51.0"

    # renovate: datasource=helm depName=trust-manager registryUrl=https://charts.jetstack.io
    TRUST_MANAGER = "v0.26.0"
