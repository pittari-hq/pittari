"""Tests for client-side secret/PII redaction and RL valuation math."""

from __future__ import annotations

from pittari import redact, schema, signals


def test_redaction_scrubs_secrets_emails_and_paths():
    stats = redact.RedactionStats()
    sample = (
        "ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456\n"
        "OPENAI=sk-proj-abcdefghijklmnopqrstuvwxyz123456\n"
        "XAI=xai-abcdefghijklmnopqrstuvwxyz123456\n"
        "GITHUB=ghp_1234567890abcdefghijklmnopqrstuvwxyz\n"
        "AWS=AKIAIOSFODNN7EXAMPLE\n"
        "DB=postgres://admin:supersecret99@db.internal:5432/prod\n"
        "Contact: alice.dev@acmecorp.io\n"
        "File: /Users/alice/projects/secret-app/main.py\n"
    )
    cleaned = redact.redact_text(sample, stats=stats)
    assert cleaned is not None
    for leaked in (
        "sk-ant-api03",
        "sk-proj-",
        "xai-abcdef",
        "ghp_12345",
        "AKIAIOSFODNN7EXAMPLE",
        "supersecret99",
        "alice.dev@acmecorp.io",
        "/Users/alice",
    ):
        assert leaked not in cleaned
    assert stats.secrets_redacted >= 6
    assert stats.emails_redacted == 1
    assert stats.paths_scrubbed >= 1


def test_correction_detection_and_scoring():
    assert schema.is_correction_message("No, don't mock the database layer here—use the test container")
    assert schema.is_correction_message("Actually, use the existing middleware instead")
    assert not schema.is_correction_message("looks good, thanks!")

    high_signal = {
        "num_turns": 6,
        "num_tool_calls": 18,
        "num_correction_turns": 3,
        "num_interruptions": 1,
        "num_error_recoveries": 2,
        "session_commits": [{"revision": "abc123"}],
        "repo_fingerprint": "root123",
    }
    tool_runs = [{"category": "test", "is_error": False, "exit_code": 0}]
    score, has_test = signals.score_session(high_signal, tool_runs)
    assert has_test is True
    assert score >= 65.0

    high_signal["rl_quality_score"] = score
    high_signal["has_passing_test_run"] = has_test
    est = signals.estimate_bundle_valuation(
        [high_signal],
        [{"repo_fingerprint": "root123", "primary_language": "Rust"}],
    )
    assert est.qualifying_sessions == 1
    assert est.seller_net_min_usd == round(est.gross_min_usd * 0.80)
    assert est.seller_net_max_usd == round(est.gross_max_usd * 0.80)
    assert est.seller_net_max_usd > est.seller_net_min_usd > 0
