"""Upload a bundle to Pittari in parts, with retries and resume.

The bundle is sent as numbered parts (S3 multipart behind presigned URLs). Each
finished part is recorded on disk, so an interrupted upload picks up from the
last finished part instead of starting again.
"""

from __future__ import annotations

import base64
import functools
import json
import os
import random
import re
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import __version__, config
from .config import Config
from .packager import BundleArtifact, sha256_file

DEFAULT_PART_SIZE = 8 * 1024 * 1024
MAX_ATTEMPTS = 6
_URL_BATCH = 10
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class NetworkError(Exception):
    pass


def require_safe_url(url: str, what: str) -> None:
    """Sessions are private: refuse to send them anywhere but https (or this machine)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and (parts.hostname or "") in _LOCAL_HOSTS:
        return
    raise NetworkError(f"Refusing to use {what} {url!r}: it must be an https URL.")


@functools.cache
def tls() -> ssl.SSLContext:
    """Which certificates https trusts.

    The built program carries its own OpenSSL, which looks for certificates where they were on the
    computer that built it. So on Mac and Windows it uses the system's own (which also covers company
    networks that add their own), and elsewhere the list that comes with certifi.
    """
    if sys.platform in ("darwin", "win32"):
        try:
            import truststore

            return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:  # an old system the library can't read: fall back to the list below
            pass
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return ssl.create_default_context()  # the person named their own
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def _json_request(url: str, method: str, body: dict | None = None, token: str | None = None, timeout: float = 30) -> dict:
    headers = {"accept": "application/json", "user-agent": f"pittari-cli/{__version__}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["content-type"] = "application/json"
    if token:
        headers["authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=tls()) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read() or b"{}")
            msg = d.get("error") or d.get("message") or f"HTTP {e.code}"
        except ValueError:
            msg = f"HTTP {e.code}"
        raise ApiError(e.code, msg) from None
    except ValueError:
        raise NetworkError(f"{url} did not return JSON") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NetworkError(f"Could not reach {url}: {getattr(e, 'reason', e)}") from None


def _put_part(url: str, data: bytes, timeout: float = 120) -> str:
    """PUT one part to object storage and return its ETag."""
    req = urllib.request.Request(url, data=data, method="PUT", headers={"content-length": str(len(data))})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=tls()) as r:
            etag = r.headers.get("ETag")
            if not etag:
                raise NetworkError("Object storage did not return an ETag for the part")
            return etag
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, f"Object storage rejected the part (HTTP {e.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NetworkError(f"Upload failed: {getattr(e, 'reason', e)}") from None


def _retry(fn: Callable[[], object], *, sleep: Callable[[float], None], attempts: int = MAX_ATTEMPTS):
    """Run `fn`, retrying network failures and retryable HTTP statuses with backoff."""
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except ApiError as e:
            if e.status not in _RETRY_STATUSES or attempt == attempts:
                raise
        except NetworkError:
            if attempt == attempts:
                raise
        sleep(min(30.0, 2.0 ** (attempt - 1)) * (0.5 + random.random() / 2))


# --- resume state -------------------------------------------------------------


@dataclass
class UploadState:
    api_url: str
    bundle_path: str
    bundle_sha256: str
    size_bytes: int
    upload_id: str
    upload_token: str
    part_size: int
    listing_id: str
    claim_token: str
    claim_url: str
    manifest: dict = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    parts: dict[str, str] = field(default_factory=dict)  # part number -> ETag

    @property
    def part_count(self) -> int:
        return max(1, -(-self.size_bytes // self.part_size))

    @property
    def done_bytes(self) -> int:
        return sum(self.part_length(int(n)) for n in self.parts)

    def part_length(self, number: int) -> int:
        start = (number - 1) * self.part_size
        return max(0, min(self.part_size, self.size_bytes - start))


def _uploads_dir() -> Path:
    return config.state_dir() / "uploads"


def _state_path(sha256: str) -> Path:
    return _uploads_dir() / f"{sha256[:32]}.json"


def _write_private(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, path)


def save_state(state: UploadState) -> None:
    _write_private(_state_path(state.bundle_sha256), asdict(state))


def clear_state(state: UploadState) -> None:
    _state_path(state.bundle_sha256).unlink(missing_ok=True)


def _load_state(path: Path) -> UploadState | None:
    try:
        return UploadState(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def unfinished(cfg: Config) -> list[UploadState]:
    """The unfinished uploads to this API whose bundles are still on disk, oldest first."""
    d = _uploads_dir()
    if not d.is_dir():
        return []
    found = []
    for state in sorted((s for p in d.glob("*.json") if (s := _load_state(p))), key=lambda s: s.created_at):
        bundle = Path(state.bundle_path)
        try:
            same_size = bundle.is_file() and bundle.stat().st_size == state.size_bytes
        except OSError:
            same_size = False
        if state.api_url == cfg.effective_api_url and same_size:
            found.append(state)
    return found


def find_resumable(cfg: Config) -> UploadState | None:
    """The newest unfinished upload to this API whose bundle is still on disk."""
    return next(iter(reversed(unfinished(cfg))), None)


def artifact_for(state: UploadState) -> BundleArtifact | None:
    """Rebuild the artifact for a saved upload, or None if the bundle on disk has changed."""
    path = Path(state.bundle_path)
    if not path.is_file() or sha256_file(path) != state.bundle_sha256:
        return None
    return BundleArtifact(path=path, sha256=state.bundle_sha256, size_bytes=state.size_bytes, manifest=state.manifest)


def save_last_upload(result: dict) -> None:
    """Keep the claim link so `pittari link` can show it again."""
    _write_private(config.state_dir() / "last_upload.json", {**result, "savedAt": time.time()})


def load_last_upload() -> dict | None:
    try:
        return json.loads((config.state_dir() / "last_upload.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --- signing in ---------------------------------------------------------------
#
# `pittari upload` shows a link, the person signs in on the web, and the server hands this
# computer a token that can do one thing: start uploads that belong to that account.

SIGN_IN_TIMEOUT_S = 600
SIGN_IN_POLL_S = 2


def _credentials_path() -> Path:
    return config.state_dir() / "credentials.json"


def _credentials() -> dict:
    try:
        held = json.loads(_credentials_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return held if isinstance(held, dict) else {}


def saved_sign_in(cfg: Config) -> dict | None:
    """The sign-in kept for this API: `{"token", "name"}`, or None."""
    held = _credentials().get(cfg.effective_api_url)
    return held if isinstance(held, dict) and isinstance(held.get("token"), str) else None


def save_sign_in(cfg: Config, token: str, name: str) -> None:
    _write_private(_credentials_path(), {**_credentials(), cfg.effective_api_url: {"token": token, "name": name}})


def forget_sign_in(cfg: Config) -> None:
    held = _credentials()
    if held.pop(cfg.effective_api_url, None) is not None:
        _write_private(_credentials_path(), held)


def start_sign_in(cfg: Config) -> dict:
    """Ask for a sign-in link. Returns `{"code", "secret", "url"}`; the secret never leaves this computer again except to ask for the token."""
    api = cfg.effective_api_url
    require_safe_url(api, "the API URL")
    found = _json_request(f"{api}/v1/cli/sign-ins", "POST", {})
    if not all(isinstance(found.get(k), str) and found[k] for k in ("code", "secret", "url")):
        raise NetworkError("Pittari gave no sign-in link. Try again.")
    require_safe_url(found["url"], "the sign-in link")
    return found


def short_code(code: str) -> str:
    """The code shown beside the sign-in link, which the web page shows too before it asks to allow the terminal."""
    letters = re.sub(r"[^a-z0-9]", "", code.removeprefix("cli_"), flags=re.I).upper()
    return f"{letters[:3]}-{letters[3:6]}"


def finish_sign_in(cfg: Config, code: str, secret: str) -> dict | None:
    """`{"token", "name"}` once the person has signed in on the web, None while they haven't."""
    api = cfg.effective_api_url
    found = _json_request(f"{api}/v1/cli/sign-ins/{urllib.parse.quote(code, safe='')}/token", "POST", {"secret": secret})
    if found.get("status") != "approved" or not isinstance(found.get("token"), str):
        return None
    return {"token": found["token"], "name": str(found.get("name") or "")}


