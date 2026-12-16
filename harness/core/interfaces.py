"""Contracts between the generic core, the game adapter and the emulator bridge.

This is the only module that all three sides import. The core must not import
anything from ``harness.gen3`` or ``harness.emu``; adapters and bridges may
import only this module from ``harness.core``.

Owned by the orchestrator. If you need a change here, ask for it in your
report instead of editing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, Sequence, runtime_checkable

from PIL import Image


class Button(str, Enum):
    """The buttons a model may press. L and R are not offered."""

    A = "A"
    B = "B"
    UP = "UP"
    DOWN = "DOWN"
    LEFT = "LEFT"
    RIGHT = "RIGHT"
    START = "START"
    SELECT = "SELECT"


MAX_PRESSES_PER_TURN = 12


@dataclass(frozen=True)
class Press:
    """One entry of a model reply: ``button`` pressed ``count`` times."""

    button: Button
    count: int = 1


@dataclass(frozen=True)
class WalkTo:
    """One entry of a model reply under the ``pathfinder`` switch: walk to the
    tile (x, y) of the place the player is in, in the coordinates the facts and
    the text map use. The adapter finds the way and presses the directions. A
    target that cannot be stood on (a person, a sign, a wall) means the nearest
    tile beside it, ending turned toward it. The reply parser accepts this entry
    only when the switch is on, so an adapter never gets one otherwise."""

    x: int
    y: int


@dataclass(frozen=True)
class GoTo:
    """One entry of a model reply under the ``pathfinder`` switch: walk to a place the
    model already knows, by its name (``place``, as the model wrote it). What a name means
    is the adapter's business: for a game with an exploration memory, a place the player
    has been, reached only through exits the player has been through. The adapter walks
    toward it through at most one exit per entry and says in the feedback how far it got
    and what is next. A name it does not know is said in the feedback, never an invalid
    reply. The reply parser accepts this entry only when the switch is on."""

    place: str


@dataclass(frozen=True)
class Choose:
    """One entry of a model reply under the ``menu_choice`` switch: pick the entry of the menu on
    the screen whose label is ``name`` (as the model wrote it). The adapter moves the cursor there
    and presses A, under the normal stop events, and says in the feedback what was chosen and what
    came of it. Which entry a name means is the adapter's business; a name that matches none, or
    several, presses nothing and is said in the feedback (with the entries there are), never an
    invalid reply. Each is matched against the menu on screen when it runs. The reply parser
    accepts this entry only when the switch is on."""

    name: str


@dataclass(frozen=True)
class Explore:
    """One entry of a model reply under the ``explore_action`` switch (``{"explore": true}``): the
    adapter walks, by itself, to what its exploration memory names as the next thing to explore (the
    same thing ``Observation.target_text`` names), through at most one exit, and says in the feedback
    where it walked and what the target was. The model names no target. The reply parser accepts this
    entry only when the switch is on; whether it may run on this turn is the ``explore`` keyword of
    ``Adapter.act`` (the core offers it only for a few turns after a stuck notice)."""


@dataclass(frozen=True)
class TypeName:
    """One entry of a model reply under the ``naming`` switch (``{"type": "SPARKY"}``): on a screen
    where a name is typed, type ``text`` and confirm it. The adapter drives the keyboard itself
    (clears what was typed before, changes pages, moves the cursor, presses OK), checks the name the
    game then holds and says it in the feedback. An empty ``text`` confirms with nothing typed, which
    keeps the name the game gives when none is typed. A text the screen cannot take (a character its
    keyboard lacks, more letters than it allows), or no such screen, presses nothing, is said in the
    feedback with what the screen allows, and ends the sequence with ``name_failed``; never an invalid
    reply. The reply parser accepts this entry only when the switch is on."""

    text: str


@dataclass(frozen=True)
class ClaimTest:
    """One entry of a model reply under the ``claim_test`` switch (``{"test": 1}``, WP8.43): the adapter
    walks, by itself, toward the thing the open offer names (something the game showed in the place a
    negative route claim of the model is about and the player has not examined: a side never on screen,
    an exit never used), through exits the player has gone through, and stops there without going through
    any exit it names. The model names no target: the offer does. The reply parser accepts this entry
    only when the switch is on; whether it may run on this turn is the ``claim_test`` keyword of
    ``Adapter.act`` (the core offers it only in a stall window, for one claim)."""


@dataclass(frozen=True)
class Turn:
    """One entry of a model reply under the ``turn_action`` switch (``{"turn": "DOWN"}``, WP7.82): the player turns to
    face ``direction`` (UP, DOWN, LEFT or RIGHT) without taking a step, so that a press after it acts on the next tile
    that way even when that tile could be walked onto. Where the player cannot turn without moving (or not at all now)
    the adapter presses nothing, says why in the feedback and ends the sequence with ``turn_failed``; never an invalid
    reply. The reply parser accepts this entry only when the switch is on."""

    direction: Button


Action = Press | WalkTo | GoTo | Choose | Explore | TypeName | ClaimTest | Turn
"""One entry of the ``actions`` list of a reply."""

@dataclass(frozen=True)
class WalkAround:
    """The ``walk_around`` help, passed to ``Adapter.act`` only when the switch is on: when the
    actions begin with a run of direction presses that is blocked before its last press, the
    adapter may walk the player around what is in the way to the tile the run would have ended on
    (see the adapter). A way around may take at most ``cap(presses)`` steps."""

    steps_per_press: float = 2.0
    extra_steps: int = 4

    def cap(self, presses: int) -> int:
        """Steps a way around a blocked run of ``presses`` presses may take at most."""
        return int(presses * self.steps_per_press) + self.extra_steps


WALKS = (WalkTo, GoTo, Choose, Explore, TypeName, ClaimTest, Turn)
"""The action types the adapter carries out by itself (walks, a menu choice under
``menu_choice``, an explore under ``explore_action``, a typed name under ``naming``, a claim's
test under ``claim_test`` and a turn under ``turn_action``), for
``isinstance``: each counts as one press and is listed once, as itself, in
``ActResult.executed``, never as the presses it made."""


# --------------------------------------------------------------------------
# Emulator bridge
# --------------------------------------------------------------------------


@runtime_checkable
class Bridge(Protocol):
    """A paused-by-default emulator. Time only advances inside step() and press().

    Implementations must be deterministic: the same ROM, start state and call
    sequence give the same memory and the same frames, every time. No
    wall-clock waits and no background threads stepping the core.
    """

    def step(self, frames: int = 1) -> None:
        """Advance exactly ``frames`` frames with the currently held keys."""

    def set_keys(self, buttons: Sequence[Button]) -> None:
        """Hold exactly these buttons (an empty sequence releases everything).

        Takes effect on the next step(). Used by press() and by manual play.
        """

    def press(self, button: Button, hold_frames: int, release_frames: int) -> None:
        """Hold ``button`` for ``hold_frames``, release it, then step ``release_frames``.

        Any other held keys are released first. Exactly
        ``hold_frames + release_frames`` frames pass.
        """

    def read8(self, address: int) -> int: ...

    def read16(self, address: int) -> int:
        """Little-endian unsigned 16-bit read."""

    def read32(self, address: int) -> int:
        """Little-endian unsigned 32-bit read."""

    def read_range(self, address: int, length: int) -> bytes:
        """``length`` bytes starting at ``address``, in one consistent snapshot."""

    def write_range(self, address: int, data: bytes) -> None:
        """Write ``data`` into work RAM at ``address`` with no side effect beyond the bytes,
        between frames (no frame passes). Only for operator commands; never on the model's
        behalf. Raises ValueError for any address outside writable RAM (ROM, I/O, ...)."""

    def frame(self) -> Image.Image:
        """The last completed video frame as a new 240x160 RGB image."""

    def frame_count(self) -> int:
        """Frames stepped since this bridge was created or last loaded a state.

        Counted by the bridge itself, so it restarts at 0 after load_state().
        """

    def save_state(self, path: Path) -> None: ...

    def load_state(self, path: Path) -> None:
        """Load a state file. Releases all keys and resets frame_count() to 0."""

    def state_bytes(self) -> bytes:
        """The current state as bytes, for in-memory snapshots and determinism tests."""

    def load_state_bytes(self, data: bytes) -> None: ...

    def game_code(self) -> str:
        """Four-character game code from the ROM header, e.g. ``BPRE``."""

    def rom_revision(self) -> int:
        """Software version byte from the ROM header (0 for v1.0)."""

    def rom_sha1(self) -> str:
        """Lower-case hex SHA-1 of the ROM file."""

    def core_version(self) -> str:
        """Emulator core version, recorded in run configs because states depend on it."""


# --------------------------------------------------------------------------
# Game adapter
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TeamMember:
    """One member of the player's team, or of the side it is facing, for the watch window.

    Only for people watching: it is never part of the prompt, whatever the switches say.
    ``status`` holds plain condition names such as ``poison`` or ``sleep``; ``icon_key`` names
    a small picture the adapter can supply (``Adapter.icon``), or is None."""

    name: str
    level: int
    hp: int
    hp_max: int
    status: tuple[str, ...] = ()
    fainted: bool = False
    icon_key: str | None = None


@dataclass(frozen=True)
class HudBadge:
    """One badge (or any token of progress a game shows as a row of pictures) for the watchers' place
    panel: its name, whether the player has it, and an ``icon_key`` for ``Adapter.icon`` (or None)."""

    name: str
    have: bool
    icon_key: str | None = None


@dataclass(frozen=True)
class Hud:
    """What a viewer's place panel shows (WP8.32): the place's label, the badges, and a few counters as
    ``(label, text)`` pairs ready to show (money, party size, play time ...). Only for people watching:
    never part of the prompt, whatever the switches say. The core never interprets it."""

    place: str
    badges: tuple[HudBadge, ...] = ()
    counters: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Observation:
    """What the adapter knows about the game right now.

    The adapter always fills every field from RAM. Help switches are applied
    later, by the prompt builder, when it decides what the model gets to see.
    """

    screenshot: Image.Image
    """Native-resolution frame. The core does the upscaling."""

    mode: str
    """Coarse game mode. Gen 3 uses ``battle``, ``overworld`` and ``other``."""

    facts_text: str
    """The facts block, ready to show. Does not include dialog text."""

    dialog_text: str | None
    """Text currently on screen, decoded from RAM, or None when there is none."""

    facts: dict[str, Any]
    """The same facts as JSON-serialisable data, for the turn log."""

    location: str
    """Short human-readable place name, used to stamp notes."""

    progress: frozenset[str] = field(default_factory=frozenset)
    """Opaque progress tokens, e.g. ``map:3.0``, ``tile:3.0:6,8``, ``exp:1234``.

    The stuck detector counts a turn as progress when it sees a token it has
    not seen before in this trial. The core never interprets the strings.
    """

    map_text: str | None = None
    """A text map of the tiles around the player with its legend, or None when
    the game is not showing a walkable map (battle, menu). Shown to the model
    only under the ``tile_grid`` switch."""

    explored_text: str | None = None
    """What the model has seen of the current place in this trial, and the
    exits seen and where those used led, or None when there is nothing to
    show. Built only from what has been on screen. Shown to the model only
    under the ``exploration_map`` switch."""

    novelty: frozenset[str] | None = field(default_factory=frozenset)
    """Opaque tokens for what the model has met since the last observation
    (ground stood on, people talked to, text read). The stuck detector notices
    when few turns bring a token it has not seen before. Unlike ``progress``,
    walking around a place already seen, or the team's condition changing,
    must give nothing new. None means this turn is not part of that rule at
    all (the Gen 3 adapter: a battle is on); what was met meanwhile then comes
    with the next set. The core never interprets the strings."""

    untried_text: str | None = None
    # The same two texts with what a pathfinder knows of the current place added (what cannot be
    # walked to from here, long ways, how an exit is entered). An adapter that can tell fills them;
    # the prompt shows them in place of the plain ones only under the ``pathfinder`` switch.
    explored_reach_text: str | None = None
    untried_reach_text: str | None = None
    # ``map_text`` with what the adapter's exploration memory has learned about the things on it
    # (where a door leads, what a sign or a person said). ``map_text`` itself is the screen only; the
    # prompt shows this one in its place only with both ``tile_grid`` and ``exploration_map`` on.
    map_memory_text: str | None = None
    # One line naming where to explore next (an unused way out, an unseen side, unwalked ground, or
    # the exit toward a place with something left); shown only under ``explore_target``.
    target_text: str | None = None
    """One or two plain sentences naming what the exploration memory holds as not
    tried yet in the current place (exits not used, people not talked to, parts
    not seen), or None when there is nothing to name. Added to the stuck
    detector's area notice, and only when both ``loop_detection`` and
    ``exploration_map`` are on."""

    # The same line and the two untried texts with what changed in the current place on this visit (ground that opened and
    # what it gives access to, what is left here), as a dict ``why``, ``target_text``, ``untried_text``,
    # ``untried_reach_text``; None when they are the plain ones. Shown in their place only under ``local_ledger``.
    ledger: dict[str, Any] | None = None

    # The places the player went through in order, while the last 30 turns hold 4 or more map
    # changes, with a repeated cycle folded; None otherwise. Shown only under ``visit_record``.
    route_text: str | None = None

    # The moments the game's own state changed (the story moved on, something was received or handed
    # over, the team grew), newest last, each with the place and the text the game showed then; None
    # when there is none. The game's words and RAM facts only, never what to do. Shown only under
    # ``event_log`` (in the prompt and in the reflection).
    events_text: str | None = None

    # The newest thing the game asked or told the player to do that still stands (what was handed
    # over with it is still held, or nothing has ended it), in the game's own words with who said it
    # and how long ago; None when there is none. Never the harness's advice. Shown right before the
    # goals only under ``asked_line`` (in the prompt and in the reflection).
    asked_text: str | None = None

    # An opaque string the adapter changes only when the game's story state changes (something given or
    # taken, a scene, a badge, a trainer beaten), never on walking, wild battles, money or experience;
    # None when the adapter cannot tell. Under ``goal_ladder`` a goal set to wait comes back when it
    # changes. The core compares it for equality only and never shows it.
    story_mark: str | None = None

    team: tuple[TeamMember, ...] = ()
    """The player's team, in order, for the watch window and the turn log only."""

    opposing: tuple[TeamMember, ...] = ()
    """The side being fought, only while a fight is really on; empty otherwise."""

    hud: Hud | None = None
    """The place panel of the web viewer (WP8.32), for watchers and the turn log only; None when the
    adapter does not say."""

    episode: str | None = None
    """An opaque label the adapter sets while something that should be remembered
    as a whole is going on, and None otherwise. It is the same string for as long
    as that one thing lasts and a different string for the next one. The prompt
    shows more of the recent turns while there is a label, covering every turn
    that carried it. The core never interprets the string."""

    free: bool | None = None
    """The player is free to move in the game's world now: no menu, text, battle or scene holds the screen
    (WP8.41). None when the adapter does not say. The core uses it only to count free turns (``intent``'s
    expiry); it is never shown to the model."""


