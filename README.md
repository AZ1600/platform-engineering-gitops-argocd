# Secure GitOps Continuous Delivery with Argo CD

A hands-on Platform Engineering project demonstrating declarative Kubernetes delivery, restricted Argo CD permissions, hardened workloads and automated recovery validation in ephemeral Kubernetes clusters.

[![Validate Kubernetes manifests](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/workflows/validate-manifests.yaml/badge.svg)](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/workflows/validate-manifests.yaml)

**Kubernetes · Argo CD · GitHub Actions · kind · NGINX · Dependabot**

## Verified engineering results

| Control or measurement | Result |
| --- | --- |
| GitOps policy regression tests | 16 passed |
| Kubernetes runtime security | Passed on both NGINX replicas |
| Last healthy replica eviction | Blocked by the Pod Disruption Budget |
| Permitted pod eviction and replacement | Passed; 17 seconds to restore two ready replicas |
| GitOps drift correction | Passed; 18 seconds to restore the desired state |
| Application health and internal HTTP connectivity | Verified after reconciliation |

Source: [Successful CI run, 2 December 2026](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/runs/46931781853). An earlier [self-healing run](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/runs/46927561158) recorded 21 seconds. These are individual controlled lab measurements, not production availability or recovery guarantees.

## Architecture

```mermaid
flowchart TD
    Dev[Developer] --> PR[Pull request]
    Bot[Dependabot] --> PR
    PR --> Static[Static validation and policy tests]
    Static --> Runtime[Ephemeral kind cluster tests]
    Runtime --> Review[Review and approval]
    Review --> Main[main: approved desired state]
    Main --> Argo[Argo CD application controller]
    Argo --> Dep
    Argo --> Svc
    Argo --> PDB
    subgraph Workload[nginx namespace]
        Dep[NGINX Deployment: 2 replicas]
        Svc[ClusterIP Service: port 80]
        PDB[Pod Disruption Budget: minAvailable 1]
        Dep --> P1[Non-root NGINX pod]
        Dep --> P2[Non-root NGINX pod]
        Svc --> P1
        Svc --> P2
        PDB -. eviction protection .-> P1
        PDB -. eviction protection .-> P2
    end
    Dep -. observed state .-> Argo
```

The pull-request workflow checks proposed changes in an isolated cluster. The persistent Argo CD Application tracks `main`, not feature branches. In CI only, a temporary Application is configured to reconcile the exact checked-out Git revision.

## Automated validation pipeline

| Job | Validation |
| --- | --- |
| Validate YAML and Kubernetes schemas | 16 regression tests, repository-specific policy baseline, Yamllint, strict Kubeconform validation including Argo CD custom resources |
| Kubernetes runtime validation | Create kind cluster, deploy manifests, check runtime security, test voluntary evictions and pod replacement, install Argo CD, verify drift correction, collect failure diagnostics and clean up |

CI uses Ubuntu 24.04, `contents: read`, SHA-pinned checkout actions with credential persistence disabled, a digest-pinned validation image and kind node image, checksum-verified kind and kubectl downloads, and a commit-pinned Argo CD installation manifest. The runtime lab uses Kubernetes 1.35.0 and Argo CD 3.6.4.

The intended review process is to approve changes only after both jobs pass. Repository branch protection is configured separately from workflow YAML; verify the required checks in GitHub settings.

## Kubernetes workload security

- Non-root UID and GID 101; RuntimeDefault seccomp configured.
- Read-only root filesystem, no privilege escalation, all Linux capabilities dropped.
- ServiceAccount token automount disabled; bounded memory-backed `/tmp`.
- Digest-pinned unprivileged NGINX image, CPU and memory requests and limits.
- Readiness and liveness probes; internal ClusterIP Service.
- Two replicas; rolling updates with `maxUnavailable: 0` and `maxSurge: 1`.

The [runtime test](scripts/verify-kubernetes-runtime.sh) checks actual identity, token absence, read-only root mount, effective capabilities, no-new-privileges, temporary storage and HTTP connectivity in both pods. The [policy checker](scripts/check_gitops_policies.py) protects the documented repository baseline; it is not a Kubernetes admission controller.

## Workload resilience

A [Pod Disruption Budget](manifests/poddisruptionbudget.yaml) requires at least one available replica. The [resilience test](scripts/verify-workload-resilience.sh) reduces redundancy inside the isolated test cluster, confirms that the Eviction API rejects eviction of the last healthy replica, restores the intended replica count and verifies a permitted eviction and replacement.

HTTP connectivity is checked after eviction. A PDB limits supported voluntary evictions; it does not prevent all failures, direct pod deletion or guarantee zero downtime. This single-node CI lab does not establish multi-node high availability.

## Argo CD reconciliation and self-healing

