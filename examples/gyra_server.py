"""Tiny local Gyra server. Standard library only (plus laya).

Two routes take the same two arguments as Laya's system_one, a state and a dict of questions:

    POST /v1/systemone   Jev-compatible. Takes a Jev System One request ({"model", "state", "questions"}) and
                         returns the strict Jev response shape: {"model", "answers", "usage": {"input_tokens",
                         "output_tokens"}}, with noul answers as {"type": "noul", "noul": p}. A client or benchmark
                         harness written for Jev can point its base URL here. The "model" field of the request
                         is ignored: this server serves one model.
    POST /v1/decide      Laya's full answer object (adds confidence, the action head and truncation facts).
    GET  /health         {"status": "ok", "model": ...}

    python gyra_server.py --model RomanRG008/gyra --port 8765
    curl -s localhost:8765/v1/systemone -d '{"model": "gyra", "state": "Command: ls\\nOutput:\\n(no output)",
      "questions": {"ok": {"type": "noul", "instructions": "Judging from the output, did the command succeed?"}}}'

Binds 127.0.0.1 by default. With --api-key (or GYRA_API_KEY), every POST must carry "Authorization: Bearer <key>".
Binding a non-loopback address without a key is refused.

The strict Jev shape has no field for truncation, so when Gyra had to cut a state to fit its window the server
logs one line to stderr and sets the X-Gyra-State-Tokens-Dropped response header.
"""
import argparse
import hmac
import ipaddress
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

import laya

MAX_BODY = 4 * 1024 * 1024  # bytes; Jev's documented request cap is far below this


def jev_strict(result, model_name):
    """Project Laya's answer object onto the strict Jev System One response (same rules as laya.serve)."""
    answers = {}
    for qid, a in (result.get("answers") or {}).items():
        kind = a.get("type") if isinstance(a, dict) else None
        if kind == "noul":
            answers[qid] = {"type": "noul", "noul": a["noul"]}
        elif kind == "choice":
            answers[qid] = {"type": "choice", "choice": a["choice"], "confidence": a["confidence"],
                            "probabilities": a["probabilities"]}
        elif kind == "score":
            answers[qid] = {"type": "score", "score": a["score"], "confidence": a["confidence"],
                            "probabilities": a["probabilities"], "legend": a["legend"]}
        else:
            answers[qid] = a
    usage = result.get("usage") or {}
    return {"model": model_name, "answers": answers,
            "usage": {"input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0)}}


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="RomanRG008/gyra")
    ap.add_argument("--model-name", default="gyra", help='"model" reported in /v1/systemone responses')
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--device", default=None, help="cpu or cuda (default: Laya's choice)")
    ap.add_argument("--api-key", default=os.environ.get("GYRA_API_KEY"),
                    help="require Authorization: Bearer <key> (default: $GYRA_API_KEY; none on loopback)")
    ap.add_argument("--max-len", type=int, default=None, help="token window per question (default: the model's)")
    ap.add_argument("--head-max-len", type=int, default=None, help="tokens kept for the question (default: the model's)")
    a = ap.parse_args()
    if not a.api_key and not is_loopback(a.host):
        sys.exit("refusing to bind %s without --api-key: this server would accept requests from the network" % a.host)

    model, lock = (laya.load(a.model, device=a.device) if a.device else laya.load(a.model)), Lock()
    model.system_one("warm up", {"q": {"type": "noul", "instructions": "Is this a test?"}})   # fail at start, not on a request
    window = {k: v for k, v in (("max_len", a.max_len), ("head_max_len", a.head_max_len)) if v is not None}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                return self._send(200, {"status": "ok", "model": a.model_name})
            self._send(404, {"error": "use POST /v1/systemone, POST /v1/decide or GET /health"})

        def do_POST(self):
            route = self.path.split("?", 1)[0].rstrip("/")
            if route not in ("/v1/systemone", "/v1/decide"):
                return self._send(404, {"error": "use POST /v1/systemone or POST /v1/decide"})
            if a.api_key:
                auth = self.headers.get("Authorization", "")
                if not hmac.compare_digest(auth.encode(), ("Bearer " + a.api_key).encode()):
                    return self._send(401, {"error": "missing or wrong bearer token"})
            try:
                n = int(self.headers.get("Content-Length", 0))
            except ValueError:
                return self._send(400, {"error": "bad Content-Length"})
            if n > MAX_BODY:
                return self._send(413, {"error": "request body over %d bytes" % MAX_BODY})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError as e:
                return self._send(400, {"error": "body is not JSON: %s" % e})
            if not isinstance(body, dict) or "state" not in body or not isinstance(body.get("questions"), dict) \
                    or not body["questions"]:
                return self._send(422, {"error": 'body needs "state" and a non-empty "questions" object'})
            try:
                with lock:
                    out = model.system_one(body["state"], body["questions"], **window)
            except (KeyError, ValueError, TypeError) as e:
                return self._send(422, {"error": str(e)})
            except Exception as e:  # keep serving; the caller sees why
                return self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})
            usage = out.get("usage") or {}
            dropped = int(usage.get("state_tokens_dropped") or 0)
            headers = {}
            if dropped or usage.get("truncated"):
                headers["X-Gyra-State-Tokens-Dropped"] = str(dropped)
                print("gyra: state truncated on %s: %d state tokens dropped, %d questions"
                      % (route, dropped, len(body["questions"])), file=sys.stderr, flush=True)
            self._send(200, jev_strict(out, a.model_name) if route == "/v1/systemone" else out, headers)

        def _send(self, code, obj, headers=None):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    print("Gyra listening on http://%s:%d (POST /v1/systemone, POST /v1/decide, GET /health)" % (a.host, a.port),
          flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


if __name__ == "__main__":
    main()
