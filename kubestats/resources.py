"""The API resources kubestats reads, with the versions to try in order."""
from __future__ import annotations

from .models import GVR

# Core and built-in APIs
NAMESPACES = GVR("", ("v1",), "namespaces", namespaced=False)
PODS = GVR("", ("v1",), "pods")
SERVICE_ACCOUNTS = GVR("", ("v1",), "serviceaccounts")
PVCS = GVR("", ("v1",), "persistentvolumeclaims")
RESOURCE_QUOTAS = GVR("", ("v1",), "resourcequotas")
LIMIT_RANGES = GVR("", ("v1",), "limitranges")
DEPLOYMENTS = GVR("apps", ("v1",), "deployments")
STATEFULSETS = GVR("apps", ("v1",), "statefulsets")
DAEMONSETS = GVR("apps", ("v1",), "daemonsets")
JOBS = GVR("batch", ("v1",), "jobs")
CRONJOBS = GVR("batch", ("v1",), "cronjobs")
HPAS = GVR("autoscaling", ("v2",), "horizontalpodautoscalers")
PDBS = GVR("policy", ("v1",), "poddisruptionbudgets")
NETWORK_POLICIES = GVR("networking.k8s.io", ("v1",), "networkpolicies")
INGRESSES = GVR("networking.k8s.io", ("v1",), "ingresses")
CRDS = GVR("apiextensions.k8s.io", ("v1",), "customresourcedefinitions", namespaced=False)

# Gateway API
GATEWAYS = GVR("gateway.networking.k8s.io", ("v1", "v1beta1"), "gateways")
HTTP_ROUTES = GVR("gateway.networking.k8s.io", ("v1", "v1beta1"), "httproutes")
GRPC_ROUTES = GVR("gateway.networking.k8s.io", ("v1", "v1alpha2"), "grpcroutes")

# Autoscaling add-ons
VPAS = GVR("autoscaling.k8s.io", ("v1",), "verticalpodautoscalers")
KEDA_SCALED_OBJECTS = GVR("keda.sh", ("v1alpha1",), "scaledobjects")

# GitOps
HELM_RELEASES = GVR("helm.toolkit.fluxcd.io", ("v2", "v2beta2", "v2beta1"), "helmreleases")
KUSTOMIZATIONS = GVR("kustomize.toolkit.fluxcd.io", ("v1", "v1beta2", "v1beta1"), "kustomizations")
ARGOCD_APPLICATIONS = GVR("argoproj.io", ("v1alpha1",), "applications")

# OpenShift
OC_PROJECTS = GVR("project.openshift.io", ("v1",), "projects", namespaced=False)
OC_ROUTES = GVR("route.openshift.io", ("v1",), "routes")
OC_DEPLOYMENTCONFIGS = GVR("apps.openshift.io", ("v1",), "deploymentconfigs")

# Istio
_ISTIO = ("v1", "v1beta1", "v1alpha3")
VIRTUAL_SERVICES = GVR("networking.istio.io", _ISTIO, "virtualservices")
DESTINATION_RULES = GVR("networking.istio.io", _ISTIO, "destinationrules")
ISTIO_GATEWAYS = GVR("networking.istio.io", _ISTIO, "gateways")
SERVICE_ENTRIES = GVR("networking.istio.io", _ISTIO, "serviceentries")
WORKLOAD_ENTRIES = GVR("networking.istio.io", _ISTIO, "workloadentries")
SIDECARS = GVR("networking.istio.io", _ISTIO, "sidecars")
ENVOY_FILTERS = GVR("networking.istio.io", ("v1alpha3",), "envoyfilters")
TELEMETRIES = GVR("telemetry.istio.io", ("v1", "v1alpha1"), "telemetries")
PEER_AUTHENTICATIONS = GVR("security.istio.io", ("v1", "v1beta1"), "peerauthentications")
AUTHORIZATION_POLICIES = GVR("security.istio.io", ("v1", "v1beta1"), "authorizationpolicies")
REQUEST_AUTHENTICATIONS = GVR("security.istio.io", ("v1", "v1beta1"), "requestauthentications")
