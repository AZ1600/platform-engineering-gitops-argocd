#!/usr/bin/env bash
set -euo pipefail

if [[ "${GITHUB_ACTIONS:-}" != "true" ]]; then
  echo "Run only in isolated GitHub Actions CI."
  exit 1
fi

if [[ "$(kubectl config current-context)" != "kind-gitops-ci" ]]; then
  echo "Unexpected Kubernetes context."
  exit 1
fi

k() {
  kubectl --context kind-gitops-ci -n nginx "$@"
}

wait_budget() {
  k wait pdb/nginx-pdb \
    --for="jsonpath={.status.currentHealthy}=$1" \
    --timeout=120s

  k wait pdb/nginx-pdb \
    --for="jsonpath={.status.disruptionsAllowed}=$2" \
    --timeout=120s
}

ready_pods() {
  k get pods -l app=nginx -o json | python3 -c '
import json
import sys

for pod in json.load(sys.stdin)["items"]:
    if pod["metadata"].get("deletionTimestamp"):
        continue
    if any(c["type"] == "Ready" and c["status"] == "True"
           for c in pod["status"].get("conditions", [])):
        print(pod["metadata"]["name"])
'
}

evict() {
  local pod="$1"

  printf '{"apiVersion":"policy/v1","kind":"Eviction","metadata":{"name":"%s","namespace":"nginx"}}' \
    "$pod" |
    k create --raw "/api/v1/namespaces/nginx/pods/$pod/eviction" -f -
}

wait_budget 2 1

echo "Healthy replicas: 2"
echo "Allowed voluntary disruptions: 1"

# Simulate reduced redundancy in the isolated test cluster.
k scale deployment/nginx --replicas=1
k rollout status deployment/nginx --timeout=180s
wait_budget 1 0

pod=$(ready_pods)

test -n "$pod"

echo "Testing protection of the last healthy replica..."

if output=$(evict "$pod" 2>&1); then
  echo "FAIL: eviction was incorrectly permitted."
  exit 1
fi

echo "$output"

echo "$output" | grep -qi "disruption budget"

echo "Last healthy replica eviction blocked: PASSED"

# Restore the intended deployment replica count.
k scale deployment/nginx --replicas=2
k rollout status deployment/nginx --timeout=180s
wait_budget 2 1

pod_names=$(ready_pods)
mapfile -t pods <<< "$pod_names"

test "${#pods[@]}" -eq 2

victim="${pods[0]}"
survivor="${pods[1]}"

echo "Evicting one replica through Kubernetes Eviction API..."

started=$(date +%s)

evict "$victim"

echo "Permitted voluntary eviction: PASSED"

# Verify HTTP connectivity from the surviving replica.
for attempt in $(seq 1 15); do
  if k exec "$survivor" -- wget -q -T 3 -O /dev/null \
    http://nginx-service/; then
    echo "Service connectivity after eviction: VERIFIED"
    break
  fi

  if [[ "$attempt" == "15" ]]; then
    echo "Service connectivity verification failed."
    exit 1
  fi

  sleep 2
done

k wait --for=delete "pod/$victim" --timeout=120s

k rollout status deployment/nginx --timeout=180s

wait_budget 2 1

replacement_names=$(ready_pods)
mapfile -t replacements <<< "$replacement_names"

test "${#replacements[@]}" -eq 2

if printf '%s\n' "${replacements[@]}" | grep -Fxq "$victim"; then
  echo "FAIL: evicted pod was not replaced."
  exit 1
fi

finished=$(date +%s)

echo "Replacement pod: VERIFIED"
echo "Ready replicas restored: 2"
echo "Recovery elapsed: $((finished-started)) seconds"

k get pods,pdb

echo "End-to-end workload resilience test: PASSED"
