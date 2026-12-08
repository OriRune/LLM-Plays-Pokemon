"""The battle transcript (WP8.52; stage 0 of the battle evidence feed, ``matchup_line`` is stage 1).

Design: the coordinator's "Battle strategy builder, version 2" (Dec 7, 2026), sections 2, 3 and 5.

**What it keeps.** Every completed text box of every act a battle touched, in order, as the executor's text
log saw it (``actions.TextLog.occ``: kept, read again, on screen at the start or the end), each with what
reached the model (``delivered``: an index of ``seen_text``, ``dialog``, ``start_boundary``, ``dedup``,
``dropped_limit``). An act entry is ``{"id": [branch, act], "battles": [n...], "ctx": {...}, "occ": [...]}``:
``ctx`` is the settled reading the act began on (mode detail, the player's battler 0 and the foe's battler 1
by species and nickname, the party's nicknames). Battles open and close on readings, as in ``learned.py``
(``see``): ``{"n", "act_open", "act_close", "trainer", "double", "demo", "outcome"}``; a battle with any
double reading is excluded whole, as is a battle the game plays by itself (``mode.is_demonstration``).

**Uses, derived, never merged.** ``derive`` reads the act entries in order (``uses``): who is on the field
is tracked from the boxes ("Go! X!", "Do it! X!", "Go for it, X!", "Your foe's weak! Get 'em, X!", "X, that's
enough! Come back!" and the other recalls, "Wild X appeared!", "<TRAINER> sent out X!", "<TRAINER> withdrew
X!"); the act's starting reading sets the occupants only at the battle's first act and at the action and move
menus, where RAM is current (never at the change question: at T2111 RAM still held a Metapod at 0 HP while the
trainer had announced Caterpie). "X used M!" is a use: its side from the prefix ("Foe", "Wild", none), its
actor must be that side's occupant and its target is the other side's occupant, else the use is
``ambiguous`` with a reason. Each message box after it until the next use, a switch-in, a faint or the end of
the battle is attached in order: ``super``, ``weak``, ``none`` ("It doesn't affect X…", X must name the
target), ``ohko``, ``crit``, ``hits:N``, ``missed``, ``failed``, ``protected``, ``substitute``, ``ability``
(the box quoted), and ``target_fainted`` (a knockout; not an effect message). A verdict that comes with no
use open, after a switch-in ended the last one, makes that use ambiguous (``send_out_between``). A use open at
an act's end stays open into the next act of its battle (``pending``). HP is never recorded as damage. An act
entry rebuilt from a log (``source: "reconstructed"``, ``tools/transcript_from_log.py``) may carry ``unknown`` (a
reason for every use of the act) or ``unknown_at`` (reasons by the ordinal of a "used" box): those uses are
``unknown`` and, like ``ambiguous`` ones, never counted.

**Move class** (``MoveTable``, from the ROM's ``gBattleMoves``: effect, power, type; 12 bytes a move) is
logged as what silence after a use means, never shown: ``status`` (power 0), ``flags_cleared`` (level damage,
Dragon Rage, Sonicboom, Super Fang, Psywave, Endeavor, Bide: pret's scripts clear the super and not-very
flags), ``typecalc2`` (Counter, Mirror Coat), ``typeless`` (Future Sight, Beat Up, Struggle),
``shown_as_normal`` (Hidden Power, Weather Ball), ``ordinary``.

**Types seen** (``see_prompt``): a move's type is recorded as shown to the model, with the act clock and the
channel: ``dialog`` (the move list's ``TYPE/<type>`` under the cursor in the Dialog, or every type of a
``menu_choice`` list that shows types), ``screenshot`` (a prompt on the move list: its picture shows the type
of the move under the cursor). ``matchup_line`` uses only the channels the core says the prompt had on. The
summary screen's move page is not read for types (not built).

**Saved** in the adapter's sidecar as ``transcript`` (``to_json`` / ``load_json``): the act entries, the
battles, the types seen, the branch names. A load replaces what is held (a checkpoint load truncates to that
checkpoint) and starts a new branch, named from the branches the loaded book holds, so loading one checkpoint
twice gives the same book. A fresh start, ``resume(keep_memory=False)`` and ``--fresh-memory`` empty it. At
``MAX_OCCURRENCES`` the oldest whole battles are dropped (``cap_dropped``).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

MAX_OCCURRENCES = 5000
DECISION_DETAILS = frozenset({"battle_action_menu", "battle_move_menu"})
"""The readings at which the player chooses a move (the change question is not one of them)."""
DEMONSTRATION_TYPES = (1 << 9) | (1 << 16)
"""BATTLE_TYPE_OLD_MAN_TUTORIAL | BATTLE_TYPE_POKEDUDE (include/constants/battle.h; ``mode.DEMONSTRATION_TYPES``)."""

# --- the ROM's move table ----------------------------------------------------------------------

BATTLE_MOVE_SIZE = 12        # struct BattleMove in the ROM (include/pokemon.h; the 12-byte stride, AGENTS.md)
BATTLE_MOVE_COUNT = 355      # MOVES_COUNT, include/constants/moves.h
BM_EFFECT, BM_POWER, BM_TYPE = 0, 1, 2   # u8 effect, u8 power, u8 type
MOVE_STRUGGLE = 165          # include/constants/moves.h
# include/constants/battle_move_effects.h
EFFECT_BIDE, EFFECT_SUPER_FANG, EFFECT_DRAGON_RAGE = 26, 40, 41
EFFECT_LEVEL_DAMAGE, EFFECT_PSYWAVE, EFFECT_COUNTER = 87, 88, 89
EFFECT_SONICBOOM, EFFECT_HIDDEN_POWER, EFFECT_MIRROR_COAT = 130, 135, 144
EFFECT_FUTURE_SIGHT, EFFECT_BEAT_UP, EFFECT_ENDEAVOR, EFFECT_WEATHER_BALL = 148, 154, 189, 203
FLAGS_CLEARED = frozenset({EFFECT_LEVEL_DAMAGE, EFFECT_DRAGON_RAGE, EFFECT_SONICBOOM, EFFECT_SUPER_FANG,
                           EFFECT_PSYWAVE, EFFECT_ENDEAVOR, EFFECT_BIDE})
TYPECALC2 = frozenset({EFFECT_COUNTER, EFFECT_MIRROR_COAT})
TYPELESS = frozenset({EFFECT_FUTURE_SIGHT, EFFECT_BEAT_UP})
SHOWN_AS_NORMAL = frozenset({EFFECT_HIDDEN_POWER, EFFECT_WEATHER_BALL})

# include/battle.h, struct DisableStruct (0x1C bytes each, gDisableStructs[4])
DISABLE_STRUCT_SIZE = 0x1C
DS_DISABLED_MOVE = 0x04      # u16 disabledMove
DS_ENCORED_MOVE = 0x06       # u16 encoredMove
DS_TAUNT_TIMER = 0x13        # u8 tauntTimer : 4 (low nibble)


def _flat(text: Any) -> str:
    return " ".join(str(text).split())


def _key(name: Any) -> str:
    return _flat(name).upper()


def move_class(effect: int, power: int, move_id: int) -> str:
    if move_id == MOVE_STRUGGLE or effect in TYPELESS:
        return "typeless"
    if effect in FLAGS_CLEARED:
        return "flags_cleared"
    if effect in TYPECALC2:
        return "typecalc2"
    if effect in SHOWN_AS_NORMAL:
        return "shown_as_normal"
    if power == 0:
        return "status"
    return "ordinary"


class MoveTable:
    """The ROM's moves by the name the battle text uses (``WATER GUN``): id, effect, power, type name."""

    def __init__(self, rows: dict[str, dict[str, Any]] | None = None):
        self.rows = rows or {}

    @classmethod
    def from_rom(cls, bridge, profile) -> "MoveTable":
        raw = bridge.read_range(profile.symbol("gBattleMoves"), BATTLE_MOVE_COUNT * BATTLE_MOVE_SIZE)
        rom_names = getattr(profile, "move_rom_names", {}) or {}
        rows: dict[str, dict[str, Any]] = {}
        for mid in range(1, BATTLE_MOVE_COUNT):
            name = rom_names.get(mid)
            if not name or name == "?":
                continue
            b = raw[mid * BATTLE_MOVE_SIZE:(mid + 1) * BATTLE_MOVE_SIZE]
            effect, power, kind = b[BM_EFFECT], b[BM_POWER], b[BM_TYPE]
            try:
                type_name = _key(profile.type_name(kind))
            except Exception:  # noqa: BLE001 - a type name only labels a sighting
                type_name = None
            rows[_key(name)] = {"id": mid, "effect": effect, "power": power, "type": type_name,
                                "class": move_class(effect, power, mid)}
        return cls(rows)

    def get(self, name: str) -> dict[str, Any] | None:
        return self.rows.get(_key(name))

    def klass(self, name: str) -> str | None:
        row = self.get(name)
        return row["class"] if row else None

    def power(self, name: str) -> int | None:
        row = self.get(name)
        return row["power"] if row else None


