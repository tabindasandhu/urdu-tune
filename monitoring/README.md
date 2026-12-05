# Monitoring Urdu Tune's Kubeflow pipelines with Prometheus and Grafana

**Scenario.** The Urdu Tune team runs its data pipelines on Kubeflow. Nobody could tell how much CPU a
pipeline uses, whether the Kubeflow API is healthy, or when a step fails. This folder makes all three
visible: a local Kubernetes cluster runs Kubeflow Pipelines, and Prometheus + Grafana watch it.

```
kind cluster "mlops-lab" (Kubernetes inside Docker)
├── namespace kubeflow     Kubeflow Pipelines: API server (ml-pipeline:8888), UI, Argo, MinIO, MySQL
│                          + the Urdu Tune pipeline's step pods
└── namespace monitoring   kube-prometheus-stack: Prometheus, Grafana, Alertmanager,
                           kube-state-metrics, node-exporter, Prometheus Operator
     ServiceMonitor kfp-api      -> Prometheus scrapes ml-pipeline:8888/metrics
     PrometheusRule kfp-alerts   -> 2 alerts, sent to Alertmanager
     ConfigMap kfp-health-dashboard -> Grafana dashboard "Kubeflow Pipelines Health"
```

| File | What it is |
|---|---|
| `setup-wsl.sh` | One-time install of kind, kubectl, Helm and Python venv inside WSL Ubuntu |
| `lab.sh` | Runs steps 1 to 7, checks each one, saves outputs to `logs/`, pauses for each screenshot |
| `urdu_tune_pipeline.py` | The Kubeflow pipeline (KFP SDK v2): `extract-features` then `check-speaker-leakage` |
| `kfp-servicemonitor.yaml` | Makes Prometheus scrape the KFP API server |
| `kfp-alerts.yaml` | Two alert rules: failed step, API server down |
| `kubeflow-pipelines-health.json` | Exported Grafana dashboard (4 panels) |
| `grafana-dashboard-configmap.yaml` | Same dashboard, loaded into Grafana automatically |
| `tests/alert-rules-test.yml` | promtool unit test proving the alerts fire when they should |

## Run it

On Windows: Docker Desktop with **Settings → Resources → WSL integration → Ubuntu** turned on. Give WSL at
least 8 GB: create `C:\Users\HP\.wslconfig` with
```
[wsl2]
memory=10GB
processors=4
```
then `wsl --shutdown` in PowerShell and reopen Ubuntu. Inside Ubuntu:
```bash
cd /mnt/c/Users/HP/urdu-tune/monitoring
bash setup-wsl.sh      # once
./lab.sh all           # steps 1-7; take each screenshot when it says SCREENSHOT
./lab.sh clean-failed  # after the last screenshot
```

---

## Step 1: Kubernetes cluster

**What happens.** `kind create cluster --name mlops-lab` starts a one-node Kubernetes cluster inside a
Docker container. **Output:** node `mlops-lab-control-plane` = `Ready`; all `kube-system` pods `Running`.

