from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from fake_api import FakeApi

from pittari import client
from pittari.config import Config
from pittari.packager import BundleArtifact


def make_bundle(tmp_path: Path, size: int = 2600) -> BundleArtifact:
    path = tmp_path / "bundle.pittari.tar.zst"
    data = os.urandom(size)
    path.write_bytes(data)
    return BundleArtifact(path=path, sha256=hashlib.sha256(data).hexdigest(), size_bytes=size, manifest={"sessionCount": 3})


def no_sleep(_seconds: float) -> None:
    pass


def test_uploads_in_parts_and_the_server_gets_the_exact_bytes(tmp_path: Path):
    art = make_bundle(tmp_path)
    seen: list[tuple[int, int]] = []
    with FakeApi(part_size=1024) as api:
        result = client.upload_trace_bundle(
            Config(api_url=api.url), art, on_progress=lambda done, total: seen.append((done, total)), sleep=no_sleep
        )
        assert api.completed == art.path.read_bytes()
        assert sorted(api.parts) == [1, 2, 3]
        assert api.manifest == {"sessionCount": 3}
    assert result["claimUrl"] == "https://app.example.test/claim/clm_1"
    assert seen[0] == (0, 2600) and seen[-1] == (2600, 2600)
    assert client.find_resumable(Config(api_url=api.url)) is None
    assert client.load_last_upload()["claimUrl"] == result["claimUrl"]


def test_retries_one_failed_part_without_resending_the_others(tmp_path: Path):
    art = make_bundle(tmp_path)
    with FakeApi(part_size=1024) as api:
        api.fail_part[2] = 2
        client.upload_trace_bundle(Config(api_url=api.url), art, sleep=no_sleep)
        assert api.put_calls == {1: 1, 2: 3, 3: 1}
        assert api.completed == art.path.read_bytes()


def test_an_interrupted_upload_continues_from_the_last_finished_part(tmp_path: Path):
    art = make_bundle(tmp_path, size=5 * 1024)
    with FakeApi(part_size=1024) as api:
        cfg = Config(api_url=api.url)
        api.outage_after = 2
        with pytest.raises(client.ApiError):
            client.upload_trace_bundle(cfg, art, sleep=no_sleep)

        state = client.find_resumable(cfg)
        assert state is not None and sorted(state.parts) == ["1", "2"]
        assert state.done_bytes == 2048
        assert client.artifact_for(state).sha256 == art.sha256

        api.outage_after = None
        api.put_calls.clear()
        client.upload_trace_bundle(cfg, art, sleep=no_sleep)
        assert sorted(api.put_calls) == [3, 4, 5]  # parts 1 and 2 were not sent again
        assert api.init_calls == 1
        assert api.completed == art.path.read_bytes()


def test_gets_a_new_url_when_one_expires(tmp_path: Path):
    art = make_bundle(tmp_path)
    with FakeApi(part_size=1024) as api:
        api.expire_once.add(2)
        client.upload_trace_bundle(Config(api_url=api.url), art, sleep=no_sleep)
        assert api.put_calls[2] == 2
        assert api.url_requests == 2
        assert api.completed == art.path.read_bytes()


def test_starts_over_when_the_server_has_dropped_the_upload(tmp_path: Path):
    art = make_bundle(tmp_path, size=3 * 1024)
    with FakeApi(part_size=1024) as api:
        cfg = Config(api_url=api.url)
        api.outage_after = 1
        with pytest.raises(client.ApiError):
            client.upload_trace_bundle(cfg, art, sleep=no_sleep)
        api.outage_after = None
        api.gone = True
        client.upload_trace_bundle(cfg, art, sleep=no_sleep)
        assert api.init_calls == 2
        assert api.completed == art.path.read_bytes()


def test_a_changed_bundle_is_not_resumed(tmp_path: Path):
    art = make_bundle(tmp_path, size=3 * 1024)
    with FakeApi(part_size=1024) as api:
        cfg = Config(api_url=api.url)
        api.outage_after = 1
        with pytest.raises(client.ApiError):
            client.upload_trace_bundle(cfg, art, sleep=no_sleep)
        state = client.find_resumable(cfg)
        art.path.write_bytes(os.urandom(3 * 1024))  # same size, different bytes
        assert client.artifact_for(state) is None


def test_refuses_to_send_sessions_over_plain_http(tmp_path: Path):
    art = make_bundle(tmp_path)
    with pytest.raises(client.NetworkError, match="https"):
        client.upload_trace_bundle(Config(api_url="http://uploads.example.test"), art, sleep=no_sleep)


def test_state_file_is_private(tmp_path: Path):
    art = make_bundle(tmp_path, size=3 * 1024)
    with FakeApi(part_size=1024) as api:
        api.outage_after = 1
        with pytest.raises(client.ApiError):
            client.upload_trace_bundle(Config(api_url=api.url), art, sleep=no_sleep)
    files = list((tmp_path / "state" / "uploads").glob("*.json"))
    assert len(files) == 1
    assert files[0].stat().st_mode & 0o777 == 0o600


def test_https_checks_certificates_without_the_build_computers_files(monkeypatch):
    import ssl

    for platform in ("darwin", "win32", "linux"):
        client.tls.cache_clear()
        monkeypatch.setattr(client.sys, "platform", platform)
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        monkeypatch.delenv("SSL_CERT_DIR", raising=False)
        context = client.tls()
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        if platform == "linux":
            # certifi's list, not wherever OpenSSL was told to look on the computer that built it.
            assert type(context) is ssl.SSLContext and context.cert_store_stats()["x509_ca"] > 0
    client.tls.cache_clear()