# --- the boxes -----------------------------------------------------------------------------------

_APPEARED = re.compile(r"^Wild (.+?) appeared!$")
_APPEARED_TWO = re.compile(r"^Wild (.+?) and (.+?) appeared!$")
_SENT_OUT = re.compile(r"^(.+?) sent out (.+?)!$")
_SENT_OUT_TWO = re.compile(r"^(.+?) sent out (.+?) and (.+?)!$")
_WITHDREW = re.compile(r"^(.+?) withdrew (.+?)!$")
_ABOUT_TO_USE = re.compile(r"^(.+?) is about to use (.+?)\.$")
_GO = re.compile(r"^(?:Go!|Do it!|Go for it,|Your foe's weak! Get 'em,) (.+?)!$")
_GO_TWO = re.compile(r"^Go! (.+?) and (.+?)!$")
_BACK = re.compile(r"^(.+?), (?:that's enough!|OK!|good!)? ?Come back!$|^(.+?), come back!$")
_USED = re.compile(r"^(?:(Foe|Wild) )?(.+?) used (.+?)!$")
_FAINTED = re.compile(r"^(?:(Foe|Wild) )?(.+?) fainted!$")
_NONE = re.compile(r"^It doesn't affect (?:(Foe|Wild) )?(.+?)…$")
_HITS = re.compile(r"^Hit (\d+) time\(s\)!$")
MESSAGES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("super", re.compile(r"^It's super effective!$")),
    ("weak", re.compile(r"^It's not very effective…$")),
    ("ohko", re.compile(r"^It's a one-hit KO!$")),
    ("crit", re.compile(r"^A critical hit!$")),
    ("missed", re.compile(r"'s attack missed!$| avoided the attack!$")),
    ("failed", re.compile(r"^But it failed!$")),
    ("protected", re.compile(r" protected itself!$")),
    ("substitute", re.compile(r"^The SUBSTITUTE took damage for ")),
    ("ability", re.compile(r" makes GROUND moves miss with | restored HP using its | made .+ useless!$"
                           r"| raised its FIRE power!$|'s WONDER GUARD")),
)
EFFECT_KINDS = ("super", "weak", "none")
"""The explicit effect messages the matchup line counts."""
BACK_TO = "send_out"


