"""Pittari's check of one upload, run on this computer. The local server's stand-in for the Lambda.

    cli/.venv/bin/python server/verifier/local.py --job job.json --bundle /path/to/bundle.tar.zst

`job.json` is the server's VerifyJob. The report, a VerifyReport, is printed to standard output
as JSON and nothing else is. It opens and checks the bundle exactly as `handler.py` does.

Who reviews: with `ANTHROPIC_API_KEY` set, the same model call the Lambda makes. Without it, a
canned reviewer that always gives the same valid answers and says every criterion is met, so the
whole flow can be tried with no key and no network. Its answers mean nothing about the session.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

from pittari import criteria, review, rubric, verify

# What the canned reviewer says yes to: a finished, tested, ordinary piece of work.
_YES = {
    "goal_up_front", "done_state_described", "agreed_done", "tests_ran", "tests_could_be_written",
    "runs_on_clean_machine", "requirements_met", "person_accepted", "tests_pass_at_end", "committed",
    "cause_had_to_be_found", "cross_cutting", "over_1h",
}  # fmt: skip
_NUMBERED = re.compile(r"^(\d+)\. ", re.MULTILINE)


def canned(prompt: str) -> str:
    """A reviewer with no model behind it: the same valid reply to every session."""
    if prompt.startswith(criteria.OPENING):
        asked = prompt.split("<buyer_criteria>\n", 1)[-1].split("\n</buyer_criteria>", 1)[0]
        return json.dumps({"criteria": [{"n": int(n), "met": True} for n in _NUMBERED.findall(asked)]})
    return json.dumps(
        {
            "title": "A session checked on this computer",
            "summary": "Reviewed by the canned reviewer, which reads nothing.",
            "category": "feature",
            "completed": True,
            "first_attempt": "most",
            "followups": [],
            "acceptance_criteria": ["The work does what the session asked for"],
            "rubric": {q: q in _YES for q in review.asked(rubric.bundled())},
        }
    )


def reviewer():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return canned
    import model  # next to this file

    claude = model.client()
    return lambda prompt: model.ask(claude, prompt)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check one uploaded bundle and print the report as JSON.")
    ap.add_argument("--job", required=True, help="The VerifyJob, as a JSON file")
    ap.add_argument("--bundle", required=True, help="The uploaded .tar.zst bundle")
    args = ap.parse_args(argv)
    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    upload_id = job.get("uploadId") if isinstance(job, dict) else None
    work = Path(tempfile.mkdtemp(prefix="pittari-verify-"))
    code = 0
    try:
        verify.open_bundle(Path(args.bundle), job, work / "bundle")
        report = verify.run(work / "bundle", job, reviewer())
    except verify.BadBundle as e:
        report = {"uploadId": upload_id, "problem": str(e)}
    except Exception:  # noqa: BLE001 - every failure becomes a report, as in the Lambda
        traceback.print_exc(file=sys.stderr)
        report, code = {"uploadId": upload_id, "problem": verify.FAILED}, 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
