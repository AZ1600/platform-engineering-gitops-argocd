"""Regression tests proving the GitOps baseline detects unsafe changes."""

import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_gitops_policies import load_documents, validate_documents


class GitOpsPolicyTests(unittest.TestCase):
    def setUp(self):
        self.docs = copy.deepcopy(load_documents())

    def expect_rejected(self, part):
        violations = validate_documents(self.docs)
        self.assertTrue(any(part in x for x in violations), violations)

    def resources(self):
        pod = self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]
        return pod["containers"][0]["resources"]

    def test_requires_each_resource_field(self):
        for section in ("requests", "limits"):
            for name in ("cpu", "memory"):
                with self.subTest(section=section, name=name):
                    values = self.resources()[section]
                    original = values.pop(name)
                    self.expect_rejected(f"{section}.{name}")
                    values[name] = original

    def test_rejects_invalid_resource_blocks(self):
        for section in ("requests", "limits"):
            for value in (None, [], "invalid", {}):
                with self.subTest(section=section, value=value):
                    resources = self.resources()
                    original = resources[section]
                    resources[section] = value
                    self.expect_rejected(f"{section}.cpu")
                    self.expect_rejected(f"{section}.memory")
                    resources[section] = original

    def test_requires_positive_millicores(self):
        for value in ("0m", "-1m", "1.5m", "0.1", "50Mi", True, 50, None):
            with self.subTest(value=value):
                self.resources()["requests"]["cpu"] = value
                self.expect_rejected("requests.cpu")

    def test_requires_positive_mebibytes(self):
        for value in ("0Mi", "-1Mi", "1Gi", "64M", "64m", False, 64, None):
            with self.subTest(value=value):
                self.resources()["limits"]["memory"] = value
                self.expect_rejected("limits.memory")

    def test_rejects_cpu_request_above_limit(self):
        self.resources()["requests"]["cpu"] = "201m"
        self.expect_rejected("requests.cpu exceeds limits.cpu")

    def test_rejects_memory_request_above_limit(self):
        self.resources()["limits"]["memory"] = "63Mi"
        self.expect_rejected("requests.memory exceeds limits.memory")

    def test_accepts_requests_equal_to_limits(self):
        self.resources()["requests"] = self.resources()["limits"].copy()
        self.assertEqual(validate_documents(self.docs), [])

    def test_compares_quantities_numerically(self):
        self.resources()["requests"] = {"cpu": "90m", "memory": "96Mi"}
        self.assertEqual(validate_documents(self.docs), [])

    def test_current_manifests_pass(self):
        self.assertEqual(validate_documents(self.docs), [])

    def test_rejects_mutable_image_tag(self):
        self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]["containers"][0]["image"] = "nginx:latest"
        self.expect_rejected("SHA256 digest")

    def test_rejects_service_account_token_mounting(self):
        self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]["automountServiceAccountToken"] = True
        self.expect_rejected("ServiceAccount token")

    def test_rejects_root_execution(self):
        self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]["securityContext"]["runAsUser"] = 0
        self.expect_rejected("non-root UID")

    def test_rejects_privilege_escalation(self):
        self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["allowPrivilegeEscalation"] = True
        self.expect_rejected("privilege escalation")

    def test_rejects_writable_root_filesystem(self):
        self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["readOnlyRootFilesystem"] = False
        self.expect_rejected("read-only")

    def test_rejects_pod_host_network(self):
        self.docs["manifests/deployment.yaml"]["spec"]["template"]["spec"]["hostNetwork"] = True
        self.expect_rejected("host networking")

    def test_rejects_public_service(self):
        self.docs["manifests/service.yaml"]["spec"]["type"] = "LoadBalancer"
        self.expect_rejected("ClusterIP")

    def test_rejects_missing_automated_sync(self):
        del self.docs["argocd/application.yaml"]["spec"]["syncPolicy"]["automated"]
        self.expect_rejected("automated sync")

    def test_rejects_disabled_or_ambiguous_sync(self):
        auto = self.docs["argocd/application.yaml"]["spec"]["syncPolicy"]["automated"]
        for value in (False, "true", 1, None):
            with self.subTest(value=value):
                auto["enabled"] = value
                self.expect_rejected("automated sync")

    def test_accepts_explicit_sync_and_reordered_options(self):
        sync = self.docs["argocd/application.yaml"]["spec"]["syncPolicy"]
        sync["automated"]["enabled"] = True
        sync["syncOptions"].reverse()
        self.assertEqual(validate_documents(self.docs), [])

    def test_requires_self_healing_and_pruning(self):
        auto = self.docs["argocd/application.yaml"]["spec"]["syncPolicy"]["automated"]
        for key in ("selfHeal", "prune"):
            with self.subTest(key=key, missing=True):
                del auto[key]
                self.expect_rejected(key)
            for value in (False, 1, "true", None):
                with self.subTest(key=key, value=value):
                    auto[key] = value
                    self.expect_rejected(key)
            auto[key] = True

    def test_preserves_empty_state_protection(self):
        auto = self.docs["argocd/application.yaml"]["spec"]["syncPolicy"]["automated"]
        del auto["allowEmpty"]
        self.expect_rejected("empty desired state")
        for value in (True, 0, "false"):
            with self.subTest(value=value):
                auto["allowEmpty"] = value
                self.expect_rejected("empty desired state")

    def test_rejects_missing_or_changed_sync_options(self):
        sync = self.docs["argocd/application.yaml"]["spec"]["syncPolicy"]
        options = sync.pop("syncOptions")
        self.expect_rejected("syncOptions")
        for value in (options[:1], options[1:], options + ["PruneLast=false"],
                      options + ["Replace=true"], options + options, [None, {}]):
            with self.subTest(value=value):
                sync["syncOptions"] = value
                self.expect_rejected("syncOptions")

    def test_rejects_tracking_unreviewed_branch(self):
        self.docs["argocd/application.yaml"]["spec"]["source"]["targetRevision"] = "development"
        self.expect_rejected("reviewed main")

    def test_rejects_project_wildcard_repo(self):
        self.docs["argocd/project.yaml"]["spec"]["sourceRepos"] = ["*"]
        self.expect_rejected("approved repository")

    def test_rejects_project_wildcard_namespace(self):
        self.docs["argocd/project.yaml"]["spec"]["destinations"][0]["namespace"] = "*"
        self.expect_rejected("nginx namespace")

    def test_rejects_extra_cluster_resource(self):
        self.docs["argocd/project.yaml"]["spec"]["clusterResourceWhitelist"].append({"group": "*", "kind": "*"})
        self.expect_rejected("cluster resource allowlist")


    def test_rejects_recreate_rollout(self):
        self.docs["manifests/deployment.yaml"]["spec"]["strategy"] = {"type": "Recreate"}
        self.expect_rejected("RollingUpdate strategy")

    def test_rejects_missing_strategy(self):
        del self.docs["manifests/deployment.yaml"]["spec"]["strategy"]
        self.expect_rejected("RollingUpdate strategy")

    def test_requires_zero_unavailable(self):
        rollout = self.docs["manifests/deployment.yaml"]["spec"]["strategy"]["rollingUpdate"]
        for value in (1, "50%", False, None):
            with self.subTest(value=value):
                rollout["maxUnavailable"] = value
                self.expect_rejected("maxUnavailable")

    def test_requires_one_surge_replica(self):
        rollout = self.docs["manifests/deployment.yaml"]["spec"]["strategy"]["rollingUpdate"]
        for value in (0, 2, "100%", True, None):
            with self.subTest(value=value):
                rollout["maxSurge"] = value
                self.expect_rejected("maxSurge")

    def test_rejects_implicit_rollout_limits(self):
        del self.docs["manifests/deployment.yaml"]["spec"]["strategy"]["rollingUpdate"]
        self.expect_rejected("maxUnavailable")
        self.expect_rejected("maxSurge")

    def test_rejects_shortened_readiness_window(self):
        spec = self.docs["manifests/deployment.yaml"]["spec"]
        for value in (0, 4, True, None):
            with self.subTest(value=value):
                spec["minReadySeconds"] = value
                self.expect_rejected("minReadySeconds")

    def test_accepts_longer_readiness_window(self):
        self.docs["manifests/deployment.yaml"]["spec"]["minReadySeconds"] = 10
        self.assertEqual(validate_documents(self.docs), [])

    def test_rejects_single_replica(self):
        self.docs["manifests/deployment.yaml"]["spec"]["replicas"] = 1
        self.expect_rejected("two NGINX replicas")

    def test_rejects_weakened_disruption_budget(self):
        self.docs["manifests/poddisruptionbudget.yaml"]["spec"]["minAvailable"] = 0
        self.expect_rejected("one available replica")

    def test_rejects_incorrect_pdb_selector(self):
        self.docs["manifests/poddisruptionbudget.yaml"]["spec"]["selector"] = {}
        self.expect_rejected("PDB selector")

    def test_rejects_widened_namespace_resource_permissions(self):
        self.docs["argocd/project.yaml"]["spec"]["namespaceResourceWhitelist"].append(
            {"group": "*", "kind": "*"}
        )
        self.expect_rejected("namespace resource allowlist")


if __name__ == "__main__":
    unittest.main()
