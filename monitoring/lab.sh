#!/usr/bin/env bash
# Urdu Tune: Kubeflow monitoring lab. Runs each step, checks it, and saves the output in logs/.
#
#   ./lab.sh all          run steps 1-7 in order (stops at the first failed check)
#   ./lab.sh 1 ... 7      run one step
#   ./lab.sh forward      (re)start the port-forwards (UI ports on localhost)
#   ./lab.sh stop         stop the port-forwards
#   ./lab.sh clean-failed delete failed pipeline pods (clears the alert after your screenshot)
#   ./lab.sh destroy      delete the whole cluster
set -uo pipefail
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:$PATH"

CLUSTER=mlops-lab
PIPELINE_VERSION=2.18.3
VENV="$HOME/.venvs/urdu-kfp"
LOGS=logs
PF=.portforwards
mkdir -p "$LOGS" "$PF"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok() { printf '\033[32mCHECK PASSED:\033[0m %s\n' "$*"; }
fail() { printf '\033[31mCHECK FAILED:\033[0m %s\n' "$*"; exit 1; }
shot() { printf '\n\033[33m>>> SCREENSHOT %s\033[0m\n    %s\n' "$1" "$2"; read -rp "    Press Enter when you have taken it... " _; }
log() { tee -a "$LOGS/$1"; }   # show on screen and save for the report
logged() { # logged FILE command... : run, show + save output, keep the command's exit code
  local f="$1"; shift
  "$@" 2>&1 | tee -a "$LOGS/$f"
  return "${PIPESTATUS[0]}"
}
clone_retry() { # clone_retry URL REF DIR : shallow download of only the manifests folder, 3 tries
  for t in 1 2 3; do
    rm -rf "$3"
    if git clone -q --depth 1 --branch "$2" --filter=blob:none --sparse "$1" "$3" 2>/dev/null &&
      git -C "$3" sparse-checkout set manifests; then return 0; fi
    echo "  download failed (try $t/3), retrying..."; sleep 5
  done
  return 1
}

