"""Manual-play window (WP2.7): play the game by hand on the project's own emulator bridge.

    .venv/bin/python tools/play.py [--rom PATH] [--state PATH] [--scale N]
                                   [--states-dir DIR] [--facts module:function]
                                   [--dump-dir DIR]

Why it exists: the harness has no emulator GUI, so this is the only way for a person to
(a) compare the facts the harness reads from RAM with what is on screen, and
(b) make save states the scripted route does not reach.

No audio: the bridge produces video only and this tool never opens an audio device.

Everything that touches the emulator runs on the main thread, one ``bridge.step`` per
display tick (eight per tick while fast-forwarding), so it stays deterministic in the
sense the bridge promises: the core only advances when this loop steps it.

The logic (input mapping, state naming and overwrite protection, panel text, the facts
provider wrapper, pacing, dumps) is importable without a window; pygame is only touched
for key constants and, inside ``PlayApp.open_window``, for the display.

Facts providers
---------------
``--facts module:function`` selects the function that fills the panel. It is called as
``provider(bridge)`` about four times a second and returns a list of text lines (or one
string). A provider MUST BE READ-ONLY: it may call ``read8/16/32/read_range/frame`` and
the like, but never ``step``, ``press``, ``set_keys``, ``load_state`` or anything else
that changes the emulator. The wrapper shows an exception's text in the panel instead of
crashing the window, and warns in the panel if the frame count moved during a call.
"""
from __future__ import annotations

import argparse
import importlib
import os
import re
import struct
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # run as a script, tools/ is sys.path[0], not the project root
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from harness.core.interfaces import Button  # noqa: E402

DEFAULT_ROM = ROOT / "Pokemon Fire Red.gba"
DEFAULT_STATES_DIR = ROOT / "states" / "firered"
DEFAULT_DUMP_DIR = ROOT / "play_dumps"
QUICK_STATE_NAME = "quick"

GBA_FRAME_RATE = 16_777_216 / 280_896  # 59.7275 Hz: ARM7 clock / cycles per frame
FAST_FORWARD = 8  # frames stepped per display tick while the fast-forward key is held
PANEL_REFRESH_S = 0.25  # facts and fps refresh interval
MESSAGE_S = 3.0
NAME_MAX = 64

# Window layout
PANEL_W = 380
BAR_H = 60  # message and hint lines under the game
MIN_H = 480
FONT_PX = 14
LINE_H = 16

# ---------------------------------------------------------------------------
# Key map

