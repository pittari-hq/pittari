"""Pittari's verifier, as a Lambda function. The only code that reads an upload.

The server starts it with a job: one upload, the task definitions its owner holds in it, and
maybe a buyer's request. It fetches that one bundle, confirms it is the file that was uploaded,
unpacks it, checks it with `pittari.verify`, and hands the report to the API function. Whatever
goes wrong, a report is sent: one with a `problem` the person who uploaded can read.

Environment:
    BUCKET                    the bucket uploads are in
    API_FUNCTION              the function the report goes to
    ANTHROPIC_KEY_PARAMETER   the name of the SSM SecureString holding the Anthropic API key

What is logged: upload ids, sizes, counts and kinds of error. Never a session's text, its code,
a criterion, the model's replies or the key.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as TookTooLong
from pathlib import Path

import boto3

import model
from pittari import verify

# Left at the end of the function's time to send the report.
RESERVE_S = 45
# With less than this left, a model call isn't started.
SHORTEST_CALL_S = 60
# The only place a Lambda function can write.
TMP = Path("/tmp")
WORK_PREFIX = "pittari-upload-"
_UPLOAD_ID = re.compile(r"^[\w-]{1,128}$")
_key: str | None = None  # the Anthropic key, read once per container


def _log(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}))


def _anthropic_key() -> str:
    global _key
    if _key is None:
        found = boto3.client("ssm").get_parameter(Name=os.environ["ANTHROPIC_KEY_PARAMETER"], WithDecryption=True)
        _key = found["Parameter"]["Value"]
    return _key


def _fetch(upload_id: str, size, archive: Path) -> None:
    """Download the upload's bundle, unless it isn't the size the server recorded."""
    s3, key = boto3.client("s3"), f"uploads/{upload_id}/bundle.tar.zst"
    if s3.head_object(Bucket=os.environ["BUCKET"], Key=key)["ContentLength"] != size:
        raise verify.BadBundle(verify.NOT_WHOLE)
    s3.download_file(os.environ["BUCKET"], key, str(archive))


def _check(job: dict, left) -> dict:
    """Fetch, open and check the job's bundle. `left` says how many seconds remain."""
    upload_id = job.get("uploadId")
    if not isinstance(upload_id, str) or not _UPLOAD_ID.match(upload_id):
        raise ValueError("no upload id")
    work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=TMP))
    try:
        archive, folder = work / "bundle.tar.zst", work / "bundle"
        _fetch(upload_id, job.get("sizeBytes"), archive)
        verify.open_bundle(archive, job, folder)
        archive.unlink()  # room for the git history to be read
        claude = model.client(_anthropic_key())

        def ask(prompt: str) -> str:
            if left() < SHORTEST_CALL_S:
                raise TimeoutError("no time left to ask the model")
            return model.ask(claude, prompt)

        return verify.run(folder, job, ask)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _send(report: dict) -> None:
    """Hand the report to the API function. It is the only way a check ever finishes, so it is tried three times."""
    payload = json.dumps({"verifierReport": report}).encode("utf-8")
    for attempt in range(3):
        try:
            reply = boto3.client("lambda").invoke(FunctionName=os.environ["API_FUNCTION"], InvocationType="RequestResponse", Payload=payload)
            if not reply.get("FunctionError"):
                return
            failure: Exception = RuntimeError("the API function failed")
        except Exception as e:  # noqa: BLE001 - whatever boto raises, the report still has to get there
            failure = e
        _log("verify.report_not_sent", uploadId=report.get("uploadId"), attempt=attempt + 1, error=type(failure).__name__)
        if attempt == 2:
            raise failure
        time.sleep(2**attempt)


def handler(event, context) -> dict:
    job = event if isinstance(event, dict) else {}
    upload_id = job.get("uploadId")
    started = time.monotonic()
    # A warm container may hold what an earlier check that ran out of time left behind.
    for old in TMP.glob(f"{WORK_PREFIX}*"):
        shutil.rmtree(old, ignore_errors=True)

    def left() -> float:
        return context.get_remaining_time_in_millis() / 1000 - RESERVE_S

    # The check runs beside this thread, so that when time runs out there is still someone to send a report.
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        report = pool.submit(_check, job, left).result(timeout=max(left(), 1))
    except verify.BadBundle as e:
        report = {"uploadId": upload_id, "problem": str(e)}
    except TookTooLong:
        _log("verify.out_of_time", uploadId=upload_id)
        report = {"uploadId": upload_id, "problem": verify.FAILED}
    except Exception as e:  # noqa: BLE001 - every failure becomes a report
        # The kind of error and where it was raised. Not its message, which can quote what was being read.
        at = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_tb(e.__traceback__)[-4:]]
        _log("verify.failed", uploadId=upload_id, error=type(e).__name__, at=at)
        report = {"uploadId": upload_id, "problem": verify.FAILED}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    tasks = report.get("tasks") or []
    _log(
        "verify.done",
        uploadId=upload_id,
        seconds=round(time.monotonic() - started, 1),
        tasks=len(tasks),
        verified=sum(1 for t in tasks if "findings" in t),
        criteria=len(report.get("criteria") or []),
        failed="problem" in report,
    )
    _send(report)
    return {"uploadId": upload_id, "sent": True}
