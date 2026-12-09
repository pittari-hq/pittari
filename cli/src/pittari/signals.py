"""RL quality scoring and transparent rough earnings estimator."""

from __future__ import annotations

from dataclasses import dataclass

SELLER_SHARE = 0.80
PITTARI_FEE = 0.20

_LANG_MULTIPLIER: dict[str, float] = {
    "Rust": 1.45,
    "C++": 1.40,
    "C": 1.35,
    "CUDA": 1.65,
    "Verilog": 1.60,
    "SystemVerilog": 1.60,
    "Zig": 1.40,
    "Go": 1.25,
    "TypeScript": 1.15,
    "Python": 1.15,
    "Java": 1.10,
    "Kotlin": 1.15,
    "Swift": 1.20,
    "Solidity": 1.35,
}


def score_session(session: dict, tool_runs: list[dict]) -> tuple[float, bool]:
    """Return (rl_quality_score [0..100], has_passing_test_run)."""
    turns = int(session.get("num_turns") or 0)
    tool_calls = int(session.get("num_tool_calls") or 0)
    corrections = int(session.get("num_correction_turns") or 0)
    interruptions = int(session.get("num_interruptions") or 0)
    recoveries = int(session.get("num_error_recoveries") or 0)
    commits = len(session.get("session_commits") or [])

    test_runs = [r for r in tool_runs if r.get("category") in ("test", "eda")]
    has_passing_test = any(not r.get("is_error") and r.get("exit_code") in (0, None) for r in test_runs)

    score = 0.0
    score += min(turns, 12) * 2.5  # up to 30
    score += min(tool_calls, 25) * 0.8  # up to 20
    score += min(corrections + interruptions, 6) * 4.5  # up to 27 (human steering is gold)
    score += min(recoveries, 4) * 2.5  # up to 10
    if commits > 0:
        score += 7.0
    if has_passing_test:
        score += 6.0
    return round(min(score, 100.0), 1), has_passing_test


@dataclass
class ValuationEstimate:
    qualifying_sessions: int
    estimated_tasks_min: int
    estimated_tasks_max: int
    gross_min_usd: int
    gross_max_usd: int
    seller_net_min_usd: int
    seller_net_max_usd: int

    def to_dict(self) -> dict:
        return {
            "qualifying_sessions": self.qualifying_sessions,
            "estimated_tasks_min": self.estimated_tasks_min,
            "estimated_tasks_max": self.estimated_tasks_max,
            "gross_min_usd": self.gross_min_usd,
            "gross_max_usd": self.gross_max_usd,
            "seller_net_min_usd": self.seller_net_min_usd,
            "seller_net_max_usd": self.seller_net_max_usd,
            "seller_share_pct": int(SELLER_SHARE * 100),
            "pittari_fee_pct": int(PITTARI_FEE * 100),
        }


def estimate_repo_value(
    session_count: int,
    correction_turns: int,
    verified_test_sessions: int,
    total_commits: int,
    primary_language: str,
) -> tuple[int, int]:
    """Return rough seller-net (80%) USD range for a single linked repository."""
    if session_count <= 0:
        return (0, 0)
    lang_mult = _LANG_MULTIPLIER.get(primary_language, 1.0)
    base_gross = session_count * 38.0 + correction_turns * 24.0 + verified_test_sessions * 45.0
    if total_commits >= 20:
        base_gross *= 1.18
    gross_mid = base_gross * lang_mult
    net_min = max(40, int(round((gross_mid * 0.65 * SELLER_SHARE) / 10.0) * 10))
    net_max = max(net_min + 60, int(round((gross_mid * 1.45 * SELLER_SHARE) / 10.0) * 10))
    return (net_min, net_max)


def estimate_bundle_valuation(sessions: list[dict], repos: list[dict]) -> ValuationEstimate:
    """Compute a conservative, transparent earnings estimate for a collected trace bundle."""
    qualifying = [
        s
        for s in sessions
        if (s.get("num_turns") or 0) >= 2 and ((s.get("num_tool_calls") or 0) >= 2 or (s.get("rl_quality_score") or 0) >= 20)
    ]
    if not qualifying and sessions:
        qualifying = [s for s in sessions if (s.get("num_turns") or 0) >= 1][: max(1, len(sessions) // 3)]

    lang_by_fp = {r["repo_fingerprint"]: r.get("primary_language", "Unknown") for r in repos}
    gross_low = 0.0
    gross_high = 0.0
    for s in qualifying:
        q = float(s.get("rl_quality_score") or 20.0)
        corr = int(s.get("num_correction_turns") or 0) + int(s.get("num_interruptions") or 0)
        has_test = bool(s.get("has_passing_test_run"))
        has_repo = bool(s.get("repo_fingerprint"))
        lang_mult = _LANG_MULTIPLIER.get(lang_by_fp.get(s.get("repo_fingerprint") or "", "Unknown"), 1.0)

        # Per-session task value scales steeply with human guidance + verifiability
        per_session = (25.0 + q * 0.9 + corr * 18.0) * (1.35 if has_test else 1.0) * (1.25 if has_repo else 0.75) * lang_mult
        gross_low += per_session * 0.65
        gross_high += per_session * 1.45

    g_min = int(round(gross_low / 25.0) * 25) if gross_low > 0 else 0
    g_max = max(g_min + (100 if qualifying else 0), int(round(gross_high / 25.0) * 25)) if gross_high > 0 else 0
    tasks_min = max(1 if qualifying else 0, int(len(qualifying) * 0.65))
    tasks_max = max(tasks_min, int(len(qualifying) * 1.25))
    return ValuationEstimate(
        qualifying_sessions=len(qualifying),
        estimated_tasks_min=tasks_min,
        estimated_tasks_max=tasks_max,
        gross_min_usd=g_min,
        gross_max_usd=g_max,
        seller_net_min_usd=int(round(g_min * SELLER_SHARE)),
        seller_net_max_usd=int(round(g_max * SELLER_SHARE)),
    )
