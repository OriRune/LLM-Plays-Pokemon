"""Whether a battle that just ended is worth a reflection (``ActResult.reflect``).

``BattleWatch.see(facts)`` is handed every settled reading of the game (the adapter's reading
listener, the same readings the exploration memory gets). It keeps, for the battle going on,
the team as it was at the first reading in battle, whether the opponent was a trainer, whether
one of the player's Pokémon fainted, and whether an opposing species was met that had not been
fought before in this trial. At the first reading after the battle it picks one reason, the
first that holds in this order, and holds it until ``take()``:

- ``you lost a battle``: ``gBattleOutcome`` says lost (the white out);
- ``a battle with a trainer ended``: the battle had the trainer flag;
- ``a battle ended and one of your Pokémon fainted``: a party Pokémon that had HP at the start
  was read at 0 HP during the battle;
- ``a battle ended and your team changed``: a level went up, a move was learned or replaced,
  a species changed, a Pokémon joined the party, or the outcome is a catch (also when the
  caught Pokémon went to a box). An evolution runs after the battle has ended, so it is not
  seen here, but it always follows a level-up, which is;
- ``a battle with something new ended``: an opposing species not fought before in this trial. A GHOST
  the game cannot identify (``party.unidentified_ghost``, WP7.68) is read with species 0 and is not
  counted: its species was never shown.

A demonstration battle (the old man's catching demonstration, a Pokédude battle:
``mode.is_demonstration``) asks for nothing: the game plays it, the catch is not the player's,
and its species are not counted as fought.

Otherwise the battle's end asks for nothing. The reasons are plain and carry no names; the
core shows them as "The game is paused because <reason>.".

State for a checkpoint (``to_json`` / ``load_json``): the species fought, the battle going on
and a reason not yet taken. Nothing here reads RAM or steps the emulator.
"""
from __future__ import annotations

from typing import Any

from harness.gen3.mode import is_demonstration
from harness.gen3.party import STATE_OK

REASON_LOST = "you lost a battle"
REASON_TRAINER = "a battle with a trainer ended"
REASON_FAINTED = "a battle ended and one of your Pokémon fainted"
REASON_TEAM = "a battle ended and your team changed"
REASON_NEW = "a battle with something new ended"

BATTLE = "battle"


def _team(party) -> dict[str, list]:
    """Party Pokémon read cleanly, by personality: [species, level, moves, hp]."""
    team = {}
    for mon in party:
        if mon.state != STATE_OK or mon.species_id is None:
            continue
        team[str(mon.personality)] = [mon.species_id, mon.level, [m.id for m in mon.moves], mon.hp]
    return team


class BattleWatch:
    """See the module docstring."""

    def __init__(self) -> None:
        self.fought: set[int] = set()
        """Opposing species met in a battle in this trial."""
        self.current: dict[str, Any] | None = None
        """The battle going on: ``team`` at its first reading, ``trainer``, ``fainted``, ``new``."""
        self.pending: str | None = None
        """The reason of a battle that ended and was not taken yet."""

    def reset(self) -> None:
        self.fought = set()
        self.current = None
        self.pending = None

    def see(self, facts) -> None:
        if facts.mode == BATTLE:
            if self.current is None:
                self.current = {"team": _team(facts.party), "trainer": False, "fainted": False, "new": False}
            cur = self.current
            if getattr(facts, "mode_state", None) is not None and is_demonstration(facts.mode_state):
                cur["demo"] = True      # the old man's or the Pokédude's: nothing of the player's is in it
                return
            battle = facts.battle
            if battle is not None:
                cur["trainer"] = cur["trainer"] or bool(battle.is_trainer)
                for foe in battle.opponents:
                    if foe.absent or not foe.species_id:
                        continue
                    if foe.species_id not in self.fought:
                        cur["new"] = True
                        self.fought.add(foe.species_id)
            start = cur["team"]
            for key, (_, _, _, hp) in _team(facts.party).items():
                if hp == 0 and key in start and start[key][3] > 0:
                    cur["fainted"] = True
            return
        if self.current is None:
            return
        reason = self._reason(self.current, facts)
        self.current = None
        if self.pending is None:
            self.pending = reason

    @staticmethod
    def _reason(cur: dict[str, Any], facts) -> str | None:
        if cur.get("demo"):
            return None
        outcome = facts.snapshot.last_battle_outcome
        if outcome == "lost":
            return REASON_LOST
        if cur["trainer"]:
            return REASON_TRAINER
        if cur["fainted"]:
            return REASON_FAINTED
        if outcome == "caught" or _team_changed(cur["team"], _team(facts.party)):
            return REASON_TEAM
        if cur["new"]:
            return REASON_NEW
        return None

    def take(self) -> str | None:
        """The reason of the last battle that ended (None if nothing worth it), once."""
        reason, self.pending = self.pending, None
        return reason

    # --- checkpoints ----------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"fought": sorted(self.fought), "current": self.current, "pending": self.pending}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take a checkpoint's state: its battle and pending reason replace the live ones (they
        describe the game as saved); the species fought are added to the live ones, like the
        exploration memory (what was met is not taken back). None (a sidecar from before
        this was kept) clears the battle and the pending reason."""
        data = data or {}
        self.fought |= {int(s) for s in data.get("fought") or ()}
        current = data.get("current")
        self.current = dict(current) if isinstance(current, dict) else None
        self.pending = data.get("pending")


def _team_changed(before: dict[str, list], after: dict[str, list]) -> bool:
    for key, (species, level, moves, _) in after.items():
        old = before.get(key)
        if old is None:
            return True                                   # joined the party
        if species != old[0] or level > old[1] or sorted(moves) != sorted(old[2]):
            return True                                   # (moves put in another order are no change)
    return False