def wait_for_sign_in(
    cfg: Config,
    started: dict,
    *,
    timeout: float | None = None,
    interval: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict | None:
    """Wait for the person to sign in on the web, then keep and return the sign-in. None when they haven't in `timeout` seconds."""
    timeout = SIGN_IN_TIMEOUT_S if timeout is None else timeout
    interval = SIGN_IN_POLL_S if interval is None else interval
    until = clock() + timeout
    while True:
        try:
            found = finish_sign_in(cfg, started["code"], started["secret"])
        except NetworkError:
            found = None  # a dropped connection is worth another try; a refusal from the server isn't
        if found:
            save_sign_in(cfg, found["token"], found["name"])
            return found
        if clock() + interval > until:
            return None
        sleep(interval)


def signed_in_as(cfg: Config) -> dict | None:
    """The saved sign-in if the server still takes it. A sign-in it refuses is forgotten."""
    held = saved_sign_in(cfg)
    if not held:
        return None
    api = cfg.effective_api_url
    require_safe_url(api, "the API URL")
    try:
        found = _json_request(f"{api}/v1/cli/me", "GET", token=held["token"])
    except ApiError as e:
        if e.status in (401, 403):
            forget_sign_in(cfg)
            return None
        raise
    name = str(found.get("name") or held.get("name") or "")
    return {"token": held["token"], "name": name}


def sign_out(cfg: Config) -> bool:
    """Forget the sign-in here and end it at Pittari. False when there was none."""
    held = saved_sign_in(cfg)
    if not held:
        return False
    forget_sign_in(cfg)
    try:
        _json_request(f"{cfg.effective_api_url}/v1/cli/sign-out", "POST", {}, token=held["token"])
    except (ApiError, NetworkError):
        pass  # it is gone from this computer either way, and it expires on its own
    return True


# --- what has been uploaded ---------------------------------------------------


def _uploaded_path() -> Path:
    return config.state_dir() / "uploaded.json"


def uploaded(cfg: Config) -> dict[str, str]:
    """The task scorecards already uploaded to this API: id -> the fingerprint of the session that went."""
    try:
        held = json.loads(_uploaded_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mine = held.get(cfg.effective_api_url) if isinstance(held, dict) else None
    return {k: v for k, v in mine.items() if isinstance(v, str)} if isinstance(mine, dict) else {}


def note_uploaded(cfg: Config, manifest: dict) -> None:
    """Remember the task scorecards in a finished upload, so the next run doesn't send them again."""
    try:
        held = json.loads(_uploaded_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = {}
    held = held if isinstance(held, dict) else {}
    mine = held.get(cfg.effective_api_url)
    mine = mine if isinstance(mine, dict) else {}
    for task in manifest.get("tasks") or []:
        if isinstance(task.get("id"), str) and isinstance(task.get("fingerprint"), str):
            mine[task["id"]] = task["fingerprint"]
    _write_private(_uploaded_path(), {**held, cfg.effective_api_url: mine})


# --- upload -------------------------------------------------------------------


def _start(
    cfg: Config, artifact: BundleArtifact, sleep: Callable[[float], None], request_id: str | None = None, sign_in: str | None = None
) -> UploadState:
    api = cfg.effective_api_url
    init = _retry(
        lambda: _json_request(
            f"{api}/v1/uploads",
            "POST",
            {
                "bundleSha256": artifact.sha256,
                "sizeBytes": artifact.size_bytes,
                "cliVersion": __version__,
                "manifest": artifact.manifest,
                # An upload for a buyer's request goes to the task's owner: there is no claim link to open.
                **({"requestId": request_id} if request_id else {}),
            },
            # Signed in, the upload belongs to that account as soon as it arrives.
            token=sign_in,
        ),
        sleep=sleep,
    )
    try:
        state = UploadState(
            api_url=api,
            bundle_path=str(artifact.path),
            bundle_sha256=artifact.sha256,
            size_bytes=artifact.size_bytes,
            upload_id=init["uploadId"],
            upload_token=init["uploadToken"],
            part_size=int(init.get("partSizeBytes") or DEFAULT_PART_SIZE),
            listing_id=init["listingId"],
            claim_token=init["claimToken"],
            claim_url=init["claimUrl"],
            manifest=artifact.manifest,
        )
    except KeyError as e:
        raise ApiError(502, f"The server's reply was missing {e}") from None
    save_state(state)
    return state


def _reconcile(state: UploadState, sleep: Callable[[float], None]) -> bool:
    """Ask the server which parts it holds. False means the upload is gone and must restart."""
    url = f"{state.api_url}/v1/uploads/{urllib.parse.quote(state.upload_id, safe='')}"
    try:
        status = _retry(lambda: _json_request(url, "GET", token=state.upload_token), sleep=sleep)
    except ApiError as e:
        if e.status in (403, 404, 410):
            return False
        raise
    if status.get("status") in ("aborted", "expired"):
        return False
    state.parts = {str(p["partNumber"]): p["etag"] for p in status.get("completedParts", [])}
    save_state(state)
    return True


def upload_trace_bundle(
    cfg: Config,
    artifact: BundleArtifact,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    request_id: str | None = None,
    sign_in: str | None = None,
) -> dict:
    """Upload `artifact`, resuming a saved upload of the same bundle when there is one.

    `request_id` names the buyer's request the upload is for, and `sign_in` is the token of the
    account it belongs to. Returns ``{"uploadId", "listingId",
    "claimToken", "claimUrl", "uploadToken"}``. The upload token reads the upload's status, and
    Pittari's check of it, afterwards: it is never saved with the link, so don't print it.
    """
    api = cfg.effective_api_url
    require_safe_url(api, "API URL")

    state = _load_state(_state_path(artifact.sha256))
    if state and (state.api_url != api or state.size_bytes != artifact.size_bytes or not _reconcile(state, sleep)):
        clear_state(state)
        state = None
    if state is None:
        state = _start(cfg, artifact, sleep, request_id, sign_in)

    base = f"{api}/v1/uploads/{urllib.parse.quote(state.upload_id, safe='')}"
    if on_progress:
        on_progress(state.done_bytes, state.size_bytes)

    missing = [n for n in range(1, state.part_count + 1) if str(n) not in state.parts]
    urls: dict[int, str] = {}

    def fetch_urls(numbers: list[int]) -> None:
        reply = _retry(
            lambda: _json_request(f"{base}/parts", "POST", {"partNumbers": numbers}, token=state.upload_token),
            sleep=sleep,
        )
        for number, url in (reply.get("urls") or {}).items():
            require_safe_url(url, "upload URL")
            urls[int(number)] = url

    with open(artifact.path, "rb") as f:
        for i, number in enumerate(missing):
            if number not in urls:
                fetch_urls(missing[i : i + _URL_BATCH])
            if number not in urls:
                raise ApiError(502, f"The server gave no upload URL for part {number}")
            f.seek((number - 1) * state.part_size)
            data = f.read(state.part_length(number))

            def put(number: int = number, data: bytes = data) -> str:
                try:
                    return _put_part(urls[number], data)
                except ApiError as e:
                    if e.status == 403:  # the presigned URL expired: get a new one and let the retry use it
                        fetch_urls([number])
                        raise NetworkError("Upload URL expired") from None
                    raise

            state.parts[str(number)] = _retry(put, sleep=sleep)
            save_state(state)
            if on_progress:
                on_progress(state.done_bytes, state.size_bytes)

    _retry(
        lambda: _json_request(
            f"{base}/complete",
            "POST",
            {
                "bundleSha256": state.bundle_sha256,
                "sizeBytes": state.size_bytes,
                "parts": [{"partNumber": int(n), "etag": e} for n, e in sorted(state.parts.items(), key=lambda kv: int(kv[0]))],
            },
            token=state.upload_token,
        ),
        sleep=sleep,
    )
    result = {
        "uploadId": state.upload_id,
        "listingId": state.listing_id,
        "claimToken": state.claim_token,
        "claimUrl": state.claim_url,
    }
    clear_state(state)
    if not sign_in and not artifact.manifest.get("request"):
        save_last_upload(result)  # an upload that already has its owner has no link to open again
    return {**result, "uploadToken": state.upload_token}


# --- a buyer's request, and Pittari's check of an upload ------------------------------

REQUEST_ID = re.compile(r"^rq_[\w-]{1,64}$")
# Pittari's check reads every session in the upload with a model, so it takes minutes.
VERIFY_TIMEOUT_S = 600
VERIFY_POLL_S = 3
VERIFY_FINISHED = ("done", "failed")


def get_request(cfg: Config, request_id: str) -> dict:
    """A buyer's request, by the id the seller was emailed: its title, criteria, offer and task scorecard."""
    if not REQUEST_ID.match(request_id or ""):
        raise ApiError(404, "Request not found.")
    api = cfg.effective_api_url.rstrip("/")
    require_safe_url(api, "the API URL")
    found = _json_request(f"{api}/v1/requests/{urllib.parse.quote(request_id, safe='')}", "GET")
    criteria = found.get("criteria") if isinstance(found, dict) else None
    if not isinstance(criteria, list) or not all(isinstance(c, str) for c in criteria) or not isinstance(found.get("cardId"), str):
        raise NetworkError("Couldn't read the request from Pittari. Try again.")
    return found


def get_verification(cfg: Config, upload_id: str, upload_token: str, sleep: Callable[[float], None] = time.sleep, attempts: int = 3) -> dict | None:
    """Pittari's check of an upload as it stands: None before it starts, else its status and results."""
    api = cfg.effective_api_url.rstrip("/")
    require_safe_url(api, "the API URL")
    url = f"{api}/v1/uploads/{urllib.parse.quote(upload_id, safe='')}"
    status = _retry(lambda: _json_request(url, "GET", token=upload_token), sleep=sleep, attempts=attempts)
    found = status.get("verification") if isinstance(status, dict) else None
    return found if isinstance(found, dict) else None


def wait_for_verification(
    cfg: Config,
    upload_id: str,
    upload_token: str,
    *,
    timeout: float | None = None,
    interval: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict | None:
    """Wait for Pittari's check of an upload to finish and return it. None when it hasn't finished in `timeout` seconds.

    Giving up here stops nothing: the check carries on at Pittari.
    """
    timeout = VERIFY_TIMEOUT_S if timeout is None else timeout
    interval = VERIFY_POLL_S if interval is None else interval
    until = clock() + timeout
    while True:
        found = get_verification(cfg, upload_id, upload_token, sleep=sleep)
        if found and found.get("status") in VERIFY_FINISHED:
            return found
        if clock() + interval > until:
            return None
        sleep(interval)


PREVIEW_PATH = "/__pittari/preview"


def _on_this_machine(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def _hand_to_local_web_app(web_url: str, claim_token: str, summary: bytes) -> bool:
    """Leave the summary with the web app's dev server on this machine, so the link can stay short.

    Only ever a loopback address, never through a proxy, and never following a redirect:
    `--local-preview` sends nothing off this machine. False when no dev server takes it.
    """
    if not _on_this_machine(web_url):
        return False
    req = urllib.request.Request(
        f"{web_url}{PREVIEW_PATH}/{claim_token}",
        data=summary,
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=2) as res:
            return res.status == 204
    except (OSError, ValueError):
        return False


def create_local_preview_claim(cfg: Config, artifact: BundleArtifact) -> dict:
    """Build a claim link for a locally running web app, without contacting any server but that app.

    The web app shows a matching listing in its demo mode from the manifest's counts (never
    session text). When its dev server is running it takes them directly and the link is short.
    Otherwise the link's hash fragment carries them, and a fragment never leaves the browser.
    """
    claim_token = f"clm_{secrets.token_urlsafe(9)}"
    listing_id = f"lst_{secrets.token_hex(6)}"
    m = artifact.manifest
    compact = {
        "listingId": listing_id,
        "claimToken": claim_token,
        "sessionCount": m.get("sessionCount", 0),
        "tokenCount": m.get("tokenCount", 0),
        "agents": m.get("agents", []),
        "projects": m.get("projects", []),
    }
    summary = json.dumps(compact, separators=(",", ":")).encode("utf-8")
    claim_url = f"{cfg.effective_web_url}/claim/{claim_token}"
    if not _hand_to_local_web_app(cfg.effective_web_url, claim_token, summary):
        # A link has to stay a length browsers accept, so it carries the largest projects only.
        summary = json.dumps({**compact, "projects": compact["projects"][:15]}, separators=(",", ":")).encode("utf-8")
        claim_url += "#bundle=" + base64.urlsafe_b64encode(summary).decode("ascii").rstrip("=")
    return {
        "uploadId": f"upl_local_{secrets.token_hex(4)}",
        "listingId": listing_id,
        "claimToken": claim_token,
        "claimUrl": claim_url,
    }


# --- task scorecards ---------------------------------------------------------------


RUBRIC_TIMEOUT_S = 3


def fetch_rubric(cfg: Config) -> dict:
    """The latest rubric from Pittari. A GET with no body, no query and no token: nothing is sent."""
    api = cfg.effective_api_url.rstrip("/")
    require_safe_url(api, "the API URL")
    return _json_request(f"{api}/v1/rubric", "GET", timeout=RUBRIC_TIMEOUT_S)


def upload_cards(cfg: Config, cards: list[dict], sleep: Callable[[float], None] = time.sleep) -> dict:
    """Send task scorecards, and nothing else, to Pittari. Returns the link that adds them to a profile."""
    api = cfg.effective_api_url.rstrip("/")
    require_safe_url(api, "the upload server")
    result = _retry(lambda: _json_request(f"{api}/v1/cards", "POST", {"cards": cards}), sleep=sleep, attempts=3)
    if not isinstance(result, dict) or not isinstance(result.get("claimUrl"), str):
        raise NetworkError("The upload server gave no link back.")
    save_last_upload(result)
    return result


def create_local_card_claim(cfg: Config, cards: list[dict]) -> dict:
    """A link that shows these cards in a web app running on this machine. Contacts nothing else."""
    claim_token = f"ccl_{secrets.token_urlsafe(9)}"
    body = json.dumps({"cards": cards}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    claim_url = f"{cfg.effective_web_url}/claim/{claim_token}"
    if not _hand_to_local_web_app(cfg.effective_web_url, claim_token, body):
        # A hash fragment never leaves the browser.
        claim_url += "#cards=" + base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")
    return {"claimToken": claim_token, "claimUrl": claim_url, "cardIds": [c["id"] for c in cards]}