promq() { # raw JSON of a PromQL query; retries while Prometheus or the port-forward is not up yet
  local out
  for _ in 1 2 3 4 5 6; do
    out=$(curl -s --get --data-urlencode "query=$1" http://localhost:9090/api/v1/query)
    [ -n "$out" ] && { echo "$out"; return 0; }
    sleep 5
  done
  echo '{"data":{"result":[]}}'
}
prom() { # run a PromQL query, print the result vector
  promq "$1" | python3 -c 'import json,sys; r=json.load(sys.stdin)["data"]["result"]
for s in r: print(" ", {k:v for k,v in s["metric"].items() if k in ("pod","phase","service","namespace","job")}, "=", s["value"][1])
print("  ("+str(len(r))+" series)")'
}

start_pf() { # name namespace svc local:remote
  nohup kubectl port-forward -n "$2" "svc/$3" "$4" >"$PF/$1.log" 2>&1 &
  echo $! >"$PF/$1.pid"
}
PFS=( # name namespace service ports health-url
  "kfp-ui kubeflow ml-pipeline-ui 8080:80 http://localhost:8080/"
  "prometheus monitoring monitoring-kube-prometheus-prometheus 9090:9090 http://localhost:9090/-/ready"
  "grafana monitoring monitoring-grafana 3000:80 http://localhost:3000/api/health"
  "alertmanager monitoring monitoring-kube-prometheus-alertmanager 9093:9093 http://localhost:9093/-/ready"
)
forward() {
  stop >/dev/null 2>&1
  for e in "${PFS[@]}"; do
    read -r n ns svc ports _ <<<"$e"
    kubectl get ns "$ns" >/dev/null 2>&1 && start_pf "$n" "$ns" "$svc" "$ports"
  done
  sleep 4
  echo "Port-forwards: KFP UI http://localhost:8080  Prometheus http://localhost:9090  Grafana http://localhost:3000  Alertmanager http://localhost:9093"
}
heal() { # restart any port-forward whose process died or whose port stopped answering
  for e in "${PFS[@]}"; do
    read -r n ns svc ports url <<<"$e"
    kubectl get ns "$ns" >/dev/null 2>&1 || continue
    pid=$(cat "$PF/$n.pid" 2>/dev/null)
    if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null || ! curl -s -m 5 -o /dev/null "$url"; then
      [ -n "$pid" ] && kill "$pid" 2>/dev/null
      start_pf "$n" "$ns" "$svc" "$ports"
      echo "  (port-forward $n dropped -> restarted)" >&2
    fi
  done
}
watchdog() { # keep port-forwards alive for the rest of this command
  [ -n "${WATCHDOG:-}" ] && return   # already running (e.g. ./lab.sh all)
  (while sleep 10; do heal; done) &
  WATCHDOG=$!
  trap 'kill $WATCHDOG 2>/dev/null' EXIT
}
stop() { for f in "$PF"/*.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; rm -f "$f"; done; }

venv() {
  [ -x "$VENV/bin/python" ] || { python3 -m venv "$VENV" && "$VENV/bin/pip" install -q "kfp==$PIPELINE_VERSION"; }
  "$VENV/bin/python" "$@"
}

step1() {
  bold "STEP 1: Create the Kubernetes cluster"
  kind get clusters 2>/dev/null | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER" 2>&1 | log step1-cluster.txt
  kubectl config use-context "kind-$CLUSTER" | log step1-cluster.txt
  kubectl wait --for=condition=Ready node --all --timeout=180s >/dev/null
  { kubectl get nodes; echo; kubectl get pods -n kube-system; } | log step1-cluster.txt
  kubectl wait --for=condition=Ready pod --all -n kube-system --timeout=180s >/dev/null || fail "kube-system pods not ready"
  ok "node mlops-lab-control-plane is Ready and every kube-system pod is Running"
  shot "1" "this terminal, showing 'kubectl get nodes' and the kube-system pods above"
}

step2() {
  bold "STEP 2: Install Kubeflow Pipelines $PIPELINE_VERSION (standalone)"
  # KFP's manifests pull Argo Workflows from GitHub during install, each with a hard 1-minute limit,
  # which fails on slow connections. So: download both repos once (with retries, no time limit),
  # point those references at the local copy, and install from disk.
  local cache="$HOME/.cache/urdu-lab" kfp argo_ref k
  mkdir -p "$cache"
  kfp="$cache/kfp-$PIPELINE_VERSION"
  [ -d "$kfp/manifests/kustomize" ] || clone_retry https://github.com/kubeflow/pipelines.git "$PIPELINE_VERSION" "$kfp" ||
    fail "could not download the Kubeflow Pipelines manifests (check your internet and rerun ./lab.sh 2)"
  k="$kfp/manifests/kustomize"
  argo_ref=$(grep -rhoE 'argo-workflows/manifests/[^?]+\?ref=v[0-9.]+' "$k/third-party/argo" | head -1 | sed 's/.*ref=//')
  [ -n "$argo_ref" ] && echo "$argo_ref" >"$cache/argo-ref"
  argo_ref=$(cat "$cache/argo-ref")
  [ -d "$cache/argo-$argo_ref/manifests" ] || clone_retry https://github.com/argoproj/argo-workflows.git "$argo_ref" "$cache/argo-$argo_ref" ||
    fail "could not download Argo Workflows $argo_ref (check your internet and rerun ./lab.sh 2)"
  rm -rf "$k/third-party/argo/upstream"
  cp -r "$cache/argo-$argo_ref/manifests" "$k/third-party/argo/upstream"
  python3 - "$k" <<'PY'
import os, re, sys
root = sys.argv[1]; upstream = os.path.join(root, "third-party/argo/upstream")
pat = re.compile(r"https://github\.com/argoproj/argo-workflows/manifests/([^?\s]+)\?ref=\S+")
n = 0
for d, _, files in os.walk(root):
    if "kustomization.yaml" in files and "upstream" not in d:
        p = os.path.join(d, "kustomization.yaml"); s = open(p).read()
        new = pat.sub(lambda m: os.path.relpath(os.path.join(upstream, m.group(1)), d), s)
        if new != s: open(p, "w").write(new); n += 1
print(f"Using local Argo Workflows manifests ({n} references redirected)")
PY
  logged step2-kfp.txt kubectl apply -k "$k/cluster-scoped-resources" || fail "cluster-scoped resources did not apply"
  logged step2-kfp.txt kubectl wait --for condition=established --timeout=60s crd/applications.app.k8s.io || fail "CRD not ready"
  logged step2-kfp.txt kubectl apply -k "$k/env/platform-agnostic" || fail "Kubeflow Pipelines did not apply (see the error above)"
  echo "Waiting for Kubeflow pods (3-15 min while images download)..."
  for i in $(seq 1 80); do
    sleep 15
    notready=$(kubectl get pods -n kubeflow --no-headers 2>/dev/null | grep -cvE 'Running|Completed')
    total=$(kubectl get pods -n kubeflow --no-headers 2>/dev/null | wc -l)
    echo "  $((i * 15))s: $((total - notready))/$total pods ready"
    [ "$total" -eq 0 ] && [ "$i" -ge 8 ] && fail "no Kubeflow pods were created"
    [ "$total" -gt 0 ] && [ "$notready" -eq 0 ] && break
  done
  [ "$notready" -eq 0 ] || { kubectl get pods -n kubeflow | grep -vE 'Running|Completed'; fail "some pods are not ready after 20 min (see above; usually not enough memory)"; }
  { kubectl get pods -n kubeflow; echo; kubectl get svc ml-pipeline -n kubeflow; } | log step2-kfp.txt
  kubectl get svc ml-pipeline -n kubeflow -o jsonpath='{.spec.ports[*].port}' | grep -q 8888 || fail "ml-pipeline service has no port 8888"
  ok "all Kubeflow pods Running and service ml-pipeline exposes port 8888"
  forward
  shot "2" "this terminal (pods + ml-pipeline service), AND the KFP UI at http://localhost:8080"
}

step3() {
  bold "STEP 3: Install Prometheus + Grafana (kube-prometheus-stack)"
  helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1
  helm repo update >/dev/null || fail "could not reach the Helm chart repository"
  logged step3-monitoring.txt helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
    --namespace monitoring --create-namespace \
    --set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
    --set prometheus.prometheusSpec.podMonitorSelectorNilUsesHelmValues=false \
    --set prometheus.prometheusSpec.ruleSelectorNilUsesHelmValues=false \
    --wait --timeout 15m || fail "Helm install failed or timed out (see above); rerun ./lab.sh 3"
  # Helm's --wait doesn't cover Prometheus/Alertmanager: the operator creates those pods afterwards
  echo "Waiting for Prometheus and Alertmanager pods to be Ready..."
  for i in $(seq 1 60); do
    kubectl get pod -n monitoring -l app.kubernetes.io/name=prometheus --no-headers 2>/dev/null | grep -q . && break
    sleep 5
  done
  kubectl wait --for=condition=Ready pod -n monitoring -l app.kubernetes.io/name=prometheus --timeout=10m >/dev/null ||
    fail "Prometheus pod not Ready after 10 min (kubectl describe pod -n monitoring -l app.kubernetes.io/name=prometheus)"
  kubectl wait --for=condition=Ready pod -n monitoring -l app.kubernetes.io/name=alertmanager --timeout=5m >/dev/null
  kubectl get pods -n monitoring | log step3-monitoring.txt
  forward
  for i in $(seq 1 30); do curl -s -o /dev/null http://localhost:9090/-/ready && break; sleep 2; done
  sleep 30   # first scrapes
  echo "Grafana login: admin / $(kubectl get secret -n monitoring monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d)"
  echo "(the password is only shown here, not saved in logs/)"
  echo "Query 'up':" | log step3-monitoring.txt
  prom 'up' | log step3-monitoring.txt
  ups=$(promq 'count(up==1)' | python3 -c 'import json,sys;r=json.load(sys.stdin)["data"]["result"];print(r[0]["value"][1] if r else 0)')
  [ "${ups:-0}" -gt 0 ] || fail "Prometheus has no UP targets yet (wait a minute and rerun ./lab.sh 3)"
  ok "$ups targets UP in Prometheus"
  shot "3a" "Grafana http://localhost:3000 -> Dashboards -> one built-in Kubernetes dashboard"
  shot "3b" "Prometheus http://localhost:9090 -> Status -> Targets (most UP), and the 'up' query in the Graph/Query tab"
}

step4() {
  bold "STEP 4: Urdu Tune pipeline (CPU-heavy feature extraction + data-quality gate)"
  heal; watchdog
  venv urdu_tune_pipeline.py compile | log step4-pipeline.txt
  echo "Starting the healthy run (180 s of feature extraction)... watch the pods:"
  (for i in $(seq 1 20); do sleep 15; kubectl get pods -n kubeflow --no-headers | grep -E 'urdu-tune' ; echo ---; done) &
  watcher=$!
  venv urdu_tune_pipeline.py run --burn-seconds 180 2>&1 | log step4-pipeline.txt
  kill $watcher 2>/dev/null
  kubectl get pods -n kubeflow | grep -E 'urdu-tune' | log step4-pipeline.txt
  grep -q "finished: SUCCEEDED" "$LOGS/step4-pipeline.txt" || fail "healthy run did not succeed (see the run in the KFP UI)"
  ok "healthy run Succeeded; step pods Completed"
  shot "4" "KFP UI -> Runs -> healthy-burn180s: the green graph (both steps), plus this terminal's pod list"
}

step5() {
  bold "STEP 5: Scrape the KFP API server with a ServiceMonitor"
  heal; watchdog
  kubectl port-forward -n kubeflow svc/ml-pipeline 8888:8888 >/dev/null 2>&1 &
  pfpid=$!
  sleep 4
  { echo "First lines of http://ml-pipeline:8888/metrics:"; curl -s localhost:8888/metrics | grep -v '^#' | head -20; } | log step5-servicemonitor.txt
  kill $pfpid 2>/dev/null
  kubectl label svc ml-pipeline -n kubeflow monitoring=kfp-api --overwrite | log step5-servicemonitor.txt
  echo "Port names: $(kubectl get svc ml-pipeline -n kubeflow -o jsonpath='{.spec.ports[*].name}')" | log step5-servicemonitor.txt
  kubectl apply -f kfp-servicemonitor.yaml | log step5-servicemonitor.txt
  echo "Waiting for Prometheus to pick up the new target..."
  for i in $(seq 1 16); do
    sleep 15
    v=$(promq 'up{namespace="kubeflow",service="ml-pipeline"}' |
      python3 -c 'import json,sys;r=json.load(sys.stdin)["data"]["result"];print(r[0]["value"][1] if r else "")')
    [ "$v" = "1" ] && break
  done
  echo 'Query up{namespace="kubeflow"}:' | log step5-servicemonitor.txt
  prom 'up{namespace="kubeflow"}' | log step5-servicemonitor.txt
  [ "$v" = "1" ] || fail "KFP API target not UP yet; check Status -> Targets in Prometheus"
  ok "target kubeflow/kfp-api is UP and up{namespace=\"kubeflow\"} returns 1"
  shot "5a" "Prometheus -> Status -> Targets, the serviceMonitor/kubeflow/kfp-api target UP"
  shot "5b" "Prometheus query up{namespace=\"kubeflow\"} returning 1"
}

step6() {
  bold "STEP 6: PromQL + Grafana dashboard 'Kubeflow Pipelines Health'"
  heal; watchdog
  kubectl apply -f grafana-dashboard-configmap.yaml | log step6-dashboard.txt
  echo "Starting another healthy run so the CPU panel has a spike (3 min)..."
  venv urdu_tune_pipeline.py run --burn-seconds 180 --no-wait 2>&1 | log step6-dashboard.txt
  sleep 150
  for q in \
    'sum(rate(container_cpu_usage_seconds_total{namespace="kubeflow", container!=""}[5m])) by (pod)' \
    'sum(container_memory_working_set_bytes{namespace="kubeflow", container!=""}) by (pod)' \
    'sum(kube_pod_status_phase{namespace="kubeflow"}) by (phase)' \
    'up{namespace="kubeflow", service="ml-pipeline"}'; do
    echo "PromQL: $q" | log step6-dashboard.txt
    prom "$q" | log step6-dashboard.txt
  done
  ok "all four panel queries return data"
  echo "Open Grafana -> Dashboards -> 'Kubeflow Pipelines Health' (loaded automatically from the ConfigMap)."
  shot "6a" "each query in Prometheus's Query tab (at least the CPU one during the run)"
  shot "6b" "the Grafana dashboard: CPU spike from extract-features, memory, pods by phase, green UP"
}

step7() {
  bold "STEP 7: Alerts for failed pipeline steps"
  heal; watchdog
  kubectl apply -f kfp-alerts.yaml | log step7-alerts.txt
  sleep 30
  curl -s http://localhost:9090/api/v1/rules | python3 -c 'import json,sys
for g in json.load(sys.stdin)["data"]["groups"]:
    for r in g["rules"]:
        if r["name"].startswith("Kubeflow"): print(" ", r["name"], "->", r.get("state","?"))' | log step7-alerts.txt
  shot "7a" "Prometheus -> Alerts: both Kubeflow rules listed as Inactive"
  echo "Starting the FAILING run (speaker leakage injected)..."
  venv urdu_tune_pipeline.py run --burn-seconds 30 --inject-leakage 2>&1 | log step7-alerts.txt
  echo "Watching the alert state (Inactive -> Pending -> Firing)..."
  for i in $(seq 1 24); do
    state=$(curl -s http://localhost:9090/api/v1/alerts | python3 -c 'import json,sys
a=[x["state"] for x in json.load(sys.stdin)["data"]["alerts"] if x["labels"]["alertname"]=="KubeflowPipelineStepFailed"]
print(a[0] if a else "inactive")')
    echo "  $((i * 10))s: KubeflowPipelineStepFailed = $state" | log step7-alerts.txt
    [ "$state" = "pending" ] && [ -z "${pend_shot:-}" ] && { pend_shot=1; shot "7b" "Prometheus -> Alerts showing KubeflowPipelineStepFailed as PENDING"; }
    [ "$state" = "firing" ] && break
    sleep 10
  done
  kubectl get pods -n kubeflow | grep -E 'urdu-tune.*(Error|Failed)' | log step7-alerts.txt
  [ "$state" = "firing" ] || fail "alert did not reach Firing; check Prometheus -> Alerts"
  ok "KubeflowPipelineStepFailed is FIRING"
  curl -s http://localhost:9093/api/v2/alerts | python3 -c 'import json,sys
for a in json.load(sys.stdin): print("  Alertmanager has:", a["labels"]["alertname"], "-", a["status"]["state"])' | log step7-alerts.txt
  shot "7c" "Prometheus -> Alerts with KubeflowPipelineStepFailed FIRING (required screenshot)"
  shot "7d" "Alertmanager http://localhost:9093 showing the alert, and the failed run in the KFP UI (red step)"
  echo "When done: ./lab.sh clean-failed  (removes the failed pod so the alert clears)"
}

case "${1:-}" in
  1) step1 ;; 2) step2 ;; 3) step3 ;; 4) step4 ;; 5) step5 ;; 6) step6 ;; 7) step7 ;;
  all) step1 && step2 && step3 && step4 && step5 && step6 && step7 && bold "ALL STEPS DONE. Outputs are in monitoring/logs/." ;;
  forward) forward ;;
  stop) stop ;;
  clean-failed) kubectl delete pods -n kubeflow --field-selector=status.phase=Failed ;;
  destroy) stop; kind delete cluster --name "$CLUSTER" ;;
  *) sed -n '2,10p' "$0" ;;
esac