**Explain it.** Kubernetes runs containers and keeps them running; kind ("Kubernetes in Docker") gives a
real cluster on a laptop with no cloud account. `kube-system` holds the cluster's own parts: the API
server (everything talks to it), etcd (the cluster's database), the scheduler (picks a node for each pod),
CoreDNS (service names → IPs).

## Step 2: Kubeflow Pipelines (standalone, v2.18.3)

**What happens.** Two `kubectl apply -k` commands: first the cluster-wide resources (custom resource types),
then KFP itself. **Output:** every pod in `kubeflow` is `Running`; service `ml-pipeline` has ports 8888
(HTTP + `/metrics`) and 8887 (gRPC).

**Explain it.** Standalone KFP = the pipeline engine and UI without the full Kubeflow platform, light
enough for a laptop. Its parts: `ml-pipeline` (API server: stores pipelines and runs), `ml-pipeline-ui`,
Argo Workflows (turns each pipeline step into a pod), MySQL (metadata), MinIO (artifacts, S3-compatible).
We wait for the CRD first because KFP's manifests use that resource type; applying them earlier fails.

## Step 3: Prometheus + Grafana (kube-prometheus-stack)

**What happens.** One Helm chart installs Prometheus, Grafana, Alertmanager, kube-state-metrics,
node-exporter and the Prometheus Operator. **Output:** all pods in `monitoring` Running; the `up` query
returns one series per scrape target, most = 1.

**Explain it.**
- **Prometheus** pulls ("scrapes") metrics from `/metrics` endpoints every 30 s and stores them as time series.
- **Grafana** draws dashboards from Prometheus queries. **Alertmanager** receives alerts and routes them.
- **kube-state-metrics** turns Kubernetes objects into metrics (e.g. `kube_pod_status_phase`);
  **cAdvisor** (in the kubelet) gives container CPU/memory.
- **Prometheus Operator** adds `ServiceMonitor` and `PrometheusRule` resource types, so scraping and alerting
  are configured with YAML in Git instead of editing Prometheus's config file.
- The three `...NilUsesHelmValues=false` flags let Prometheus pick up ServiceMonitors and rules from *any*
  namespace, not only ones created by this Helm release. Without them our `kubeflow` ServiceMonitor is ignored.
- `up` = 1 if the last scrape of a target worked, 0 if not.

## Step 4: The Urdu Tune pipeline

**What happens.** `urdu_tune_pipeline.py` is compiled to `urdu_tune_pipeline.yaml`, uploaded to KFP, and run
with `burn_seconds=180`. **Output:** run `healthy-burn180s` = Succeeded; two step pods `Completed`.

| Step | What it does | Why it is in the lab |
|---|---|---|
| `extract-features` | Computes 80-band log-mel spectrograms (25 ms windows, 10 ms hop, 16 kHz), the input format Whisper uses, for N seconds | CPU-heavy: about 1 core (limit set to 1), so it shows as a spike |
| `check-speaker-leakage` | Fails if any speaker is in both train and test (Urdu Tune's real data-quality rule) | With `inject_leakage=true` it fails, which fires the alert |

**Explain it.** Each `@dsl.component` becomes its own container/pod; Argo runs them in order because the
gate uses the feature step's output. Caching is turned off so every run really does the work. The failure is
a realistic one: a test speaker leaked into training would inflate test scores, so the dataset is rejected.

## Step 5: ServiceMonitor for the KFP API server

**What happens.** We confirm `ml-pipeline:8888/metrics` serves Prometheus metrics (`go_goroutines`,
`process_resident_memory_bytes`...), label the service `monitoring=kfp-api`, and apply
`kfp-servicemonitor.yaml`. **Output:** target `serviceMonitor/kubeflow/kfp-api/0` = UP;
`up{namespace="kubeflow"}` = 1.

**Explain it.** Pod CPU/memory already came from cAdvisor, but that says nothing about whether *Kubeflow
itself* works. A ServiceMonitor says "scrape every Service with label X, port Y, path Z". The operator
turns it into Prometheus config. It selects by label and *port name* (`http`), not number, so the port can
change without breaking monitoring.

## Step 6: PromQL + Grafana dashboard

| Panel | PromQL | What it shows |
|---|---|---|
| CPU per pod (cores) | `sum(rate(container_cpu_usage_seconds_total{namespace="kubeflow", container!=""}[5m])) by (pod)` | `extract-features` rises to about 1 core during the run, then drops |
| Memory per pod | `sum(container_memory_working_set_bytes{namespace="kubeflow", container!=""}) by (pod)` | Memory actually in use (what the OOM killer looks at), unit Bytes (IEC) |
| Pods by phase | `sum(kube_pod_status_phase{namespace="kubeflow"}) by (phase)` | How many pods are Running / Succeeded / Failed / Pending |
| KFP API server up | `up{namespace="kubeflow", service="ml-pipeline"}` | 1 → green UP, 0 → red DOWN (value mapping) |

**Explain the CPU query.** `container_cpu_usage_seconds_total` is a counter (only goes up: total CPU-seconds
used). `rate(...[5m])` turns it into CPU-seconds per second over 5 minutes, i.e. **cores in use**.
`container!=""` drops the pod-level total so it isn't counted twice. `sum by (pod)` adds the containers in
each pod. Because of the 5-minute window, the curve rises and falls gradually rather than instantly.

The dashboard is in Git twice: `kubeflow-pipelines-health.json` (Grafana export) and a ConfigMap that
Grafana's sidecar loads automatically: **dashboards as code**, so a rebuilt cluster has it back without clicking.

## Step 7: Alerts

**What happens.** `kfp-alerts.yaml` adds two rules. A failing run (`burn_seconds=30`, `inject_leakage=true`)
makes the `check-speaker-leakage` pod end `Failed`. **Output:** `KubeflowPipelineStepFailed` goes
Inactive → Pending → Firing and appears in Alertmanager.

| Alert | Expression | `for` | Meaning |
|---|---|---|---|
| KubeflowPipelineStepFailed | `sum(kube_pod_status_phase{namespace="kubeflow", phase="Failed"}) > 0` | 1m | a step pod failed |
| KubeflowApiServerDown | `up{namespace="kubeflow", service="ml-pipeline"} == 0` | 2m | Prometheus can't reach the API server |

**Explain it.** *Inactive* = expression false. *Pending* = true but not yet for the whole `for` time.
*Firing* = true for the full `for` time, so it's sent to Alertmanager. `for` stops one-off blips from
paging anyone. Prometheus decides **when** to alert; Alertmanager decides **who** hears about it (grouping,
silencing, routing to email/Slack). The alert keeps firing while the failed pod exists, so
`./lab.sh clean-failed` clears it. The rules are unit-tested with `promtool test rules` (`tests/`).

---

## Likely evaluator questions

- **Why Prometheus pulls instead of apps pushing?** Prometheus knows what *should* be there, so a dead target shows up as `up == 0` instead of just going quiet.
- **Counter vs gauge?** Counter only increases (CPU seconds, requests): use `rate()`. Gauge goes up and down (memory, pods by phase): use directly.
- **Why `kube_pod_status_phase` and not a KFP metric?** It comes from Kubernetes itself, so it catches failures of any step and works even if KFP changes its own metrics.
- **What would you add in production?** Alertmanager routes to Slack/email, Grafana persistence, per-pipeline labels, alerts on run duration, and monitoring the Urdu Tune inference API (latency, error rate).
- **Limitation of the failed-step alert?** It counts failed pods, so it stays firing until they're cleaned up, and it can't say *which* pipeline failed without adding the pod name to the alert's labels.
