import copy
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest

from hono_check import assert_expected_amount, assert_expected_addresses, compare, write_report
from x402_check import TERMS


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
