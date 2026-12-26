"""Local x402 v2 rehearsal. It cannot send blockchain transactions."""
import argparse
import base64
import binascii
import json
import re
import secrets
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

NETWORK = "eip155:2368"
UINT256_EXCLUSIVE = 1 << 256
TERMS = {
    "scheme": "exact",
    "network": NETWORK,
    "amount": "10000",
    "payTo": "0x" + "11" * 20,
    "asset": "0x" + "22" * 20,
    "maxTimeoutSeconds": 60,
}


def encode(obj):
    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode()


class DuplicateJSONMember(ValueError):
    """A JSON object contains more than one value for the same member."""


def unique_json_loads(data):
    """Do not silently collapse ambiguous objects, including nested objects."""
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise DuplicateJSONMember("duplicate JSON member")
            result[key] = value
        return result

    try:
        return json.loads(data, object_pairs_hook=unique_pairs)
    except RecursionError as exc:
        raise ValueError("JSON nesting too deep") from exc


def decode(header):
    if not header or len(header) > 8192:
        raise ValueError("missing or oversized x402 header")
    try:
        obj = unique_json_loads(base64.b64decode(header, validate=True).decode("utf-8"))
    except DuplicateJSONMember:
        raise
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid x402 header encoding") from exc
    if not isinstance(obj, dict):
        raise ValueError("x402 header must contain a JSON object")
    return obj


def choose_terms(header, endpoint):
    challenge = decode(header)
    resource = challenge.get("resource")
    if type(challenge.get("x402Version")) is not int or challenge["x402Version"] != 2:
        raise ValueError("expected x402 v2")
    if not isinstance(resource, dict) or resource.get("url") != endpoint:
        raise ValueError("payment resource does not match the request URL")
    offers = challenge.get("accepts")
    if not isinstance(offers, list):
        raise ValueError("missing payment options")
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        if offer.get("scheme") != "exact" or offer.get("network") != NETWORK:
            continue
        amount = offer.get("amount")
        if not isinstance(amount, str) or not re.fullmatch(r"[1-9][0-9]{0,77}", amount):
            raise ValueError("amount must be a positive integer string")
        # A 78-digit decimal can still exceed the ERC-20 atomic amount range.
        # Parse only after the bounded, canonical decimal check above.
        if int(amount) >= UINT256_EXCLUSIVE:
            raise ValueError("amount exceeds uint256 range")
        for field in ("payTo", "asset"):
            value = offer.get(field)
            if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
                raise ValueError(f"invalid {field} address")
        if type(offer.get("maxTimeoutSeconds")) is not int or offer["maxTimeoutSeconds"] <= 0:
            raise ValueError("invalid maxTimeoutSeconds")
        return resource, offer
    raise ValueError("no matching Kite testnet payment option")


@contextmanager
def fixture():
    # Random per process; the proof is not a signature and never leaves loopback.
    proof = secrets.token_hex(16)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, status, body, header=None):
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            if header:
                self.send_header(header[0], encode(header[1]))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if self.path != "/paid":
                self.reply(404, {"error": "not found"})
                return
            resource = {"url": f"http://127.0.0.1:{self.server.server_port}/paid",
                        "description": "Loopback example", "mimeType": "application/json"}
            challenge = {"x402Version": 2, "resource": resource, "accepts": [TERMS]}
            try:
                payment = decode(self.headers.get("PAYMENT-SIGNATURE"))
                if payment != fake_payment(resource, TERMS, proof):
                    raise ValueError("invalid local proof")
            except ValueError:
                self.reply(402, {"mode": "local simulation"}, ("PAYMENT-REQUIRED", challenge))
                return
            self.reply(200, {"message": "paid content (simulated)"},
                       ("PAYMENT-RESPONSE", {"success": True, "network": NETWORK,
                                             "transaction": "simulation-no-transaction"}))

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield server.server_port, proof
        finally:
            server.shutdown()
            thread.join()


def fake_payment(resource, terms, proof):
    return {"x402Version": 2, "resource": resource, "accepted": terms,
            "payload": {"localSimulationProof": proof}}


def request(port, headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/paid", headers=headers or {})
        response = connection.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        connection.close()


def simulate():
    with fixture() as (port, proof):
        endpoint = f"http://127.0.0.1:{port}/paid"
        status, headers, _ = request(port)
        if status != 402:
            raise ValueError(f"expected HTTP 402, received {status}")
        resource, terms = choose_terms(headers.get("payment-required"), endpoint)

        invalid_status, _, _ = request(port, {
            "PAYMENT-SIGNATURE": encode(fake_payment(resource, terms, "invalid"))
        })
        if invalid_status != 402:
            raise ValueError("invalid local proof was not rejected")

        paid_status, headers, body = request(port, {
            "PAYMENT-SIGNATURE": encode(fake_payment(resource, terms, proof))
        })
        if paid_status != 200:
            raise ValueError(f"expected HTTP 200, received {paid_status}")
        settlement = decode(headers.get("payment-response"))
        if (settlement.get("success") is not True or settlement.get("network") != NETWORK
                or settlement.get("transaction") != "simulation-no-transaction"):
            raise ValueError("unexpected local settlement response")
        return {"mode": "local simulation (no wallet, no on-chain settlement)",
                "network": terms["network"], "amount_base_units": terms["amount"],
                "http_statuses": [status, invalid_status, paid_status],
                "response": json.loads(body)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["demo"], help="run loopback-only rehearsal")
    parser.parse_args()
    try:
        print(json.dumps(simulate(), indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Demo failed: {exc}\n")