def _name(name: str | None) -> str:
    """A name as the battle text writes it, without a "Foe " / "Wild " prefix, for comparing."""
    n = _key(name or "")
    for pre in ("FOE ", "WILD "):
        if n.startswith(pre):
            n = n[len(pre):]
    return n


def _battler(data: dict[str, Any], side: str) -> dict[str, Any] | None:
    battle = data.get("battle") if isinstance(data.get("battle"), dict) else None
    for b in (battle or {}).get("battlers") or ():
        if b.get("side") == side and not b.get("absent"):
            return b
    return None


def context_of(data: dict[str, Any] | None) -> dict[str, Any]:
    """What an act's starting reading says about the field (an act entry's ``ctx``)."""
    if not isinstance(data, dict):
        return {}
    me, foe = _battler(data, "player"), _battler(data, "opponent")
    party: dict[str, list[str]] = {}
    for mon in data.get("party") or ():
        if isinstance(mon, dict) and mon.get("state") == "ok" and mon.get("species") and mon.get("nickname"):
            party.setdefault(_key(mon["nickname"]), []).append(str(mon["species"]))
    return {"mode": data.get("mode"), "detail": data.get("mode_detail"),
            "player": {"nickname": _key(me.get("nickname")), "species": me.get("species")} if me else None,
            "foe": {"species": foe.get("species")} if foe else None, "party": party}


