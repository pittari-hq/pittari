"""The model Pittari's verifier asks: one prompt in, one reply out.

Used by the Lambda (`handler.py`) and, when `ANTHROPIC_API_KEY` is set, by the check that runs
on a laptop (`local.py`). The `anthropic` package is imported only when a client is made, so the
laptop check runs without it.

The prompt holds an uploaded session and its code: text Pittari didn't write. No tools are given
to the model, so the most a session can do by talking to it is change an answer.
"""

from __future__ import annotations

MODEL = "claude-opus-5-5"
# Thinking counts toward this, so it is set high and the reply is streamed. A reply is a small JSON object.
MAX_TOKENS = 64000
# Opus 5.5 defaults to medium. Reading a session against a rubric is worth more than that.
EFFORT = "high"
# When the model's safety classifiers decline a request, the API runs it again on the model
# Anthropic recommends for that kind of decline, inside the same call. Sessions about security
# work are the likely false positives here.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Between two pieces of a streamed reply, not for the whole reply.
TIMEOUT_S = 300.0
MAX_RETRIES = 1


class NoAnswer(RuntimeError):
    """The model gave nothing usable: it declined, or ran out of room before finishing."""


def client(api_key: str | None = None):
    """An Anthropic client. With no key it uses the environment's (`ANTHROPIC_API_KEY`)."""
    import anthropic

    if api_key:
        return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_S, max_retries=MAX_RETRIES)
    return anthropic.Anthropic(timeout=TIMEOUT_S, max_retries=MAX_RETRIES)


def ask(claude, prompt: str) -> str:
    """Put one prompt to the model and return the text of its reply. Raises when there is none to use."""
    with claude.beta.messages.stream(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        thinking={"type": "adaptive"},
        output_config={"effort": EFFORT},
        betas=[FALLBACK_BETA],
        fallbacks="default",
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        message = stream.get_final_message()
    # Checked before the content is read: a declined reply has none, and a cut one is half a JSON object.
    if message.stop_reason == "refusal":
        raise NoAnswer("the model declined")  # the fallback model declined too, or the kind of decline has none
    if message.stop_reason == "max_tokens":
        raise NoAnswer("the reply was cut off")
    text = "".join(block.text for block in message.content if block.type == "text")
    if not text.strip():
        raise NoAnswer("the reply was empty")
    return text
