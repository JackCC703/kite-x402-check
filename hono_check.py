"""Compare the discovery and unpaid challenge of a local Kite x402 Hono gateway."""
import argparse
import json
import os
import re
import tempfile
from http.client import HTTPConnection, HTTPException, IncompleteRead
from pathlib import Path

from x402_check import choose_terms, unique_json_loads

BODY_LIMIT = 65536


def read_get(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        # Inspect raw framing headers before http.client normalizes them.
        # This local probe supports close-delimited, single-length, or chunked bodies.
        lengths = response.headers.get_all("Content-Length", [])
        encodings = response.headers.get_all("Transfer-Encoding", [])
        if (len(lengths) > 1
                or (lengths and (not re.fullmatch(r"[0-9]+", lengths[0].strip(" \t"))
                                 or response.length is None))
                or (encodings and (lengths or len(encodings) != 1
                                   or encodings[0].strip(" \t").lower() != "chunked"
                                   or not response.chunked))):
            raise ValueError(f"invalid gateway HTTP framing at {path}")
        # Bounded reads may silently return short Content-Length bodies at EOF.
        expected_length = response.length
        if expected_length is not None and expected_length > BODY_LIMIT:
            raise ValueError("gateway response exceeded 64 KiB")
        data = response.read(BODY_LIMIT + 1)
        if len(data) > BODY_LIMIT:
            raise ValueError("gateway response exceeded 64 KiB")
        if expected_length is not None and len(data) != expected_length:
            raise ValueError(f"truncated gateway response at {path}")
        return response.status, response.getheader("payment-required"), data
    except IncompleteRead as exc:
        raise ValueError(f"truncated gateway response at {path}") from exc
    except HTTPException as exc:
        raise ValueError(f"invalid gateway HTTP response at {path}") from exc
    finally:
        connection.close()


def compare(discovery, terms):
    if not isinstance(discovery, dict):
        raise ValueError("discovery must be an object")
    asset, pricing = discovery.get("asset"), discovery.get("pricing")
    if not isinstance(asset, dict) or not isinstance(pricing, dict):
        raise ValueError("discovery is missing asset or pricing information")
    decimals = asset.get("decimals")
    if type(decimals) is not int or not 0 <= decimals <= 36:
        raise ValueError("invalid token precision")
    amount = terms["amount"]
    checks = {
        "version": (discovery.get("x402Version"), 2),
        "network": (discovery.get("network"), terms["network"]),
        "scheme": (discovery.get("scheme"), terms["scheme"]),
        "asset": (str(asset.get("address")).lower(), terms["asset"].lower()),
        "pay_to": (str(pricing.get("payTo")).lower(), terms["payTo"].lower()),
        "amount": (pricing.get("atomicAmount"), amount),
    }
    mismatches = [field for field, (actual, expected) in checks.items()
                  if type(actual) is not type(expected) or actual != expected]
    if mismatches:
        raise ValueError("discovery/challenge differ: " + ", ".join(mismatches))
    digits = amount.zfill(decimals + 1)
    human = digits if not decimals else f"{digits[:-decimals]}.{digits[-decimals:]}"
    if decimals:
        human = human.rstrip("0").rstrip(".")
    return {"verified_fields": list(checks), "network": terms["network"],
            "asset_address": terms["asset"].lower(), "pay_to": terms["payTo"].lower(),
            "asset_symbol_from_discovery": asset.get("symbol"),
            "amount_atomic": amount, "amount_token_units": human}


def check(port):
    if not 1 <= port <= 65535:
        raise ValueError("invalid port")
    ds, _, discovery = read_get(port, "/.well-known/x402")
    cs, header, _ = read_get(port, "/v1/echo")
    if (ds, cs) != (200, 402):
        raise ValueError(f"expected 200/402; got {ds}/{cs}")
    _, terms = choose_terms(header, f"http://127.0.0.1:{port}/v1/echo")
    return {"mode": "unsigned loopback probe; no payment",
            "http_statuses": {"discovery": ds, "challenge": cs},
            **compare(unique_json_loads(discovery), terms)}


def assert_expected_amount(report, expected):
    """Compare exact token units, without floating point or a rounding context."""
    if len(expected) > 128 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", expected):
        raise ValueError("expected token units must be a plain decimal (max 128 characters)")
    whole, _, fraction = expected.partition(".")
    fraction = fraction.rstrip("0")
    canonical = (whole.lstrip("0") or "0") + (f".{fraction}" if fraction else "")
    actual = report["amount_token_units"]
    if canonical != actual:
        raise ValueError(f"expected {canonical} token units; gateway quoted {actual}")


def assert_expected_addresses(report, *, asset=None, pay_to=None):
    """Match independently supplied EVM addresses, not names or display symbols."""
    for field, label, expected in (
        ("asset_address", "asset", asset), ("pay_to", "pay-to", pay_to),
    ):
        if expected is None:
            continue
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", expected):
            raise ValueError(f"expected {label} must be a 0x-prefixed 20-byte address")
        actual = report[field]
        if expected.lower() != actual.lower():
            raise ValueError(f"expected {label} {expected.lower()}; gateway quoted {actual}")

def write_report(path, output):
    """Publish a complete report, leaving the previous file intact on an I/O error."""
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".x402-report-", delete=False
        ) as stream:
            temp_path = Path(stream.name)
            stream.write(output + "\n")
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--expect-token-units", help="fail if the quote differs from this exact decimal")
    parser.add_argument("--expect-asset", help="fail if the quoted token address differs")
    parser.add_argument("--expect-pay-to", help="fail if the quoted recipient address differs")
    args = parser.parse_args()
    try:
        report = check(args.port)
        if args.expect_token_units is not None:
            assert_expected_amount(report, args.expect_token_units)
        assert_expected_addresses(report, asset=args.expect_asset, pay_to=args.expect_pay_to)
        output = json.dumps(report, indent=2)
        if args.report:
            write_report(args.report, output)
        print(output)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Probe failed: {exc}\n")