def _delivered(o: dict[str, Any]) -> bool:
    d = o.get("delivered")
    return d == "dialog" or (isinstance(d, int) and not isinstance(d, bool))


def derive(entries: Sequence[dict[str, Any]], battles: dict[int, dict[str, Any]],
           moves: MoveTable | None = None) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """The uses in ``entries`` (see the module docstring) and, per battle, who was on the field at the end of
    its last act (``{"player", "player_species", "foe", "pending"}``)."""
    uses: list[dict[str, Any]] = []
    state: dict[int, dict[str, Any]] = {}
    species_of: dict[str, str] = {}
    for entry in entries:
        ids = [n for n in entry.get("battles") or () if n in battles]
        if not ids:
            continue
        n = ids[0]
        battle = battles[n]
        st = state.get(n)
        ctx = entry.get("ctx") or {}
        party = {k: list(v) for k, v in (ctx.get("party") or {}).items()}
        fresh = st is None
        if st is None:
            st = state[n] = {"player": None, "player_species": None, "foe": None, "pending": None, "ended": None,
                             "acts": 0}
        st["acts"] += 1
        if ctx.get("mode") == "battle" and (fresh or ctx.get("detail") in DECISION_DETAILS):
            if ctx.get("player"):
                st["player"], st["player_species"] = ctx["player"]["nickname"], ctx["player"]["species"]
            if ctx.get("foe"):
                st["foe"] = ctx["foe"]["species"]
        if battle.get("double") or battle.get("demo"):
            continue
        branch, act = (entry.get("id") or [None, None])[:2]
        for o in entry.get("occ") or ():
            if o.get("kind") == "start":
                continue        # the previous act's box on screen at its end: counted there
            text = _flat(o.get("text") or "")
            oid = [branch, act, o.get("ordinal")]
            before = len(uses)
            _read_box(text, oid, o, st, uses, party, species_of, n, moves)
            # a reconstructed act (or one use of it) that may have lost boxes (tools/transcript_from_log.py)
            unknown = entry.get("unknown") or (entry.get("unknown_at") or {}).get(str(o.get("ordinal")))
            if unknown and len(uses) > before and uses[-1]["attribution"] == "ok":
                uses[-1]["attribution"], uses[-1]["reason"] = "unknown", unknown
    return uses, state


def _end(st: dict[str, Any], why: str) -> None:
    if st["pending"] is not None:
        st["ended"] = (st["pending"], why)
    st["pending"] = None