The [Application](argocd/application.yaml) enables automated synchronisation, pruning and self-healing, with `allowEmpty: false`. The [AppProject](argocd/project.yaml) restricts the source repository, in-cluster destination, `nginx` namespace and allowed resource types (Deployment, Service, PodDisruptionBudget and Namespace).

```mermaid
flowchart TD
    A[Git: 2 desired replicas] --> B[Argo CD: Synced and Healthy]
    B --> C[CI patches live Deployment to 1 replica]
    C --> D[Argo CD detects drift]
    D --> E[Automatic sync operation succeeds]
    E --> F[2 ready and available replicas restored]
    F --> G[Synced and Healthy; HTTP verified]
```

The [self-healing test](scripts/verify-argocd-self-healing.sh) verifies the exact Git revision, introduces drift through the Kubernetes API, then waits for a new successful sync operation and restoration of two available replicas without issuing a manual sync or scale-up command. Automatic pruning is configured but is not separately exercised by this test.

## Automated dependency maintenance

[Dependabot](.github/dependabot.yml) is configured to check GitHub Actions and Docker image references in Kubernetes manifests weekly on Mondays at 09:00 Europe/London time. Proposed updates are reviewed through pull requests and the CI pipeline; no automatic merge is configured here. Manually pinned installation URLs and binary versions still need separate maintenance.

## Repository structure

```text
.github/
  dependabot.yml
  workflows/validate-manifests.yaml
argocd/
  application.yaml
  project.yaml
manifests/
  deployment.yaml
  service.yaml
  poddisruptionbudget.yaml
scripts/
  check_gitops_policies.py
  verify-kubernetes-runtime.sh
  verify-workload-resilience.sh
  verify-argocd-self-healing.sh
tests/
  test_gitops_policies.py
docs/
  gitops-implementation-guide.md
  screenshots/
```

## Run locally

For static checks, clone the repository, create a Python virtual environment and install the linter (which also installs PyYAML):

```bash
git clone https://github.com/AZ1600/platform-engineering-gitops-argocd.git
cd platform-engineering-gitops-argocd
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install yamllint==1.37.1
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 scripts/check_gitops_policies.py
```

For local deployment, use Docker Desktop Kubernetes or another dedicated lab cluster, Git and kubectl. Confirm the context before making changes:

```bash
kubectl config current-context
kubectl cluster-info
```

With Argo CD installed in the intended lab cluster, bootstrap the approved `main` Application:

```bash
kubectl apply -f argocd/project.yaml
kubectl apply -f argocd/application.yaml
kubectl -n argocd get application nginx
kubectl -n nginx get deployments,pods,services,pdb
```

Access NGINX locally using `kubectl -n nginx port-forward service/nginx-service 8080:80`, then open http://localhost:8080.

The destructive drift and eviction tests are restricted to the isolated GitHub Actions lab. Run them via the [validation workflow](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/workflows/validate-manifests.yaml), not against a shared or production cluster.

For detailed installation, UI access, troubleshooting and the original implementation walkthrough, see the [historical implementation guide](docs/gitops-implementation-guide.md).

## Technical evidence

### Argo CD resource tree (local lab)

![Argo CD resource tree](docs/screenshots/argocd-resource-tree.png)

### Kubernetes resources (local lab)

![Kubernetes resources](docs/screenshots/kubectl-resources.png)

Additional evidence: [original project overview](docs/screenshots/gitops-argocd-overview.png), [protected pull request](docs/screenshots/protected-pr-validation.png), [NGINX application](docs/screenshots/nginx-application.png).

Automated validation evidence:

| Upgrade | Evidence |
| --- | --- |
| Kubernetes runtime security | [PR #14](https://github.com/AZ1600/platform-engineering-gitops-argocd/pull/14) · [CI run](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/runs/46920456048) |
| Disruption protection and recovery | [PR #15](https://github.com/AZ1600/platform-engineering-gitops-argocd/pull/15) · [CI run](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/runs/46922196822) |
| Argo CD self-healing | [PR #16](https://github.com/AZ1600/platform-engineering-gitops-argocd/pull/16) · [CI run](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/runs/46927561158) |
| CI hardening and dependency automation | [PR #17](https://github.com/AZ1600/platform-engineering-gitops-argocd/pull/17) · [CI run](https://github.com/AZ1600/platform-engineering-gitops-argocd/actions/runs/46931781853) |

## Scope and next steps

This is a local and ephemeral-CI GitOps lab, not a production deployment. Possible extensions include multi-node scheduling and topology spread, NetworkPolicy enforcement, Kustomize environment overlays, admission policies, vulnerability scanning and operational monitoring.

The project demonstrates Git as the source of truth, policy-driven change control, least-privilege workload configuration, automated runtime verification and reconciliation rather than manual repair.
