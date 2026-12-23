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