KEYMAP: dict[int, Button] = {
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
OPPOSITES = {Button.UP: Button.DOWN, Button.DOWN: Button.UP,
             Button.LEFT: Button.RIGHT, Button.RIGHT: Button.LEFT}
FAST_FORWARD_KEYS = (pygame.K_SPACE, pygame.K_TAB)

HELP_LINES = [
    "KEYS",
    "  Arrows            D-pad",
    "  Z / X             A / B",
    "  Enter             START",
    "  Backspace, R-Shift  SELECT",
    "  Space or Tab      fast-forward while held (x%d)" % FAST_FORWARD,
    "  P                 pause / resume;  . (period) = one frame while paused",
    "  F5 / F8           quick save / quick load (file 'quick.state')",
    "  F6                save as: type a name, Enter. Never overwrites without Y",
    "  F7                pick a state to load: Up/Down, Enter, Esc",
    "  F12               dump panel text + screenshot to the dump folder",
    "  F2                power-cycle the console (asks first)",
    "  F1                this help;  Ctrl+Q or close the window quits",
    "",
    "Emulation stops while a prompt is open. Nothing is saved unless you ask.",
    "No audio: this tool is video only.",
]
HINT_LINE = "F1 help  F5 save  F8 load  F6 save as  F7 pick  F12 dump  P pause  Space ff"


class InputState:
    """Which emulator keys are physically down, from KEYDOWN/KEYUP events.

    Tracks key codes in press order, so two keys held at once both count, two keys that
    map to the same button are fine (the button stays held until both are up), and when
    opposite directions are both held the one pressed last wins (a real D-pad cannot
    press both).
    """

    def __init__(self, keymap: dict[int, Button] = KEYMAP):
        self.keymap = keymap
        self._down: list[int] = []

    def key_down(self, key: int) -> None:
        if key in self.keymap and key not in self._down:
            self._down.append(key)

    def key_up(self, key: int) -> None:
        if key in self._down:
            self._down.remove(key)

    def clear(self) -> None:
        self._down.clear()

    def buttons(self) -> list[Button]:
        last: dict[Button, int] = {}
        for i, key in enumerate(self._down):
            last[self.keymap[key]] = i
        for button, opposite in OPPOSITES.items():
            if button in last and opposite in last and last[button] < last[opposite]:
                del last[button]
        return [b for b in Button if b in last]


# ---------------------------------------------------------------------------
# Pacing

class Pacer:
    """Holds a loop to ``rate`` iterations a second without drifting.

    Deadlines advance by exactly one period, so the average rate is exact even though
    sleeps overshoot. If the loop falls more than ``max_lag`` seconds behind (window
    dragged, machine stalled) it resynchronises instead of running a burst to catch up.
    """

    def __init__(self, rate: float = GBA_FRAME_RATE, clock: Callable[[], float] = time.perf_counter,
                 sleep: Callable[[float], None] = time.sleep, max_lag: float = 0.1):
        self.period = 1.0 / rate
        self.clock, self.sleep, self.max_lag = clock, sleep, max_lag
        self._next = clock() + self.period

    def reset(self) -> None:
        self._next = self.clock() + self.period

    def wait(self) -> None:
        now = self.clock()
        if now - self._next > self.max_lag:
            self._next = now
        elif self._next > now:
            self.sleep(self._next - now)
        self._next += self.period


# ---------------------------------------------------------------------------
# State files

_NAME_OK = re.compile(r"[A-Za-z0-9_.-]+")


def sanitize_state_name(text: str) -> str:
    """Typed text to a safe file stem: spaces become ``_``, a ``.state`` suffix is dropped.

    Raises ValueError, with a message fit for the screen, if nothing usable is left.
    """
    name = text.strip().replace(" ", "_")
    if name.lower().endswith(".state"):
        name = name[:-len(".state")]
    if not name:
        raise ValueError("type a name first")
    if len(name) > NAME_MAX:
        raise ValueError(f"name is longer than {NAME_MAX} characters")
    if not _NAME_OK.fullmatch(name) or name.startswith("."):
        raise ValueError("use only letters, digits, _ - . and no leading dot")
    return name


def state_path(states_dir: Path, name: str) -> Path:
    return Path(states_dir) / f"{sanitize_state_name(name)}.state"


def list_states(states_dir: Path) -> list[Path]:
    states_dir = Path(states_dir)
    if not states_dir.is_dir():
        return []
    return sorted((p for p in states_dir.glob("*.state") if p.is_file()), key=lambda p: p.name.lower())


def save_state_file(bridge, path: Path, overwrite: bool = False) -> Path:
    """Write the bridge's current state to ``path``. Refuses to replace a file unless
    ``overwrite``; writes to a temporary file first so a failed write never leaves half a state."""
    path = Path(path)
    if path.exists() and not overwrite:
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(bridge.state_bytes())
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# Facts providers

FactsProvider = Callable[[object], "Iterable[str] | str"]


def raw_facts(bridge) -> list[str]:
    """Built-in provider: the values already verified against the emulator (AGENTS.md).

    Map group.number and x, y come from the save block, re-read through
    ``gSaveBlock1Ptr`` every call; ``gMain.callback2`` is named from the ``CB2_*``
    symbols (a stored function pointer has bit 0 set). Read-only.
    """
    from harness.gen3.profiles.firered_us_v10_symbols import SYMBOLS

    if bridge.game_code() != "BPRE" or bridge.rom_revision() != 0:
        return [f"raw provider is for FireRed US v1.0 (BPRE, rev 0); this ROM is "
                f"{bridge.game_code()} rev {bridge.rom_revision()}"]
    lines = []
    sb1 = bridge.read32(SYMBOLS["gSaveBlock1Ptr"][0])
    if 0x02000000 <= sb1 <= 0x0203FFFA:
        x, y, group, number = struct.unpack("<hhbb", bridge.read_range(sb1, 6))
        lines.append(f"map     {group}.{number}   x={x}  y={y}")
    else:
        lines.append(f"map     (save block pointer {sb1:#010x} not set yet)")
    cb2 = bridge.read32(SYMBOLS["gMain"][0] + 4)
    names = {addr | 1: name for name, (addr, _) in SYMBOLS.items() if name.startswith("CB2_")}
    if cb2 == 0:
        lines.append("cb2     (null)")
    else:
        lines.append(f"cb2     {names.get(cb2, 'unknown')}  ({cb2:#010x})")
    return lines


def load_provider(spec: str) -> FactsProvider:
    """``raw`` or ``module:function``. Raises ValueError with a readable message."""
    if spec == "raw":
        return raw_facts
    module_name, sep, func_name = spec.partition(":")
    if not sep or not module_name or not func_name:
        raise ValueError(f"--facts must look like module:function, got {spec!r}")
    try:
        module = importlib.import_module(module_name)
    except Exception as error:
        raise ValueError(f"cannot import {module_name!r}: {type(error).__name__}: {error}") from error
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ValueError(f"{module_name} has no callable {func_name!r}")
    return func


def safe_facts(provider: FactsProvider, bridge) -> list[str]:
    """Call ``provider(bridge)``; never raises. A failure becomes lines of panel text."""
    try:
        before = bridge.frame_count()
    except Exception:
        before = None
    try:
        result = provider(bridge)
        if isinstance(result, str):
            lines = result.splitlines()
        else:
            lines = [str(line) for line in result]
    except Exception as error:  # a broken provider must not take the window down
        tb = error.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        where = f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}" if tb else "?"
        return ["FACTS PROVIDER ERROR", f"{type(error).__name__}: {error}", f"at {where}"]
    try:
        if before is not None and bridge.frame_count() != before:
            lines.append("WARNING: provider stepped the emulator (providers must be read-only)")
    except Exception:
        pass
    return lines


