#!/usr/bin/env python3
"""
A CONTRACT STUB of a commodity broker for a Murabaha (Theme T2, docs/INTEGRATIONS.md §2g). No real broker is reachable
or contracted from this repository: this server speaks Helix's pull contract `helix.commodity-broker/1` so the adapter
in decision-service (`/api/commodity-murabaha`) can be driven end to end. Its data is FIXED and illustrative.

    POST /orders                  {contract, clientOrderId, commodity, amount, currency, buyerId}
                                  -> {brokerOrderRef, status ACCEPTED | REJECTED, reason}. Idempotent on clientOrderId:
                                  the same clientOrderId is the same order and the same brokerOrderRef.
    GET  /orders/{brokerOrderRef} -> {brokerOrderRef, clientOrderId, confirmations: [{type PURCHASE_CONFIRMED |
                                  OWNERSHIP_TRANSFERRED, at, commodity, quantity, unit, price, currency, certificateRef,
                                  owner}]}; the ownership's owner is the order's buyerId. Answered per the stub's mode:
                                    normal           both confirmations, at the order's own time (default)
                                    reject           POST /orders answers REJECTED
                                    delay            POST /orders waits 3 s, then answers as normal (within the 10 s
                                                     exchange: an order in flight); `delay+<mode>` waits 3 s, then
                                                     answers as <mode> (review e-r2-4: `delay+unstated`,
                                                     `delay+eicar_order`, `delay+down`)
                                    unstated         POST /orders answers 200 with status QUEUED (neither ACCEPTED nor
                                                     REJECTED: an answer Helix cannot use; the order is registered)
                                    eicar_order      POST /orders accepts the order with the EICAR anti-virus test
                                                     string raw in its reason (the order is registered)
                                    differ           the purchase confirmation re-delivered with another time and
                                                     certificate (a differing re-delivery)
                                    fine             the normal answer at a finer precision than a landed step keeps
                                                     (sub-millisecond time, a seventh decimal): the same content
                                    no_ownership     the purchase confirmation only
                                    future_ownership ownership stated one day after now
                                    wrong_amount     both confirmations at the order's amount + 1
                                    slow             sleeps 12 s before answering (longer than the 10 s exchange)
                                    redirect         302 to http://127.0.0.1:9/elsewhere
                                    eicar            the normal answer with the EICAR anti-virus test string in a field
                                    wrong_owner      the ownership confirmation names another owner than the buyerId
                                    partial_ownership the ownership confirmation states half the purchased quantity
                                    ownership_only   the ownership confirmation only (no purchase confirmation)
                                    ownership_first  ownership listed before the purchase confirmation
                                    duplicate        the purchase confirmation listed twice, then ownership
                                    down             503
    POST /__mode                  {mode}  set the mode
    GET  /__hits                  every request received: {method, path, body}
    POST /__reset                 forget orders, modes and hits
    GET  /health

Binds 127.0.0.1 on an OS-assigned port (never 8080-8093 or 8101-8110). Import it:
`stub = commodity_broker_stub.Stub()` (a daemon thread; `stub.base`, `stub.set(mode)`, `stub.hits()`, `stub.stop()`),
or run it standalone: `python3 scripts/commodity_broker_stub.py --port 0`.
"""
import argparse
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Stub:
    def __init__(self, host="127.0.0.1", port=0):
        self.mode = "normal"
        self.orders = {}       # brokerOrderRef -> order
        self.by_client = {}    # clientOrderId -> brokerOrderRef
        self._hits = []
        self.lock = threading.Lock()
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, status, obj=None, raw=None, headers=None):
                body = raw if raw is not None else (b"" if obj is None else json.dumps(obj).encode())
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass   # the caller gave up first (the slow mode), as a real client would

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, {"status": "UP"})
                if self.path.startswith("/__hits"):
                    with stub.lock:
                        return self._send(200, list(stub._hits))
                with stub.lock:
                    stub._hits.append({"method": "GET", "path": self.path, "body": None})
                    mode = stub.mode
                if not self.path.startswith("/orders/"):
                    return self._send(404, {"message": "no such path"})
                if mode == "slow":
                    time.sleep(12)
                if mode == "redirect":
                    return self._send(302, {}, headers={"Location": "http://127.0.0.1:9/elsewhere"})
                if mode == "down":
                    return self._send(503, {"message": "the broker is unavailable"})
                ref = self.path[len("/orders/"):]
                with stub.lock:
                    o = stub.orders.get(ref)
                if o is None:
                    return self._send(404, {"message": "no such order"})
                out = stub.confirmations(o, mode)
                if mode == "eicar":
                    # the test string raw in the bytes (JSON would escape its backslash), as a real infected answer
                    return self._send(200, raw=json.dumps(out).replace(EICAR.replace("\\", "\\\\"), EICAR).encode())
                return self._send(200, out)

            def do_POST(self):
                raw = self._body()
                if self.path.startswith("/__mode"):
                    with stub.lock:
                        stub.mode = (json.loads(raw or b"{}").get("mode") or "normal")
                    return self._send(200, {"mode": stub.mode})
                if self.path.startswith("/__reset"):
                    stub.reset()
                    return self._send(200, {})
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    body = None
                with stub.lock:
                    stub._hits.append({"method": "POST", "path": self.path, "body": body})
                    mode = stub.mode
                if self.path != "/orders":
                    return self._send(404, {"message": "no such path"})
                if mode == "slow":
                    time.sleep(12)
                if mode == "delay" or mode.startswith("delay+"):
                    time.sleep(3)
                    mode = mode[len("delay+"):] if mode.startswith("delay+") else "normal"
                if mode == "redirect":
                    return self._send(302, {}, headers={"Location": "http://127.0.0.1:9/elsewhere"})
                if mode == "down":
                    return self._send(503, {"message": "the broker is unavailable"})
                if not isinstance(body, dict) or body.get("contract") != "helix.commodity-broker/1":
                    return self._send(400, {"message": "not a helix.commodity-broker/1 order"})
                if mode == "reject":
                    return self._send(200, {"brokerOrderRef": None, "status": "REJECTED",
                                            "reason": "the commodity is not available in that quantity"})
                cid = body.get("clientOrderId")
                with stub.lock:
                    ref = stub.by_client.get(cid)
                    if ref is None:
                        ref = "BRK-%04d" % (len(stub.orders) + 1)
                        stub.by_client[cid] = ref
                        stub.orders[ref] = {"brokerOrderRef": ref, "clientOrderId": cid,
                                            "commodity": body.get("commodity"), "amount": str(body.get("amount")),
                                            "currency": body.get("currency"), "buyerId": body.get("buyerId"),
                                            "at": datetime.now(timezone.utc) - timedelta(seconds=5)}
                if mode == "eicar_order":
                    out = json.dumps({"brokerOrderRef": ref, "status": "ACCEPTED", "reason": EICAR})
                    return self._send(200, raw=out.replace(EICAR.replace("\\", "\\\\"), EICAR).encode())
                if mode == "unstated":
                    return self._send(200, {"brokerOrderRef": ref, "status": "QUEUED", "reason": None})
                return self._send(200, {"brokerOrderRef": ref, "status": "ACCEPTED", "reason": None})

        if port in RESERVED:
            raise SystemExit(f"port {port} belongs to the shared stack or a built-in module")
        self.server = ThreadingHTTPServer((host, port), H)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def confirmations(self, o, mode):
        price = o["amount"]
        if mode == "wrong_amount":
            price = str(float(price) + 1)
        qty = "100"
        purchase = {"type": "PURCHASE_CONFIRMED", "at": _iso(o["at"]), "commodity": o["commodity"], "quantity": qty,
                    "unit": "TONNE", "price": price, "currency": o["currency"],
                    "certificateRef": "WR-" + o["brokerOrderRef"], "owner": None}
        if mode == "differ":
            purchase = dict(purchase, at=_iso(o["at"] + timedelta(minutes=7)), certificateRef="WR-X-" + o["brokerOrderRef"])
        own_at = datetime.now(timezone.utc) + timedelta(days=1) if mode == "future_ownership" else o["at"]
        owner = {"type": "OWNERSHIP_TRANSFERRED", "at": _iso(own_at), "commodity": o["commodity"], "quantity": qty,
                 "unit": "TONNE", "price": price, "currency": o["currency"],
                 "certificateRef": "WR-" + o["brokerOrderRef"], "owner": o.get("buyerId")}
        if mode == "eicar":
            owner = dict(owner, owner=EICAR)
        if mode == "wrong_owner":
            owner = dict(owner, owner="ANOTHER CLIENT (illustrative)")
        if mode == "partial_ownership":
            owner = dict(owner, quantity="50")
        if mode == "fine":
            def finer(c):
                return dict(c, at=c["at"].replace("Z", ".000000400Z"), quantity=c["quantity"] + ".0000001",
                            price=str(c["price"]) + ("0000001" if "." in str(c["price"]) else ".0000001"))
            purchase, owner = finer(purchase), finer(owner)
        confs = {"no_ownership": [purchase], "ownership_only": [owner], "ownership_first": [owner, purchase],
                 "duplicate": [purchase, purchase, owner]}.get(mode, [purchase, owner])
        return {"brokerOrderRef": o["brokerOrderRef"], "clientOrderId": o["clientOrderId"], "confirmations": confs}

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def set(self, mode):
        with self.lock:
            self.mode = mode

    def hits(self):
        with self.lock:
            return list(self._hits)

    def reset(self):
        with self.lock:
            self.mode = "normal"
            self.orders.clear()
            self.by_client.clear()
            self._hits.clear()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    s = Stub(a.host, a.port)
    print(s.base, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()


if __name__ == "__main__":
    main()
