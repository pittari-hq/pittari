"""Token counting. Pricing is worked out by surrender.AI after upload, per task, never here."""

from __future__ import annotations

CHARS_PER_TOKEN = 4

# The step fields that make up a session's content.
CONTENT_FIELDS = ("text", "tool_input", "tool_output")


def count_tokens(text: str | None) -> int:
    """Approximate token count: 4 characters per token, rounded up."""
    if not text:
        return 0
    return -(-len(text) // CHARS_PER_TOKEN)


def step_tokens(step: dict) -> int:
    return sum(count_tokens(step.get(f)) for f in CONTENT_FIELDS if isinstance(step.get(f), str))
