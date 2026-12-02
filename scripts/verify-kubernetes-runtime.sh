#!/usr/bin/env bash
set -euo pipefail

if [[ "${GITHUB_ACTIONS:-}" != "true" ]]; then
  echo "This test is restricted to isolated GitHub Actions CI."
  exit 1
fi

if [[ "$(kubectl config current-context)" != "kind-gitops-ci" ]]; then
  echo "Unexpected Kubernetes context."
  exit 1
fi

k() {
  kubectl --context kind-gitops-ci "$@"
}

echo "Isolated Kubernetes context: VERIFIED"

k create namespace nginx

k -n nginx apply -f manifests/

k -n nginx rollout status deployment/nginx --timeout=180s

k -n nginx wait \
  --for=condition=Ready pod \
  -l app=nginx \
  --timeout=180s

replicas=$(k -n nginx get deployment nginx \
  -o jsonpath='{.status.readyReplicas}')

test "$replicas" = "2"

echo "Deployment rollout: PASSED"
echo "Ready replicas: $replicas"

pod_names=$(k -n nginx get pods -l app=nginx -o name)
mapfile -t pods <<< "$pod_names"

test "${#pods[@]}" -eq 2

for pod in "${pods[@]}"; do
  echo "Validating runtime security: $pod"

  k -n nginx exec "$pod" -- sh -ec '
    test "$(id -u)" = "101"
    echo "Non-root UID 101: VERIFIED"

    test "$(id -g)" = "101"
    echo "Non-root GID 101: VERIFIED"

    test ! -e /var/run/secrets/kubernetes.io/serviceaccount/token
    echo "ServiceAccount token protection: VERIFIED"

    awk '"'"'
      $5 == "/" && $6 ~ /(^|,)ro(,|$)/ {found=1}
      END {exit !found}
    '"'"' /proc/self/mountinfo

    echo "Read-only root filesystem: VERIFIED"

    awk '"'"'
      $1 == "CapEff:" && $2 ~ /^0+$/ {found=1}
      END {exit !found}
    '"'"' /proc/self/status

    echo "Effective Linux capabilities dropped: VERIFIED"

    grep -Eq "^NoNewPrivs:[[:space:]]+1$" /proc/self/status
    echo "No-new-privileges: VERIFIED"

    touch /tmp/runtime-validation
    rm /tmp/runtime-validation
    echo "Writable temporary filesystem: VERIFIED"

    wget -q -T 5 -O /dev/null http://nginx-service/
    echo "Internal Service HTTP connectivity: VERIFIED"
  '
done

k -n nginx get deployments,pods,services

echo "Kubernetes runtime security validation: PASSED"
echo "End-to-end Kubernetes runtime test: PASSED"
