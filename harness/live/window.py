"""The live watch window: messages in, a drawn surface out. No pipe and no display here.

``LiveWindow`` keeps the state of the watched run, turns the parent's messages into
updates, turns key presses and the mouse into requests (pause, speed) and scrolling, and
draws itself on any surface. ``harness.live.child`` owns the real window and the pipe around it.

The operator console. The window tells the run what to do through the trial's operator folder,
which the ``trial_start`` event names (``operator_dir``), never through the pipe: the same commands
work from a shell (see ``harness.core.loop.Operator`` and ``harness.core.operator``).

- Space queues ``pause`` or ``resume``; the loop holds before its next turn and says so with a
  ``paused`` event, which turns "PAUSING" into "PAUSED". N queues ``step`` (one turn, then paused).
- F2 takes the controls: it pauses the run (when it was running) and from then on the arrow keys,
  Z (A), X (B), Enter (START) and Backspace (SELECT) are game buttons, one ``press`` command per
  key, the mapping of ``tools/play.py``. F2 again gives them back (``release``, and ``resume`` when
  the run was running before). The game keeps moving in the window: it comes from the run's bridge.
- G, Shift+G, P, H and C open a small editor: the goals (prefilled, one per line; Ctrl+Enter or Ctrl+S
  saves), a hint (one line; Enter sends) and a command for the game (one line; Enter sends; the answer
  is shown in the editor when it comes back, Esc closes it). While an editor is open every key is text
  for it, except Esc (cancel) and the submit keys; nothing acts as a window key. The editor has a
  caret: Left/Right, Up/Down (by line), Home/End, Ctrl+Home/End (the ends of the text), Ctrl+Left/Right
  and Ctrl+Backspace/Delete (words), Delete, Ctrl+V (the clipboard, when pygame can read it), a click
  to place it; held keys repeat (the window process turns repeat on only while an editor is open).
- T opens the tips panel (WP8.29): every tip of the trial, the config's and the operator's, with its number,
  on or off, where it is shown, the turns it has left and whether this turn's prompt showed it. Up/Down
  choose; A adds one (an editor: the text on the first line, then ``places:`` and ``turns:`` lines, empty for
  everywhere and until removed); E or Enter edits the chosen one; Space turns it off or on; Delete removes it;
  L lists the tip library (``tips/*.toml``, ``harness.core.tips.load_library``), where Enter adds the chosen
  tip and E opens it in the editor first; Esc goes back, T or Esc closes. Each action is one operator
  command (``tip``, ``tip_edit``, ``tip_on``, ``tip_off``, ``tip_remove``), applied before the next turn; the
  list follows the loop's ``tips`` data, so a change shows once the loop has made it.
- S shows the story: the model's short account of each stretch of play (``harness.core.story``), newest
  at the bottom; a one-line notice in the status line says when a new entry arrives.
- I shows the inspector: the last turn written to the trial's ``turns.jsonl`` in full.
- F5 asks for a save: it writes ``save.txt``, and the loop's ``checkpoint`` event then turns
  "save requested" into "saved at turn N".
- Ctrl+Q saves and stops: it sends the operator command ``quit`` (a kept checkpoint at the next turn
  boundary, at once while paused, then the trial ends as stopped). The band over the game reads
  "STOPPING: Saving and stopping after this turn..." until the trial ends, then stays (for any ending:
  "Stopped at turn N. Saved. This window can be closed.") until the window is closed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

import pygame

from harness.core.interfaces import Button
from harness.live import protocol as P
from harness.core.tips import LIBRARY_DIR, LibraryTip, load_library, operator_tip, plain_form, tip_payload
from harness.live.render import DIM, GOOD, HELP_LINES, TEXT, EditorView, LogScroll, Painter, TipsPanelView, ViewState, frame_surface
from harness.live.state import LiveState
from harness.live.textedit import TextBuffer

BAR_TEXTS = (
    "Space pause  N step  F2 play  G goals  H hint  C cmd  I inspect  S story  F5 save  Ctrl+Q save+quit  Tab detail  F11 full  F1 help",
    "Space pause  N step  F2 play  G goals  H hint  C cmd  I inspect  S story  F5 save  Ctrl+Q quit  Tab detail  F1 help",
    "Space pause  N step  F2 play  G goals  H hint  C cmd  I inspect  F5 save  Ctrl+Q quit  Tab detail  F1 help",
    "Space pause  F2 play  G/H/C goals/hint/cmd  I inspect  F5 save  Ctrl+Q quit  Tab detail  F1 help",
    "Space pause  F2 play  F5 save  Ctrl+Q quit  Tab detail  F1 help",
    "Space pause  F2 play  F5 save  Tab detail  F1 help",
)
BAR_TEXT = BAR_TEXTS[0]
DETAIL_BAR_TEXTS = (
    "Tab back   wheel or PgUp/PgDn scroll the column under the pointer   [ ] column   F11 full screen   Space pause   F5 save   Ctrl+Q quit   F1 help",
    "Tab back   wheel scroll   [ ] column   F11 full   Space pause   F5 save   Ctrl+Q quit   F1 help",
    "Tab back   wheel scroll   F1 help",
)
INSPECT_BAR_TEXTS = (
    "I back   wheel or PgUp/PgDn scroll the column under the pointer   [ ] column   Space pause   N step   F1 help",
    "I back   wheel scroll   [ ] column   Space pause   F1 help",
    "I back   F1 help",
)
STORY_BAR_TEXTS = (
    "S back   wheel or PgUp/PgDn scroll   Home/End oldest / newest   Space pause   F11 full screen   F1 help",
    "S back   wheel scroll   Space pause   F1 help",
    "S back   F1 help",
)
PLAYING_BAR_TEXTS = (
    "YOU ARE PLAYING: arrows, Z = A, X = B, Enter = START, Backspace = SELECT   F2 give back   Space resume",
    "arrows  Z=A  X=B  Enter=START  Backspace=SELECT  F2 give back",
    "F2 give back",
)
WHEEL_LINES = 3  # lines a notch of the mouse wheel scrolls

#: Keys that are game buttons while the person has the controls (the mapping of tools/play.py).
GAME_KEYS: dict[int, Button] = {
    pygame.K_UP: Button.UP,
    pygame.K_DOWN: Button.DOWN,
    pygame.K_LEFT: Button.LEFT,
    pygame.K_RIGHT: Button.RIGHT,
    pygame.K_z: Button.A,
    pygame.K_x: Button.B,
    pygame.K_RETURN: Button.START,
    pygame.K_KP_ENTER: Button.START,
    pygame.K_BACKSPACE: Button.SELECT,
    pygame.K_RSHIFT: Button.SELECT,
}

EDITORS = {
    "goals": ("The model's goals: one per line, at most 5", "Enter new line · Ctrl+Enter or Ctrl+S save · Esc cancel", True),
    "side_goals": ("The model's side goals: one per line, at most 5", "Enter new line · Ctrl+Enter or Ctrl+S save · Esc cancel", True),
    "pinned": ("Pinned goals, only you can change them: one per line, at most 5; saving nothing clears them", "Enter new line · Ctrl+Enter or Ctrl+S save · Esc cancel", True),
    "hint": ("A hint for the model: text first; a line turns: N shows it N turns (else 10)",
             "Enter new line · Ctrl+Enter or Ctrl+S send · Esc cancel", True),
    "command": ("A command for the game (testing only; 'help' lists them)", "Enter send · Esc close", False),
    "tip": ("A new tip: text first; places (a, b) and turns may stay empty",
            "Enter new line · Ctrl+Enter or Ctrl+S add · Esc cancel", True),
    "tip_edit": ("Edit the tip: text first; places (a, b) and turns may stay empty",
                 "Enter new line · Ctrl+Enter or Ctrl+S save · Esc cancel", True),
}

TIPS_DIR = Path(__file__).resolve().parents[2] / LIBRARY_DIR
"""The tip library the window offers (the project's ``tips/`` folder)."""

TIPS_HELP = "Up/Down choose · A add · E or Enter edit · Space on/off · Del remove · L library · T or Esc close"
LIBRARY_HELP = "Up/Down choose · Enter add this tip · E edit it first · Esc back to the tips"


class TipsPanel:
    """The open tips panel: which tip is chosen, and the library while it is listed."""

    def __init__(self) -> None:
        self.selected = 0
        self.library: list[LibraryTip] | None = None  # listed (library mode) when not None
        self.lib_selected = 0
        self.problems: list[str] = []


def tip_head(tip: dict) -> str:
    """The first line of a tip in the panel: number, on/off, shown now, source, places, turns left."""
    on = bool(tip.get("on", True))
    bits = [f"#{tip.get('id')}", "ON" if on else "OFF"]
    if on:
        bits.append("shown now" if tip.get("shown_now") else "not shown here")
    source = str(tip.get("source") or "")
    bits.append(source + (" (edited)" if tip.get("edited") is not None and source == "config" else ""))
    places = [str(x) for x in tip.get("places") or []]
    bits.append("places: " + ", ".join(places) if places else "everywhere")
    turns = tip.get("turns")
    if isinstance(turns, int):
        left = tip.get("turns_left")
        bits.append(f"{left if isinstance(left, int) else turns} of {turns} turns left")
    else:
        bits.append("until removed")
    return " · ".join(bits)


def library_head(item: LibraryTip) -> str:
    bits = [item.name, f"({item.file})"]
    bits.append("places: " + ", ".join(item.tip.places) if item.tip.places else "everywhere")
    if item.tip.turns is not None:
        bits.append(f"for {item.tip.turns} turns")
    return " · ".join(bits)
EDITOR_MAX_CHARS = 2000


def clipboard_text() -> str | None:
    """The clipboard's text, or None when pygame cannot read it here (no display, no clipboard,
    nothing text on it). Never raises."""
    try:
        import pygame.scrap

        if not pygame.scrap.get_init():
            pygame.scrap.init()
        for kind in ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING"):
            data = pygame.scrap.get(kind)
            if data:
                if isinstance(data, str):
                    return data
                return bytes(data).split(b"\0", 1)[0].decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - any failure of the clipboard means "nothing to paste"
        return None
    return None


class Editor:
    """A small text editor: typing at a caret, the arrow keys, Home and End, Delete and Backspace
    (Ctrl for words, Ctrl+Home and Ctrl+End for the ends of the text), Ctrl+V, Enter, Esc.
    The text and caret are a ``TextBuffer``."""

    def __init__(self, kind: str, text: str = ""):
        self.kind = kind
        self.title, self.help, self.multiline = EDITORS[kind]
        self.buffer = TextBuffer(text, max_chars=EDITOR_MAX_CHARS)
        self.sent = False  # a command editor stays open to show the answer
        self.target: int | None = None  # tip_edit: the tip's number
        self.error: list[str] = []  # a tip the window could not read, shown under the text

    @property
    def text(self) -> str:
        return self.buffer.text

    @text.setter
    def text(self, value: str) -> None:
        self.buffer.text = value  # the caret goes to the end

    @property
    def caret(self) -> int:
        return self.buffer.caret

    def view(self, result: list[str]) -> EditorView:
        shown = list(result) if self.kind == "command" and self.sent else list(self.error)
        if self.kind == "command" and self.sent and not shown:
            shown = ["(waiting for the answer: the run reads commands between turns)"]
        return EditorView(self.title, self.text, self.help, self.multiline, shown, caret=self.caret)


class LiveWindow:
    def __init__(self, send: Callable[[str, Any], None]):
        self.send = send  # tells the run what the person asked for
        self.painter = Painter()
        self.state = LiveState()
        self.show_help = False
        self.view = ViewState()  # which view is showing, and how far each panel is scrolled
        self.editor: Editor | None = None
        self.tips_panel: TipsPanel | None = None  # the tips panel (T), under any editor it opens
        self.tips_dir = TIPS_DIR
        self._was_paused = False  # whether the run was paused when the controls were taken
        self._record: dict | None = None  # the turn the inspector shows
        self._record_stale = True
        self._frame: tuple[int, int, bytes] | None = None
        self._game: pygame.Surface | None = None
        self.dirty = True
        self.attached = False  # attached to a live run's bus (python -m harness watch): the run never waits for it

    @property
    def scroll(self) -> LogScroll:
        """How far the thought log is scrolled back."""
        return self.view.scroll_of("log")

    # ----------------------------------------------------------- messages

    def handle_message(self, kind: str, payload: Any) -> None:
        self.dirty = True
        if kind == P.FRAME:
            self._frame = payload
        elif kind == P.EVENT:
            name, data = payload
            self.state.apply(name, data)
            if name in ("turn_end", "manual_turn", "reflection", "trial_start"):
                self._record_stale = True  # a new turn may be in turns.jsonl now
            if name in ("trial_end", "trial_start") and self.state.control:
                self.state.control = False
        elif kind == P.DELTA:
            if isinstance(payload, (tuple, list)) and len(payload) == 2:
                self.state.apply_delta(str(payload[0]), str(payload[1]))
        elif kind == P.HELLO:
            self.state.apply_hello(payload)
        elif kind == P.KEYS:
            self.state.held = list(payload)
        elif kind == P.BLOCKED:
            self.state.blocked = bool(payload)
        elif kind == P.PACING:  # another watcher changed the speed
            if isinstance(payload, dict) and isinstance(payload.get("speed"), (int, float)):
                self.state.speed = float(payload["speed"])
        elif kind == P.END:
            self.state.report = str(payload or "")
            if self.state.ended is None:
                self.state.ended = "the run is over"
            self.state.paused = self.state.blocked = self.state.control = self.state.stepping = False
            self.state.held = []
        # anything else is a message from a newer harness: ignore it

    # --------------------------------------------------------------- keys

    def handle_key(self, key: int, unicode: str = "", mod: int = 0) -> bool:
        """React to a key (``unicode`` is the text it types, ``mod`` the modifier keys held). True means
        the person wants the window closed."""
        self.dirty = True
        if self.editor is not None:
            self._editor_key(key, unicode, mod)
            return False
        if self.tips_panel is not None:
            self._tips_key(key, mod)
            return False
        if key == pygame.K_q and mod & pygame.KMOD_CTRL:  # save and stop the run (see LiveState.request_quit)
            if self.state.ended is not None:  # nothing left to stop: Ctrl+Q closes the window
                return True
            self.state.request_quit()
            return False
        if self.state.control and key in GAME_KEYS:
            self.state.send_operator("press", GAME_KEYS[key].value)
            return False
        target = self.view.scroll_of(self.view.target)
        if key == pygame.K_ESCAPE:
            if self.state.control:  # Esc while playing gives the controls back; it does not close the window
                self._toggle_control()
                return False
            if self.view.story:
                self.view.toggle_story()
                return False
            if self.view.inspect:
                self.view.toggle_inspect()
                return False
            return True
        if key == pygame.K_TAB:
            self.view.inspect = self.view.story = False
            self.view.detail = not self.view.detail
        elif key == pygame.K_s:
            self.view.toggle_story()
        elif key == pygame.K_i:
            self.view.toggle_inspect()
            self._record_stale = True
        elif key == pygame.K_LEFTBRACKET and (self.view.detail or self.view.inspect):
            self.view.cycle_focus(-1)
        elif key == pygame.K_RIGHTBRACKET and (self.view.detail or self.view.inspect):
            self.view.cycle_focus(1)
        elif key == pygame.K_PAGEUP:
            target.page(1)
        elif key == pygame.K_PAGEDOWN:
            target.page(-1)
        elif key == pygame.K_UP:
            target.scroll(WHEEL_LINES)
        elif key == pygame.K_DOWN:
            target.scroll(-WHEEL_LINES)
        elif key == pygame.K_HOME:
            target.to_top()
        elif key == pygame.K_END:
            target.to_bottom()
        elif key == pygame.K_F1:
            self.show_help = not self.show_help
        elif key == pygame.K_F5:
            self.state.request_save()
        elif key == pygame.K_SPACE and self.state.ended is None:
            self._pause_or_resume()
        elif key == pygame.K_n and self.state.ended is None:
            self._step()
        elif key == pygame.K_F2 and self.state.ended is None:
            self._toggle_control()
        elif key == pygame.K_g and self.state.ended is None:
            which = "side_goals" if mod & pygame.KMOD_SHIFT else "goals"
            known = self.state.knowledge
            items = (known.get(which) or []) if known is not None else getattr(self.state, which)
            self.editor = Editor(which, "\n".join(items))
        elif key == pygame.K_p and self.state.ended is None:
            known = self.state.knowledge
            self.editor = Editor("pinned", "\n".join((known.get("pinned") or []) if known is not None else []))
        elif key == pygame.K_h and self.state.ended is None:
            self.editor = Editor("hint")
        elif key == pygame.K_c and self.state.ended is None:
            self.editor = Editor("command")
        elif key == pygame.K_t and self.state.ended is None:
            self.tips_panel = TipsPanel()
        elif key in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS, pygame.K_MINUS, pygame.K_KP_MINUS):
            direction = 1 if key in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS) else -1
            self.state.speed = P.next_speed(self.state.speed if self.state.speed is not None else 2.0, direction)
            self.send(P.SPEED, self.state.speed)
        return False

    def on_close(self) -> None:
        """The window is closing: the run goes on without it, so a pause or the controls it holds are
        given back (otherwise the run would wait for a window that is gone).

        An attached window (``attached``) gives back only the controls it holds, as F2 would (and lets the
        run go on when it was running before F2); a pause stays, since the run never waits for this
        window: it can be attached again, or resumed with ``operator DIR resume``."""
        s = self.state
        if self.attached:
            if s.ended is None and s.control:
                self._toggle_control()
            return
        if s.ended is None and (s.control or s.paused or s.blocked or s.stepping):
            if s.control:
                s.send_operator("release")
            s.send_operator("resume")
            s.control = s.paused = s.stepping = False

    def _pause_or_resume(self) -> None:
        s = self.state
        if s.control:  # Space while playing: give the controls back and let the model go on
            s.control = False
            if s.send_operator("release"):
                s.send_operator("resume")
                s.paused = s.stepping = False
            return
        if s.paused or s.blocked or s.stepping:
            if s.send_operator("resume"):
                s.paused = s.stepping = False
        elif s.send_operator("pause"):
            s.paused = True

    def _step(self) -> None:
        s = self.state
        if not (s.paused or s.blocked):
            s.save_notice, s.save_notice_at = "N plays one turn of a paused run: pause first (Space)", time.monotonic()
            return
        if s.send_operator("step"):
            s.stepping = True

    def _toggle_control(self) -> None:
        s = self.state
        if not s.control:
            self._was_paused = s.paused or s.blocked
            if not self._was_paused and not s.send_operator("pause"):
                return
            s.control = s.paused = True
            return
        s.control = False
        if s.send_operator("release") and not self._was_paused:
            s.send_operator("resume")
            s.paused = s.stepping = False

    @property
    def wants_key_repeat(self) -> bool:
        """True while an editor is open: the window process then turns key repeat on (and off again
        after, so that a held game key or Space does not repeat)."""
        return self.editor is not None

    def _editor_key(self, key: int, unicode: str, mod: int) -> None:
        editor = self.editor
        assert editor is not None
        buf = editor.buffer
        ctrl = bool(mod & pygame.KMOD_CTRL)
        if key == pygame.K_ESCAPE:
            self.editor = None
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER) and editor.multiline and not ctrl:
            buf.insert("\n")
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER) or (ctrl and key == pygame.K_s):
            self._submit(editor)
        elif key == pygame.K_BACKSPACE:
            buf.backspace_word() if ctrl else buf.backspace()
            editor.sent = False
        elif key == pygame.K_DELETE:
            buf.delete_word() if ctrl else buf.delete()
            editor.sent = False
        elif key == pygame.K_LEFT:
            buf.word_left() if ctrl else buf.left()
        elif key == pygame.K_RIGHT:
            buf.word_right() if ctrl else buf.right()
        elif key == pygame.K_UP:
            buf.up()
        elif key == pygame.K_DOWN:
            buf.down()
        elif key == pygame.K_HOME:
            buf.text_start() if ctrl else buf.home()
        elif key == pygame.K_END:
            buf.text_end() if ctrl else buf.end()
        elif ctrl and key == pygame.K_v:
            pasted = clipboard_text()
            if pasted:
                if editor.sent:
                    buf.text, editor.sent = "", False
                buf.paste(pasted, editor.multiline)
        elif unicode and unicode.isprintable() and not ctrl:
            if editor.sent:  # typing a new command after an answer starts afresh
                buf.text, editor.sent = "", False
            buf.insert(unicode)

    def handle_click(self, pos: tuple[int, int]) -> None:
        """A left click while an editor is open: the caret goes to the character nearest the pointer
        (a click anywhere else does nothing)."""
        if self.editor is None:
            return
        index = self.painter.editor_hit(pos)
        if index is not None:
            self.editor.buffer.set_caret(index)
            self.dirty = True

    # ------------------------------------------------------------------ tips

    def _tips_key(self, key: int, mod: int) -> None:
        """A key while the tips panel is open (and no editor over it)."""
        panel = self.tips_panel
        assert panel is not None
        if panel.library is not None:
            items = panel.library
            if key == pygame.K_ESCAPE:
                panel.library = None
            elif key == pygame.K_UP:
                panel.lib_selected = max(0, panel.lib_selected - 1)
            elif key == pygame.K_DOWN:
                panel.lib_selected = min(max(0, len(items) - 1), panel.lib_selected + 1)
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER) and items:
                item = items[panel.lib_selected]
                if self.state.send_operator("tip", tip_payload(item.tip.text, item.tip.places, item.tip.turns)):
                    self._tip_notice(f"tip \"{item.name}\" sent: it is added before the next turn")
                panel.library = None
            elif key == pygame.K_e and items:
                self.editor = Editor("tip", plain_form(items[panel.lib_selected].tip))
                self.editor.buffer.set_caret(0)
                panel.library = None
            return
        tips = self.state.tips
        if key in (pygame.K_ESCAPE, pygame.K_t):
            self.tips_panel = None
        elif key == pygame.K_UP:
            panel.selected = max(0, panel.selected - 1)
        elif key == pygame.K_DOWN:
            panel.selected = min(max(0, len(tips) - 1), panel.selected + 1)
        elif key in (pygame.K_a, pygame.K_INSERT):
            self.editor = Editor("tip", plain_form())
            self.editor.buffer.set_caret(0)
        elif key == pygame.K_l:
            panel.library, panel.problems = load_library(self.tips_dir)
            panel.lib_selected = 0
        elif not tips:
            return
        else:
            panel.selected = min(panel.selected, len(tips) - 1)
            tip = tips[panel.selected]
            ident = tip.get("id")
            if key in (pygame.K_e, pygame.K_RETURN, pygame.K_KP_ENTER):
                self.editor = Editor("tip_edit", plain_form_of(tip))
                self.editor.target = ident if isinstance(ident, int) else None
                self.editor.title = f"Edit tip #{ident}: text first; places (a, b) and turns may stay empty"
                self.editor.buffer.set_caret(0)
            elif key == pygame.K_SPACE:
                kind = "tip_off" if tip.get("on", True) else "tip_on"
                if self.state.send_operator(kind, str(ident)):
                    self._tip_notice(f"tip #{ident} turned {'off' if kind == 'tip_off' else 'on'}: it applies before the next turn")
            elif key == pygame.K_DELETE:
                if self.state.send_operator("tip_remove", str(ident)):
                    self._tip_notice(f"tip #{ident} removed: it applies before the next turn")

    def _tip_notice(self, text: str) -> None:
        self.state.save_notice, self.state.save_notice_at = text, None

    def _tips_view(self) -> TipsPanelView | None:
        panel = self.tips_panel
        if panel is None:
            return None
        notice = self.state.current_save_notice()
        notes = [notice] if notice and notice.startswith(("tip", "tip_")) else []
        if panel.library is not None:
            rows = [(library_head(item), item.tip.text, TEXT) for item in panel.library]
            return TipsPanelView(f"Tip library ({self.tips_dir.name}/): {len(rows)} ready tips", LIBRARY_HELP, rows,
                                 panel.lib_selected if rows else None,
                                 f"(no tips in {self.tips_dir}: add TOML files with name, text, places, turns)",
                                 [f"not read: {p}" for p in panel.problems] + notes)
        tips = self.state.tips
        rows = [(tip_head(t), str(t.get("text") or ""),
                 (GOOD if t.get("shown_now") else TEXT) if t.get("on", True) else DIM) for t in tips]
        shown = sum(1 for t in tips if t.get("on", True) and t.get("shown_now"))
        title = f"Tips: {len(tips)}, {shown} shown in this turn's prompt" if tips else "Tips"
        selected = min(panel.selected, len(rows) - 1) if rows else None
        return TipsPanelView(title, TIPS_HELP, rows, selected,
                             "(no tips: A adds one, L picks one from the library)", notes)

    def _submit_tip(self, editor: Editor) -> None:
        """A tip editor's Ctrl+Enter: read the tip here first (a tip the loop would refuse stays in the
        editor, with the reason under it), then send it as JSON."""
        try:
            tip = operator_tip(editor.text, 0)
        except ValueError as exc:
            editor.error = [f"not sent: {exc}"]
            return
        payload = tip_payload(tip.text, tip.places, tip.turns)
        if editor.kind == "tip_edit":
            if editor.target is None:
                editor.error = ["not sent: this tip has no number"]
                return
            if self.state.send_operator("tip_edit", f"{editor.target}\n{payload}"):
                self._tip_notice(f"tip #{editor.target} edited: it applies before the next turn")
        elif self.state.send_operator("tip", payload):
            self._tip_notice("tip sent: it is added before the next turn")
        self.editor = None

    def _submit(self, editor: Editor) -> None:
        s = self.state
        if editor.kind in ("tip", "tip_edit"):
            return self._submit_tip(editor)
        text = editor.text.strip("\n") if editor.multiline else " ".join(editor.text.split())
        if editor.kind in ("goals", "side_goals", "pinned"):
            lines = [line.strip() for line in text.split("\n") if line.strip()]
            if s.send_operator(editor.kind, "\n".join(lines)):
                s.save_notice, s.save_notice_at = f"{editor.kind.replace('_', ' ')} sent: they apply before the next turn", None
            self.editor = None
        elif not text:
            self.editor = None if editor.kind == "hint" else editor
        elif editor.kind == "hint":
            if s.send_operator("hint", text):
                s.save_notice, s.save_notice_at = "hint sent: it goes into the next prompts", None
            self.editor = None
        else:
            if s.send_operator("command", text):
                s.command_result = []
                editor.sent = True

    # -------------------------------------------------------------- mouse

    def handle_wheel(self, dy: int, pos: tuple[int, int] | None = None) -> None:
        """The mouse wheel: ``dy`` notches up (positive) scroll back, three lines a notch. It scrolls the
        panel under the pointer at ``pos``; with no position, or none under it, the thought log (or the
        chosen column in the detail view)."""
        self.dirty = True
        name = self.painter.panel_at(pos) if pos is not None else None
        if name is None or (name in self.view.scrolls and not self.view.shows(name)):
            name = self.view.target
        self.view.scroll_of(name).scroll(WHEEL_LINES * dy)

    def handle_motion(self, pos: tuple[int, int]) -> None:
        """The pointer moved: in the detail view (and the inspector) the column under it is the one PgUp/PgDn scroll."""
        name = self.painter.panel_at(pos)
        if self.view.inspect and name in ("i_prompt", "i_details") and name != self.view.inspect_focus:
            self.view.inspect_focus = name
            self.dirty = True
        elif self.view.detail and not self.view.inspect and name in ("d_sees", "d_memory", "d_turns", "d_text") and name != self.view.focus:
            self.view.focus = name
            self.dirty = True

    # ------------------------------------------------------------ drawing

    def inspected(self) -> dict | None:
        """The last turn record in the trial's turns.jsonl (read again after each turn), or None."""
        if self._record_stale and self.state.operator_dir:
            found = last_record(Path(self.state.operator_dir).parent / "turns.jsonl")
            if found is not None:
                self._record = found
            self._record_stale = False
        return self._record

    def draw(self, surface: pygame.Surface, now: float | None = None) -> None:
        if self._frame is not None:
            self._game = frame_surface(*self._frame)
            self._frame = None
        self.state.tick(now)
        if self.view.story:
            bar = STORY_BAR_TEXTS
        elif self.view.inspect:
            bar = INSPECT_BAR_TEXTS
        elif self.view.detail:
            bar = DETAIL_BAR_TEXTS
        else:
            bar = PLAYING_BAR_TEXTS if self.state.control else BAR_TEXTS
        self.painter.draw(
            surface,
            self.state,
            self._game,
            now=now,
            bar=bar,
            help_lines=HELP_LINES if self.show_help else None,
            view=self.view,
            editor=self.editor.view(self.state.command_result) if self.editor is not None else None,
            tips_panel=self._tips_view(),
            record=self.inspected() if self.view.inspect else None,
        )
        self.dirty = False


