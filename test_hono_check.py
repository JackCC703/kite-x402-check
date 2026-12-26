import base64
import copy
import json
import subprocess
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest

from hono_check import assert_expected_amount, assert_expected_addresses, compare, read_get, write_report
from x402_check import TERMS, encode


TERMS = dict(TERMS, amount="1000000000000000")
DISCOVERY = {"x402Version": 2, "scheme": TERMS["scheme"], "network": TERMS["network"],
             "asset": {"address": TERMS["asset"], "symbol": "pieUSD", "decimals": 18},
             "pricing": {"atomicAmount": TERMS["amount"], "payTo": TERMS["payTo"]}}


class DiscoveryConsistencyTests(unittest.TestCase):
    def test_exact_display(self):
        self.assertEqual(compare(DISCOVERY, TERMS)["amount_token_units"], "0.001")

    def test_no_decimal_asset(self):
        d = copy.deepcopy(DISCOVERY)
        d["asset"]["decimals"] = 0
        self.assertEqual(compare(d, TERMS)["amount_token_units"], TERMS["amount"])

    def test_declared_price_drift(self):
        d = copy.deepcopy(DISCOVERY)
        d["pricing"]["atomicAmount"] = "2000000000000000"
        with self.assertRaisesRegex(ValueError, "amount"):
            compare(d, TERMS)

    def test_declared_network_drift(self):
        with self.assertRaisesRegex(ValueError, "network"):
            compare(dict(DISCOVERY, network="eip155:2366"), TERMS)

    def test_missing_discovery_fields(self):
        with self.assertRaisesRegex(ValueError, "asset"):
            compare({}, TERMS)

    def test_expected_amount_is_exact(self):
        report = {"amount_token_units": "0.000000000000000000000000000000000001"}
        assert_expected_amount(report, "000.0000000000000000000000000000000000010")
        with self.assertRaisesRegex(ValueError, "gateway quoted"):
            assert_expected_amount(report, "0.000000000000000000000000000000000002")

    def test_expected_amount_rejects_non_decimal(self):
        for value in ("1e-3", "-0.001", " 0.001", "NaN", "０.００１", "1" * 129):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "plain decimal"):
                    assert_expected_amount({"amount_token_units": "0.001"}, value)

    def test_report_addresses_and_case_insensitive_expectation(self):
        terms = dict(TERMS, asset="0x" + "aB" * 20)
        discovery = copy.deepcopy(DISCOVERY)
        discovery["asset"]["address"] = "0x" + "Ab" * 20
        report = compare(discovery, terms)
        self.assertEqual(report["asset_address"], "0x" + "ab" * 20)
        self.assertEqual(report["pay_to"], TERMS["payTo"])
        assert_expected_addresses(report, asset="0x" + "AB" * 20, pay_to=TERMS["payTo"])

    def test_matching_surfaces_can_disagree_with_independent_addresses(self):
        report = compare(DISCOVERY, TERMS)
        for key, label in (("asset", "asset"), ("pay_to", "pay-to")):
            with self.subTest(field=key):
                with self.assertRaisesRegex(ValueError, f"expected {label} .*gateway quoted"):
                    assert_expected_addresses(report, **{key: "0x" + "33" * 20})

    def test_invalid_expected_address_rejected(self):
        report = compare(DISCOVERY, TERMS)
        for value in ("", "0x12", "0x" + "gg" * 20, "0x" + "12" * 21):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "0x-prefixed 20-byte"):
                    assert_expected_addresses(report, asset=value)

class ReportPublicationTests(unittest.TestCase):
    def test_replaces_previous_report_with_complete_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            report.write_text('{"previous": true}\n')
            write_report(report, '{"current": true}')
            self.assertEqual(report.read_text(), '{"current": true}\n')
            self.assertEqual(list(Path(tmp).iterdir()), [report])

    def test_failed_publish_preserves_previous_report_and_cleans_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            report.write_text('{"previous": true}\n')
            with patch("hono_check.os.replace", side_effect=OSError("simulated replace error")):
                with self.assertRaisesRegex(OSError, "simulated replace"):
                    write_report(report, '{"current": true}')
            self.assertEqual(report.read_text(), '{"previous": true}\n')
            self.assertEqual(list(Path(tmp).iterdir()), [report])


