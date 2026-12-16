"""What decides a stop: the flags and vars a coord event's script reads (WP7.54).

A stop (``explore.MapMemory.stops``) is a tile where a step started a message by itself. Until WP7.54
every stop on every map was forgotten whenever the story changed at all (``evidence.stop_story``): in
the Qwen 4 35B game of Dec 6, 2026, Daisy handing over the Town Map at turn 5240 erased Route 23's
Cascade Badge guard row (met again at turn 5223) and the locked Viridian Gym door's stop, and both
came back as targets and as a goal-menu candidate the model took. The user's decision: a stop is
cleared only when a flag or var that decides it changes value.

``stop_watch`` finds them from the ROM for one tile of one map. The game starts a script on a step
onto a tile through the map's coord events (``GetCoordEventScriptAtPosition`` and
``TryRunCoordEventScript`` in src/field_control_avatar.c): an event at that tile with a script and a
trigger var other than 0 runs when ``VarGet(trigger) == (u8)index``. What decides the stop is then
each such event's trigger var and every flag and var its script reads, on every path the script can
take: ``script_reads`` walks it the way the script engine runs it (src/scrcmd.c; encodings from
asm/macros/event.inc, opcodes from data/script_cmd_table.inc), following ``goto``, ``call`` and
``return``, and at a conditional jump both ways unless the comparison is known from what the script
itself set before (``switch VAR_TEMP_1`` after ``setvar VAR_TEMP_1, 2`` takes only ``case 2``).
Read are: ``checkflag``, ``checktrainerflag`` (the trainer's flag, ``TRAINER_FLAGS_START`` + id),
``compare_var_to_value``, ``compare_var_to_var``, ``copyvar`` / ``setorcopyvar`` from a var, and a
``trainerbattle``'s trainer flag. Not watched: temporary flags and vars (cleared on every map load)
and the special vars, which are no story.

``None`` (the caller falls back to forgetting the stop on any story change, the old rule) when the
tile has no such event, or a path meets a command whose length is not known here, a jump the walk
cannot follow (``vgoto``, a RAM script), a decision on something other than flags and vars (a
comparison after ``checkitem``, ``special``, ``specialvar``, ``callnative``, ``checkmoney``...), a
decision on a temporary flag or var the script did not set itself (a map script may have set it from
the story on load), or more than ``MAX_STEPS`` commands in all. Standard scripts (``callstd``: message
boxes, receiving an item) are not walked: they print and give, they do not decide.

The three stops met so far, as read here (checked against pret): Route 23's Cascade Badge guard
(``Route23_EventScript_CascadeBadgeGuardTrigger``, five tiles) watches ``VAR_MAP_SCENE_ROUTE23``
(0x4050, trigger at 1) and ``FLAG_BADGE02_GET``; the locked Viridian Gym door at (36,11)
(``ViridianCity_EventScript_GymDoorLocked``) watches only ``VAR_MAP_SCENE_VIRIDIAN_CITY_GYM_DOOR``
(trigger at 0), which the city's on-transition script sets to 1 once the seven badges are held; the
old man at (22,11) (``ViridianCity_EventScript_RoadBlocked``) only ``VAR_MAP_SCENE_VIRIDIAN_CITY_OLD_MAN``
(trigger at 0). Reads the ROM only; ``read_values`` reads the save block's flags and vars.

A stop that turns everybody back now (WP7.83)
=============================================

``turns_back`` asks more of one tile: with every flag and var as it is now, does every path of the script that
a step there starts end with the player moved off the tile again by the script itself, or taken to another
place? Then nobody walks past it while those flags and vars stay as they are, whatever else the script decides
on (the bag, a native function, the player's own answer: both ways are walked). The sailor of Vermilion City's
pier once the S.S. Anne has sailed (``VermilionCity_EventScript_CheckTicketLeft`` / ``Right``) is the case it was
built for: his script cannot be watched (``checkitem``, two specials), so the stop was forgotten at every change
of the story and every sailing of the ferry, and the ship's rooms were "Elsewhere, nearest first: in S.S. Anne -
B1F Room 4 (through 9 exits): the north not seen" for a whole game (Terra T25223 to T26148). Not proven, so None:
a path that ends with the player free on the tile (the same sailor with the ship in harbour and the S.S. Ticket in
the bag; the Pewter Museum's desk, where paying lets the player in), one that changes a flag or var the script
decides on or the event's own trigger (a scene that plays once), a battle, a standard script the path ends in. A
path that ends with the field still locked by its ``lockall`` hands the player on to something else (the ferry's
``DoSeagallopFerryScene``) or cannot happen (a destination list with no such entry), and proves nothing either
way. What a script does is ROM data; what the player has not met is never asked (the memory asks of the stops it
holds only)."""
from __future__ import annotations

import struct
from dataclasses import dataclass

from harness.gen3.reader import (NUM_FLAG_BYTES, SPECIAL_FLAGS_START, SPECIAL_VARS_START, TEMP_FLAGS_END,
                                 VARS_COUNT, VARS_START)
from harness.gen3.tilemap import (COORD_EVENT_SCRIPT, COORD_EVENT_SIZE, COORD_EVENT_VALUE, COORD_EVENT_VAR,
                                  EVENTS_COORD_COUNT, EVENTS_COORDS, HEADER_EVENTS)

TEMP_VARS_END = 0x400F            # include/constants/vars.h: VAR_TEMP_F
SAILOR_X = 24                     # src/seagallop.c: IsPlayerLeftOfVermilionSailor, pos.x < 24 in Vermilion City
TRAINER_FLAGS_START = 0x500       # include/constants/flags.h: TRAINER_FLAGS_START (FLAG_0x4FF + 1)
VAR_RESULT = 0x800D               # include/constants/vars.h: VAR_RESULT
SPECIAL_VARS_END = 0x8014         # include/constants/vars.h: SPECIAL_VARS_END