# ---------------------------------------------------------------------------
# Panel text and dumps

@dataclass
class PanelInfo:
    frame: int
    total_frames: int
    fps: float | None  # None while paused
    held: list[str]
    state_label: str
    mode: str = ""  # "", "PAUSED", "FAST-FORWARD xN", "PROMPT"


def build_panel_lines(info: PanelInfo, facts: list[str], provider_name: str = "raw") -> list[str]:
    speed = "paused" if info.fps is None else f"{info.fps:5.1f} fps (target {GBA_FRAME_RATE:.2f})"
    lines = [
        f"frame    {info.frame}  (since load/start)",
        f"session  {info.total_frames} frames stepped",
        f"speed    {speed}" + (f"  [{info.mode}]" if info.mode else ""),
        f"held     {' '.join(info.held) if info.held else '-'}",
        f"state    {info.state_label}",
        f"--- facts: {provider_name} ---",
    ]
    return lines + list(facts)


def write_dump(dump_dir: Path, panel_lines: list[str], image, header: list[str],
               when: datetime | None = None, frame: int = 0) -> tuple[Path, Path]:
    """Write ``play_<timestamp>_f<frame>.txt`` and ``.png`` (never overwriting). Returns both paths."""
    dump_dir = Path(dump_dir)
    dump_dir.mkdir(parents=True, exist_ok=True)
    stem = f"play_{(when or datetime.now()):%Y%m%d_%H%M%S}_f{frame:07d}"
    n, base = 1, stem
    while (dump_dir / f"{stem}.txt").exists() or (dump_dir / f"{stem}.png").exists():
        n += 1
        stem = f"{base}_{n}"
    txt, png = dump_dir / f"{stem}.txt", dump_dir / f"{stem}.png"
    txt.write_text("\n".join(header + [""] + panel_lines) + "\n", encoding="utf-8")
    image.save(png)
    return txt, png


# ---------------------------------------------------------------------------
# The app

@dataclass
class Modal:
    kind: str  # "name", "overwrite", "reset", "pick"
    text: str = ""
    items: list[Path] = field(default_factory=list)
    index: int = 0
    target: Path | None = None