def plain_form_of(tip: dict) -> str:
    """A tip of the loop's listing (``TipEntry.view``) as the editor's plain form. ``turns:`` holds the turns
    it has left, since an edit counts its turns again from then."""
    lines = [str(tip.get("text") or "")]
    places = [str(x) for x in tip.get("places") or []]
    lines.append("places: " + ", ".join(places))
    turns = tip.get("turns_left") if isinstance(tip.get("turns_left"), int) else tip.get("turns")
    lines.append("turns: " + (str(turns) if isinstance(turns, int) and turns > 0 else ""))
    return "\n".join(lines)


def last_record(path: Path, chunk: int = 1 << 16) -> dict | None:
    """The last complete line of a ``turns.jsonl`` as a dict, read from the end of the file (the
    file can be many megabytes), or None when there is none yet."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            want = chunk
            while True:
                start = max(0, size - want)
                fh.seek(start)
                data = fh.read(size - start)
                end = data.rfind(b"\n")
                if end < 0:
                    if start == 0:
                        return None
                    want *= 4
                    continue
                begin = data.rfind(b"\n", 0, end)
                if begin < 0 and start > 0:
                    want *= 4
                    continue
                line = data[begin + 1:end]
                try:
                    record = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    return None
                return record if isinstance(record, dict) else None
    except OSError:
        return None
