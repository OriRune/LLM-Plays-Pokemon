"""Info cards for a person looking at the game (WP8.36, "look around" without a press).

``build_cards`` turns one facts reading (``facts.read_facts``) and a little ROM data into plain cards for the web
display and console: the party in full (moves with PP, type, power and accuracy; ability, nature, held item,
stats, experience), the bag by pocket with quantities and the game's own description of each item, the trainer
(money, badges, Pokédex counts, play time) and, when the adapter passes one, the place's explored summary. A card
is ``{"key", "title", "groups": [{"title", "lines": [str, ...]}]}``; nothing here decides how it looks.

The cards are for the people watching only: the model never sees them (they are not in any ``Observation``), and
building them reads RAM and ROM only, never steps the emulator (the adapter builds them on a throwaway copy of its
own memories, so a card request changes nothing).

ROM data read here, from pret ``pokefirered``:

- ``gItems`` (``struct Item``, ``include/item.h``; 44 bytes per entry in the ROM): ``const u8 *description`` at
  0x14 (the offsets ``mode.py`` uses for the bag's own description line, WP2.19).
- ``gBattleMoves`` (``struct BattleMove``, ``include/pokemon.h``; 12 bytes per entry in the ROM): ``u8 effect``,
  ``u8 power`` (+1), ``u8 type`` (+2), ``u8 accuracy`` (+3).
"""
from __future__ import annotations

from typing import Any

from harness.gen3 import text as gtext
from harness.gen3.facts import BADGE_NAMES, Facts
from harness.gen3.mode import BATTLE_MOVE_COUNT, BATTLE_MOVE_SIZE, BATTLE_MOVE_TYPE, ITEM_DESCRIPTION, ITEM_SIZE
from harness.gen3.party import STATE_EMPTY, STATE_OK, battler_line, opponent_line

BATTLE_MOVE_POWER = 0x01      # struct BattleMove: u8 power
BATTLE_MOVE_ACCURACY = 0x03   # struct BattleMove: u8 accuracy
DESCRIPTION_READ = 160        # bytes read for one description (the longest FireRed item text is ~110)
STAT_WORDS = (("attack", "Attack"), ("defense", "Defense"), ("sp_attack", "Sp. Atk"), ("sp_defense", "Sp. Def"),
              ("speed", "Speed"))


def _rom_string(bridge, ptr: int, limit: int = DESCRIPTION_READ) -> str:
    """The EOS-terminated game string at ``ptr`` on one line, "" when it cannot be read."""
    if not 0x08000000 <= ptr < 0x0A000000:
        return ""
    try:
        raw = bridge.read_range(ptr, limit)
    except ValueError:
        return ""
    end = raw.find(bytes([gtext.EOS]))
    if end < 0:
        return ""
    try:
        return " ".join(gtext.decode(raw[:end + 1]).split())
    except Exception:  # noqa: BLE001 - a card line is never worth a failure
        return ""


def item_description(bridge, profile, item_id: int) -> str:
    """``gItems[item_id].description`` on one line ("" when unknown)."""
    if item_id not in getattr(profile, "item_rom_names", {item_id: None}):
        return ""
    entry = profile.symbol("gItems") + ITEM_SIZE * item_id
    return _rom_string(bridge, bridge.read32(entry + ITEM_DESCRIPTION))


def move_details(bridge, profile, move_id: int) -> str:
    """``TYPE, power P, accuracy A%`` of a move from ``gBattleMoves`` ("" for an unknown id). Power and
    accuracy 0 are left out (status moves; moves that never miss)."""
    if not 0 < move_id < BATTLE_MOVE_COUNT:
        return ""
    entry = profile.symbol("gBattleMoves") + BATTLE_MOVE_SIZE * move_id
    power = bridge.read8(entry + BATTLE_MOVE_POWER)
    kind = bridge.read8(entry + BATTLE_MOVE_TYPE)
    accuracy = bridge.read8(entry + BATTLE_MOVE_ACCURACY)
    try:
        words = [profile.type_name(kind)]
    except Exception:  # noqa: BLE001
        words = []
    if power > 1:
        words.append(f"power {power}")
    if accuracy:
        words.append(f"accuracy {accuracy}%")
    return ", ".join(w for w in words if w)


