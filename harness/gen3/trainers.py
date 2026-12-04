"""Which map objects are trainers, and the names the game gives them in battle (WP7.44).

A trainer is an object whose script battles: it runs a ``trainerbattle`` command (any variant). Until
WP7.44 only a script whose first command was ``trainerbattle`` counted (WP7.9), so every gym leader
was missed: ``PewterCity_Gym_EventScript_Brock`` starts with ``famechecker`` (three commands) and
battles only in its second statement, and in the Haiku and Gemma games of Dec 3, 2026 the beaten Brock
was "young man (6,5)" while both models looked for Brock.

``script_trainer`` walks a script's first commands the way the script engine would on its main path
(``ScriptContext`` in src/script.c, command table data/script_cmd_table.inc, encodings in
asm/macros/event.inc): it follows ``goto`` and ``call`` (and returns from a call), steps over
conditional jumps and calls without taking them (the main path of an object's script is the one with
no condition met), and stops at ``end``, at a command it does not know the length of, or after
``MAX_COMMANDS`` commands or ``MAX_JUMPS`` jumps. The trainer id is the ``trainerbattle`` command's,
two bytes in (``GetTrainerFlagFromScriptPointer`` in src/battle_setup.c reads it there). Over the
maps from Pallet Town to Cerulean City this adds Brock (``famechecker`` first), Misty, Giovanni in the
Viridian Gym, the Cerulean City Rocket grunt and Mt. Moon's super nerd Miguel (``lock``,
``faceplayer``, checks, then a ``call`` to the battle), and the Nugget Bridge Rocket on Route 24 (a
message, an item check and the Nugget first); further on, the other five gym leaders and Giovanni in
the Rocket Hideout. Every other object keeps its WP7.9 classification. Checked against pret's sources
when written: over every object of all maps, the walk finds the same trainer as pret's main path.

``trainer_name`` builds the name the way the battle text does (``B_TXT_TRAINER1_CLASS`` and
``B_TXT_TRAINER1_NAME`` in src/battle_message.c: "LEADER BROCK would like to battle!"): the class name
from ``gTrainerClassNames`` and the trainer's own name from ``gTrainers``, except for the rival's
classes, whose name is the rival's name in the save block. Nothing else gives a name: not the sprite,
not pret's constant names."""
from __future__ import annotations

import struct

from harness.gen3.text import decode

# asm/macros/event.inc: the script commands, by opcode, whose encoding has a fixed length (opcode
# byte included) and that neither jump nor end the script. Each is .byte opcode then its arguments.
_FIXED = {
    0x00: 1,   # nop
    0x01: 1,   # nop1
    0x09: 2,   # callstd function (msgbox: loadword then callstd; the standard script returns)
    0x0B: 3,   # callstd_if condition, function
    0x0E: 2,   # setmysteryeventstatus
    0x0F: 6,   # loadword destination(u8), value(u32)
    0x10: 3,   # loadbyte destination, value
    0x11: 6,   # setptr value, ptr
    0x12: 6,   # loadbytefromptr destination, source
    0x13: 6,   # setptrbyte source, destination
    0x14: 3,   # copylocal destination, source
    0x15: 9,   # copybyte destination, source
    0x16: 5,   # setvar destination, value
    0x17: 5,   # addvar
    0x18: 5,   # subvar
    0x19: 5,   # copyvar
    0x1A: 5,   # setorcopyvar
    0x1B: 3,   # compare_local_to_local
    0x1C: 3,   # compare_local_to_value
    0x1D: 6,   # compare_local_to_ptr
    0x1E: 6,   # compare_ptr_to_local
    0x1F: 6,   # compare_ptr_to_value
    0x20: 9,   # compare_ptr_to_ptr
    0x21: 5,   # compare_var_to_value
    0x22: 5,   # compare_var_to_var
    0x23: 5,   # callnative
    0x25: 3,   # special function (famechecker: setvar, setvar, special)
    0x26: 5,   # specialvar output, function
    0x28: 3,   # delay
    0x29: 3,   # setflag
    0x2A: 3,   # clearflag
    0x2B: 3,   # checkflag
    0x2F: 3,   # playse
    0x30: 1,   # waitse
    0x31: 3,   # playfanfare
    0x32: 1,   # waitfanfare
    0x33: 4,   # playbgm song(u16), save(u8)
    0x34: 3,   # savebgm
    0x35: 1,   # fadedefaultbgm
    0x36: 3,   # fadenewbgm
    0x37: 2,   # fadeoutbgm
    0x38: 2,   # fadeinbgm
    0x42: 5,   # getplayerxy
    0x43: 1,   # getpartysize
    0x44: 5,   # additem item, quantity (giveitem_msg: additem, then msgreceiveditem)
    0x46: 5,   # checkitemspace item, quantity
    0x47: 5,   # checkitem
    0x4F: 7,   # applymovement localId(u16), movements(u32)
    0x51: 3,   # waitmovement localId(u16)
    0x53: 3,   # removeobject localId(u16)
    0x55: 3,   # addobject localId(u16)
    0x5A: 1,   # faceplayer
    0x5B: 4,   # turnobject localId(u16), direction(u8)
    0x60: 3,   # checktrainerflag trainer (goto_if_defeated: checktrainerflag then goto_if)
    0x66: 1,   # waitmessage
    0x67: 5,   # message text
    0x68: 1,   # closemessage
    0x69: 1,   # lockall
    0x6A: 1,   # lock
    0x6D: 1,   # waitbuttonpress
    0x8F: 3,   # random
    0xA0: 1,   # checkplayergender
    0xA1: 5,   # playmoncry
    0xC5: 1,   # waitmoncry
    0xC7: 2,   # textcolor color
}
CMD_END = 0x02          # end
CMD_RETURN = 0x03       # return
CMD_CALL = 0x04         # call destination(u32)
CMD_GOTO = 0x05         # goto destination(u32)
CMD_GOTO_IF = 0x06      # goto_if condition(u8), destination(u32): stepped over, not taken
CMD_CALL_IF = 0x07      # call_if condition(u8), destination(u32): stepped over, not taken
_COND_LENGTH = 6
CMD_TRAINERBATTLE = 0x5C  # trainerbattle type(u8), trainer(u16), local_id(u16), ...
TRAINER_ID_AT = 2         # the trainer id's offset in the command (GetTrainerFlagFromScriptPointer)

