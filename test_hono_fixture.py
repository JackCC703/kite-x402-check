"""Opt-in integration test using an independently built Kite Hono gateway."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

FIXTURE = Path(__file__).with_name("hono_fixture.mjs").resolve()
HONO_DIST = os.environ.get("KITE_HONO_DIST")


@unittest.skipUnless(HONO_DIST, "set KITE_HONO_DIST to the built Hono dist/index.js")
class HonoFixtureTests(unittest.TestCase):
    def run_probe(self, report, *args):
        return subprocess.run(
            ["node", str(FIXTURE), str(Path(HONO_DIST).resolve()),
             "--check", "--report", str(report), *args],
            capture_output=True, text=True, timeout=20, check=False,
        )

    def test_one_shot_writes_report_and_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            result = self.run_probe(report, "--expect-token-units", "0.0010")
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)
            self.assertEqual(json.loads(report.read_text()), output)
            self.assertEqual(output["http_statuses"], {"discovery": 200, "challenge": 402})
            self.assertEqual(output["amount_token_units"], "0.001")

    def test_failed_report_write_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "missing-directory" / "report.json"
            result = self.run_probe(report)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("Probe failed:", result.stderr)
            self.assertFalse(report.exists())
            self.assertFalse(result.stdout)

    def test_matching_endpoints_still_fail_if_expected_quote_differs(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            result = self.run_probe(report, "--expect-token-units", "0.002")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("expected 0.002 token units; gateway quoted 0.001", result.stderr)
            self.assertFalse(report.exists())
