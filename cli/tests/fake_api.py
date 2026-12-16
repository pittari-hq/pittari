"""A local stand-in for the Pittari upload API and its object storage."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeApi:
    def __init__(self, part_size: int = 1024, fail_cards: int = 0) -> None:
        self.part_size = part_size
        # One entry per upload started, in order. `parts`, `completed` and `manifest` are the newest one's.
        self.uploads: list[dict] = []
        self.put_calls: dict[int, int] = {}
        self.init_calls = 0
        self.url_requests = 0
        # Signing in from the CLI. The person "signs in on the web" when the CLI has asked `approve_on`
        # times; None is someone who never does.
        self.approve_on: int | None = 1
        self.account = "sam-rivera"
        self.tokens: set[str] = set()  # the CLI tokens that work
        self.sign_ins = 0
        self.token_polls = 0
        self.signed_out: list[str] = []
        self.upload_auth: list[str | None] = []  # the Authorization header each upload was started with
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
                upload = re.fullmatch(r"/v1/uploads/upl_(\d+)/(parts|complete)", self.path)
                held_upload = api.uploads[int(upload[1]) - 1] if upload and 1 <= int(upload[1]) <= len(api.uploads) else None
                if self.path == "/v1/cli/sign-ins":
                    api.sign_ins += 1
                    api.token_polls = 0
                    code = f"cli_Zk3vQ9made-up_{api.sign_ins}"
                    self._json(201, {"code": code, "secret": "cls_made_up", "url": f"{api.web_url}/cli/{code}", "expiresInSeconds": 600})
                elif re.fullmatch(r"/v1/cli/sign-ins/cli_[\w-]+/token", self.path):
                    if body.get("secret") != "cls_made_up":
                        self._json(404, {"error": "This link doesn't work."})
                        return
                    api.token_polls += 1
                    if api.approve_on is None or api.token_polls < api.approve_on:
                        self._json(200, {"status": "waiting"})
                        return
                    token = f"clt_made_up_{api.sign_ins}"
                    api.tokens.add(token)
                    self._json(200, {"status": "approved", "token": token, "name": api.account})
                elif self.path == "/v1/cli/sign-out":
                    token = (self.headers.get("authorization") or "").removeprefix("Bearer ")
                    api.signed_out.append(token)
                    api.tokens.discard(token)
                    self._json(200, {})
                elif self.path == "/v1/cards":
                    api.requests.append(("POST", self.path, raw))
                    if api.fail_cards:
                        self._json(api.fail_cards, {"error": "That card can't be accepted"})
                        return
                    ids = [c["id"] for c in body["cards"]]
                    self._json(201, {"claimToken": "ccl_test", "claimUrl": f"{api.web_url}/claim/ccl_test", "cardIds": ids})
                elif self.path == "/v1/uploads":
                    auth = self.headers.get("authorization")
                    if auth is not None and auth.removeprefix("Bearer ") not in api.tokens:
                        self._json(401, {"error": "Sign in again."})
                        return
                    api.upload_auth.append(auth)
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
                    api.uploads.append({"manifest": body.get("manifest"), "parts": {}, "completed": None})
                    api.gone = False
                    n = len(api.uploads)
                    self._json(
                        200,
                        {
                            "uploadId": f"upl_{n}",
                            "uploadToken": "tok_upload",
                            "partSizeBytes": api.part_size,
                            "listingId": f"lst_{n}",
                            "claimToken": f"clm_{n}",
                            "claimUrl": f"https://app.example.test/claim/clm_{n}",
                        },
                    )
                elif held_upload is not None and upload[2] == "parts":
                    if not self._authed():
                        return
                    api.url_requests += 1
                    base = f"http://127.0.0.1:{api.port}/storage/{upload[1]}"
                    self._json(200, {"urls": {str(n): f"{base}/{n}?sig={api.url_requests}" for n in body["partNumbers"]}})
                elif held_upload is not None and upload[2] == "complete":
                    if not self._authed():
                        return
                    data = b"".join(held_upload["parts"][p["partNumber"]] for p in body["parts"])
                    if hashlib.sha256(data).hexdigest() != body["bundleSha256"]:
                        self._json(400, {"error": "Checksum mismatch"})
                        return
                    held_upload["completed"] = data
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
                if self.path == "/v1/cli/me":
                    token = (self.headers.get("authorization") or "").removeprefix("Bearer ")
                    if token in api.tokens:
                        self._json(200, {"name": api.account})
                    else:
                        self._json(401, {"error": "Sign in again."})
                    return
                upload = re.fullmatch(r"/v1/uploads/upl_(\d+)", self.path)
                if not upload or not 1 <= int(upload[1]) <= len(api.uploads):
                    self._json(404, {"error": "Not found"})
                    return
                if not self._authed():
                    return
                if api.gone:
                    self._json(410, {"error": "Upload expired"})
                    return
                held = api.uploads[int(upload[1]) - 1]
                done = [{"partNumber": n, "etag": f'"etag-{n}"'} for n in sorted(held["parts"])]
                status = {"status": "complete" if held["completed"] else "uploading", "partSizeBytes": api.part_size, "completedParts": done}
                api.status_calls += 1
                if held["completed"] is not None:
                    found = api.verification
                    if isinstance(found, list):
                        found = found.pop(0) if len(found) > 1 else found[0]
                    if callable(found):
                        found = api.verification = found(held["completed"])  # worked out once, like the real check
                    status["verification"] = found
                self._json(200, status)

            def do_PUT(self) -> None:
                data = self._body()
                which, number = (int(x) for x in self.path.split("?")[0].split("/")[2:4])
                parts = api.uploads[which - 1]["parts"]
                api.put_calls[number] = api.put_calls.get(number, 0) + 1
                if api.outage_after is not None and len(parts) >= api.outage_after:
                    self._json(500, {"error": "Storage is down"})
                elif number in api.expire_once:
                    api.expire_once.discard(number)
                    self._json(403, {"error": "Request has expired"})
                elif api.fail_part.get(number, 0) > 0:
                    api.fail_part[number] -= 1
                    self._json(500, {"error": "Try again"})
                else:
                    parts[number] = data
                    self._json(200, {}, {"ETag": f'"etag-{number}"'})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def parts(self) -> dict[int, bytes]:
        return self.uploads[-1]["parts"] if self.uploads else {}

    @property
    def completed(self) -> bytes | None:
        return self.uploads[-1]["completed"] if self.uploads else None

    @property
    def manifest(self) -> dict | None:
        return self.uploads[-1]["manifest"] if self.uploads else None

    def __enter__(self) -> "FakeApi":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
