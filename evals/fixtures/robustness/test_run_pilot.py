"""Offline-only regression tests; HTTP calls use MockTransport."""

import csv
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import httpx

import run_pilot as runner


class SimulatedPilot:
    def __init__(self, cases, approval, failure=None):
        self.by_project = {
            value: next(c for c in cases if c["id"] == key)
            for key, value in approval["project_ids"].items()
        }
        self.tenant = approval["tenant_id"]
        self.uploads = {}
        self.posts = 0
        self.failure = failure

    def request(self, request):
        path = request.url.path.split("/")
        assert path[:4] == ["", "api", "v1", "projects"]
        project = path[4]
        case = self.by_project[project]
        if request.method == "GET":
            if len(path) == 5:
                tenant = (
                    str(UUID(int=999))
                    if self.failure == "wrong_tenant"
                    else self.tenant
                )
                return httpx.Response(200, json={"id": project, "tenant_id": tenant})
            items = [self.uploads[project]] if project in self.uploads else []
            if self.failure == "nonempty":
                items = [{"id": str(UUID(int=999))}]
            return httpx.Response(200, json={"total_count": len(items), "items": items})
        assert request.method == "POST"
        self.posts += 1
        assert project not in self.uploads
        assert case["file"].encode() in request.read()
        if self.failure == "transport":
            raise httpx.ReadTimeout("simulated", request=request)
        if case["expected"]["outcome"] == "reject_explicitly":
            return httpx.Response(400, json={"detail": "invalid synthetic file"})
        item = {
            "id": str(UUID(int=1000 + self.posts)),
            "filename": case["file"],
            "document_type": runner.document_type(case),
            "lifecycle_status": "processing"
            if self.failure == "timeout"
            else "review_required",
        }
        self.uploads[project] = item
        return httpx.Response(
            202,
            json={
                **item,
                "project_id": project,
                "tenant_id": self.tenant,
            },
        )


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.cases, sha = runner.load_cases(runner.ROOT)
        self.approval = {
            "approved_by": "G2",
            "environment": "integrated-uat",
            "approval_ref": "mock-only",
            "base_url": "https://pilot.invalid",
            "tenant_id": str(UUID(int=100)),
            "manifest_sha256": sha,
            "expires_utc": (runner.utc_now() + timedelta(hours=1)).isoformat(),
            "project_ids": {
                case["id"]: str(UUID(int=i)) for i, case in enumerate(self.cases, 1)
            },
        }

    def run_mock(self, failure=None, timeout=1):
        pilot = SimulatedPilot(self.cases, self.approval, failure)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.csv"
            with httpx.Client(
                base_url=self.approval["base_url"],
                transport=httpx.MockTransport(pilot.request),
            ) as client:
                result = runner.run_batch(
                    client,
                    self.cases,
                    self.approval,
                    runner.ROOT,
                    path,
                    timeout,
                    0,
                    base=path.parent,
                )
            with path.open(newline="") as stream:
                rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 22)
        return result, rows, pilot.posts

    def test_all_cases_once_and_csv(self):
        result, rows, posts = self.run_mock()
        self.assertEqual((result, posts), (0, 22))
        self.assertTrue(all(row["status_check"] == "EXPECTED_STATUS" for row in rows))
        self.assertEqual(sum(row["final_status"] == "rejected_http" for row in rows), 2)

    def test_transport_timeout_no_retry(self):
        result, rows, posts = self.run_mock("transport")
        self.assertEqual((result, posts), (1, 1))
        self.assertEqual(rows[0]["status_check"], "UNCONFIRMED")
        self.assertTrue(all(row["status_check"] == "NOT_RUN" for row in rows[1:]))

    def test_processing_timeout_no_next_upload(self):
        result, rows, posts = self.run_mock("timeout", timeout=0.01)
        self.assertEqual((result, posts), (1, 1))
        self.assertEqual(rows[0]["status_check"], "UNCONFIRMED")
        self.assertEqual(rows[-1]["status_check"], "NOT_RUN")

    def test_wrong_tenant_blocks_all_uploads(self):
        result, rows, posts = self.run_mock("wrong_tenant")
        self.assertEqual((result, posts), (1, 0))
        self.assertTrue(all(row["status_check"] == "NOT_RUN" for row in rows))

    def test_nonempty_project_blocks_all_uploads(self):
        result, rows, posts = self.run_mock("nonempty")
        self.assertEqual((result, posts), (1, 0))
        self.assertEqual(rows[0]["detail"], "nonempty_or_unverified_project")

    def test_approval_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "approval.json"
            path.write_text(json.dumps(self.approval))
            runner.read_approval(path, self.cases, self.approval["manifest_sha256"])
            with self.assertRaises(ValueError):
                runner.read_approval(path, self.cases, "wrong-sha")

    def test_no_execute_flag_never_constructs_client(self):
        with (
            patch("sys.argv", ["run_pilot.py"]),
            patch.object(runner.httpx, "Client") as client,
        ):
            self.assertEqual(runner.main(), 0)
            client.assert_not_called()

    def test_report_path_inside_base_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            target = runner.private_report_path(base / "report.csv", base)
            self.assertEqual(target, base.resolve() / "report.csv")

    def test_report_path_outside_base_refused(self):
        with (
            tempfile.TemporaryDirectory() as base,
            tempfile.TemporaryDirectory() as other,
        ):
            with self.assertRaises(ValueError):
                runner.private_report_path(Path(other) / "report.csv", base)

    def test_report_path_relative_escape_refused(self):
        with (
            tempfile.TemporaryDirectory() as base,
            tempfile.TemporaryDirectory() as other,
        ):
            with self.assertRaises(ValueError):
                runner.private_report_path(Path(base) / ".." / Path(other).name / "r.csv", base)

    def test_report_path_link_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            real = base / "real.csv"
            real.write_text("x")
            link = base / "link.csv"
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                runner.private_report_path(link, base)

    def test_report_path_existing_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            existing = base / "report.csv"
            existing.write_text("x")
            with self.assertRaises(ValueError):
                runner.private_report_path(existing, base)

    def test_run_batch_refuses_output_outside_base(self):
        with (
            tempfile.TemporaryDirectory() as base,
            tempfile.TemporaryDirectory() as other,
        ):
            with self.assertRaises(ValueError):
                runner.run_batch(
                    None, [], {}, runner.ROOT, Path(other) / "r.csv", 1, 0, base=base
                )

    def test_execute_needs_g2_approval(self):
        with (
            patch("sys.argv", ["run_pilot.py", "--execute"]),
            patch.object(runner.httpx, "Client") as client,
        ):
            with self.assertRaises(SystemExit):
                runner.main()
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