MAX_COMMANDS = 24
"""Commands read along one script's path at most (Miguel's battle is the 13th)."""
MAX_JUMPS = 4
"""``goto`` and ``call`` followed at most."""
_HEAD = 16
"""Bytes read at a time: the longest command the walk steps over is 9."""

# struct Trainer (include/battle.h), 0x28 bytes: u8 trainerClass at 0x01, u8 trainerName[12] at 0x04
TRAINER_SIZE = 0x28
TRAINER_CLASS = 0x01
TRAINER_NAME = 0x04
TRAINER_NAME_LENGTH = 12
CLASS_NAME_LENGTH = 13      # const u8 gTrainerClassNames[][13]
TRAINERS_COUNT = 743        # gTrainers' size in the sym file (0x7418) over TRAINER_SIZE
# include/constants/trainers.h: the classes whose battle name is the rival's (B_TXT_TRAINER1_NAME)
TRAINER_CLASS_RIVAL_EARLY = 81
TRAINER_CLASS_RIVAL_LATE = 89
TRAINER_CLASS_CHAMPION = 90
_RIVAL_CLASSES = frozenset({TRAINER_CLASS_RIVAL_EARLY, TRAINER_CLASS_RIVAL_LATE, TRAINER_CLASS_CHAMPION})


def script_trainer(bridge, script: int) -> int | None:
    """The trainer id a script battles on its main path within its first commands (module docstring),
    or None. ``script`` is the ROM address of an object's script. Reads the ROM only."""
    pc, stack, jumps = script, [], 0
    for _ in range(MAX_COMMANDS):
        if not 0x08000000 <= pc < 0x0A000000:
            return None
        head = bridge.read_range(pc, _HEAD)
        op = head[0]
        if op == CMD_TRAINERBATTLE:
            return struct.unpack_from("<H", head, TRAINER_ID_AT)[0]
        if op in (CMD_GOTO, CMD_CALL):
            jumps += 1
            if jumps > MAX_JUMPS:
                return None
            if op == CMD_CALL:
                stack.append(pc + 5)
            pc = struct.unpack_from("<I", head, 1)[0]
        elif op == CMD_RETURN:
            if not stack:
                return None
            pc = stack.pop()
        elif op in (CMD_GOTO_IF, CMD_CALL_IF):
            pc += _COND_LENGTH
        elif op in _FIXED:
            pc += _FIXED[op]
        else:                   # end, or a command whose length is not known here
            return None
    return None


_CLASS_CACHE: dict[int, tuple[int, str, str]] = {}


def _trainer_row(bridge, profile, trainer: int) -> tuple[int, str, str]:
    """(class, class name, trainer name) of a trainer id, from the ROM (cached)."""
    row = _CLASS_CACHE.get(trainer)
    if row is None:
        data = bridge.read_range(profile.symbol("gTrainers") + trainer * TRAINER_SIZE, TRAINER_SIZE)
        klass = data[TRAINER_CLASS]
        raw = bridge.read_range(profile.symbol("gTrainerClassNames") + klass * CLASS_NAME_LENGTH, CLASS_NAME_LENGTH)
        row = _CLASS_CACHE[trainer] = (klass, _plain(decode(raw)),
                                       _plain(decode(data[TRAINER_NAME:TRAINER_NAME + TRAINER_NAME_LENGTH])))
    return row


def _plain(text: str) -> str:
    """The glyphs the screen shows as PKMN written as such ("PKMN TRAINER", "PKMN PROF.")."""
    return " ".join(text.replace("[PK][MN]", "PKMN").split())


def trainer_name(bridge, profile, trainer: int, rival_name: str | None = None) -> str | None:
    """``LEADER BROCK``: the trainer's class name and name as the battle text writes them (module
    docstring); a rival's name is ``rival_name`` (``SaveBlock1.rivalName``). None for an id out of the
    table, or a rival with no name given. Reads the ROM only."""
    if not 0 < trainer < TRAINERS_COUNT:
        return None
    klass, class_name, name = _trainer_row(bridge, profile, trainer)
    if klass in _RIVAL_CLASSES:
        name = rival_name or ""
    name = " ".join(f"{class_name} {name}".split())
    return name or None