def _read_box(text: str, oid: list[Any], o: dict[str, Any], st: dict[str, Any], uses: list[dict[str, Any]],
              party: dict[str, list[str]], species_of: dict[str, str], n: int, moves: MoveTable | None) -> None:
    m = _APPEARED_TWO.match(text) or _SENT_OUT_TWO.match(text) or _GO_TWO.match(text)
    if m:
        st["double_text"] = True
        _end(st, BACK_TO)
        return
    m = _APPEARED.match(text)
    if m:
        st["foe"] = _name(m.group(1)).title()
        _end(st, BACK_TO)
        return
    m = _GO.match(text)
    if m:
        nick = _key(m.group(1))
        sp = party.get(nick) or []
        st["player"] = nick
        st["player_species"] = sp[0] if len(sp) == 1 else None
        st["player_ambiguous"] = None if len(sp) == 1 else ("doubled_nickname" if sp else "unknown_name")
        _end(st, BACK_TO)
        return
    m = _BACK.match(text)
    if m:
        st["player"] = st["player_species"] = None
        _end(st, BACK_TO)
        return
    m = _ABOUT_TO_USE.match(text)
    if m:       # the change question: the foe coming in is the one announced (T2111), never RAM's fainted one
        st["foe"] = _name(m.group(2)).title()
        _end(st, BACK_TO)
        return
    m = _WITHDREW.match(text)
    if m:
        st["foe"] = None
        _end(st, BACK_TO)
        return
    m = _SENT_OUT.match(text)
    if m and not _USED.match(text):
        st["foe"] = _name(m.group(2)).title()
        _end(st, BACK_TO)
        return
    m = _USED.match(text)
    if m:
        prefix, actor, move = m.group(1), _key(m.group(2)), _key(m.group(3))
        side = "foe" if prefix else "player"
        use: dict[str, Any] = {"id": oid, "battle": n, "side": side, "actor": actor, "move": move,
                               "delivered": _delivered(o), "messages": [], "attribution": "ok"}
        if moves is not None:
            use["move_class"] = moves.klass(move)
        if moves is not None and moves.rows and moves.get(move) is None:
            use["attribution"], use["reason"] = "ambiguous", "unknown_move"     # an item: "RED used POKé BALL!"
        if side == "player":
            use["actor_species"] = st.get("player_species")
            use["target"] = st.get("foe")
            if st.get("player") is None or actor != st.get("player"):
                use["attribution"], use["reason"] = "ambiguous", "actor_not_on_field"
            elif st.get("player_species") is None:
                use["attribution"], use["reason"] = "ambiguous", st.get("player_ambiguous") or "unknown_species"
        else:
            use["actor_species"] = st.get("foe")
            use["target"] = st.get("player_species")
            use["target_nickname"] = st.get("player")
            if st.get("foe") is None or _name(actor) != _key(st["foe"]):
                use["attribution"], use["reason"] = "ambiguous", "actor_not_on_field"
        if use["attribution"] == "ok" and use.get("target") is None:
            use["attribution"], use["reason"] = "ambiguous", "target_unknown"
        uses.append(use)
        st["pending"], st["ended"] = use, None
        return
    m = _FAINTED.match(text)
    if m:
        p = st["pending"]
        who, foe_side = _key(m.group(2)), bool(m.group(1))
        if p is not None:
            target_foe = p["side"] == "player"
            if foe_side == target_foe:
                p["messages"].append({"kind": "target_fainted", "id": oid, "delivered": _delivered(o)})
        if foe_side:
            st["foe"] = None
        elif who == st.get("player"):
            st["player"] = st["player_species"] = None
        _end(st, "fainted")
        return
    kind, extra = None, {}
    m = _NONE.match(text)
    if m:
        kind = "none"
        extra = {"names": _key(m.group(2))}
    m = _HITS.match(text)
    if m:
        kind = f"hits:{m.group(1)}"
    if kind is None:
        for k, rx in MESSAGES:
            if rx.search(text):
                kind = k
                break
    if kind is None:
        return              # a stat change, a status, weather: neither a use nor a message on one
    p = st["pending"]
    msg = {"kind": kind, "id": oid, "delivered": _delivered(o), "text": text}
    if p is None:
        ended = st.get("ended")
        if kind in EFFECT_KINDS and ended is not None and ended[1] == BACK_TO:
            u = ended[0]
            if u["attribution"] == "ok":
                u["attribution"], u["reason"] = "ambiguous", "send_out_between"
            u.setdefault("orphans", []).append(msg)
        return
    if kind == "none":
        target = p.get("target_nickname") if p["side"] == "foe" else p.get("target")
        if target is None or extra["names"] != _key(target):
            if p["attribution"] == "ok":
                p["attribution"], p["reason"] = "ambiguous", "none_names_another"
    p["messages"].append(msg)


# --- the transcript ------------------------------------------------------------------------------

