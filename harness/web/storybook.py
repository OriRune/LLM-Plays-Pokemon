"""The story side sheet and the milestones strip of the display (WP8.44): plain data from files on disk.

- **Books.** ``tools/story_book.py chapters RUN_DIR --out DIR`` writes ``chapters.json`` (and one digest per
  chapter) into a folder that is never a run folder; a writer's chapters are ``chapter_NN.written.md`` beside it.
  The display looks for books in the folders it is given (by default ``<runs>/.books``, plus ``python -m harness
  ui --books DIR``): a folder, or any folder one level under it, holding ``chapters.json`` whose ``source`` is the
  live trial, its run, or a trial or run the live trial was resumed from (``harness.core.story.follow_chain``).
  Only ``chapters.json`` and the ``chapter_NN.written.md`` files it names are read.
- **Sections.** The story entries of the run (``story.jsonl``, WP8.9) are grouped into the book's chapters (an entry
  goes with the chapter its first turn falls in; entries after the book's last turn form a section of their own).
  Without a book, the run is cut into parts at its milestones ("Up to Starter Obtained").
- **Milestones before this trial.** A resumed trial starts with milestones it latched earlier, with no turn; the turn
  and the place come from the earlier trials' ``milestone_<name>.state.loop.json`` checkpoints.

Nothing here knows a game: milestone names, places and chapter text are shown as they are.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from harness.core.runlog import sanitize_component
from harness.core.story import StoryEntry, follow_chain

BOOKS_DIR = ".books"
"""The folder under the runs folder where the display looks for story books by default."""
MAX_BOOK_BYTES = 4 << 20
"""A ``chapters.json`` or written chapter larger than this is not read."""
_WRITTEN = re.compile(r"^chapter_\d{2,3}\.written\.md$")


def _read_json(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_BOOK_BYTES:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def chain_folders(trial_dir: Path) -> list[Path]:
    """The trial and every trial it was resumed from, with their run folders, resolved."""
    try:
        chain, _ = follow_chain(trial_dir)
    except (OSError, ValueError):
        chain = [(trial_dir, None)]
    out: list[Path] = []
    for path, _ in chain:
        try:
            p = Path(path).resolve()
        except OSError:
            continue
        out += [p, p.parent]
    return out


def find_book(dirs: Sequence[Path], trial_dir: Path | None) -> Path | None:
    """The newest book folder under ``dirs`` written from the live trial's game (see the module doc), or None."""
    if trial_dir is None:
        return None
    wanted = set(chain_folders(Path(trial_dir)))
    found: list[tuple[float, Path]] = []
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        try:
            candidates = [d] + sorted(p for p in d.iterdir() if p.is_dir())
        except OSError:
            continue
        for folder in candidates:
            info_path = folder / "chapters.json"
            if not info_path.is_file():
                continue
            info = _read_json(info_path)
            if not isinstance(info, dict) or not isinstance(info.get("source"), str):
                continue
            try:
                source = Path(info["source"]).resolve()
            except OSError:
                continue
            if source in wanted:
                found.append((info_path.stat().st_mtime, folder))
    return max(found)[1] if found else None


def written_parts(text: str) -> dict[str, Any]:
    """A written chapter's title (its ``## `` line), body (up to the ``---`` rule) and ``Summary:`` paragraph; the
    same reading as ``tools/story_book.py``'s, without the tool."""
    lines = [line for line in text.strip().splitlines() if not line.strip().startswith("```")]
    title, body, rest, ruled = None, [], [], False
    for line in lines:
        if title is None and line.startswith("## "):
            title = line[3:].strip()
            continue
        if not ruled and line.strip() == "---":
            ruled = True
            continue
        (rest if ruled else body).append(line)
    m = re.search(r"^Summary:\s*(.*?)(?:\n\s*\n|\nTurns used:|\Z)", "\n".join(rest), re.S | re.M)
    summary = " ".join(m.group(1).split()) if m else None
    return {"title": title, "body": "\n".join(body).strip(), "summary": summary}


def read_book(folder: Path) -> dict[str, Any] | None:
    """A book's chapters as plain data: number, turns, places, milestones, the gist, and the writer's title, body and
    summary when that chapter is written."""
    info = _read_json(Path(folder) / "chapters.json")
    if not isinstance(info, dict) or not isinstance(info.get("chapters"), list):
        return None
    chapters = []
    for c in info["chapters"]:
        if not isinstance(c, dict) or not isinstance(c.get("first"), int) or not isinstance(c.get("last"), int):
            continue
        written = None
        name = c.get("written")
        if isinstance(name, str) and _WRITTEN.match(name):
            path = Path(folder) / name
            try:
                if path.is_file() and path.stat().st_size <= MAX_BOOK_BYTES:
                    written = written_parts(path.read_text(encoding="utf-8"))
            except OSError:
                written = None
        chapters.append({
            "number": c.get("number") if isinstance(c.get("number"), int) else len(chapters) + 1,
            "first": c["first"], "last": c["last"],
            "gist": str(c.get("gist") or ""),
            "places": [str(p) for p in c.get("places") or []][:6],
            "milestones": [str(m) for m in c.get("milestones") or []],
            "written": written,
        })
    chapters.sort(key=lambda c: c["first"])
    return {"name": Path(folder).name, "model": info.get("model"), "first_turn": info.get("first_turn"),
            "last_turn": info.get("last_turn"), "chapters": chapters}


