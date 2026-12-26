import base64
import unittest

from x402_check import NETWORK, TERMS, choose_terms, decode, encode, simulate


URL = "http://127.0.0.1:1234/paid"


def challenge(terms=None, **changes):
    return encode({"x402Version": 2, "resource": {"url": URL},
                   "accepts": [dict(TERMS) if terms is None else terms], **changes})


class X402Tests(unittest.TestCase):
    def test_demo(self):
        result = simulate()
        self.assertEqual(result["http_statuses"], [402, 402, 200])
        self.assertEqual(result["network"], NETWORK)
        self.assertIn("simulated", result["response"]["message"])

    def test_accepts_kite_testnet(self):
        self.assertEqual(choose_terms(challenge(), URL)[1], TERMS)

    def test_rejects_other_network(self):
        with self.assertRaisesRegex(ValueError, "no matching"):
            choose_terms(challenge(dict(TERMS, network="eip155:1")), URL)

    def test_rejects_bad_amounts(self):
        for amount in (1, "1.00", "0", "-1", "01", "1e4", "1" * 79):
            with self.subTest(amount=amount), self.assertRaisesRegex(ValueError, "amount"):
                choose_terms(challenge(dict(TERMS, amount=amount)), URL)

    def test_accepts_uint256_max_amount(self):
        amount = str((1 << 256) - 1)
        self.assertEqual(choose_terms(challenge(dict(TERMS, amount=amount)), URL)[1]["amount"], amount)

    def test_rejects_uint256_overflow_amount(self):
        for amount in (str(1 << 256), "9" * 78):
            with self.subTest(amount=amount), self.assertRaisesRegex(ValueError, "amount.*uint256"):
                choose_terms(challenge(dict(TERMS, amount=amount)), URL)

    def test_rejects_bad_addresses(self):
        for field in ("asset", "payTo"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                choose_terms(challenge(dict(TERMS, **{field: "0x00"})), URL)

    def test_rejects_bad_timeout(self):
        for timeout in (0, -1, True, "30"):
            with self.subTest(timeout=timeout), self.assertRaisesRegex(ValueError, "Timeout"):
                choose_terms(challenge(dict(TERMS, maxTimeoutSeconds=timeout)), URL)

    def test_rejects_mismatched_resource(self):
        with self.assertRaisesRegex(ValueError, "resource"):
            choose_terms(challenge(), "http://127.0.0.1:1234/another")

    def test_rejects_v1_payload(self):
        with self.assertRaisesRegex(ValueError, "v2"):
            choose_terms(challenge(x402Version=1), URL)

    def test_rejects_malformed_headers(self):
        for value in (None, "%%%", "A" * 8193, encode([1, 2])):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode(value)


    def test_duplicate_decoded_header_member_is_rejected(self):
        # Escaped keys decode to the same JSON member name.
        raw = br'{"x402Version":2,"x402Versi\u006fn":2}'
        header = base64.b64encode(raw).decode()
        with self.assertRaisesRegex(ValueError, "duplicate JSON member"):
            decode(header)