def _mon_group(bridge, profile, mon) -> dict[str, Any]:
    if mon.state != STATE_OK:
        why = {"bad_checksum": "could not be read this frame", "bad_egg": "a bad egg"}.get(mon.state, mon.state)
        return {"title": f"Slot {mon.slot + 1}", "lines": [f"({why})"]}
    if mon.is_egg:                      # the game's summary shows nothing of what is inside (WP2.30)
        return {"title": "Egg", "lines": ["Held item: " + (mon.held_item or "none")]}
    name = mon.nickname or mon.species or "?"
    title = f"{name} Lv {mon.level}" if (mon.species or "").casefold() == name.casefold() else \
        f"{name} ({mon.species}) Lv {mon.level}"
    lines = [f"HP {mon.hp}/{mon.max_hp}" + (" (fainted)" if mon.hp == 0 else ""),
             "Status: " + (", ".join(mon.status_names) if mon.status_names else "none")]
    if mon.types:
        lines.append("Type: " + "/".join(mon.types))
    for move in mon.moves:
        pp = f"{move.pp}/{move.max_pp}" if move.max_pp is not None else str(move.pp)
        about = move_details(bridge, profile, move.id)
        lines.append(f"Move: {move.name}, PP {pp}" + (f" ({about})" if about else ""))
    lines.append(f"Ability: {mon.ability or '?'}")
    lines.append(f"Nature: {mon.nature or '?'}")
    lines.append(f"Held item: {mon.held_item or 'none'}")
    stats = mon.stats or {}
    if stats:
        lines.append(", ".join(f"{word} {stats[key]}" for key, word in STAT_WORDS if key in stats))
    if mon.experience is not None:
        lines.append(f"Experience: {mon.experience:,}")
    if mon.friendship is not None:
        lines.append(f"Friendship: {mon.friendship}")
    if mon.ot_name:
        lines.append(f"Trainer: {mon.ot_name} (ID {mon.trainer_id:05d})" if mon.trainer_id is not None else f"Trainer: {mon.ot_name}")
    return {"title": title, "lines": lines}


def party_card(bridge, profile, facts: Facts) -> dict[str, Any]:
    groups = [_mon_group(bridge, profile, mon) for mon in facts.party if mon.state != STATE_EMPTY]
    if facts.battle is not None:
        lines = [battler_line(b) for b in facts.battle.battlers if b.side == "player" and not b.absent]
        lines += [opponent_line(b) for b in facts.battle.opponents if not b.absent]
        groups.insert(0, {"title": "In battle now", "lines": lines})
    return {"key": "party", "title": f"Party ({sum(1 for m in facts.party if m.state != STATE_EMPTY)})",
            "groups": groups or [{"title": None, "lines": ["No Pokémon yet."]}]}


def bag_card(bridge, profile, facts: Facts) -> dict[str, Any]:
    s = facts.snapshot
    groups = []
    for pocket, stacks in s.bag.items():
        lines = []
        for st in stacks:
            about = item_description(bridge, profile, st.item_id)
            amount = "" if pocket == "Key Items" and st.quantity == 1 else f" x{st.quantity}"
            lines.append(f"{st.name}{amount}" + (f": {about}" if about else ""))
        groups.append({"title": f"{pocket} ({len(stacks)})", "lines": lines or ["(empty)"]})
    if s.pc_items:
        groups.append({"title": f"PC item storage ({len(s.pc_items)})",
                       "lines": [f"{st.name} x{st.quantity}" for st in s.pc_items]})
    return {"key": "bag", "title": "Bag", "groups": groups}


def trainer_card(facts: Facts) -> dict[str, Any]:
    s = facts.snapshot
    have = [f"{name} Badge" for name, got in zip(BADGE_NAMES, s.badges) if got]
    lines = [f"Name: {s.player_name or '?'}", f"Rival: {s.rival_name or '?'}", f"Money: ¥{s.money:,}",
             f"Badges: {s.badge_count} of {len(BADGE_NAMES)}" + (f" ({', '.join(have)})" if have else ""),
             ("Pokédex: " + (f"{s.dex_owned} caught, {s.dex_seen} seen" if s.story.has_pokedex else "not received yet")),
             f"Play time: {s.play_time.hours}:{s.play_time.minutes:02d}"]
    if s.coins:
        lines.append(f"Coins: {s.coins:,}")
    return {"key": "trainer", "title": "Trainer", "groups": [{"title": None, "lines": lines}]}


def place_card(facts: Facts, explored: str | None) -> dict[str, Any]:
    s = facts.snapshot
    lines = [f"{facts.place}, at ({s.x},{s.y}) facing {s.facing}"]
    groups = [{"title": None, "lines": lines}]
    if explored:
        groups.append({"title": "What the exploration memory holds", "lines": explored.splitlines()})
    return {"key": "place", "title": "Place", "groups": groups}


def build_cards(bridge, profile, facts: Facts, explored: str | None = None) -> list[dict[str, Any]]:
    """The cards for this reading (see the module docstring); before the game world exists (the new-game
    intro), only the place."""
    if facts.data.get("intro"):
        return [{"key": "place", "title": "Place", "groups": [{"title": None, "lines": [facts.location]}]}]
    return [party_card(bridge, profile, facts), bag_card(bridge, profile, facts), trainer_card(facts),
            place_card(facts, explored)]