MAX_STEPS = 800
"""Commands walked over all paths of one stop's scripts at most (the Cascade Badge guard's: about 60)."""

# asm/macros/event.inc: the length (opcode byte included) of each command the walk steps over without
# its doing anything the walk needs to know, by opcode (data/script_cmd_table.inc).
_PLAIN = {
    0x00: 1,   # nop
    0x01: 1,   # nop1
    0x0E: 2,   # setmysteryeventstatus
    0x0F: 6,   # loadword
    0x10: 3,   # loadbyte
    0x11: 6,   # setptr
    0x12: 6,   # loadbytefromptr
    0x13: 6,   # setptrbyte
    0x14: 3,   # copylocal
    0x15: 9,   # copybyte
    0x27: 1,   # waitstate
    0x28: 3,   # delay
    0x2C: 5,   # initclock
    0x2D: 1,   # dotimebasedevents
    0x2E: 1,   # gettime
    0x2F: 3,   # playse
    0x30: 1,   # waitse
    0x31: 3,   # playfanfare
    0x32: 1,   # waitfanfare
    0x33: 4,   # playbgm
    0x34: 3,   # savebgm
    0x35: 1,   # fadedefaultbgm
    0x36: 3,   # fadenewbgm
    0x37: 2,   # fadeoutbgm
    0x38: 2,   # fadeinbgm
    0x39: 8,   # warp map(2), warpId(1), x(2), y(2)
    0x3A: 8,   # warpsilent
    0x3B: 8,   # warpdoor
    0x3C: 3,   # warphole map
    0x3D: 8,   # warpteleport
    0x3E: 8,   # setwarp
    0x3F: 8,   # setdynamicwarp
    0x40: 8,   # setdivewarp
    0x41: 8,   # setholewarp
    0x4F: 7,   # applymovement localId(2), movements(4)
    0x50: 9,   # applymovementat localId(2), movements(4), map(2)
    0x51: 3,   # waitmovement
    0x52: 5,   # waitmovementat
    0x53: 3,   # removeobject
    0x54: 5,   # removeobjectat
    0x55: 3,   # addobject
    0x56: 5,   # addobjectat
    0x57: 7,   # setobjectxy
    0x58: 5,   # showobjectat localId(2), map(2)
    0x59: 5,   # hideobjectat
    0x5A: 1,   # faceplayer
    0x5B: 4,   # turnobject
    0x5D: 1,   # dotrainerbattle
    0x61: 3,   # settrainerflag
    0x62: 3,   # cleartrainerflag
    0x63: 7,   # setobjectxyperm
    0x64: 3,   # copyobjectxytoperm
    0x65: 4,   # setobjectmovementtype
    0x66: 1,   # waitmessage
    0x67: 5,   # message
    0x68: 1,   # closemessage
    0x69: 1,   # lockall
    0x6A: 1,   # lock
    0x6B: 1,   # releaseall
    0x6C: 1,   # release
    0x6D: 1,   # waitbuttonpress
    0x72: 1,   # drawbox
    0x73: 5,   # erasebox
    0x74: 5,   # drawboxtext
    0x75: 5,   # showmonpic
    0x76: 1,   # hidemonpic
    0x77: 2,   # showcontestpainting
    0x78: 5,   # braillemessage
    0x7D: 4,   # bufferspeciesname
    0x7E: 2,   # bufferleadmonspeciesname
    0x7F: 4,   # bufferpartymonnick
    0x80: 4,   # bufferitemname
    0x81: 4,   # bufferdecorationname
    0x82: 4,   # buffermovename
    0x83: 4,   # buffernumberstring
    0x84: 4,   # bufferstdstring
    0x85: 6,   # bufferstring
    0x86: 5,   # pokemart
    0x87: 5,   # pokemartdecoration
    0x88: 5,   # pokemartdecoration2
    0x89: 3,   # playslotmachine
    0x8A: 4,   # setberrytree
    0x90: 6,   # addmoney
    0x91: 6,   # removemoney
    0x93: 4,   # showmoneybox
    0x94: 3,   # hidemoneybox
    0x95: 4,   # updatemoneybox
    0x97: 2,   # fadescreen
    0x98: 3,   # fadescreenspeed
    0x99: 3,   # setflashlevel
    0x9A: 2,   # animateflash
    0x9B: 5,   # messageautoscroll
    0x9C: 3,   # dofieldeffect
    0x9D: 4,   # setfieldeffectargument
    0x9E: 3,   # waitfieldeffect
    0x9F: 3,   # setrespawn
    0xA1: 5,   # playmoncry
    0xA2: 9,   # setmetatile
    0xA3: 1,   # resetweather
    0xA4: 3,   # setweather
    0xA5: 1,   # doweather
    0xA6: 2,   # setstepcallback
    0xA7: 3,   # setmaplayoutindex
    0xA8: 6,   # setobjectsubpriority localId(2), map(2), subpriority(1)
    0xA9: 5,   # resetobjectsubpriority localId(2), map(2)
    0xAA: 9,   # createvobject
    0xAB: 3,   # turnvobject
    0xAC: 5,   # opendoor
    0xAD: 5,   # closedoor
    0xAE: 1,   # waitdooranim
    0xAF: 5,   # setdooropen
    0xB0: 5,   # setdoorclosed
    0xB1: 8,   # addelevmenuitem
    0xB2: 1,   # showelevmenu
    0xB6: 6,   # setwildbattle
    0xB7: 1,   # dowildbattle
    0xBD: 5,   # vmessage
    0xBE: 5,   # vbuffermessage
    0xBF: 6,   # vbufferstring
    0xC0: 3,   # showcoinsbox
    0xC1: 3,   # hidecoinsbox
    0xC2: 3,   # updatecoinsbox
    0xC3: 2,   # incrementgamestat
    0xC4: 8,   # setescapewarp
    0xC5: 1,   # waitmoncry
    0xC6: 4,   # bufferboxname
    0xC7: 2,   # textcolor
    0xC8: 5,   # loadhelp
    0xC9: 1,   # unloadhelp
    0xCA: 1,   # signmsg
    0xCB: 1,   # normalmsg
    0xCD: 3,   # setmonmodernfatefulencounter
    0xD0: 3,   # setworldmapflag
    0xD1: 8,   # warpspinenter
    0xD2: 4,   # setmonmetlocation
    0xD4: 6,   # bufferitemnameplural
}
# Commands that leave VAR_RESULT holding something other than flags and vars decide (the bag, the
# party, the money, a native function): a later comparison on it cannot be watched.
_RESULT_OPAQUE = {
    0x43: 1,   # getpartysize
    0x47: 5,   # checkitem
    0x48: 3,   # checkitemtype
    0x4A: 5,   # checkpcitem
    0x4D: 3,   # checkdecor
    0x4E: 3,   # checkdecorspace
    0x79: 15,  # givemon
    0x7A: 3,   # giveegg
    0x7B: 5,   # setmonmove
    0x7C: 3,   # checkpartymove (also VAR_0x8004)
    0x92: 6,   # checkmoney
    0x96: 3,   # getpokenewsactive
    0xCE: 3,   # checkmonmodernfatefulencounter
    0xD3: 5,   # getbraillestringwidth
}
# Commands that leave VAR_RESULT holding the player's own choice or chance, or whether an item fits in
# the bag (a reward after the scene: the scene's own var decides whether it stops the player again;
# the Cerulean City grunt and the Route 24 Rocket check room for their TM and Nugget), which no stop waits on.
_RESULT_CHOICE = {
    0x44: 5,   # additem
    0x45: 5,   # removeitem
    0x46: 5,   # checkitemspace
    0x49: 5,   # addpcitem
    0x4B: 3,   # adddecoration
    0x4C: 3,   # removedecoration
    0xB4: 3,   # addcoins
    0xB5: 3,   # removecoins
    0x6E: 3,   # yesnobox
    0x6F: 5,   # multichoice
    0x70: 6,   # multichoicedefault
    0x71: 6,   # multichoicegrid
    0x8F: 3,   # random
    0xA0: 1,   # checkplayergender
    0x42: 5,   # getplayerxy (two vars it names: the player's tile)
}
# Commands that set the comparison result from something other than flags and vars.
_COMPARE_OPAQUE = {
    0xCC: 6,   # comparestat
}
OP_CHECKCOINS = 0xB3      # checkcoins var: the coins into the var it names