def _entry(e: StoryEntry) -> dict[str, Any]:
    return {"first_turn": e.first_turn, "last_turn": e.last_turn, "places": list(e.places), "text": e.text}


def sections(entries: Iterable[StoryEntry], book: dict[str, Any] | None,
             milestones: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """The story sheet's sections, oldest first. With a book: one per chapter (the entries whose first turn falls in
    it), then "After the book" for later entries. Without: parts cut at the milestones with a turn."""
    entries = sorted(entries, key=lambda e: (e.first_turn, e.last_turn))
    out: list[dict[str, Any]] = []
    if book and book.get("chapters"):
        chapters = book["chapters"]
        used: set[int] = set()
        for c in chapters:
            mine = [i for i, e in enumerate(entries) if c["first"] <= e.first_turn <= c["last"] and i not in used]
            used.update(mine)
            w = c.get("written")
            title = f"Chapter {c['number']}" + (f": {w['title']}" if w and w.get("title") else "")
            out.append({"key": f"ch{c['number']}", "kind": "chapter", "number": c["number"], "title": title,
                        "first": c["first"], "last": c["last"], "places": c["places"], "milestones": c["milestones"],
                        "gist": c["gist"], "written": w, "entries": [_entry(entries[i]) for i in mine]})
        rest = [e for i, e in enumerate(entries) if i not in used]
        if rest:
            out.append({"key": "after", "kind": "after", "number": None, "title": "After the book",
                        "first": rest[0].first_turn, "last": rest[-1].last_turn, "places": [], "milestones": [],
                        "gist": "", "written": None, "entries": [_entry(e) for e in rest]})
        return out
    cuts = sorted((m["turn"], m["title"]) for m in milestones if isinstance(m.get("turn"), int))
    start = None
    k = 0
    for turn, title in cuts:
        mine = [e for e in entries if (start is None or e.first_turn > start) and e.first_turn <= turn]
        if not mine and not out:
            start = turn
            continue
        k += 1
        out.append({"key": f"part{k}", "kind": "part", "number": k, "title": f"Up to {title} (turn {turn:,})",
                    "first": mine[0].first_turn if mine else (start or 0) + 1, "last": turn, "places": [],
                    "milestones": [title], "gist": "", "written": None, "entries": [_entry(e) for e in mine]})
        start = turn
    rest = [e for e in entries if start is None or e.first_turn > start]
    if rest or not out:
        k += 1
        title = "The story so far" if not cuts else f"Since {cuts[-1][1]}"
        out.append({"key": f"part{k}", "kind": "part", "number": k, "title": title,
                    "first": rest[0].first_turn if rest else None, "last": rest[-1].last_turn if rest else None,
                    "places": [], "milestones": [], "gist": "", "written": None, "entries": [_entry(e) for e in rest]})
    return out


def chapter_of(book: dict[str, Any] | None, turn: int | None) -> dict[str, Any] | None:
    """The book chapter holding ``turn`` (number and title), for the story strip."""
    if not book or not isinstance(turn, int):
        return None
    for c in book.get("chapters") or []:
        if c["first"] <= turn <= c["last"]:
            w = c.get("written") or {}
            return {"number": c["number"], "title": w.get("title") or ""}  # a gist is no title: "Ch. 2" alone
    return None


def earlier_milestones(trial_dir: Path, names: Iterable[str]) -> dict[str, dict[str, Any]]:
    """For milestones a resumed trial started with: ``{name: {"turn", "place"}}`` from the newest earlier trial of the
    chain that kept a ``milestone_<name>`` checkpoint. Names with none are left out."""
    names = list(names)
    try:
        chain, _ = follow_chain(trial_dir)
    except (OSError, ValueError):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for path, limit in reversed(chain):
        for name in names:
            if name in out:
                continue
            loop = _read_json(Path(path) / "checkpoints" / f"milestone_{sanitize_component(name, 'unnamed', 80)}.state.loop.json")
            if not isinstance(loop, dict) or not isinstance(loop.get("turn"), int):
                continue
            if limit is not None and loop["turn"] > limit:
                continue
            game = loop.get("game") if isinstance(loop.get("game"), dict) else {}
            out[name] = {"turn": loop["turn"], "place": str(game.get("location") or "") or None}
    return out