class BattleTranscript:
    """See the module docstring."""

    def __init__(self, moves: MoveTable | None = None):
        self.moves = moves
        self.reset()

    def reset(self) -> None:
        self.branch = "b1"
        self.branches: list[str] = ["b1"]
        self.entries: list[dict[str, Any]] = []
        self.battles: dict[int, dict[str, Any]] = {}
        self.count = 0
        self.open: int | None = None
        self.types_seen: dict[str, dict[str, Any]] = {}
        self.cap_dropped = 0
        self._ctx: dict[str, Any] = {}
        self._touched: set[int] = set()
        self._derived: tuple[list[dict[str, Any]], dict[int, dict[str, Any]]] | None = None

    # --- readings ----------------------------------------------------------------------------------

    def see(self, data: dict[str, Any], act: int) -> None:
        """One settled reading's facts data: battles open and close here."""
        if not isinstance(data, dict) or data.get("intro"):
            return
        snap = data.get("snapshot") or {}
        outcome = snap.get("last_battle_outcome")
        if data.get("mode") == "battle":
            battle = data.get("battle") if isinstance(data.get("battle"), dict) else {}
            if self.open is None:
                if outcome not in ("none", None):
                    return          # the tail of a battle that ended, or a transition
                self.count += 1
                self.open = self.count
                self.battles[self.open] = {"n": self.open, "act_open": act, "act_close": None, "trainer": False,
                                           "double": False, "demo": False, "outcome": None, "branch": self.branch}
            b = self.battles[self.open]
            if battle.get("is_trainer"):
                b["trainer"] = True
            if battle.get("is_double"):
                b["double"] = True
            if int(battle.get("type_flags") or 0) & DEMONSTRATION_TYPES:
                b["demo"] = True
            self._touched.add(self.open)
            return
        if self.open is not None:
            b = self.battles.get(self.open)
            if b is not None:
                b["act_close"], b["outcome"] = act, outcome
            self._touched.add(self.open)
            self.open = None

    def begin_act(self, data: dict[str, Any] | None) -> None:
        """The act begins on the last settled reading's facts data."""
        self._ctx = context_of(data)
        self._touched = {self.open} if self.open is not None else set()

    def end_act(self, occurrences: Iterable[dict[str, Any]], act: int) -> dict[str, Any] | None:
        """Keep the act's boxes when a battle touched it; returns the act's log record (``extra["transcript"]``)
        or None for an act no battle touched."""
        occ = [dict(o) for o in occurrences]
        if not self._touched:
            return None
        entry = {"id": [self.branch, act], "battles": sorted(self._touched), "ctx": self._ctx, "occ": occ}
        self.entries.append(entry)
        self._derived = None
        self._cap()
        uses, state = self.derived()
        here = [u for u in uses if u["id"][:2] == [self.branch, act]]
        n = entry["battles"][0]
        st = state.get(n) or {}
        pending = st.get("pending")
        b = self.battles.get(n) or {}
        return {"act": [self.branch, act], "battles": entry["battles"], "source": entry.get("source", "live"),
                "excluded": "double" if b.get("double") else "demonstration" if b.get("demo") else None,
                "occurrences": occ, "uses": here,
                "field": {"player": st.get("player"), "player_species": st.get("player_species"), "foe": st.get("foe")},
                "pending": pending["id"] if pending else None}

    def _cap(self) -> None:
        total = sum(len(e["occ"]) for e in self.entries)
        while total > MAX_OCCURRENCES and self.entries:
            oldest = self.entries[0]["battles"][0]
            keep = [e for e in self.entries if oldest not in e["battles"]]
            dropped = sum(len(e["occ"]) for e in self.entries) - sum(len(e["occ"]) for e in keep)
            if not dropped:
                break
            self.entries = keep
            self.battles.pop(oldest, None)
            self.cap_dropped += dropped
            total -= dropped

    def derived(self) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
        if self._derived is None:
            self._derived = derive(self.entries, self.battles, self.moves)
        return self._derived

    # --- types shown ---------------------------------------------------------------------------------

    def see_prompt(self, data: dict[str, Any], dialog: str | None, act: int) -> None:
        """A prompt was built on this reading: record each move type its Dialog or picture showed."""
        if not isinstance(data, dict) or data.get("mode") != "battle":
            return
        if data.get("mode_detail") == "battle_move_menu":
            for move, kind in _types_in(data.get("mode_text")):
                self._type(move, kind, "screenshot", act)
        for move, kind in _types_in(dialog):
            self._type(move, kind, "dialog", act)

    def _type(self, move: str, kind: str, channel: str, act: int) -> None:
        row = self.types_seen.setdefault(_key(move), {"type": _key(kind), "channels": {}})
        row["channels"].setdefault(channel, [self.branch, act])

    def type_shown(self, move: str, channels: Iterable[str], before: int) -> str | None:
        row = self.types_seen.get(_key(move))
        if not row:
            return None
        for ch in channels:
            seen = row["channels"].get(ch)
            if seen and seen[1] < before:
                return row["type"]
        return None

    # --- saving -------------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"version": 1, "branch": self.branch, "branches": list(self.branches), "count": self.count,
                "open": self.open, "battles": [self.battles[k] for k in sorted(self.battles)],
                "entries": self.entries, "types_seen": self.types_seen, "cap_dropped": self.cap_dropped}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Replace what is held with a checkpoint's book and start a new branch (see the module docstring)."""
        self.reset()
        if isinstance(data, dict) and data.get("version") == 1:
            self.branches = [str(b) for b in data.get("branches") or ["b1"]]
            self.count = int(data.get("count") or 0)
            self.open = data.get("open")
            self.battles = {int(b["n"]): dict(b) for b in data.get("battles") or () if isinstance(b, dict)}
            self.entries = [e for e in data.get("entries") or () if isinstance(e, dict)]
            self.types_seen = dict(data.get("types_seen") or {})
            self.cap_dropped = int(data.get("cap_dropped") or 0)
        self.branch = f"b{len(self.branches) + 1}"
        self.branches.append(self.branch)

    # --- stage 1: the matchup line ---------------------------------------------------------------------

    def matchup(self, data: dict[str, Any], legal: Sequence[str], act: int,
                channels: Iterable[str] = ()) -> dict[str, Any]:
        """The record line for this decision reading (see ``harness.gen3.transcript`` "matchup line" in the
        adapter's ``matchup_line``): ``{"line", "why_not", "legal", "active", "foe", "cited", "counts"}``."""
        me, foe = _battler(data, "player"), _battler(data, "opponent")
        out: dict[str, Any] = {"line": None, "why_not": None, "legal": list(legal), "cited": [], "counts": {},
                               "detail": data.get("mode_detail")}
        b = self.battles.get(self.open) if self.open is not None else None
        if data.get("mode") != "battle" or data.get("mode_detail") not in DECISION_DETAILS:
            out["why_not"] = "not_a_decision"
            return out
        if b is None:
            out["why_not"] = "no_battle"
            return out
        if b.get("double") or (data.get("battle") or {}).get("is_double"):
            out["why_not"] = "double"
            return out
        if b.get("demo"):
            out["why_not"] = "demonstration"
            return out
        if me is None or foe is None:
            out["why_not"] = "no_battlers"
            return out
        active, foe_sp = str(me.get("species")), str(foe.get("species"))
        out["active"], out["foe"] = active, foe_sp
        uses, state = self.derived()
        tracked = (state.get(self.open) or {}).get("foe")
        if tracked is not None and _key(tracked) != _key(foe_sp):
            out["why_not"] = "foe_ambiguous"
            out["tracked_foe"] = tracked
            return out
        counts: dict[str, dict[str, Any]] = {}
        for u in uses:
            if (u["side"] != "player" or u["attribution"] != "ok" or not u["delivered"]
                    or _key(u.get("actor_species")) != _key(active) or _key(u.get("target")) != _key(foe_sp)):
                continue
            row = counts.setdefault(u["move"], {"uses": 0, "ids": []})
            row["uses"] += 1
            row["ids"].append(u["id"])
            for kind in EFFECT_KINDS:
                said = [m for m in u["messages"] if m["kind"] == kind and m["delivered"]]
                if said:
                    k = row.setdefault(kind, {"n": 0, "text": said[0]["text"], "ids": []})
                    k["n"] += 1
                    k["ids"].append(said[0]["id"])
        out["counts"] = {m: {"uses": row["uses"], **{k: {"n": row[k]["n"], "text": row[k]["text"]}
                                                     for k in EFFECT_KINDS if k in row}}
                         for m, row in counts.items()}
        if not any(any(k in counts.get(_key(m), {}) for k in EFFECT_KINDS) for m in legal):
            out["why_not"] = "no_effect_message"
            return out
        parts = []
        for m in legal:
            row = counts.get(_key(m))
            kind = self.type_shown(m, channels, act)
            label = _key(m) + (f" ({kind})" if kind else "")
            if not row:
                parts.append(f"{label}: no use seen.")
                continue
            n = row["uses"]
            said = [f'"{row[k]["text"]}" after {row[k]["n"]}' for k in EFFECT_KINDS if k in row]
            parts.append(f"{label}: {n} use{'s' if n != 1 else ''}; " + (", ".join(said) if said else "no effect message")
                         + ".")
            out["cited"] += row["ids"] + [i for k in EFFECT_KINDS if k in row for i in row[k]["ids"]]
        out["line"] = (f"What the game said earlier after your {active}'s moves hit {foe_sp}, in menu order: "
                       + " ".join(parts))
        return out