class PlayApp:
    def __init__(self, bridge, *, states_dir: Path = DEFAULT_STATES_DIR, dump_dir: Path = DEFAULT_DUMP_DIR,
                 scale: int = 3, provider: FactsProvider = raw_facts, provider_name: str = "raw",
                 state_label: str = "(power-on, nothing loaded)"):
        self.bridge = bridge
        self.states_dir, self.dump_dir = Path(states_dir), Path(dump_dir)
        self.scale = scale
        self.provider, self.provider_name = provider, provider_name
        self.state_label = state_label
        self.input = InputState()
        self.paused = False
        self.step_once = False
        self.fast_forward_keys: set[int] = set()
        self.show_help = False
        self.modal: Modal | None = None
        self.quit = False
        self.message = ""
        self.message_until = 0.0
        self.message_is_error = False
        self.total_frames = 0
        self.facts: list[str] = []
        self.fps: float | None = 0.0
        self._last_refresh = -1e9
        self._fps_mark = (time.monotonic(), 0)
        self.screen = None
        self._font = None
        self._line_cache: dict[tuple[str, tuple], object] = {}
        self.game_w, self.game_h = 240 * scale, 160 * scale
        self.window_size = (self.game_w + PANEL_W, max(MIN_H, self.game_h + BAR_H))

    # -- messages -----------------------------------------------------------

    def notify(self, text: str, error: bool = False) -> None:
        self.message, self.message_is_error = text, error
        self.message_until = time.monotonic() + (MESSAGE_S * 2 if error else MESSAGE_S)

    # -- events -------------------------------------------------------------

    def handle_event(self, event) -> None:
        if event.type == pygame.QUIT:
            self.quit = True
        elif event.type == pygame.WINDOWFOCUSLOST:
            self.input.clear()  # the KEYUPs would go to another window
            self.fast_forward_keys.clear()
        elif event.type == pygame.KEYDOWN:
            if event.mod & pygame.KMOD_CTRL and event.key == pygame.K_q:
                self.quit = True
            elif self.modal is not None:
                self.modal_key(event)
            else:
                self.key_down(event)
        elif event.type == pygame.KEYUP:
            self.input.key_up(event.key)
            self.fast_forward_keys.discard(event.key)

    def key_down(self, event) -> None:
        key = event.key
        if key == pygame.K_F1:
            self.show_help = not self.show_help
        elif key == pygame.K_ESCAPE:
            self.show_help = False
        elif key == pygame.K_F5:
            self.quick_save()
        elif key == pygame.K_F8:
            self.quick_load()
        elif key == pygame.K_F6:
            self.open_modal(Modal("name"))
        elif key == pygame.K_F7:
            items = list_states(self.states_dir)
            if items:
                self.open_modal(Modal("pick", items=items))
            else:
                self.notify(f"no .state files in {self.states_dir}", error=True)
        elif key == pygame.K_F2:
            self.open_modal(Modal("reset"))
        elif key == pygame.K_F12:
            self.dump()
        elif key == pygame.K_p:
            self.paused = not self.paused
            self.notify("paused" if self.paused else "resumed")
        elif key == pygame.K_PERIOD:
            if self.paused:
                self.step_once = True
        elif key in FAST_FORWARD_KEYS:
            self.fast_forward_keys.add(key)
        else:
            self.input.key_down(key)

    def open_modal(self, modal: Modal) -> None:
        self.modal = modal
        self.input.clear()
        self.fast_forward_keys.clear()
        self.show_help = False
        try:
            pygame.key.set_repeat(400, 40)  # backspace and list scrolling repeat while a prompt is open
        except pygame.error:
            pass

    def close_modal(self) -> None:
        self.modal = None
        try:
            pygame.key.set_repeat()
        except pygame.error:
            pass

    def modal_key(self, event) -> None:
        m, key = self.modal, event.key
        if key == pygame.K_ESCAPE:
            self.close_modal()
            self.notify("cancelled")
        elif m.kind == "name":
            if key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.finish_name()
            elif key == pygame.K_BACKSPACE:
                m.text = m.text[:-1]
            else:
                ch = event.unicode or (chr(key) if 32 <= key < 127 else "")
                if ch and len(m.text) < NAME_MAX and (ch == " " or _NAME_OK.fullmatch(ch)):
                    m.text += ch
        elif m.kind in ("overwrite", "reset"):
            if key == pygame.K_y:
                self.close_modal()
                if m.kind == "overwrite":
                    self.save_named(m.target, overwrite=True)
                else:
                    self.power_cycle()
            elif key == pygame.K_n:
                self.close_modal()
                self.notify("cancelled")
        elif m.kind == "pick":
            if key == pygame.K_UP:
                m.index = max(0, m.index - 1)
            elif key == pygame.K_DOWN:
                m.index = min(len(m.items) - 1, m.index + 1)
            elif key == pygame.K_PAGEUP:
                m.index = max(0, m.index - 10)
            elif key == pygame.K_PAGEDOWN:
                m.index = min(len(m.items) - 1, m.index + 10)
            elif key == pygame.K_HOME:
                m.index = 0
            elif key == pygame.K_END:
                m.index = len(m.items) - 1
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.close_modal()
                self.load_file(m.items[m.index])

    # -- save and load ------------------------------------------------------

    def quick_save(self) -> None:
        self.save_named(self.states_dir / f"{QUICK_STATE_NAME}.state", overwrite=True)

    def quick_load(self) -> None:
        path = self.states_dir / f"{QUICK_STATE_NAME}.state"
        if not path.is_file():
            self.notify("no quick state yet (F5 saves one)", error=True)
            return
        self.load_file(path)

    def finish_name(self) -> None:
        try:
            path = state_path(self.states_dir, self.modal.text)
        except ValueError as error:
            self.notify(str(error), error=True)  # stay in the prompt so the name can be fixed
            return
        if path.exists():
            self.modal = Modal("overwrite", target=path)
        else:
            self.close_modal()
            self.save_named(path, overwrite=False)

    def save_named(self, path: Path, overwrite: bool) -> None:
        try:
            save_state_file(self.bridge, path, overwrite=overwrite)
        except FileExistsError:
            self.notify(f"{path.name} exists, not overwritten", error=True)
            return
        except Exception as error:
            self.notify(f"save failed: {type(error).__name__}: {error}", error=True)
            return
        self.state_label = f"{path.stem} (saved)"
        self.notify(f"saved {path.name}")

    def load_file(self, path: Path) -> None:
        try:
            self.bridge.load_state(path)
        except Exception as error:
            self.notify(f"load failed: {type(error).__name__}: {error}", error=True)
            return
        self.state_label = f"{path.stem} (loaded)"
        self.notify(f"loaded {path.name}")

    def power_cycle(self) -> None:
        try:
            self.bridge.reset()
        except Exception as error:
            self.notify(f"reset failed: {type(error).__name__}: {error}", error=True)
            return
        self.state_label = "(power-on, nothing loaded)"
        self.notify("power-cycled")

    # -- panel and dump -----------------------------------------------------

    def held_names(self) -> list[str]:
        held = getattr(self.bridge, "held_keys", None)
        buttons = held() if held else self.input.buttons()
        return [b.value for b in buttons]

    def mode_label(self) -> str:
        if self.modal is not None:
            return "PROMPT"
        if self.paused:
            return "PAUSED"
        if self.fast_forward_keys:
            return f"FAST-FORWARD x{FAST_FORWARD}"
        return ""

    def panel_lines(self) -> list[str]:
        info = PanelInfo(self.bridge.frame_count(), self.total_frames,
                         None if (self.paused or self.modal) else self.fps,
                         self.held_names(), self.state_label, self.mode_label())
        return build_panel_lines(info, self.facts, self.provider_name)

    def refresh_facts(self, now: float, force: bool = False) -> None:
        if not force and now - self._last_refresh < PANEL_REFRESH_S:
            return
        self._last_refresh = now
        t0, f0 = self._fps_mark
        if now > t0:
            self.fps = (self.total_frames - f0) / (now - t0)
        self._fps_mark = (now, self.total_frames)
        self.facts = safe_facts(self.provider, self.bridge)

    def dump(self) -> None:
        self.refresh_facts(time.monotonic(), force=True)
        lines = self.panel_lines()
        header = [f"time      {datetime.now().isoformat(timespec='seconds')}",
                  f"rom       {self.bridge.game_code()} rev {self.bridge.rom_revision()} sha1 {self.bridge.rom_sha1()}",
                  f"core      {self.bridge.core_version()}",
                  f"scale     screenshot is the {self.scale}x nearest-neighbour upscale of the 240x160 frame"]
        image = self.bridge.frame().resize((240 * self.scale, 160 * self.scale), 0)  # 0 = NEAREST
        try:
            txt, png = write_dump(self.dump_dir, lines, image, header, frame=self.bridge.frame_count())
        except Exception as error:
            self.notify(f"dump failed: {type(error).__name__}: {error}", error=True)
            return
        self.notify(f"dumped {txt.name} (+ .png) in {self.dump_dir}")

    # -- one display tick ---------------------------------------------------

    def advance(self) -> int:
        """Step the emulator for this tick; returns how many frames."""
        buttons = [] if self.modal is not None else self.input.buttons()
        self.bridge.set_keys(buttons)
        if self.modal is not None:
            frames = 0
        elif self.paused:
            frames = 1 if self.step_once else 0
        else:
            frames = FAST_FORWARD if self.fast_forward_keys else 1
        self.step_once = False
        if frames:
            self.bridge.step(frames)
            self.total_frames += frames
        return frames

    def tick(self) -> bool:
        """Events, one step, one draw. Returns False once the app wants to close."""
        for event in pygame.event.get():
            self.handle_event(event)
        if self.quit:
            return False
        self.advance()
        self.refresh_facts(time.monotonic())
        if self.screen is not None:
            self.render()
        return True

    def run(self, max_ticks: int | None = None, on_tick: Callable[["PlayApp", int], None] | None = None,
            pace: bool = True) -> int:
        """Main loop. ``on_tick(app, n)`` runs after each drawn tick (used by tests).
        Returns the number of ticks run. The window is closed on the way out."""
        self.open_window()
        pacer = Pacer()
        ticks = 0
        try:
            while self.tick():
                ticks += 1
                if on_tick is not None:
                    on_tick(self, ticks)
                if max_ticks is not None and ticks >= max_ticks:
                    break
                if pace:
                    if self.paused or self.modal is not None:
                        pacer.reset()  # no catch-up burst after a long pause
                    pacer.wait()
        except KeyboardInterrupt:
            pass
        finally:
            self.close_window()
        return ticks

    # -- drawing ------------------------------------------------------------

    def open_window(self) -> None:
        pygame.display.init()
        pygame.font.init()
        self.screen = pygame.display.set_mode(self.window_size)
        pygame.display.set_caption("Pokemon FireRed - manual play")
        path = pygame.font.match_font("dejavusansmono,liberationmono,couriernew,monospace")
        self._font = pygame.font.Font(path, FONT_PX)
        self._char_w = self._font.size("M")[0]

    def close_window(self) -> None:
        self.screen = None
        pygame.font.quit()
        pygame.display.quit()

    def _text(self, text: str, color: tuple, x: int, y: int) -> None:
        key = (text, color)
        surf = self._line_cache.get(key)
        if surf is None:
            if len(self._line_cache) > 400:
                self._line_cache.clear()
            surf = self._line_cache[key] = self._font.render(text or " ", True, color)
        self.screen.blit(surf, (x, y))

    def _clip(self, text: str, width_px: int) -> str:
        n = max(8, width_px // self._char_w)
        return text if len(text) <= n else text[:n - 3] + "..."

    def render(self) -> None:
        screen = self.screen
        screen.fill((16, 16, 20))
        image = self.bridge.frame()
        surf = pygame.image.frombytes(image.tobytes(), image.size, "RGB")
        screen.blit(pygame.transform.scale(surf, (self.game_w, self.game_h)), (0, 0))

        # message and hint under the game
        now = time.monotonic()
        if self.message and now < self.message_until:
            color = (255, 120, 100) if self.message_is_error else (140, 230, 140)
            self._text(self._clip(self.message, self.game_w - 8), color, 6, self.game_h + 6)
        self._text(self._clip(HINT_LINE, self.game_w - 8), (150, 150, 160), 6, self.game_h + 6 + 2 * LINE_H)

        # panel
        x = self.game_w + 10
        pygame.draw.line(screen, (60, 60, 70), (self.game_w, 0), (self.game_w, self.window_size[1]))
        lines = self.panel_lines()
        for i, line in enumerate(lines[: (self.window_size[1] - 10) // LINE_H]):
            color = (255, 180, 80) if line.startswith(("FACTS PROVIDER", "WARNING")) else (
                (120, 170, 255) if line.startswith("---") else (225, 225, 230))
            self._text(self._clip(line, PANEL_W - 16), color, x, 6 + i * LINE_H)

        if self.modal is not None or self.show_help:
            self.render_overlay()
        pygame.display.flip()

    def overlay_lines(self) -> list[tuple[str, tuple]]:
        white, grey, yellow = (235, 235, 240), (150, 150, 160), (255, 220, 120)
        m = self.modal
        if m is None:
            return [(line, white if i else yellow) for i, line in enumerate(HELP_LINES)]
        if m.kind == "name":
            return [("SAVE AS", yellow), (f"into {self.states_dir}", grey), ("", white),
                    (f"name: {m.text}_", white), ("", white),
                    ("Enter = save    Esc = cancel", grey)]
        if m.kind == "overwrite":
            return [(f"{m.target.name} already exists", yellow), ("", white),
                    ("Overwrite it?   Y = yes     N or Esc = no", white)]
        if m.kind == "reset":
            return [("POWER-CYCLE THE CONSOLE", yellow), ("Unsaved progress is lost.", white), ("", white),
                    ("Y = yes     N or Esc = no", white)]
        first = max(0, min(m.index - 8, len(m.items) - 17))
        rows = [("LOAD STATE   (Up/Down, Enter = load, Esc = cancel)", yellow), ("", white)]
        for i in range(first, min(len(m.items), first + 17)):
            kb = m.items[i].stat().st_size / 1024
            rows.append((f"{'>' if i == m.index else ' '} {m.items[i].name}   {kb:.0f} KB",
                         yellow if i == m.index else white))
        return rows

    def render_overlay(self) -> None:
        w, h = self.window_size
        veil = pygame.Surface((w, h), pygame.SRCALPHA)
        veil.fill((0, 0, 0, 220))
        self.screen.blit(veil, (0, 0))
        for i, (line, color) in enumerate(self.overlay_lines()):
            self._text(self._clip(line, w - 40), color, 20, 20 + i * (LINE_H + 2))


# ---------------------------------------------------------------------------
# Command line

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Play the game by hand on the harness's own emulator bridge. Video only, no audio.",
        epilog="\n".join(HELP_LINES), formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rom", type=Path, default=DEFAULT_ROM, help="ROM file (default: %(default)s)")
    p.add_argument("--state", type=Path, help="state file to load at start (default: power-on)")
    p.add_argument("--scale", type=int, default=3, help="window scale, nearest-neighbour (default 3)")
    p.add_argument("--states-dir", type=Path, default=DEFAULT_STATES_DIR,
                   help="where quick and named states live (default: %(default)s)")
    p.add_argument("--facts", default="raw",
                   help="facts provider, 'raw' or module:function; the function takes the bridge, "
                        "returns text lines and must be read-only (never step the emulator)")
    p.add_argument("--dump-dir", type=Path, default=DEFAULT_DUMP_DIR,
                   help="where F12 writes panel text + screenshot (default: %(default)s)")
    args = p.parse_args(argv)
    if args.scale < 1:
        p.error("--scale must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        provider = load_provider(args.facts)
    except ValueError as error:
        print(f"play.py: {error}", file=sys.stderr)
        return 2
    if not args.rom.is_file():
        print(f"play.py: ROM not found: {args.rom}", file=sys.stderr)
        return 2
    from harness.emu.bridge import MgbaBridge

    bridge = MgbaBridge(args.rom)
    label = "(power-on, nothing loaded)"
    if args.state is not None:
        try:
            bridge.load_state(args.state)
        except Exception as error:
            print(f"play.py: cannot load {args.state}: {type(error).__name__}: {error}", file=sys.stderr)
            return 2
        label = f"{args.state.stem} (loaded)"
    app = PlayApp(bridge, states_dir=args.states_dir, dump_dir=args.dump_dir, scale=args.scale,
                  provider=provider, provider_name=args.facts, state_label=label)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
