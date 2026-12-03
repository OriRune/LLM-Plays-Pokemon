"""How long each party member has had its status condition (WP2.18).

In the 12B's 3,083-turn game (Dec 2 to 3, 2026) Wartortle was paralysed on 64% of the turns, in
stretches of 93 to 503 turns, and the model wrote of it as new or passing. The facts said only
"paralysis". The user's rule (Dec 3, 2026): show more true game state, never game knowledge. So the
facts now say when the condition was first seen, as an age on the act clock, and nothing of what it
does, how it ends or how to cure it: ``paralysis (since 312 turns ago)``.

``StatusClock.see(party, act)`` takes each settled reading's party (``Facts.party``) and the adapter's
act clock (``EventLog.acts``: the clock of the event log's "N turns ago", one tick per ``act``). A
party member is known by personality and OT id, never by slot, since the party menu reorders the
party. Its entry holds the condition's kind (the status names without sleep's turn counter: sleep,
poison, bad poison, burn, freeze, paralysis) and the act it was first seen in. The entry ends when the
condition clears (a heal, a cure, a faint: the game clears the status of a fainted Pokémon) or
changes kind (poison to bad poison is a new entry), and when the member leaves the party.

When it started is known only when a reading showed the member without the condition first. A member
whose first reading (since the trial began, since a checkpoint was loaded, or since it joined the party:
a Pokémon caught while paralysed) already shows it gets an entry with ``known`` false, shown as
``since at least N turns ago``: the true statement, since the condition is at least that old. That is
also how a sidecar from before WP2.18 (no ``status_ages``) loads. The other choice, saying nothing until
the condition is seen to start, would have hidden a 500-turn paralysis carried through a resume.

The ages are game state the facts show under ``ram_facts`` (no switch of their own). The age uses the
event log's rule: something in the act just played is "1 turn ago". A status that starts in a battle
counts from that act, since the party copy of the status changes in the same frame as the battle's.

Saved in the adapter sidecar as ``status_ages`` (``to_json`` / ``load_json``); a checkpoint load takes
the saved entries in place of the live ones (the game is the saved one), on the event log's clock,
which a load sets to the larger of the live and saved clocks.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

Identity = tuple[int, int]
"""(personality, OT id) of a party member."""


def identity(mon) -> Identity:
    return (int(mon.personality), int(mon.ot_id))


def kind_of(status_names: Iterable[str]) -> str:
    """The condition's kind: its names joined (``paralysis``, ``bad poison``), "" for none. Sleep's turn
    counter is not part of it, so a sleep counting down stays the same kind."""
    return "+".join(status_names)


def ago_text(now: int, act: int) -> str:
    """As the event log words it (``events._ago``): the act just played is 1 turn ago."""
    ago = max(1, now - act + 1)
    return "1 turn ago" if ago == 1 else f"{ago} turns ago"


@dataclass
class Since:
    kind: str
    act: int
    """The act clock at the first reading that showed the condition."""
    known: bool
    """A reading showed the member without it before: ``act`` is when it started, to within one act."""

    def text(self, now: int) -> str:
        """``since 312 turns ago``, or ``since at least 312 turns ago`` when the start was not seen."""
        return f"since {'' if self.known else 'at least '}{ago_text(now, self.act)}"

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "act": self.act, "known": self.known}


def _key(ident: Identity) -> str:
    return f"{ident[0]:08x}:{ident[1]:08x}"


class StatusClock:
    """See the module docstring."""

    def __init__(self) -> None:
        self.entries: dict[Identity, Since] = {}
        self._seen: set[Identity] = set()
        """Members read at least once since the clock began or the game jumped (a load): a condition
        on any other member's first reading has an unknown start."""

    def reset(self) -> None:
        self.__init__()

    def forget_reading(self) -> None:
        """The game jumped (a state was loaded): the next reading is a first reading for every member."""
        self._seen = set()

    def see(self, party, act: int) -> None:
        """One settled reading's party (``Facts.party``). Unreadable slots are left as they were."""
        present: set[Identity] = set()
        complete = True
        for mon in party:
            if mon.state == "empty":
                continue
            if mon.state != "ok":
                complete = False
                continue
            ident = identity(mon)
            present.add(ident)
            kind = kind_of(mon.status_names)
            old = self.entries.get(ident)
            if not kind:
                self.entries.pop(ident, None)
            elif old is None or old.kind != kind:
                self.entries[ident] = Since(kind, act, known=ident in self._seen)
            self._seen.add(ident)
        if complete:            # a member gone from a fully read party has left it
            for ident in [i for i in self.entries if i not in present]:
                del self.entries[ident]
            self._seen &= present

    def ages(self, now: int) -> dict[Identity, str]:
        """``since ...`` text by member, for ``facts.facts_text``."""
        return {ident: since.text(now) for ident, since in self.entries.items()}

    def to_json(self) -> dict[str, Any]:
        return {_key(i): s.to_json() for i, s in sorted(self.entries.items())}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """A checkpoint's entries, in place of the live ones; None (a sidecar from before WP2.18) leaves
        none, so the conditions the loaded game shows get entries with an unknown start."""
        self.entries = {}
        self.forget_reading()
        for key, d in (data or {}).items():
            try:
                p, o = (int(x, 16) for x in str(key).split(":"))
                self.entries[(p, o)] = Since(str(d["kind"]), int(d["act"]), bool(d.get("known", False)))
            except (ValueError, KeyError, TypeError):
                continue
