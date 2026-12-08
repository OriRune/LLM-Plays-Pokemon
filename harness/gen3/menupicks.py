"""Which menu entry an act's presses chose, and the menu a prompt decides at (WP8.54, the ``said_vs_pressed``
switch; the matching of the model's words is the core's, ``harness.core.said_pressed``).

Why. In the Qwen 4 game of Dec 6, 2026 (``runs/20261206-190256_*``, the Magnemite battle T7801 to 7811) the
reasoning said Water Gun five times while the buttons chose Bubble (T7801, 7808, 7810: the cursor moved down a
2x2 grid) or Tackle (T7806, 7809, 7811: UP from Bubble), and the result said only "chose TACKLE"; about a
quarter of the moves picked with buttons in that game differed from the one the reasoning named (Claude's
round-2 count, 43 of about 170).

Only the battle's move list is covered: its entries are move names, which a reasoning names in a way that can
be matched; the action menu's FIGHT, BAG and RUN are common words. ``picks(records)`` gives, for every A the act
pressed on the move list (a button or a choose; auto-advance presses are never on it), ``{"kind": "move",
"labels", "chosen", "who"}``: the list's entries and the one under the cursor as the screen showed them, and the
personality of the Pokémon whose moves they are. ``menu_now(data)`` gives the same for a prompt whose screen
decides a move (the action menu, where FIGHT then a move is chosen in one reply, and the move list), from the
facts data: the active Pokémon's moves, the move list's entries as shown when it is open. Pure.
"""
from __future__ import annotations

from typing import Any, Iterable

MOVE_KIND = "move"
MOVE_SCREENS = frozenset({"battle_action_menu", "battle_move_menu"})
"""The screens at which a move is decided: FIGHT and a move in one reply, or a move on the open list."""


def move_labels(text: str | None) -> list[str]:
    """The entries of the move list's text (the grid of ``mode.grid``: "  TACKLE    WATER GUN" / "> BUBBLE ..."),
    "-" (an empty slot) left out; the lines after it (PP, TYPE, "Switch which?") are not entries."""
    out: list[str] = []
    for line in (text or "").split("\n"):
        if not (line.startswith("  ") or line.startswith("> ")):
            break
        for cell in line.replace("> ", "  ").split("  "):
            cell = cell.strip()
            if cell and cell != "-":
                out.append(cell)
    return out


def _cursor(text: str | None) -> str | None:
    for line in (text or "").split("\n"):
        if line.startswith("> "):
            at = 0
        elif line.startswith("  ") and "  > " in line:
            at = line.index("  > ") + 2
        else:
            continue
        return line[at + 2:].split("  ")[0].strip() or None
    return None


def active(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """The player's Pokémon in battle (position 0) from the facts data, or None."""
    for b in ((data or {}).get("battle") or {}).get("battlers") or ():
        if isinstance(b, dict) and b.get("side") == "player" and not b.get("absent") and b.get("position", 0) == 0:
            return b
    return None


def picks(records: Iterable[Any]) -> list[dict[str, Any]]:
    """The move-list picks of an act's press records (``actions.PressRecord``), in order."""
    out = []
    for r in records:
        button = getattr(getattr(r, "button", None), "value", getattr(r, "button", None))
        before = getattr(r, "before", None)
        if button != "A" or before is None or getattr(r, "auto", False):
            continue
        ms = getattr(before, "mode_state", None)
        if ms is None or ms.detail != "battle_move_menu":
            continue
        chosen = _cursor(ms.text)
        labels = move_labels(ms.text)
        if not chosen or chosen == "-" or not labels:
            continue
        mon = active(getattr(before, "data", None))
        out.append({"kind": MOVE_KIND, "labels": labels, "chosen": chosen,
                    "who": mon.get("personality") if mon else None, "by": "choose" if r.choose is not None else "button"})
    return out


def menu_now(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """The move decision a prompt's screen holds, or None: ``{"kind", "labels", "who", "screen"}``."""
    data = data or {}
    if data.get("mode") != "battle" or data.get("mode_detail") not in MOVE_SCREENS:
        return None
    mon = active(data)
    if data.get("mode_detail") == "battle_move_menu":
        labels = move_labels(data.get("mode_text"))
    else:
        labels = [str(m.get("name")).upper() for m in (mon or {}).get("moves") or () if isinstance(m, dict) and m.get("name")]
    if not labels:
        return None
    return {"kind": MOVE_KIND, "labels": labels, "who": mon.get("personality") if mon else None,
            "screen": data.get("mode_detail")}