def legal_moves(data: dict[str, Any], disable: bytes | None, moves: MoveTable | None) -> list[str]:
    """The active Pokémon's moves it may choose now, in menu order (pret ``TrySetCantSelectMoveBattleScript``):
    PP above 0, not the disabled move, no move of power 0 under Taunt, only the encored move under Encore.
    Torment, a Choice Band lock and Imprison are not read (none is met before the third gym)."""
    me = _battler(data, "player")
    if me is None:
        return []
    disabled = encored = taunt = 0
    if disable is not None and len(disable) >= DISABLE_STRUCT_SIZE:
        disabled = int.from_bytes(disable[DS_DISABLED_MOVE:DS_DISABLED_MOVE + 2], "little")
        encored = int.from_bytes(disable[DS_ENCORED_MOVE:DS_ENCORED_MOVE + 2], "little")
        taunt = disable[DS_TAUNT_TIMER] & 0x0F
    out = []
    for mv in me.get("moves") or ():
        if not isinstance(mv, dict) or not mv.get("name") or not mv.get("id"):
            continue
        if int(mv.get("pp") or 0) <= 0 or mv["id"] == disabled:
            continue
        if encored and mv["id"] != encored:
            continue
        if taunt and moves is not None and moves.power(_rom_move(mv, moves)) == 0:
            continue
        out.append(_rom_move(mv, moves))
    return out


