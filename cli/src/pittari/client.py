"""AWS-ready HTTPS + S3-presigned upload client and local preview claim generator."""

from __future__ import annotations

import base64
import json
import secrets
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .config import Config
from .packager import BundleArtifact


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class NetworkError(Exception):
    pass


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
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read() or b"{}")
            msg = d.get("error") or d.get("message") or f"HTTP {e.code}"
        except ValueError:
            msg = f"HTTP {e.code}"
        raise ApiError(e.code, msg) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NetworkError(f"Could not reach {url}: {getattr(e, 'reason', e)}") from None


def _put_presigned(url: str, path: Path, content_type: str = "application/zstd", timeout: float = 300) -> None:
    data = path.read_bytes()
    req = urllib.request.Request(
        url,
        data=data,
        method="PUT",
        headers={"content-type": content_type, "content-length": str(len(data))},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status not in (200, 201, 204):
                raise NetworkError(f"Object storage returned HTTP {r.status}")
    except urllib.error.HTTPError as e:
        raise NetworkError(f"Object storage rejected upload (HTTP {e.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NetworkError(f"Upload failed: {getattr(e, 'reason', e)}") from None


def upload_trace_bundle(cfg: Config, artifact: BundleArtifact) -> dict:
    """Phase-1 upload against AWS API Gateway + S3 presigned URL.

    Returns ``{"uploadId", "listingId", "claimToken", "claimUrl"}``.
    """
    api = cfg.effective_api_url
    init = _json_request(
        f"{api}/v1/uploads/init",
        "POST",
        {
            "bundleSha256": artifact.sha256,
            "sizeBytes": artifact.size_bytes,
            "cliVersion": __version__,
            "manifest": artifact.manifest,
        },
    )
    _put_presigned(init["presignedPutUrl"], artifact.path)
    _json_request(
        f"{api}/v1/uploads/{init['uploadId']}/complete",
        "POST",
        {"bundleSha256": artifact.sha256, "sizeBytes": artifact.size_bytes},
    )
    return init


def push_repo_bundle(cfg: Config, listing_id: str, repo_fingerprint: str, artifact: BundleArtifact, token: str | None = None) -> dict:
    """Phase-2 upload of a verified git repo bundle for an approved repository."""
    api = cfg.effective_api_url
    init = _json_request(
        f"{api}/v1/listings/{listing_id}/repos/{repo_fingerprint}/bundle-init",
        "POST",
        {
            "bundleSha256": artifact.sha256,
            "sizeBytes": artifact.size_bytes,
            "manifest": artifact.manifest,
        },
        token=token,
    )
    _put_presigned(init["presignedPutUrl"], artifact.path)
    return _json_request(
        f"{api}/v1/listings/{listing_id}/repos/{repo_fingerprint}/bundle-complete",
        "POST",
        {"bundleSha256": artifact.sha256, "sizeBytes": artifact.size_bytes},
        token=token,
    )


def create_local_preview_claim(cfg: Config, artifact: BundleArtifact) -> dict:
    """Generate a local claim link that hydrates the React frontend in mock/local-preview mode.

    Encodes ONLY aggregate stats, detected tool counts, redaction counts, valuation range,
    and repo metadata (zero source code, zero trace text) in the URL hash fragment so
    nothing sensitive is sent over HTTP.
    """
    claim_token = f"clm_{secrets.token_urlsafe(9)}"
    listing_id = f"lst_{secrets.token_hex(6)}"
    m = artifact.manifest
    compact = {
        "listingId": listing_id,
        "claimToken": claim_token,
        "bundleSha256": artifact.sha256[:16],
        "sizeBytes": artifact.size_bytes,
        "sessionCount": m.get("sessionCount", 0),
        "turnCount": m.get("turnCount", 0),
        "stepCount": m.get("stepCount", 0),
        "toolRunCount": m.get("toolRunCount", 0),
        "agents": m.get("agents", []),
        "agentCounts": m.get("agentCounts", {}),
        "redaction": m.get("redaction", {}),
        "valuation": m.get("valuation", {}),
        "repos": m.get("repos", [])[:15],
    }
    encoded = base64.urlsafe_b64encode(json.dumps(compact, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    claim_url = f"{cfg.effective_web_url}/claim/{claim_token}#bundle={encoded}"
    return {
        "uploadId": f"upl_local_{secrets.token_hex(4)}",
        "listingId": listing_id,
        "claimToken": claim_token,
        "claimUrl": claim_url,
    }