OP_END, OP_RETURN, OP_CALL, OP_GOTO, OP_GOTO_IF, OP_CALL_IF = 0x02, 0x03, 0x04, 0x05, 0x06, 0x07
OP_GOTOSTD, OP_CALLSTD, OP_GOTOSTD_IF, OP_CALLSTD_IF, OP_RETURNRAM, OP_ENDRAM = 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D
OP_SETVAR, OP_ADDVAR, OP_SUBVAR, OP_COPYVAR, OP_SETORCOPYVAR = 0x16, 0x17, 0x18, 0x19, 0x1A
OP_CMP_LOCAL_FIRST, OP_CMP_LOCAL_LAST = 0x1B, 0x20      # compare_local_* / compare_ptr_*: script bytes
_CMP_LOCAL_LENGTH = {0x1B: 3, 0x1C: 3, 0x1D: 6, 0x1E: 6, 0x1F: 6, 0x20: 9}
OP_CMP_VAR_VALUE, OP_CMP_VAR_VAR = 0x21, 0x22
OP_CALLNATIVE, OP_GOTONATIVE, OP_SPECIAL, OP_SPECIALVAR = 0x23, 0x24, 0x25, 0x26
OP_SETFLAG, OP_CLEARFLAG, OP_CHECKFLAG = 0x29, 0x2A, 0x2B
OP_TRAINERBATTLE, OP_GOTOPOSTBATTLE, OP_GOTOBEATEN = 0x5C, 0x5E, 0x5F
OP_CHECKTRAINERFLAG = 0x60
# asm/macros/event.inc trainerbattle: type(1), trainer(2), local_id(2), then 4-byte pointers by type
# (include/constants/battle_setup.h TRAINER_BATTLE_*).
_TRAINERBATTLE_POINTERS = {0: 2, 1: 3, 2: 3, 3: 1, 4: 3, 5: 2, 6: 4, 7: 3, 8: 4, 9: 2}
_CONDITIONS = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (0, 1, 1), (1, 0, 1))
"""``sScriptConditionTable`` (src/scrcmd.c): [condition][comparison result 0 <, 1 =, 2 >]."""

_OPAQUE = "opaque"
"""A value no flag or var decides (the bag, the party, a native function, a temporary var the script
did not set): a decision on it cannot be watched."""


class _Unwatchable(Exception):
    pass


def _is_temp_var(v: int) -> bool:
    return VARS_START <= v <= TEMP_VARS_END


def _is_story_var(v: int) -> bool:
    return TEMP_VARS_END < v < VARS_START + VARS_COUNT


def _is_special_var(v: int) -> bool:
    return SPECIAL_VARS_START <= v <= SPECIAL_VARS_END


def _is_story_flag(f: int) -> bool:
    return TEMP_FLAGS_END < f < NUM_FLAG_BYTES * 8


def _compare(a: int, b: int) -> int:
    return 0 if a < b else 1 if a == b else 2


