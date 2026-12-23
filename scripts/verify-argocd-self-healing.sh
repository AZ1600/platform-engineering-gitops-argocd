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
  kubectl --context kind-gitops-ci --request-timeout=30s "$@"
}

revision=$(git rev-parse HEAD)

echo "Isolated Kubernetes context: VERIFIED"
echo "Git revision under test: $revision"

# Remove the workload from the previous direct deployment test.
k delete namespace nginx --wait=true --timeout=180s

echo "Installing Argo CD v3.6.4..."

k create namespace argocd

k apply --server-side --force-conflicts \
  -n argocd \
  -f https://raw.githubusercontent.com/argoproj/argo-cd/79451a971995f2e3d61cb6dd222755f78c172afd/manifests/install.yaml

# Newly created CRDs can briefly expose null status.conditions to kubectl.
wait_for_argocd_crds() {
  local deadline=$((SECONDS + 120)) remaining output
  local missing='error: .status.conditions accessor error: <nil> is of the type <nil>, expected []interface{}'
  while (( SECONDS < deadline )); do
    remaining=$((deadline - SECONDS))
    if output=$(k wait --for=condition=Established \
      crd/applications.argoproj.io crd/appprojects.argoproj.io \
      --timeout="${remaining}s" 2>&1); then
      printf '%s\n' "$output"
      return 0
    fi
    printf '%s\n' "$output" >&2
    if [[ "${output##*$'\n'}" != "$missing" ]]; then
      return 1
    fi
    sleep 2
  done
  echo "Timed out waiting for Argo CD CRDs to become Established" >&2
  return 1
}

wait_for_argocd_crds

k -n argocd rollout status \
  deployment/argocd-redis --timeout=300s

k -n argocd rollout status \
  deployment/argocd-repo-server --timeout=300s

k -n argocd rollout status \
  statefulset/argocd-application-controller --timeout=300s

echo "Argo CD controller and repository server: READY"

k apply -f argocd/project.yaml

# Test the exact checked-out Git revision without changing
# the repository's permanent main-branch Application.
k patch --local -f argocd/application.yaml \
  --type=merge \
  -p "{\"spec\":{\"source\":{\"targetRevision\":\"$revision\"}}}" \
  -o yaml | k apply -f -

app_field() {
  k -n argocd get application nginx -o "jsonpath=$1"
}

deployment_field() {
  k -n nginx get deployment nginx -o "jsonpath=$1"
}

wait_for_reconciliation() {
  local previous_operation="${1:-}"
  local deadline=$((SECONDS + 300))

  while (( SECONDS < deadline )); do
    sync=$(app_field '{.status.sync.status}' 2>/dev/null || true)
    health=$(app_field '{.status.health.status}' 2>/dev/null || true)
    actual_revision=$(app_field '{.status.sync.revision}' 2>/dev/null || true)
    phase=$(app_field '{.status.operationState.phase}' 2>/dev/null || true)
    operation=$(app_field '{.status.operationState.startedAt}' 2>/dev/null || true)

    desired=$(deployment_field '{.spec.replicas}' 2>/dev/null || true)
    ready=$(deployment_field '{.status.readyReplicas}' 2>/dev/null || true)
    available=$(deployment_field '{.status.availableReplicas}' 2>/dev/null || true)

    if [[ "$sync" == "Synced" &&
          "$health" == "Healthy" &&
          "$actual_revision" == "$revision" &&
          "$phase" == "Succeeded" &&
          -n "$operation" &&
          "$operation" != "$previous_operation" &&
          "$desired" == "2" &&
          "$ready" == "2" &&
          "$available" == "2" ]]; then
      return 0
    fi

    sleep 3
  done

  echo "FAIL: Argo CD reconciliation timed out."
  return 1
}

echo "Waiting for initial GitOps deployment..."

wait_for_reconciliation

echo "Initial GitOps synchronisation: PASSED"
echo "Git revision verification: PASSED"
echo "Application state: Synced / Healthy"
echo "Desired replicas: 2"
echo "Ready replicas: 2"

previous_operation=$(app_field '{.status.operationState.startedAt}')

echo "Introducing controlled replica drift..."

started=$(date +%s)

drift=$(k -n nginx patch deployment nginx \
  --type=merge \
  -p '{"spec":{"replicas":1}}' \
  -o jsonpath='{.spec.replicas}')

echo "Replica count returned by API: $drift"

if [[ "$drift" != "1" ]]; then
  echo "FAIL: expected patched replica count of 1, got $drift"
  exit 1
fi

echo "Configuration drift introduced: VERIFIED"
echo "Live replicas requested: 1"
echo "Git desired replicas: 2"

# Do not manually sync or restore replicas.
# Allow Argo CD to reconcile automatically.

wait_for_reconciliation "$previous_operation"

finished=$(date +%s)

echo "New automatic sync operation: VERIFIED"
echo "Argo CD self-healing: PASSED"
echo "Desired replicas restored: 2"
echo "Ready replicas restored: 2"
echo "Application state: Synced / Healthy"
echo "Reconciliation elapsed: $((finished-started)) seconds"

k -n nginx exec deployment/nginx -- \
  wget -q -T 5 -O /dev/null http://nginx-service/

echo "Application HTTP connectivity: VERIFIED"

k -n argocd get applications
k -n nginx get deployments,pods,pdb

echo "End-to-end Argo CD self-healing test: PASSED"
