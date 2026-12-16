"""A local stand-in for the Pittari upload API and its object storage."""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeApi:
    def __init__(self, part_size: int = 1024, fail_cards: int = 0) -> None:
        self.part_size = part_size
        self.parts: dict[int, bytes] = {}
        self.put_calls: dict[int, int] = {}
        self.init_calls = 0
        self.url_requests = 0
        self.completed: bytes | None = None
        self.manifest: dict | None = None
        self.fail_part: dict[int, int] = {}  # part number -> how many times to answer 500
        self.expire_once: set[int] = set()  # part numbers whose first URL is rejected with 403
        self.outage_after: int | None = None  # refuse every part once this many are stored
        self.gone = False  # the upload expired server-side
        self.fail_cards = fail_cards  # the status to answer a card upload with, when not 0
        self.requests: list[tuple[str, str, bytes]] = []  # every card call: method, path, body
        self.web_url = "https://app.example.test"
        self.rubric: dict | None = None  # served at GET /v1/rubric when set
        self.rubric_requests: list[tuple[dict, bytes]] = []  # the headers and body of each rubric request
        self.buyer_requests: dict[str, dict] = {}  # served at GET /v1/requests/<id>
        self.request_calls: list[str] = []  # every request id asked for
        self.request_id: str | None = None  # the `requestId` the last upload was started with
        # Pittari's check of the upload, as GET /v1/uploads/upl_1 reports it: a dict, a function of the
        # finished bundle, or a list answered one per call (the last one stays, and only it may be a
        # function). Nothing until the upload is complete.
        self.verification = None
        self.status_calls = 0

        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _json(self, status: int, body: dict, headers: dict | None = None) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def _body(self) -> bytes:
                return self.rfile.read(int(self.headers.get("content-length") or 0))

            def _authed(self) -> bool:
                if self.headers.get("authorization") == "Bearer tok_upload":
                    return True
                self._json(401, {"error": "Missing upload token"})
                return False

            def do_POST(self) -> None:
                raw = self._body()
                body = json.loads(raw or b"{}")
                if self.path == "/v1/cards":
                    api.requests.append(("POST", self.path, raw))
                    if api.fail_cards:
                        self._json(api.fail_cards, {"error": "That card can't be accepted"})
                        return
                    ids = [c["id"] for c in body["cards"]]
                    self._json(201, {"claimToken": "ccl_test", "claimUrl": f"{api.web_url}/claim/ccl_test", "cardIds": ids})
                elif self.path == "/v1/uploads":
                    wanted = body.get("requestId")
                    if wanted is not None:
                        held = api.buyer_requests.get(wanted)
                        if held is None:
                            self._json(404, {"error": "Request not found."})
                            return
                        if not any(t.get("id") == held["cardId"] for t in (body.get("manifest") or {}).get("tasks") or []):
                            self._json(400, {"error": "This upload doesn't hold the task the request is for."})
                            return
                    api.request_id = wanted
                    api.init_calls += 1
                    api.manifest = body.get("manifest")
                    api.parts.clear()
                    api.gone = False
                    self._json(
                        200,
                        {
                            "uploadId": "upl_1",
                            "uploadToken": "tok_upload",
                            "partSizeBytes": api.part_size,
                            "listingId": "lst_1",
                            "claimToken": "clm_1",
                            "claimUrl": "https://app.example.test/claim/clm_1",
                        },
                    )
                elif self.path == "/v1/uploads/upl_1/parts":
                    if not self._authed():
                        return
                    api.url_requests += 1
                    base = f"http://127.0.0.1:{api.port}/storage"
                    self._json(200, {"urls": {str(n): f"{base}/{n}?sig={api.url_requests}" for n in body["partNumbers"]}})
                elif self.path == "/v1/uploads/upl_1/complete":
                    if not self._authed():
                        return
                    data = b"".join(api.parts[p["partNumber"]] for p in body["parts"])
                    if hashlib.sha256(data).hexdigest() != body["bundleSha256"]:
                        self._json(400, {"error": "Checksum mismatch"})
                        return
                    api.completed = data
                    self._json(200, {"status": "complete"})
                else:
                    self._json(404, {"error": "Not found"})

            def do_GET(self) -> None:
                if self.path.startswith("/v1/rubric"):
                    api.rubric_requests.append((dict(self.headers), self._body() if self.headers.get("content-length") else b""))
                    if api.rubric is None:
                        self._json(404, {"error": "Not found"})
                    else:
                        self._json(200, api.rubric)
                    return
                if self.path.startswith("/v1/requests/"):
                    wanted = self.path.rsplit("/", 1)[1]
                    api.request_calls.append(wanted)
                    if wanted in api.buyer_requests:
                        self._json(200, api.buyer_requests[wanted])
                    else:
                        self._json(404, {"error": "Request not found."})
                    return
                if self.path != "/v1/uploads/upl_1":
                    self._json(404, {"error": "Not found"})
                    return
                if not self._authed():
                    return
                if api.gone:
                    self._json(410, {"error": "Upload expired"})
                    return
                done = [{"partNumber": n, "etag": f'"etag-{n}"'} for n in sorted(api.parts)]
                status = {"status": "complete" if api.completed else "uploading", "partSizeBytes": api.part_size, "completedParts": done}
                api.status_calls += 1
                if api.completed is not None:
                    found = api.verification
                    if isinstance(found, list):
                        found = found.pop(0) if len(found) > 1 else found[0]
                    if callable(found):
                        found = api.verification = found(api.completed)  # worked out once, like the real check
                    status["verification"] = found
                self._json(200, status)

            def do_PUT(self) -> None:
                data = self._body()
                number = int(self.path.split("/")[2].split("?")[0])
                api.put_calls[number] = api.put_calls.get(number, 0) + 1
                if api.outage_after is not None and len(api.parts) >= api.outage_after:
                    self._json(500, {"error": "Storage is down"})
                elif number in api.expire_once:
                    api.expire_once.discard(number)
                    self._json(403, {"error": "Request has expired"})
                elif api.fail_part.get(number, 0) > 0:
                    api.fail_part[number] -= 1
                    self._json(500, {"error": "Try again"})
                else:
                    api.parts[number] = data
                    self._json(200, {}, {"ETag": f'"etag-{number}"'})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "FakeApi":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