def script_reads(bridge, script: int, profile=None) -> frozenset[int] | None:
    """The story flags (ids below 0x4000) and vars (0x4010 and up) a script reads on any path, or None
    when something else decides it (module docstring). ``script`` is a ROM address; ``profile`` gives
    ``gSpecials`` and ``GetQuestLogState`` (without it, ``goto_if_questlog`` is a decision on something
    else). Reads the ROM only."""
    reads: set[int] = set()
    try:
        _walk(bridge, script, reads, profile)
    except _Unwatchable:
        return None
    return frozenset(reads)


def why_not(bridge, script: int, profile=None) -> str | None:
    """Why ``script_reads`` gives None for ``script`` (for tools and tests), or None when it does not."""
    try:
        _walk(bridge, script, set(), profile)
    except _Unwatchable as e:
        return str(e)
    return None


class _Now:
    """The walk of ``turns_back``: the flags and vars as they are now, and where each path leaves the player."""

    def __init__(self, value, tile: tuple[int, int]):
        self.value = value
        self.tile = tile
        self.to: set[tuple[int, int]] = set()
        self.sets: set[int] = set()

    def end(self, trace: tuple) -> None:
        """A path ended: ``trace`` is (dx, dy, taken to another place, field locked, what it set)."""
        dx, dy, gone, locked, sets = trace
        self.sets.update(sets)
        if gone or (locked and not (dx or dy)):
            return
        if not (dx or dy):
            raise _Unwatchable("a path leaves the player on the tile")
        self.to.add((self.tile[0] + dx, self.tile[1] + dy))


# include/constants/event_object_movement.h: the movement actions that take an object to another tile, first action ->
# tiles, each four in a row (down, up, left, right).
_STEPS = {0x08: 1, 0x0C: 1, 0x10: 1, 0x14: 2, 0x1D: 1, 0x31: 1, 0x35: 1, 0x39: 1, 0x3D: 1, 0x41: 1, 0x46: 1,
          0x4E: 1, 0x9B: 1, 0xA0: 1, 0xA6: 1}
"""WALK_SLOWER, WALK_SLOW, WALK_NORMAL, JUMP_2, WALK_FAST, RIDE_WATER_CURRENT, WALK_FASTER, SLIDE, PLAYER_RUN,
PLAYER_RUN_SLOW, JUMP_SPECIAL, JUMP, WALK_SLOWEST, GLIDE, JUMP_SPECIAL_WITH_EFFECT."""
_WAYS = ((0, 1), (0, -1), (-1, 0), (1, 0))
MOVEMENT_STEP_END = 0xFE
MAX_MOVES = 64
_UNKNOWN_MOVES = range(0x6E, 0x98)
"""The affine walk, the Acro Bike's hops and the spins: no script here moves the player with them."""


def movement_of(bridge, moves: int) -> tuple[int, int]:
    """(dx, dy) of an ``applymovement`` list in the ROM (``step_end`` ends it)."""
    if not 0x08000000 <= moves < 0x0A000000:
        raise _Unwatchable("a movement not in the ROM")
    dx = dy = 0
    for a in bridge.read_range(moves, MAX_MOVES):
        if a == MOVEMENT_STEP_END:
            return dx, dy
        if a in _UNKNOWN_MOVES:
            break
        first = next((f for f in _STEPS if f <= a < f + 4), None)
        if first is not None:
            x, y = _WAYS[a - first]
            dx, dy = dx + x * _STEPS[first], dy + y * _STEPS[first]
    raise _Unwatchable("a movement of unknown length")


_WARPS = (0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0xD1)    # warp, warpsilent, warpdoor, warphole, warpteleport, warpspinenter
_LOCKS, _RELEASES = (0x69, 0x6A), (0x6B, 0x6C)
_STD_RELEASES = (2, 3)            # include/constants/script.h: MSGBOX_NPC, MSGBOX_SIGN (data/scripts/std_msgbox.inc)
MAX_STEPS_NOW = 6000
"""Commands walked over all paths by ``turns_back`` at most (the Vermilion sailor with the Rainbow Pass: about 900)."""