def _rom_move(mv: dict[str, Any], moves: MoveTable | None) -> str:
    """A party move's name as the battle text writes it (``Water Gun`` -> ``WATER GUN``)."""
    if moves is not None:
        for name, row in moves.rows.items():
            if row["id"] == mv.get("id"):
                return name
    return _key(mv.get("name"))


_TYPE_LINE = re.compile(r"^TYPE/(\S+)\s*$", re.M)
_CHOICE_TYPE = re.compile(r"^(?:> |  )?(.+?) \(PP \d+/\d+, ([A-Z?]+)\)\s*$", re.M)


def _types_in(text: str | None) -> list[tuple[str, str]]:
    """(move, type) pairs a move list's text shows: the ``TYPE/`` line of the move under the cursor, and every
    ``NAME (PP x/y, TYPE)`` entry of a choice list that shows types."""
    if not text:
        return []
    out = [(m.group(1), m.group(2)) for m in _CHOICE_TYPE.finditer(text)]
    t = _TYPE_LINE.search(text)
    if t:
        cursor = None
        for line in text.split("\n"):
            for cell in re.split(r"\s{2,}", line):
                if cell.startswith("> "):
                    cursor = cell[2:].strip()
            if "> " in line and cursor is None:
                cursor = line.split("> ", 1)[1].split("  ")[0].strip()
        if cursor:
            out.append((cursor, t.group(1)))
    return out