@contextmanager
def malformed_gateway(mode):
    """Serve a malformed response or quote."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            discovery = self.path == "/.well-known/x402"
            quote = copy.deepcopy(DISCOVERY)
            terms = dict(TERMS)
            if mode == "uint256-overflow":
                terms["amount"] = str(1 << 256)
                quote["pricing"]["atomicAmount"] = terms["amount"]
            body = json.dumps(quote if discovery else {}).encode()
            if discovery and mode == "duplicate-discovery":
                body = body.replace(b'"atomicAmount":', b'"atomicAmount": "900", "atomicAmount":')
            self.send_response(200 if discovery else 402)
            if not discovery:
                endpoint = f"http://127.0.0.1:{self.server.server_port}/v1/echo"
                payload = {"x402Version": 2, "resource": {"url": endpoint}, "accepts": [terms]}
                header = encode(payload)
                if mode == "duplicate-challenge":
                    raw = json.dumps(payload).replace('"amount":', '"amount": "900", "amount":')
                    header = base64.b64encode(raw.encode()).decode()
                self.send_header("PAYMENT-REQUIRED", header)
            if discovery and mode in ("chunked", "valid-chunked", "chunked-with-length"):
                self.send_header("Transfer-Encoding", "chunked")
                if mode == "chunked-with-length":
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                # The payload is complete JSON, but the terminating chunk is absent.
                self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n")
                if mode != "chunked":
                    self.wfile.write(b"0\r\n\r\n")
            else:
                truncated = mode == ("discovery" if discovery else "challenge")
                if not discovery and mode == "unsupported-transfer":
                    self.send_header("Transfer-Encoding", "gzip")
                elif discovery and mode == "invalid-length":
                    self.send_header("Content-Length", f"+{len(body)}")
                elif discovery and mode == "unparseable-length":
                    self.send_header("Content-Length", "9" * 5000)
                else:
                    self.send_header("Content-Length", str(len(body) + (10 if truncated else 0)))
                if discovery and mode == "conflicting-length":
                    self.send_header("Content-Length", str(len(body) + 10))
                self.end_headers()
                self.wfile.write(body)
            self.close_connection = True

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class HTTPResponseIntegrityTests(unittest.TestCase):
    def test_truncated_discovery_or_challenge_fails_without_overwriting_report(self):
        for mode in ("discovery", "challenge"):
            with self.subTest(mode=mode), malformed_gateway(mode) as port, tempfile.TemporaryDirectory() as tmp:
                report = Path(tmp) / "report.json"
                previous = b'{"previous": true}\n'
                report.write_bytes(previous)
                result = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name("hono_check.py")),
                     str(port), "--report", str(report)],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("truncated gateway response", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(report.read_bytes(), previous)

    def test_ambiguous_framing_fails_without_overwriting_report(self):
        for mode in ("conflicting-length", "invalid-length", "unparseable-length",
                     "chunked-with-length", "unsupported-transfer"):
            with self.subTest(mode=mode), malformed_gateway(mode) as port, tempfile.TemporaryDirectory() as tmp:
                report = Path(tmp) / "report.json"
                previous = b'{"previous": true}\n'
                report.write_bytes(previous)
                result = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name("hono_check.py")),
                     str(port), "--report", str(report)],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 1, result.stdout)
                if mode == "unparseable-length":
                    self.assertRegex(result.stderr, "invalid gateway HTTP framing|gateway response exceeded 64 KiB")
                else:
                    self.assertIn("invalid gateway HTTP framing", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(report.read_bytes(), previous)

    def test_incomplete_chunked_response_reports_clean_failure(self):
        with malformed_gateway("chunked") as port:
            with self.assertRaisesRegex(ValueError, "truncated gateway response"):
                read_get(port, "/.well-known/x402")


    def test_complete_chunked_response_is_accepted(self):
        with malformed_gateway("valid-chunked") as port:
            status, _, body = read_get(port, "/.well-known/x402")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), DISCOVERY)


class AmbiguousQuoteTests(unittest.TestCase):
    def test_duplicate_nested_quote_fields_fail_without_replacing_report(self):
        for mode in ("duplicate-discovery", "duplicate-challenge"):
            with self.subTest(mode=mode), malformed_gateway(mode) as port, tempfile.TemporaryDirectory() as tmp:
                report = Path(tmp) / "report.json"
                previous = b'{"previous": true}\n'
                report.write_bytes(previous)
                result = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name("hono_check.py")),
                     str(port), "--report", str(report)],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("duplicate JSON member", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(report.read_bytes(), previous)

    def test_matching_out_of_range_quote_fails_without_replacing_report(self):
        with malformed_gateway("uint256-overflow") as port, tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            previous = b'{"previous": true}\n'
            report.write_bytes(previous)
            result = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("hono_check.py")),
                 str(port), "--report", str(report)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("amount exceeds uint256", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(report.read_bytes(), previous)