def _walk(bridge, script: int, reads: set[int], profile=None, now: _Now | None = None) -> None:
    # ``now`` (``turns_back``): the story's flags and vars have their values of the moment, a decision on anything else
    # goes both ways, and where each path leaves the player is told to ``now.end``.
    # A state: (pc, call stack, known vars, known flags, comparison result). Known vars and flags are the
    # ones the script set on this path (or read and found _OPAQUE); the comparison result is 0, 1, 2,
    # None (decided by a watched value or the player: both ways) or _OPAQUE.
    specials = profile.symbol("gSpecials") if profile is not None else None
    quest_log = profile.symbol("GetQuestLogState") | 1 if profile is not None else None   # a Thumb pointer
    left_of_sailor = None
    if now is not None and profile is not None and "IsPlayerLeftOfVermilionSailor" in profile.symbols:
        left_of_sailor = profile.symbol("IsPlayerLeftOfVermilionSailor") | 1
    limit = MAX_STEPS if now is None else MAX_STEPS_NOW
    todo = [(script, (), (), (), None, (0, 0, False, False, ()))]
    seen: set = set()
    steps = 0
    while todo:
        state = todo.pop()
        if state in seen:
            continue
        seen.add(state)
        pc, stack, var_items, flag_items, cmp, trace = state
        known_vars, known_flags = dict(var_items), dict(flag_items)
        while True:
            steps += 1
            if steps > limit or not 0x08000000 <= pc < 0x0A000000:
                raise _Unwatchable(f"steps or pc {pc:#x}")
            head = bridge.read_range(pc, 16)
            op = head[0]

            def u16(at: int) -> int:
                return struct.unpack_from("<H", head, at)[0]

            def value_of(v: int):
                """VarGet(v) as far as the walk knows: a number, None (a watched var) or _OPAQUE."""
                if v in known_vars:
                    return known_vars[v]
                if _is_story_var(v):
                    reads.add(v)
                    return None if now is None else now.value(v)
                if _is_temp_var(v) or _is_special_var(v):
                    return _OPAQUE
                return v                    # VarGet of a number that is no var is the number

            def branch(condition: int):
                """(taken, not taken) of a conditional jump on the comparison result."""
                if cmp is None or (now is not None and (cmp == _OPAQUE or condition >= len(_CONDITIONS))):
                    return True, True
                if cmp == _OPAQUE or condition >= len(_CONDITIONS):
                    raise _Unwatchable(f"decision on opaque at {pc:#x}")
                taken = bool(_CONDITIONS[condition][cmp])
                return taken, not taken

            def fork(dest: int, new_stack: tuple) -> None:
                todo.append((dest, new_stack, tuple(sorted(known_vars.items(), key=str)),
                             tuple(sorted(known_flags.items(), key=str)), cmp, trace))

            if now is not None:
                dx, dy, gone, locked, sets = trace
                if op in (OP_END, OP_ENDRAM) or (op in (OP_RETURN, OP_RETURNRAM) and not stack):
                    now.end(trace)
                    break
                if op in (OP_GOTOSTD, OP_GOTOSTD_IF, OP_GOTONATIVE, OP_GOTOPOSTBATTLE, OP_GOTOBEATEN, OP_TRAINERBATTLE):
                    raise _Unwatchable("a path ends in a battle or a standard script")
                if op in _WARPS:
                    gone = True
                elif op in _LOCKS:
                    locked = True
                elif op in _RELEASES or (op == OP_CALLSTD and head[1] in _STD_RELEASES):
                    locked = False
                elif op == OP_APPLYMOVEMENT:
                    who = u16(1)
                    if who >= VARS_START:
                        who = known_vars.get(who, _OPAQUE)
                    if who == LOCALID_PLAYER:
                        mx, my = movement_of(bridge, struct.unpack_from("<I", head, 3)[0])
                        dx, dy = dx + mx, dy + my
                elif op == OP_SETVAR and _is_story_var(u16(1)) and now.value(u16(1)) != u16(3):
                    sets = tuple(sorted({*sets, u16(1)}))
                elif op in (OP_ADDVAR, OP_SUBVAR, OP_COPYVAR, OP_SETORCOPYVAR) and _is_story_var(u16(1)):
                    sets = tuple(sorted({*sets, u16(1)}))
                elif op in (OP_SETFLAG, OP_CLEARFLAG) and _is_story_flag(u16(1)) \
                        and now.value(u16(1)) != (op == OP_SETFLAG):
                    sets = tuple(sorted({*sets, u16(1)}))
                trace = (dx, dy, gone, locked, sets)

            if op in (OP_END, OP_ENDRAM, OP_GOTOSTD, OP_GOTONATIVE, OP_GOTOPOSTBATTLE, OP_GOTOBEATEN):
                break                       # the path ends (a standard script, a native wait, the battle's own)
            if op in (OP_RETURN, OP_RETURNRAM):
                if not stack:
                    break
                pc, stack = stack[-1], stack[:-1]
                continue
            if op in (OP_GOTO, OP_CALL):
                dest = struct.unpack_from("<I", head, 1)[0]
                if op == OP_CALL:
                    stack = stack + (pc + 5,)
                pc = dest
                continue
            if op in (OP_GOTO_IF, OP_CALL_IF):
                dest = struct.unpack_from("<I", head, 2)[0]
                taken, not_taken = branch(head[1])
                if taken:
                    fork(dest, stack + (pc + 6,) if op == OP_CALL_IF else stack)
                if not not_taken:
                    break
                pc += 6
                continue
            if op == OP_GOTOSTD_IF:         # taken: the path ends in the standard script
                taken, not_taken = branch(head[1])
                if not not_taken:
                    break
                pc += 3
                continue
            if op in (OP_CALLSTD, OP_CALLSTD_IF):
                if op == OP_CALLSTD_IF:
                    branch(head[1])
                known_vars[VAR_RESULT] = None   # a box's YES or NO, whether an item fitted: no stop waits on it
                pc += 2 if op == OP_CALLSTD else 3
                continue
            if op == OP_SETVAR:
                known_vars[u16(1)] = u16(3)
                pc += 5
                continue
            if op in (OP_ADDVAR, OP_SUBVAR):
                v, n = u16(1), u16(3)
                old = value_of(v)
                known_vars[v] = (old + n if op == OP_ADDVAR else old - n) & 0xFFFF if isinstance(old, int) else old
                pc += 5
                continue
            if op in (OP_COPYVAR, OP_SETORCOPYVAR):
                dest, src = u16(1), u16(3)
                if op == OP_COPYVAR and not (VARS_START <= src or _is_special_var(src)):
                    raise _Unwatchable      # GetVarPointer of a number: not a script the walk knows
                known_vars[dest] = value_of(src)
                pc += 5
                continue
            if OP_CMP_LOCAL_FIRST <= op <= OP_CMP_LOCAL_LAST:
                cmp = _OPAQUE               # script bytes and RAM pointers: not flags or vars
                pc += _CMP_LOCAL_LENGTH[op]
                continue
            if op == OP_CMP_VAR_VALUE:
                a = value_of(u16(1))
                cmp = _OPAQUE if a == _OPAQUE else None if a is None else _compare(a, u16(3))
                pc += 5
                continue
            if op == OP_CMP_VAR_VAR:
                a, b = value_of(u16(1)), value_of(u16(3))
                cmp = _OPAQUE if _OPAQUE in (a, b) else None if a is None or b is None else _compare(a, b)
                pc += 5
                continue
            if op == OP_SPECIAL and quest_log is not None \
                    and bridge.read32(specials + 4 * u16(1)) == quest_log:
                known_vars[VAR_RESULT] = None if now is None else 0   # goto_if_questlog: a replay, never the player
                pc += 3
                continue
            if op in (OP_CALLNATIVE, OP_SPECIAL, OP_SPECIALVAR):
                for v in range(SPECIAL_VARS_START, SPECIAL_VARS_END + 1):
                    known_vars[v] = _OPAQUE
                if op == OP_SPECIALVAR:
                    known_vars[u16(1)] = _OPAQUE
                    if left_of_sailor is not None and bridge.read32(specials + 4 * u16(3)) == left_of_sailor:
                        known_vars[u16(1)] = int(now.tile[0] < SAILOR_X)     # asked of the tile the step ended on
                pc += {OP_CALLNATIVE: 5, OP_SPECIAL: 3, OP_SPECIALVAR: 5}[op]
                continue
            if op in (OP_SETFLAG, OP_CLEARFLAG):
                known_flags[u16(1)] = 1 if op == OP_SETFLAG else 0
                pc += 3
                continue
            if op in (OP_CHECKFLAG, OP_CHECKTRAINERFLAG):
                f = u16(1)
                if op == OP_CHECKTRAINERFLAG:
                    t = value_of(f)
                    if not isinstance(t, int):
                        raise _Unwatchable  # a trainer id held in a var
                    f = TRAINER_FLAGS_START + t
                if f in known_flags:
                    cmp = known_flags[f]
                elif _is_story_flag(f):
                    reads.add(f)
                    cmp = None if now is None else int(now.value(f))
                else:
                    cmp = _OPAQUE           # a temporary or special flag the script did not set
                pc += 3
                continue
            if op == OP_TRAINERBATTLE:
                pointers = _TRAINERBATTLE_POINTERS.get(head[1])
                if pointers is None:
                    raise _Unwatchable(f"trainerbattle type {head[1]}")
                trainer = u16(2)
                if _is_story_flag(TRAINER_FLAGS_START + trainer):
                    reads.add(TRAINER_FLAGS_START + trainer)
                known_vars[VAR_RESULT] = None   # won or lost: the player's battle, not the story
                pc += 6 + 4 * pointers
                continue
            if op == OP_CHECKCOINS:
                known_vars[u16(1)] = _OPAQUE
                pc += 3
                continue
            if op in _RESULT_OPAQUE:
                known_vars[VAR_RESULT] = _OPAQUE
                pc += _RESULT_OPAQUE[op]
                continue
            if op in _RESULT_CHOICE:
                known_vars[VAR_RESULT] = None
                if op == 0x42:              # getplayerxy: the two vars it names hold the player's tile
                    known_vars[u16(1)] = None if now is None else now.tile[0] + trace[0]
                    known_vars[u16(3)] = None if now is None else now.tile[1] + trace[1]
                pc += _RESULT_CHOICE[op]
                continue
            if op in _COMPARE_OPAQUE:
                cmp = _OPAQUE
                pc += _COMPARE_OPAQUE[op]
                continue
            if op in _PLAIN:
                pc += _PLAIN[op]
                continue
            raise _Unwatchable(f"opcode {op:#x} at {pc:#x}")   # vgoto and the like, or a command not listed here


