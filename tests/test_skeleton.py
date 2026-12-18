"""Skeleton: manifest shape, health, owner scoping, job tree/idempotency/restart, fake delegation."""
import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend import jobs
from backend.app import create_app
from backend.config import Settings
from backend.delegation import DelegationUnavailable, FakeSonicForge, HostDelegation
from backend.store import Store

ROOT = Path(__file__).resolve().parents[1]


class Manifest(unittest.TestCase):
    def setUp(self):
        self.m = json.loads((ROOT / "addon.json").read_text(encoding="utf-8"))

    def test_identity_and_no_gpu_lease(self):
        self.assertEqual(self.m["id"], "tale-forge")
        self.assertNotIn("resources.acquire", self.m["host_capabilities"])  # GPU is SonicForge's

    def test_delegations_target_real_sonicforge_contributions(self):
        sonic = json.loads((ROOT / "tests" / "data" / "sonic-forge-contributions.json").read_text())
        for d in self.m["delegations"]:
            self.assertEqual(d["addon"], "sonic-forge")
            self.assertIn(d["contribution"], sonic[d["kind"]])

    def test_runtime_port_matches_config(self):
        from backend import config
        self.assertTrue(self.m["runtime"]["base_url"].endswith(f":{config.PORT}"))


class Core(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.settings = Settings(data_dir=Path(d.name))
        self.store = Store(self.settings.db_path)
        self.client = TestClient(create_app(self.settings, self.store, FakeSonicForge()))

    def test_health(self):
        body = self.client.get("/health").json()
        self.assertEqual(body["status"], "healthy")
        # Host の AddonHealthReport（契約 2.0・extra=forbid）が受け付ける項目だけであること
        self.assertEqual(body["contract_version"], "2.0")
        self.assertLessEqual(set(body), {"status", "contract_version", "reason_code", "message", "action", "contributions", "setup"})

    def test_work_requires_rights_confirmation(self):
        self.assertEqual(self.client.post("/api/works", json={"title": "t", "rights_confirmed": False}).status_code, 422)
        r = self.client.post("/api/works", json={"title": "t", "rights_confirmed": True})
        self.assertEqual((r.status_code, r.json()["classification"]), (201, "local_only"))

    def test_owner_scoping(self):
        w = self.store.create_work("alice", "mine")
        self.assertIsNone(self.store.get_work("bob", w["id"]))
        with self.assertRaises(jobs.JobError):
            jobs.create(self.store, "bob", w["id"], "book", "k", "rev")
        j = jobs.create(self.store, "alice", w["id"], "book", "k", "rev")
        self.assertIsNone(jobs.get(self.store, "bob", j["id"]))
        self.assertEqual(self.client.get(f"/api/jobs/{j['id']}").status_code, 404)  # app owner is "local"

    def test_job_tree_idempotent_and_state_machine(self):
        w = self.store.create_work("local", "b")
        book = jobs.create(self.store, "local", w["id"], "book", "book-1", "rev", total=2)
        self.assertEqual(jobs.create(self.store, "local", w["id"], "book", "book-1", "rev")["id"], book["id"])
        ch = jobs.create(self.store, "local", w["id"], "chapter", "ch-1", "rev", parent_id=book["id"])
        self.assertEqual([c["id"] for c in jobs.children(self.store, "local", book["id"])], [ch["id"]])
        with self.assertRaises(jobs.JobError):
            jobs.transition(self.store, "local", ch["id"], "succeeded")  # queued -> succeeded refused
        jobs.transition(self.store, "local", ch["id"], "running")
        jobs.transition(self.store, "local", ch["id"], "waiting", wait_reason="gpu_busy")
        self.assertEqual(self.client.get(f"/api/jobs/{book['id']}").json()["children"][0]["wait_reason"], "gpu_busy")

    def test_external_job_id_is_set_once(self):
        w = self.store.create_work("local", "b")
        j = jobs.create(self.store, "local", w["id"], "batch", "b-1", "rev")
        jobs.record_external(self.store, "local", j["id"], "x1")
        jobs.record_external(self.store, "local", j["id"], "x1")
        with self.assertRaises(jobs.JobError):
            jobs.record_external(self.store, "local", j["id"], "x2")

    def test_restart_marks_running_interrupted_and_persists(self):
        w = self.store.create_work("local", "b")
        j = jobs.create(self.store, "local", w["id"], "batch", "b-1", "rev")
        jobs.transition(self.store, "local", j["id"], "running")
        store2 = Store(self.settings.db_path)  # a new process opening the same file
        self.assertEqual(jobs.recover_after_restart(store2), 1)
        self.assertEqual(jobs.get(store2, "local", j["id"])["state"], "interrupted")


class Delegation(unittest.TestCase):
    def test_host_route_refuses_when_not_configured(self):
        with self.assertRaises(DelegationUnavailable):
            HostDelegation().call("sonic-forge", "agent_tools", "sonic.generate.batch", {}, job_id="j")

    def test_fake_sonicforge_batch_bounds(self):
        f = FakeSonicForge()
        out = f.call("sonic-forge", "agent_tools", "sonic.generate.batch", {"items": [{}] * 3}, job_id="j")
        self.assertTrue(out["fake"])
        self.assertEqual(len(out["items"]), 3)
        with self.assertRaises(ValueError):
            f.call("sonic-forge", "agent_tools", "sonic.generate.batch", {"items": [{}] * 51}, job_id="j")


if __name__ == "__main__":
    unittest.main()