MOMENT_KINDS = ("battle_start", "battle_turn", "battle_end", "faint", "catch", "new_place", "new_person",
                "conversation", "item", "badge", "new_member")
"""The kinds of moment an act can bring (``ActResult.moments``; the monologue levels, ``harness.core.monologue``):
a battle began, a battle turn played out, a battle ended, one of the player's team fainted, a creature was caught,
the player came to a place for the first time, talked with someone for the first time, had a conversation that said
something new, got an item (the count of a kind rose), earned a badge, or a new member joined the team."""


@dataclass(frozen=True)
class Moment:
    """One moment of an act (``ActResult.moments``): its ``kind`` (one of ``MOMENT_KINDS``) and ``words``, a short
    plain phrase the core can put in a sentence after "A moment worth a comment:" ("a battle with a wild PIDGEY
    began", "POTION went into your bag"). The words are the adapter's; the core decides which kinds ask."""

    kind: str
    words: str

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "words": self.words}


@dataclass(frozen=True)
class ActResult:
    """What happened when the adapter executed a list of presses."""

    executed: "tuple[Button | WalkTo | GoTo | Choose | Explore | TypeName | ClaimTest | Turn, ...]"
    """Presses actually sent, in order. Shorter than requested after a stop event.
    A walk is listed once, as the ``WalkTo`` or ``GoTo`` itself, when it was tried; the
    direction presses it made are not listed (they are in the adapter's details). A ``Choose``
    likewise, with its cursor moves and A in the details, and a ``TypeName`` with its keyboard presses."""

    requested: int
    """Total presses the reply asked for, after expanding counts. A walk counts as 1."""

    stop_event: str | None
    """Why the sequence ended early (``mode_changed``, ``map_changed``,
    ``blocked``, ``dialog_changed``, ``walk_failed`` for a walk that could not
    start or could not get there, or ``choice_failed`` for a ``Choose`` that pressed no A:
    no menu, a name that matches no entry or several, a cursor that would not get there),
    ``explore_unavailable`` for an ``Explore`` on a turn it is not offered (also as the last entry),
    ``test_unavailable`` for a ``ClaimTest`` with no offer open (also as the last entry),
    ``name_failed`` for a ``TypeName`` that confirmed no name (no naming screen, a text the screen
    cannot take, a keyboard that did not do what was pressed; also as the last entry),
    ``turn_failed`` for a ``Turn`` that pressed nothing because the player cannot turn in place (also as the last entry),
    or None if it ran to the end. A ``GoTo`` that did
    not reach its place (it went through one exit of several, was stopped, or could not
    start) sets the event even when it was the last entry."""

    feedback: str
    """One line saying what happened, in plain words, for the next prompt."""

    frames: int
    """Emulator frames that passed while acting."""

    settle_capped: bool = False
    """True if, after any press, the game never reported idle and the wait ran
    to its cap. Not a stop event: the sequence carries on."""

    seen_text: tuple[str, ...] = ()
    """Distinct on-screen texts that appeared and went by while acting, in
    order, such as battle messages that advance by themselves. The text still
    on screen at the end is in the next observation, not here. Shown to the
    model only when the dialog-text switch is on."""

    details: dict[str, Any] = field(default_factory=dict)
    """Diagnostics for the turn log only, never shown to the model: how each
    press settled, where a cap was hit, which stop-policy row applied."""

    reflect: str | None = None
    """A plain label when something just came to an end that is worth thinking
    back over, such as ``a battle ended``; None otherwise. The core may then
    ask the model to update its knowledge base. The core never interprets it."""

    blocked_note: str | None = None
    """When a move in this act was blocked: one plain sentence saying what stood in the
    way of the last blocked move, in the words the text map uses (a ledge, a person, a
    sign, a tile that cannot be walked on, the edge of the place). None when nothing was
    blocked or the adapter cannot tell. The adapter always fills it; the core adds it to
    the feedback only when both ``action_feedback`` and ``tile_grid`` are on."""

    visit_note: str | None = None
    """For an act that changed the place: what the visits so far say of the place entered (when
    visited 3 times or more: its visit number, when it was last left and who was talked to then) and
    of the way back to the place left (when that was visited 3 times or more). None otherwise. Shown
    only under ``visit_record``."""

    visit_note_replaces: str | None = None
    """A sentence of ``blocked_note`` that ``visit_note`` says better (both about the same door);
    when ``visit_note`` is shown, that sentence is left out of the blocked note. None otherwise."""

    explore: dict[str, Any] | None = None
    """For an act whose actions held an ``Explore``: what the first one did, as plain data for the turn
    log; None otherwise. Keys the core reads: ``used`` (bool: the explore pressed at least one button,
    which uses up the turns it is offered in), ``outcome`` (a short word: ``unavailable`` when it was
    sent on a turn it was not offered, ``no_target``, ``not_free``, or how the walk ended), ``target``
    (the target's line, or None) and ``kind`` (the adapter's class of target, or None). An adapter may
    add more."""

    claim_test: dict[str, Any] | None = None
    """For an act whose actions held a ``ClaimTest`` (WP8.43): what the first one did, as plain data for the
    turn log; None otherwise. Keys the core reads: ``used`` (bool: it pressed at least one button), ``done``
    (bool: it got as far as a test can, arriving or finding no way on, which closes the offer; a test stopped
    by a battle on the way is not done), ``outcome`` (a short word: ``unavailable`` when it was sent with no offer open,
    ``not_free``, ``no_way``, or how the walk ended) and ``verdict`` (what the walk showed, as words the
    core puts after "Tested on turn N: ", or None when there is nothing to say). An adapter may add more."""

    journey: dict[str, Any] | None = None
    """For an act whose actions held a ``GoTo`` (WP8.47): what the last one did, as plain data; None otherwise.
    Keys the core reads (``harness.core.journey``): ``to`` (the full name of the place meant, as a later
    ``go_to`` may send it; None when the name was not resolved), ``crossed`` (bool: the act went through at
    least one exit toward it), ``arrived`` (bool: the player is in the place now), ``failed`` (bool: no way
    toward it is known or found, or the name means no place), ``left`` (exits still to go, or None) and ``next``
    (the next step's words as the result said them, or None). A ``go_to`` cut short (a battle, a dialog) before
    any exit is neither crossed nor failed. Filled whatever the switches say; only ``journey`` shows anything."""

    moment: str | None = None
    """A moment worth a comment that this act ended on, as a short plain phrase the core can put in a
    sentence ("a conversation just ended", "a battle turn just played out"), or None. Only the
    ``character`` switch reads it (WP8.22): the next prompt asks for a comment on it."""

    moments: tuple[Moment, ...] = ()
    """Every moment of this act by kind (``MOMENT_KINDS``), in the order found, with the adapter's words; empty when
    there was none. Read under the ``character`` switch when ``[character] monologue`` is a level (``low``, ``high``,
    ``always``): the core asks a comment on the kinds its level lists (``harness.core.monologue``). With the default
    level ``moments`` only ``moment`` above is read. Logged as ``extra["moments"]`` whatever the switches say."""

    clue_trigger: dict[str, Any] | None = None
    """Set by the adapter when this act met something that blocks the way and showed text saying so (a tree
    to CUT, a guard, a locked door; WP8.39), else None: ``kind`` (a short word), ``words`` (the blocking
    sentences), ``blocker`` (a key for the repeat limit: the object, else the text), ``sources`` (the ids of
    the blocker's own texts in ``seen_texts``), ``own_texts``, ``skip`` (words that are no key terms: the
    player's and the party's names, words every text has) and ``now`` (the adapter's act clock, the clock of
    ``seen_texts``). The core matches it (``harness.core.clues.match``) and fills the two fields below."""

    clue_note: str | None = None
    """Filled by the core from ``clue_trigger``: one line quoting up to two earlier texts the player saw
    that share a rare key word with the blocker, with place and how long ago ("Something you saw earlier that
    mentions CUT: in S.S. Anne - 3F Corridor (277 turns ago), a sailor said "...""); None otherwise. Shown
    after the result only under the ``clues`` switch."""

    clues: dict[str, Any] | None = None
    """Filled by the core from ``clue_trigger``: what the matcher weighed (trigger, key terms, candidates with
    scores, what was shown or held back by the repeat limit), for the turn log as ``extra["clues"]`` whatever
    the switches say; None when the act met no blocker."""