@dataclass(frozen=True)
class StopWatch:
    """What decides a stop at one tile (``stop_watch``)."""
    triggers: tuple[tuple[int, int], ...]
    """(trigger var, value) of each coord event at the tile that runs a script: the step runs it while
    ``VarGet(var) == value``."""
    ids: frozenset[int]
    """The flags (below 0x4000) and vars (0x4000 and up) to watch: the triggers' vars and what the
    scripts read."""


def coord_events_at(bridge, header: int, tile: tuple[int, int]) -> list[tuple[int, int, int]]:
    """(trigger var, value, script) of each coord event of the map ``header`` at ``tile`` that runs a script
    when stepped on (a script and a trigger other than 0; ROM data)."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_COORD_COUNT)
    if not count:
        return []
    data = bridge.read_range(bridge.read32(events + EVENTS_COORDS), count * COORD_EVENT_SIZE)
    out = []
    for i in range(count):
        base = i * COORD_EVENT_SIZE
        x, y = struct.unpack_from("<HH", data, base)
        var, value = struct.unpack_from("<HH", data, base + COORD_EVENT_VAR)
        script = struct.unpack_from("<I", data, base + COORD_EVENT_SCRIPT)[0]
        if (x, y) == tuple(tile) and script and var:
            out.append((var, value & 0xFF, script))
    return out


def header_of(bridge, profile, key: str) -> int:
    """The ROM address of map ``key``'s (``G.N``) header (``gMapGroups[group][num]``)."""
    group, num = (int(v) for v in key.split("."))
    table = bridge.read32(profile.symbol("gMapGroups") + 4 * group)
    return bridge.read32(table + 4 * num)


_CACHE: dict[tuple[int, str, tuple[int, int]], StopWatch | None] = {}


def stop_watch(bridge, profile, key: str, tile: tuple[int, int]) -> StopWatch | None:
    """What decides a stop at ``tile`` of map ``key`` (module docstring), or None: no coord event with a
    script there, or one whose script decides on something else. Cached per ROM, map and tile."""
    ck = (id(profile), key, tuple(tile))
    if ck not in _CACHE:
        events = coord_events_at(bridge, header_of(bridge, profile, key), tile)
        watch = None
        if events and all(not _is_temp_var(var) and not _is_special_var(var) for var, _, _ in events):
            ids: set[int] = set()
            for var, _, script in events:
                reads = script_reads(bridge, script, profile)
                if reads is None:
                    ids = None
                    break
                ids.add(var)
                ids |= reads
            if ids is not None:
                watch = StopWatch(tuple((var, value) for var, value, _ in events), frozenset(ids))
        _CACHE[ck] = watch
    return _CACHE[ck]


