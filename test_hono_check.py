import copy
import unittest

from hono_check import assert_expected_amount, compare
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