@dataclass(frozen=True)
class SaveMoment:
    """A moment worth a checkpoint of its own (WP5.9): a start a later test could be built from. Given by
    the adapter's optional ``save_moments`` (and by the core for its own moments, such as a stall); the
    core decides whether and where to save (``harness/core/eventsaves.py``). Never shown to the model."""

    label: str
    """A short word for the kind of moment, used in the checkpoint's file name and the index (``new_map``,
    ``badge``, ``before_boss``, ``stall``, ...). Letters, digits and ``_`` only."""
    detail: str = ""
    """One plain line saying what happened ("first time in Route 3", "before the battle with LEADER BROCK")."""
    when: str = "now"
    """``now``: the game as it is after this turn (saved at the first later turn end that is free, within
    ``run.event_checkpoint_wait`` turns); ``before``: the last free game before this turn began (a battle
    that started in this turn: the save is of the turn before it)."""
    limited: bool = False
    """A common moment (a new map, a new part, a stall): at most one save of its label every
    ``run.event_checkpoint_gap`` turns, and at most ``run.event_checkpoint_max`` such saves in a trial.
    Rare moments (a badge, a key item, a boss battle) are always saved."""

    def to_json(self) -> dict[str, Any]:
        return {"label": self.label, "detail": self.detail, "when": self.when, "limited": self.limited}