_TURNS_BACK: dict[tuple[int, str, tuple[int, int]], list[tuple[dict[int, int], frozenset[tuple[int, int]] | None]]] = {}
_EVENTS: dict[tuple[int, str, tuple[int, int]], list[tuple[int, int, int]]] = {}
MAX_TURNS_BACK = 8
"""Sets of values kept per tile by ``turns_back``."""


def turns_back(bridge, profile, key: str, tile: tuple[int, int], value) -> frozenset[tuple[int, int]] | None:
    """The tiles the script at ``tile`` of map ``key`` moves the player to, when with the flags and vars as they are
    now (``value``: ``Values.get``) every step onto it is turned back ("A stop that turns everybody back now"), else
    None: also when no coord event there fires now. Kept per tile and values of what it read."""
    tile = (int(tile[0]), int(tile[1]))
    ck = (id(profile), key, tile)
    if ck not in _EVENTS:
        _EVENTS[ck] = coord_events_at(bridge, header_of(bridge, profile, key), tile)
    event = next(((var, script) for var, n, script in _EVENTS[ck] if not _is_temp_var(var) and not _is_special_var(var) and value(var) == n), None)
    if event is None:
        return None
    kept = _TURNS_BACK.setdefault(ck, [])
    for values, found in kept:
        if all(value(i) == v for i, v in values.items()):
            return found
    reads: set[int] = {event[0]}
    now = _Now(value, tile)
    try:
        _walk(bridge, event[1], reads, profile, now)
        found = frozenset(now.to) if now.to and now.sets.isdisjoint(reads) else None
    except _Unwatchable:
        found = None
    kept.append(({i: value(i) for i in reads}, found))
    del kept[:-MAX_TURNS_BACK]
    return found


class StopReader:
    """What ``Explorer.update`` asks of the game about the stops it holds: called, what decides one (``stop_watch``,
    WP7.54: its values now and whether its event fires, or None); ``closed``, where one puts everybody back who steps
    onto it, or None (``turns_back``, WP7.83). ``reader`` (a save-block reader) is read once, at the first question."""

    def __init__(self, bridge, profile, reader):
        self.bridge, self.profile, self.values = bridge, profile, Values(reader)

    def __call__(self, key: str, tile: tuple[int, int]) -> tuple[dict[int, int], bool] | None:
        w = stop_watch(self.bridge, self.profile, key, tile)
        return None if w is None else self.values.of(w)

    def closed(self, key: str, tile: tuple[int, int]) -> frozenset[tuple[int, int]] | None:
        return turns_back(self.bridge, self.profile, key, tile, self.values.get)


class Values:
    """The save block's flags and vars, read once (through the save-block pointer, at the reading that
    asks) for the stops of every map."""

    def __init__(self, reader):
        self.reader = reader
        self._flags: bytes | None = None
        self._vars: bytes | None = None

    def get(self, ident: int) -> int:
        if ident < SPECIAL_FLAGS_START:
            if self._flags is None:
                self._flags = self.reader.flags_bytes()
            return self._flags[ident >> 3] >> (ident & 7) & 1
        if self._vars is None:
            self._vars = self.reader.vars_bytes()
        i = (ident - VARS_START) * 2
        return self._vars[i] | self._vars[i + 1] << 8

    def of(self, watch: StopWatch) -> tuple[dict[int, int], bool]:
        """(the watched values by id, whether a trigger at the tile fires now)."""
        values = {i: self.get(i) for i in sorted(watch.ids)}
        return values, any(values[var] == value for var, value in watch.triggers)


# --- who speaks at a stop (WP7.57) -------------------------------------------------------------

LOCALID_PLAYER = 0xFF             # include/constants/event_objects.h: LOCALID_PLAYER
LOCALID_CAMERA = 0x7F             # include/constants/event_objects.h: LOCALID_CAMERA
OP_LOADWORD, OP_MESSAGE, OP_APPLYMOVEMENT = 0x0F, 0x67, 0x4F
# include/constants/event_object_movement.h: MOVEMENT_ACTION_FACE_DOWN .. FACE_RIGHT_FAST (0x00..0x07) and
# MOVEMENT_ACTION_WALK_IN_PLACE_SLOW_DOWN .. WALK_IN_PLACE_FASTER_RIGHT (0x21..0x30), each down, up, left, right.
_TURNS = ("down", "up", "left", "right")
_SPEAKER_SKIP = {OP_CHECKFLAG: 3, OP_CMP_VAR_VALUE: 5, OP_CMP_VAR_VAR: 5, OP_ADDVAR: 5, OP_SUBVAR: 5,
                 OP_COPYVAR: 5, OP_SETORCOPYVAR: 5}
"""Commands the walk to a stop's first message steps over besides ``_PLAIN`` (``switch`` is a ``copyvar``)."""
SPEAKER_STEPS = 40
"""Commands walked from a coord event's script to its first message at most."""


@dataclass(frozen=True)
class StopSpeaker:
    """Who the scene of a stop turns to before its first message (``stop_speaker``)."""
    local_id: int | None
    """The object the script moves or turns before the message (Route 23's badge guards walk in place
    toward the player; Oak in his lab faces down), or None."""
    faces: str | None
    """Else the way the script turns the player before it ("right": the Saffron gates' guards), or None."""


_SPEAKERS: dict[int, StopSpeaker | None] = {}


def stop_speaker(bridge, profile, key: str, tile: tuple[int, int], value=None) -> StopSpeaker | None:
    """Who the coord event at ``tile`` of map ``key`` turns to before its first message (ROM data): an object it
    moves (its local id, also one held in a var the script set), else the way it turns the player. ``value``:
    a var's value now (``Values.get``), to keep only the events that fire now (Oak's lab has two at each tile of
    its door row, one per scene); without it, all of them. None when there is no such event, the events kept
    disagree, the script prints before it turns anyone, or the walk meets a call, an end or a command not known
    here first. The script is followed through ``goto``; a conditional jump ends the walk with what was found by
    then (the scene has turned to its speaker before it decides what to say). Cached per script."""
    events = coord_events_at(bridge, header_of(bridge, profile, key), tile)
    if value is not None:
        events = [e for e in events if value(e[0]) == e[1]]
    found = set()
    for _, _, script in events:
        if script not in _SPEAKERS:
            _SPEAKERS[script] = _speaker_of(bridge, script)
        found.add(_SPEAKERS[script])
    return found.pop() if len(found) == 1 else None


