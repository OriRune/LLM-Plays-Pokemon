"""``run.stop_on_cut_prompts`` (WP8.64): stop a run whose model server drops part of every prompt.

Some programs cut a prompt that does not fit their context without any error, most of them from the front, where the
rules of the reply stand. The model then plays on without its rules, its goals or its memory, and nothing in the run
says so. What gives it away is the number of prompt tokens the server counts: it stays at the size of the context
while the text grows.

``PromptWatch`` compares the characters sent in a play call with the tokens the server counted for it. Measured on our
own logs (Dec 13, 2026: 186,845 turns with one call and a count, 1,273 trials, 27 models, with and without a picture),
a prompt had at most 3.75 characters for each token counted, and never more than 3.6 with most models; a picture only
adds tokens. Measured again on Dec 14, 2026 (907 trials, 205,434 turns; runs/*/trial_* and runs/bench): the rule
fires on none, the largest is 3.74 on a played turn and 4.51 on one turn whose reply was a runaway the turn skipped
(one turn, so the rule's three in a row is not met). ``MOST_CHARS`` is 4.5, a fifth above the largest played turn. ``TURNS`` calls in a row above it, with none
between them that was not, and the loop saves and stops at the next turn boundary as the operator's ``quit`` does, with
``stopped_because``. A model counts about 3.1 to 3.5 characters a token, so a cut is seen once a quarter to a third of
the prompt is missing. A rule against the run's own earlier turns would see smaller cuts and was measured too: it would
have stopped a run whose server read everything (a count that fell by a third from one turn to the next), so it is not
used.

A server that counts nothing is never judged, and one that leaves out the tokens it kept from the call before
(``cached_tokens``) gets them added. Only the first call of a turn is looked at. Nothing here changes a prompt or a
turn record."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

MOST_CHARS = 4.5
"""Characters for each token the server counted; above it, part of the text was not read."""
TURNS = 3
WORDS_PER_TOKEN = 0.75
USUAL_CHARS = 3.3
"""Characters a token in our prompts, for saying in words how much was sent."""


def _chars(messages: Sequence[Any]) -> int:
    total = 0
    for message in messages:
        content = message.get("content") if isinstance(message, Mapping) else None
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, (list, tuple)):
            total += sum(len(p["text"]) for p in content if isinstance(p, Mapping) and isinstance(p.get("text"), str))
    return total


def _words(tokens: float) -> str:
    """``5,500``: about so many words."""
    return f"{max(100, round(tokens * WORDS_PER_TOKEN / 100) * 100):,}"


class PromptWatch:
    """The play calls in a row whose prompt did not arrive whole."""

    def __init__(self) -> None:
        self.short = 0
        self.stopped: str | None = None

    def answered(self, messages: Sequence[Any], prompt_tokens: int | None, cached_tokens: int | None = None) -> None:
        if not prompt_tokens or prompt_tokens < 0:
            return
        chars = _chars(messages)
        if chars <= prompt_tokens * MOST_CHARS or chars <= (prompt_tokens + (cached_tokens or 0)) * MOST_CHARS:
            self.short = 0
            return
        self.short += 1
        if self.short >= TURNS:
            self.stopped = (
                f"The AI only got part of what we sent it, {self.short} turns in a row: about {_words(prompt_tokens)} of "
                f"{_words(chars / USUAL_CHARS)} words. The program it runs in cuts off what does not fit, starting "
                "with the rules it plays by. Give the model more room there (a longer context), or choose a different AI.")

    def blocked(self) -> str | None:
        return self.stopped