@dataclass(frozen=True)
class Scenario:
    """A fixed start and a pass condition."""

    name: str
    description: str
    state_path: Path
    pass_milestone: str | None
    """Milestone that ends the trial as a pass, or None for an open run."""
    budget_turns: int
    fail_milestones: tuple[str, ...] = ()
    """Milestones (or trial conditions, such as a lost battle) that end the trial at once as
    ``failed``. Checked before the pass: a turn that reaches both fails."""
    record_milestones: tuple[str, ...] = ()
    """Trial conditions to log when reached, neither pass nor fail (a battle's outcome)."""

    def watched(self) -> tuple[str, ...]:
        """Every name the adapter is asked to judge (``watch_milestones``): pass, fail, recorded."""
        return tuple(n for n in (self.pass_milestone, *self.fail_milestones, *self.record_milestones) if n)


@runtime_checkable
class Adapter(Protocol):
    """Everything the core needs from a game. One adapter instance per trial."""

    # --- the five methods of the turn loop -------------------------------

    def observe(self) -> Observation: ...

    def act(self, presses: Sequence[Action], *, auto_advance_text: bool = False,
            walk_around: WalkAround | None = None, explore: bool | None = None,
            claim_test: Any = None) -> ActResult:
        """Execute presses one at a time, settling after each and stopping
        early on a stop event. Never raises for a blocked or ignored press.

        A ``WalkTo`` entry (only ever passed under the ``pathfinder`` switch) is
        walked step by step under the same stop events; when it ends without one
        the entries after it still run. A target that cannot be reached, or a
        ``WalkTo`` when the player is not free to walk, is said in the feedback
        and ends the sequence; it never raises.

        A ``Choose`` entry (only ever passed under the ``menu_choice`` switch) moves
        the cursor of the menu on screen to the entry it names, checks that it is
        there, and presses A, all under the same stop events. One that cannot be
        done presses no A, is said in the feedback and ends the sequence.

        A ``TypeName`` entry (only ever passed under the ``naming`` switch) types its text
        on the naming screen and confirms it, then says the name the game holds. One that
        cannot be done is said in the feedback and ends the sequence (``name_failed``).

        A ``Turn`` entry (only ever passed under the ``turn_action`` switch) turns the player to face its
        direction without a step. One that cannot be done presses nothing, is said in the feedback and ends
        the sequence (``turn_failed``); one toward where the player faces already presses nothing and the
        sequence goes on.

        With ``auto_advance_text`` the adapter itself then pages through plain
        text that only waits for a button (no choice to make), and stops at the
        first screen that needs a decision or when control returns. Text paged
        through this way is reported in ``seen_text``; the presses the adapter
        added are not part of ``executed`` and are counted in ``details``.

        ``walk_around`` (a ``WalkAround``) is passed only when that switch is on (the
        core never passes the keyword otherwise, so an adapter without it still works).
        A way around that the adapter walks is listed in ``executed`` as a ``WalkTo`` of
        the tile it led to, after the blocked press, though the model did not ask for
        one.

        ``explore`` is passed only when the ``explore_action`` switch is on (never otherwise): True
        on a turn the core offers the ``Explore`` action, False on any other. An ``Explore`` entry
        with ``explore`` not True presses nothing, ends the sequence with the stop event
        ``explore_unavailable`` (also as the last entry) and is said in the feedback; the core adds
        why. Otherwise it is walked as a ``WalkTo`` or ``GoTo`` is, toward the adapter's own
        exploration target; with no target, nothing is pressed (stop event ``walk_failed``, also as
        the last entry). ``ActResult.explore`` says what it did.

        ``claim_test`` is passed only when the ``claim_test`` switch is on (never otherwise): the open
        offer's ``target`` (the adapter's own data from ``claim_test_offer``, kept by the core) while an
        offer is open, False otherwise. A ``ClaimTest`` entry without an open offer presses nothing, ends
        the sequence with the stop event ``test_unavailable`` (also as the last entry) and is said in the
        feedback; the core adds why. Otherwise it walks toward the offer's target as a ``GoTo`` and then a
        ``WalkTo`` would, under the same stop events; ``ActResult.claim_test`` says what it did."""

    def fingerprint(self) -> str:
        """A string that is equal on two turns only if the model is in the
        same situation. The stuck detector counts how often it recurs."""

    def milestones(self) -> list[str]:
        """Milestones reached so far in this trial, in the order reached.
        Detected from RAM and latched: once reached, always listed."""

    def prompt_text(self) -> str:
        """Game-specific rules for the fixed part of the prompt: what each
        button does. No walkthrough or strategy."""

    # --- run control ------------------------------------------------------

    def scenarios(self) -> dict[str, Scenario]: ...

    def start(self, scenario: Scenario, idle_frames: int) -> None:
        """Load the scenario's state, clear latched milestones, then idle
        ``idle_frames`` frames with no keys held to vary the game's RNG."""

    def save_checkpoint(self, path: Path) -> None: ...

    def load_checkpoint(self, path: Path) -> None: ...

    # Optional, found with ``getattr`` by the core (which falls back to ``load_checkpoint``):
    #
    #   def resume(self, path: Path, *, keep_memory: bool = True) -> list[str]:
    #       """Start a new trial from a checkpoint another trial wrote: load the game and the
    #       adapter's own state, treat every milestone reached so far as reached before the
    #       start, and with ``keep_memory=False`` empty the adapter's memory of the game
    #       (what has been explored). Returns plain lines saying what was carried over."""
    #
    #   def save_info(self) -> dict[str, Any]:
    #       """A short description of the game right now for a save's label: location, party,
    #       badges, milestones. Reads only; never steps the emulator."""
    #
    #   def save_moments(self) -> dict[str, Any]:
    #       """Moments worth a checkpoint since the last call (WP5.9), and whether the game as it stands
    #       now is a good start for a trial: ``{"free": bool | None, "moments": [SaveMoment, ...]}``.
    #       ``free`` is True only when the player is free in the game's world (no battle, menu, text or
    #       scene, settled); None when the adapter cannot tell. Moments found in every ``act`` are kept
    #       until asked for (an adapter keeps a few dozen at most); the loop asks once at the end of each
    #       turn, only with ``run.event_checkpoints`` on. Reads only; never steps the emulator, and asking
    #       or not changes nothing in play."""
    #
    #   def watch_milestones(self, names: Sequence[str]) -> None:
    #       """Also report these trial conditions through ``milestones()`` when they become true
    #       (``Scenario.watched()``: names that compare the game with the trial's start, such as a
    #       battle won or the map left). Called by the loop and by replay right after ``start`` or
    #       ``resume``. Raises ValueError for a name it does not know. An adapter without it
    #       reports its story milestones only, so a scenario passing on a condition never passes."""
    #
    #   def icon(self, icon_key: str) -> bytes | None:
    #       """A small PNG (RGBA, transparent background) for ``TeamMember.icon_key`` (or
    #       ``HudBadge.icon_key``), or None.
    #       Read from the game's own data at run time; reads only, never steps the emulator."""
    #
    #   def operator_command(self, text: str) -> str:
    #       """Run one line typed by the operator (a testing tool such as giving an item or
    #       setting a flag; ``help`` lists what the adapter offers) and return one or more
    #       plain lines saying what was done. Raises ValueError with a readable message for
    #       a line it cannot run. May change the game; never called on the model's behalf,
    #       and a trial in which it was used is marked assisted."""
    #
    #   def team_now(self) -> tuple[tuple[TeamMember, ...], tuple[TeamMember, ...]]:
    #       """The team and the opposing side as of now (what ``Observation.team`` and
    #       ``.opposing`` hold), for the watch window. Reads only; never steps the emulator."""
    #
    #   def hud_now(self) -> Hud | None:
    #       """The place panel as of now (what ``Observation.hud`` holds), for the watchers after a
    #       turn's presses (WP8.32). Its badges' ``icon_key`` go through ``icon`` like the team's.
    #       Reads only; never steps the emulator."""
    #
    #   def recap_points(self, record: dict, state) -> tuple[list[dict], object]:
    #       """The game's points of one logged turn record for the recaps of earlier play (WP8.34),
    #       and the state to pass with the next record. Pure over the record's logged fields (turn,
    #       facts, extra, feedback, stop_event, skipped): never reads the game, so recaps rebuilt from
    #       a log equal the live ones. Each point is ``{"cat", "text", "n", "rank", "key", "place",
    #       "tally"}`` (``harness/core/recap.py``)."""
    #
    #   def claim_evidence(self, text: str, written: str | None = None, about: str | None = None) -> dict | None:
    #       """What the adapter's memory of the game shows about the place a negative route claim of the
    #       model is about (WP8.38, ``harness/core/claims.py``): ``{"places": [labels], "open": bool,
    #       "clauses": [{"kind", "place", "text"}, ...]}``, each clause ``used`` (a way the player has used
    #       between places the text names), ``open`` (something seen there and not tried: an exit not used, a
    #       side never seen, a part never stood in) or ``closed`` (nothing there left untried); None when it
    #       knows none of the places. ``written``: the location label of the turn the text was written in;
    #       ``about``: the place a goal's tag or a place note names. Only what the player has seen; reads
    #       only, never steps the emulator."""
    #
    #   def claim_test_offer(self, text: str, written: str | None = None, about: str | None = None) -> dict | None:
    #       """For the ``claim_test`` switch (WP8.43): something the memory of the game shows in a place the
    #       negative route claim ``text`` is about that the player has not examined (a side never on screen,
    #       an exit never used) and that ways the player has gone through reach, or None. ``{"what": "the
    #       west side of Mt. Moon - 1F has never been on screen", "reached": "you have reached Mt. Moon - 1F
    #       before (...)", "target": {...}}``: ``what`` and ``reached`` are clauses the core puts in the
    #       offer; ``target`` is the adapter's own data, handed back to ``act(..., claim_test=...)``. Never
    #       where an unused exit leads, never whether the claim is true. Reads only; never steps the
    #       emulator."""
    #
    #   def journey_from_here(self, to: str) -> dict | None:
    #       """For a go_to trip under way (WP8.47, ``harness/core/journey.py``): the place ``to`` (as
    #       ``ActResult.journey["to"]`` named it) seen from where the player stands now, as ``{"arrived": bool,
    #       "known": bool, "left": int | None, "next": str | None}``: in it already; a way through exits the player
    #       has used is known; exits still to go; the next place on the way as the go_to result would name it
    #       (only while more than one exit is left). None when the adapter cannot tell. The core asks it at each
    #       model turn's start while a journey is open, so the line it shows stays true after the player moved by
    #       other means; it ends the journey when ``arrived`` or not ``known``. Reads only; never steps the
    #       emulator."""
    #
    #   def place_of(self, text: str) -> str | None:
    #       """The location label a text points at, when coordinates in it match exactly one thing the
    #       adapter remembers (a door, a sign, a person) in a place the player has been; None when it
    #       cannot tell. The core asks it when a goal or side goal is first written and shows the answer
    #       in the goal's tag ("[in Pallet Town; written turn 30]"), so that a goal written while inside
    #       a house about a sign outside does not read as being about the house. Reads only; never steps
    #       the emulator, and must give the same answer for the same memory (replays depend on it)."""
    #
    #   def spot_of(self, text: str, about: str | None = None, written: str | None = None) -> str | None:
    #       """One short sentence saying what is, right now, at the coordinates a text (a goal) names in
    #       the place the player is in ("Here, (10,5) is open ground with nobody on it."), or None when
    #       the text names no coordinates or the adapter cannot tell. A fact about the current map only:
    #       never where to go and never whether the goal is right. The core asks it for every goal and
    #       side goal on every prompt and shows the answer under the goal only with ``goal_check`` on.
    #       ``about`` is the place the goal's tag names (this adapter's ``place_of`` answer when the
    #       goal was written), or None; ``written`` is the location label (``Observation.location``)
    #       of the turn the goal was written in, or None, so that coordinates written in another
    #       place are not described as the current place's. An adapter may take the text alone, or
    #       the text and ``about``; the core then asks without the rest.
    #       Reads only; never steps the emulator."""
    #
    #   def entries_note(self, entries: list[tuple[str, str | None]]) -> str | None:
    #       """One short sentence on what the player last saw of movable things that the shown memory entries
    #       ((text, place written in)) speak of in the current place, or None (WP7.80). Shown after them under
    #       ``goal_check``; a fact, never a verdict on an entry. Reads only; never steps the emulator."""
    #
    #   def goal_evidence(self, text: str, about: str | None = None,
    #                     turns_ago: int | None = None) -> dict[str, list[str]]:
    #       """What the player's own play holds about a goal, for the goal ladder (``goal_ladder``): a
    #       dict of lists of plain sentences, each possibly empty. ``events``: what happened in the game
    #       since the goal was written (``turns_ago`` turns ago; None: all), oldest first, such as an item
    #       received, the team growing, a place entered for the first time, a scene. ``blocks``: what
    #       stopped the player or came back the same, in the place the player is in and the place the goal
    #       points at (``about``, the place its tag names, when known): scripted stops with their message
    #       and count, exits tried that did not open, the same text shown again and again, doors gone
    #       through many times. ``names``: the names the record holds (places been to, people's names as
    #       the game printed them, signs read). Only what was on screen or happened in play; never
    #       advice, never where to go. Reads only; never steps the emulator."""
    #
    #   def goal_candidates(self, *, target: str | None, asked: str | None, untried: str | None,
    #                       location: str | None, prompt_text: str, reach_text: bool) -> list[dict[str, Any]]:
    #       """Goal sentences for the goal menu (``goal_menu``), made only from texts a prompt showed: the
    #       exploration target line (``Observation.target_text``), the asked line (``asked_text``) and the
    #       untried list (``untried_text``, or ``untried_reach_text`` when ``reach_text``); None for a text
    #       that prompt did not show. ``location`` is the location label of that prompt's turn and
    #       ``prompt_text`` the whole prompt. Each item is a dict with ``text`` (the goal sentence) and
    #       ``source`` (the exact string of the prompt it was made from; the core drops an item whose source
    #       is not in the prompt), and may have ``kind``, ``origin``, ``place``, ``coord`` (``"(x,y)"``),
    #       ``reachable`` (True, False, or None: unknown), ``covers`` (names that make it the same as a goal
    #       naming one) and ``goes_to`` (it goes to a place as a whole). In the order to offer them, not yet
    #       de-duplicated against the goals (the core does that). Never says anything the texts do not;
    #       reads only those texts, never the game."""
    #
    #   def game_knowledge(self, words: Sequence[str] = (), tokens: int = 400) -> str | None:
    #       """What the player has learned in this game, as a short text for the section "What you have
    #       learned in this game" (``game_knowledge``, WP8.33), or None when nothing is known: only what the
    #       player saw happen in play (where ways out lead, what people said, what the game said of each move
    #       against each foe, what items did and where they were got), never game knowledge from outside it.
    #       ``words`` are the texts of the goals (pinned, goals, side goals): what shares a word with them
    #       comes first, as does what bears on the battle going on and the place the player is in. At most
    #       about ``tokens`` tokens; what does not fit is counted. The loop asks on every prompt and logs it
    #       as ``extra["game_knowledge"]``. Reads only; never steps the emulator.
    #       (WP8.52) It may also take ``foe_line: bool = True``; the loop passes ``foe_line=False`` only on a
    #       prompt whose facts show the ``matchup_record`` line, and the text then leaves out its line on the foe
    #       now on the field, which that line replaces. An adapter without the keyword is never asked with it
    #       while the matchup line is off."""
    #
    #   def matchup_line(self, channels: Sequence[str] = ("dialog",)) -> dict[str, Any] | None:
    #       """The record line of ``matchup_record`` (WP8.52) for the last observation: at the battle's action menu
    #       and move list a dict ``{"line": str | None, "anchor": str | None, "why_not": str | None, "legal": [...],
    #       "cited": [...], "counts": {...}, "stratum": "S" | "W" | None, "damaging": [...], ...}``, None at any other
    #       reading. ``line`` gives, for each move the active Pokémon may choose now in menu order, the explicit
    #       effect messages the model was shown after that species' earlier uses of the move on the foe species
    #       now on the field, with the use counts; None with ``why_not`` when nothing would be shown (no such
    #       message, a double battle, a demonstration, the foe in doubt). ``anchor`` is the row of
    #       ``facts_text`` the line goes after (the core also passes over the ``battle_record`` and
    #       ``catch_facts`` rows that follow it). ``channels`` are the ways this config shows text and pictures
    #       (``dialog``, ``screenshot``): a move's type is named only when an earlier prompt showed it through one
    #       of them. The loop asks on every prompt, logs the answer as ``extra["matchups"]`` whatever the switch
    #       says, and inserts the line only under the switch. Reads RAM and memory only; never steps the
    #       emulator."""
    #
    #   (WP8.53 to WP8.55, Dec 7, 2026) ``battle_record`` also takes ``turn=`` (ages counted in the core's turns), and
    #   the optional ``catch_facts(words, turn)``, ``remedy_record(words, turn)`` (dicts with ``facts_text`` and what was
    #   logged), ``menu_picks()`` (A presses on the battle move list this act: labels, cursor label, active member) and
    #   ``menu_now()`` (the move decision on screen) back the switches ``catch_facts``, ``remedy_record`` and
    #   ``said_vs_pressed``; an adapter without them gives no such lines.
    #
    #   def progress_record(self) -> dict[str, Any] | None:
    #       """What the player opened before by its own doing and what still stands of it, where that bears on the
    #       last observation (``progress_record``, WP8.60): ``{"here": str | None, "standing": str | None,
    #       "why_not": [...]}`` or None. The core shows ``here`` and ``standing`` as two sections after the goals
    #       under the switch, and logs the answer always. Reads RAM and memory only."""
    #
    #   def obstacle_record(self) -> dict[str, Any] | None:
    #       """The player's own record of an obstacle tried again and again, where it bears on the last observation
    #       (``obstacle_record``, WP7.90): ``{"text": str, "contrast": str | None, "why": str, ...}`` or None. The core
    #       shows ``text`` as a section right after the result of the last action under the switch, and ``contrast``
    #       after it under ``obstacle_contrast``; it logs the answer always. Reads RAM and memory only."""
    #
    #   def move_record(self, scope: str, battles: int, turn: int | None = None) -> dict[str, Any] | None:
    #       """The record of the moves of the Pokémon that is learning a move (``move_record``, WP7.91): on the
    #       learn questions and the forget screen, ``{"lines": [str, ...], "member": ..., "to_learn": ...}``,
    #       with uses and foes finished over the whole game (``scope`` "game") or the last ``battles`` trainer
    #       battles ("recent"), how each move was learned and when its PP last came back to full; else None.
    #       Asked every turn (``turn`` is the turn the next act belongs to); shown at the end of the facts under
    #       the switch, logged always. No ranking."""
    #
    #   def battle_record(self, words: Sequence[str] = ()) -> dict[str, Any] | None:
    #       """The player's own record of wild battles fought while trying to catch (``battle_record``,
    #       WP8.45): ``{"lines": [str, ...], "goal": str | None, "facts_text": str}`` while the last
    #       observation was in a wild battle and ``words`` (the pinned goals, goals and side goals) hold a goal
    #       about catching (the adapter decides from the goal texts) and there is something to say, else None.
    #       ``facts_text`` is that observation's ``facts_text`` with the lines placed where the adapter puts
    #       them; the core shows it in place of ``facts_text`` under the switch. Only outcomes the game
    #       recorded in play, never game knowledge. The loop asks on every prompt (the adapter may use the
    #       goals it is given to decide whether a battle began while catching) and logs the lines as
    #       ``extra["battle_record"]``. Reads only; never steps the emulator."""
    #
    #   def goal_tie(self, goal_text: str, about: str | None = None, go_to: bool = True) -> dict[str, Any] | None:
    #       """One line tying a goal to something the player can reach now (``goal_tie``, WP8.46):
    #       ``{"kind": str, "line": str, "target": dict}`` or None. ``line`` is a sentence about the goal
    #       without the words for whose goal it is (the core puts "For your goal 1: " or "For the first goal
    #       the person running this game set: " in front). ``about`` is the place the goal's tag names
    #       (``GoalStamp.about``), when known. Only what the game showed this player (places used, people and
    #       things seen, texts seen), never game knowledge, and never a direction to go. None while the player
    #       is not free to walk. ``go_to`` false (the loop passes it only when ``pathfinder`` is off, WP8.48):
    #       the line must not name a go_to, which the reply would not parse. The loop asks it for the first goal
    #       on every prompt and logs it as ``extra["goal_tie"]``. Reads only; never steps the emulator."""
    #
    #   def inspect_cards(self) -> list[dict[str, Any]]:
    #       """Info cards for a person looking at the game (WP8.36), never for the model: plain data,
    #       each ``{"key", "title", "groups": [{"title", "lines": [str, ...]}]}`` (the party in full, the
    #       bag, the trainer's badges and money, the place). Reads only and changes no memory of the
    #       adapter: a trial asked for cards every turn plays exactly as one never asked."""
    #
    #   def snapshot(self) -> object:
    #       """Everything a press can change (the emulator's state and the adapter's own memories), taken
    #       at a turn boundary before a person looks around (WP8.36). Presses made after it, through
    #       ``act``, go into a game ``restore`` throws away. No frame passes."""
    #
    #   def restore(self, snapshot: object) -> dict[str, Any]:
    #       """Put the game and the adapter back as ``snapshot`` holds them, and check it: a JSON dict with
    #       ``restored`` (True only when every check matched), ``checks`` (name -> {"before", "after",
    #       "same"}) and ``tries``. The checks are the adapter's to choose (Gen 3: the RAM regions, the
    #       picture and the adapter's memories). After a True, the trial's next turn plays exactly as it
    #       would have with no look-around."""
    #
    #   def seen_texts(self) -> list[tuple[str, str, int, str | None, str | None]]:
    #       """Every text the game showed the player outside battle that the adapter keeps, one row per
    #       distinct text: (text, place label, act clock of its latest sighting, who showed it as the subject
    #       of a verb such as "a sailor said" or None, the id of the object or sign it came from or None)
    #       (WP8.39). The loop reads them only after an act with a ``clue_trigger``. Reads only."""

    def describe(self) -> dict[str, Any]:
        """Identity for the run config: game code, revision, ROM SHA-1,
        emulator core version, profile name."""