def _speaker_of(bridge, script: int) -> StopSpeaker | None:
    return _speaker_walk(bridge, script)[0]


def _speaker_walk(bridge, script: int) -> tuple[StopSpeaker | None, int | None]:
    """(who the script turns to before its first message, the address of that message's command); the address is
    None when the walk did not reach a message."""
    pc, known = script, {}
    obj: int | None = None
    faces: str | None = None
    for _ in range(SPEAKER_STEPS):
        if not 0x08000000 <= pc < 0x0A000000:
            return None, None
        head = bridge.read_range(pc, 8)
        op = head[0]
        if op == OP_GOTO:
            pc = struct.unpack_from("<I", head, 1)[0]
            continue
        if op in (OP_LOADWORD, OP_MESSAGE):        # msgbox is loadword 0, text; callstd
            break
        if op in (OP_GOTO_IF, OP_CALL_IF):
            pc = None
            break
        if op == OP_SETVAR:
            var, value = struct.unpack_from("<HH", head, 1)
            known[var] = value
            pc += 5
            continue
        if op == OP_APPLYMOVEMENT:
            who, moves = struct.unpack_from("<HI", head, 1)
            if who >= VARS_START:
                who = known.get(who, -1)
            if who == LOCALID_PLAYER:
                first = bridge.read8(moves) if 0x08000000 <= moves < 0x0A000000 else 0xFE
                if first <= 0x07:
                    faces = _TURNS[first & 3]
                elif 0x21 <= first <= 0x30:
                    faces = _TURNS[(first - 0x21) & 3]
            elif 0 < who < LOCALID_CAMERA:
                obj = who
            pc += 7
            continue
        if op in _PLAIN or op in _SPEAKER_SKIP:
            pc += _PLAIN.get(op) or _SPEAKER_SKIP[op]
            continue
        return None, None
    else:
        return None, None
    if obj is None and faces is None:
        return None, pc
    return StopSpeaker(obj, None if obj is not None else faces), pc


# --- who speaks in a map's scene (the app's first game, item 1) ------------------------------------

MAP_HEADER_SCRIPTS = 0x08          # struct MapHeader: const u8 *mapScripts, (u8 tag, u32 pointer) pairs ended by tag 0
MAP_SCRIPT_ON_FRAME_TABLE = 2      # include/constants/map_scripts.h
ON_FRAME_ENTRY = 8                 # map_script_2: u16 var, u16 value, u32 script (src/script.c, MapHeaderCheckScriptTable)
SCRIPT_CTX_DEPTH, SCRIPT_CTX_PTR, SCRIPT_CTX_STACK = 0x00, 0x08, 0x0C   # struct ScriptContext (include/script.h)
SCRIPT_STACK_SIZE = 20
MESSAGE_REACH = 16
"""The running script stands at most this many bytes past a scene's first message command while that message is
shown: msgbox is loadword (6 bytes) then callstd (2), which keeps the address after it on the script's stack."""


def on_frame_scripts(bridge, header: int) -> list[int]:
    """The scripts of the ON_FRAME table of the map whose header is at ``header`` (ROM data), whatever their vars."""
    scripts = bridge.read32(header + MAP_HEADER_SCRIPTS)
    if not 0x08000000 <= scripts < 0x0A000000:
        return []
    table = 0
    for i in range(16):
        tag = bridge.read8(scripts + 5 * i)
        if tag == 0:
            return []
        if tag == MAP_SCRIPT_ON_FRAME_TABLE:
            table = struct.unpack("<I", bridge.read_range(scripts + 5 * i + 1, 4))[0]
            break
    out = []
    for i in range(32 if 0x08000000 <= table < 0x0A000000 else 0):
        var, _, script = struct.unpack("<HHI", bridge.read_range(table + ON_FRAME_ENTRY * i, 8))
        if var == 0:
            break
        out.append(script)
    return out


def scene_speaker(bridge, profile) -> StopSpeaker | None:
    """Who the current map's ON_FRAME scene that shows its first message now turned to before it (the app's first
    game, item 1: the Viridian Mart clerk walks in place toward the player, then "Hey! You came from PALLET TOWN?",
    and stayed "not talked to yet" for 90 turns): an object it moved, else the way it turned the player, as
    ``stop_speaker`` reads a coord event's scene. None when no ON_FRAME script of the map is at its first message now
    (the running script, ``sGlobalScriptContext``, and its return addresses: none lies just past that message's
    command), or the scene turns nobody before it. Read-only."""
    header = profile.symbol("gMapHeader")
    scripts = on_frame_scripts(bridge, header)
    if not scripts:
        return None
    ctx = profile.symbol("sGlobalScriptContext")
    depth = min(bridge.read8(ctx + SCRIPT_CTX_DEPTH), SCRIPT_STACK_SIZE)
    at = [bridge.read32(ctx + SCRIPT_CTX_PTR)] + [bridge.read32(ctx + SCRIPT_CTX_STACK + 4 * i) for i in range(depth)]
    for script in scripts:
        if script not in _SCENES:
            _SCENES[script] = _speaker_walk(bridge, script)
        said, msg = _SCENES[script]
        if said is not None and msg is not None and any(msg < a <= msg + MESSAGE_REACH for a in at):
            return said
    return None


_SCENES: dict[int, tuple[StopSpeaker | None, int | None]] = {}
