# Kubernetes + GitOps deployment

Mirrors the compose stack with Operator CRs. The Prometheus Operator **watches** `ServiceMonitor`, `PodMonitor`,
`PrometheusRule`, `AlertmanagerConfig`, **generates** the Prometheus config and **manages** Prometheus and Alertmanager.

```bash
# 1. Cluster monitoring stack (operator + CRDs + Prometheus + Alertmanager + Grafana); release name must be "kps"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install kps prometheus-community/kube-prometheus-stack -n monitoring --create-namespace

# 2. Build and push images (CI does this on a v* tag), or for kind:
docker build -t ghcr.io/example/aurevia-payments:1.0.0 --build-arg MODULE=payments.app services
docker build -t ghcr.io/example/aurevia-fraud:1.0.0    --build-arg MODULE=fraud.app    services
docker build -t ghcr.io/example/aurevia-ledger:1.0.0   --build-arg MODULE=ledger.worker services
docker build -t ghcr.io/example/aurevia-alert-sink:1.0.0 tools/alert-sink
kind load docker-image ghcr.io/example/aurevia-payments:1.0.0 ghcr.io/example/aurevia-fraud:1.0.0 \
  ghcr.io/example/aurevia-ledger:1.0.0 ghcr.io/example/aurevia-alert-sink:1.0.0

# 3a. Apply directly
kubectl apply -k k8s/overlays/prod
# 3b. ...or let ArgoCD (GitOps) own it
kubectl apply -n argocd -f argocd/application.yaml

# 4. Verify
kubectl -n aurevia get pods,hpa,pdb,servicemonitor,prometheusrule
kubectl -n monitoring port-forward svc/kps-kube-prometheus-stack-prometheus 9090
```

Notes
- `50-prometheusrule.yaml` and `60-generated-config.yaml` are generated: edit `prometheus/rules/*.yml`, `db/init.sql`
  or `gateway/nginx.conf`, then run `make gen` (CI fails if they are stale).
- Logs and traces: point `OTLP_ENDPOINT` in `00-core.yaml` at your Tempo/collector and ship logs with your cluster's
  log agent (Promtail/Alloy) to Loki. The dashboards in `grafana/dashboards/` can be loaded via the Grafana sidecar.
- `00-core.yaml` contains a demo Secret. Replace it with External Secrets / Sealed Secrets before production.
- Container-level alert `ContainerRestartLoop` targets compose names; on Kubernetes use kube-state-metrics
  (`kube_pod_container_status_restarts_total`).
