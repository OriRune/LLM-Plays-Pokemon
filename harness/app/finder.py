"""Model programs running on this computer: which are there, and which models each offers.

Only lists are asked for, and only with ``GET``: nothing here loads a model. The usual addresses are LM Studio's,
Ollama's, llama.cpp's and Strata's. A program that gives more than the plain list is asked for it (Ollama's
``/api/tags`` and LM Studio's ``/api/v0/models`` say whether a model can chat and see pictures).

Ollama's list mixes models on this computer with models in its cloud. A game sent to one of those leaves the computer,
so they are marked; models that cannot chat (embedding models) are left out.

``more_room`` is the one thing here that changes something, and only when the person presses the button for it: Ollama
loads a model with a small room (4,096 tokens) whatever the model allows and cuts what does not fit from the front,
without an error. It makes a second entry of the same model with 32,768, which takes no second copy of the model.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable

ROOM = 32_768
TIMEOUT_S = 3.0
CREATE_TIMEOUT_S = 120.0

#: (port, the program that usually answers there). LM Studio, Strata or llama.cpp, llama.cpp, Ollama.
USUAL: tuple[tuple[int, str], ...] = ((1234, "LM Studio"), (8080, "llama.cpp"), (8081, "llama.cpp"), (11434, "Ollama"))

Get = Callable[[str], Any]
_NO_CHAT = re.compile(r"embed|bge-|rerank|whisper|minilm", re.I)


@dataclass(frozen=True)
class Found:
    """One model that could play."""

    id: str
    program: str
    base_url: str
    model: str
    name: str
    pictures: bool | None = None
    """It says it can (or cannot) see pictures; None when the program does not say. The practice turns find out."""
    cloud: bool = False
    """It runs on the program maker's computers, not on this one."""
    room: int | None = None
    """Tokens it can hold as it is loaded now, when the program says."""

    def public(self) -> dict[str, Any]:
        return asdict(self)


def get_json(url: str, timeout: float = TIMEOUT_S) -> Any:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _try(get: Get, url: str) -> Any:
    try:
        return get(url)
    except (OSError, ValueError):
        return None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _rows(data: Any, key: str) -> list[dict[str, Any]]:
    rows = data.get(key) if isinstance(data, dict) else None
    return [r for r in rows or [] if isinstance(r, dict)]


def _ollama(root: str, get: Get) -> list[Found] | None:
    tags = _try(get, f"{root}/api/tags")
    if not isinstance(tags, dict) or "models" not in tags:
        return None
    out = []
    for m in _rows(tags, "models"):
        name = str(m.get("name") or m.get("model") or "")
        says = m.get("capabilities") if isinstance(m.get("capabilities"), list) else None
        families = " ".join(str(f) for f in ((m.get("details") or {}).get("families") or []))
        if not name or (says is not None and "completion" not in says) \
                or (says is None and (_NO_CHAT.search(name) or "bert" in families)):
            continue
        cloud = bool(m.get("remote_host")) or name.endswith("cloud")
        out.append(Found(f"{root}|{name}", "Ollama", f"{root}/v1", name, name.removesuffix(":latest"),
                         None if says is None else "vision" in says, cloud))
    return out


def _lm_studio(root: str, get: Get) -> list[Found] | None:
    data = _try(get, f"{root}/api/v0/models")
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return None
    out = []
    for m in _rows(data, "data"):
        name, kind = str(m.get("id") or ""), m.get("type")
        if not name or kind in ("embeddings", "embedding") or (kind is None and _NO_CHAT.search(name)):
            continue
        out.append(Found(f"{root}|{name}", "LM Studio", f"{root}/v1", name, name,
                         {"vlm": True, "llm": False}.get(str(kind)), False, _int(m.get("loaded_context_length"))))
    return out


def _plain(root: str, get: Get, program: str) -> list[Found] | None:
    data = _try(get, f"{root}/v1/models")
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return None
    out = []
    for m in _rows(data, "data"):
        name = str(m.get("id") or "")
        if not name or _NO_CHAT.search(name):
            continue
        owner = str(m.get("owned_by") or "").lower()
        who = "llama.cpp" if owner == "llamacpp" else "Strata" if "strata" in owner else program
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        shown = re.split(r"[\\/]", name)[-1].removesuffix(".gguf")
        out.append(Found(f"{root}|{name}", who, f"{root}/v1", name, shown, None, False, _int(meta.get("n_ctx"))))
    return out


def look_at(port: int, usual: str, get: Get = get_json) -> list[Found]:
    """The models of whatever answers on ``port``; an empty list when nothing does."""
    root = f"http://127.0.0.1:{port}"
    for ask in ((_ollama,) if usual == "Ollama" else (_lm_studio,) if usual == "LM Studio" else ()):
        found = ask(root, get)
        if found is not None:
            return found
    return _plain(root, get, usual if usual not in ("Ollama", "LM Studio") else "Another program") or []


def look(places: Iterable[tuple[int, str]] = USUAL, get: Get = get_json) -> list[Found]:
    """Every model found, those on this computer first."""
    places = list(places)
    with ThreadPoolExecutor(max_workers=max(1, len(places))) as pool:
        found = [f for rows in pool.map(lambda p: look_at(p[0], p[1], get), places) for f in rows]
    return sorted(found, key=lambda f: f.cloud)


# ---------------------------------------------------------------------------------------------- Ollama's room


class RoomError(Exception):
    """Ollama did not make the entry; the text is for the person."""


def roomy_name(model: str) -> str:
    """``gemma4:12b`` -> ``gemma4-12b-for-games``."""
    base = model.removesuffix(":latest")
    return re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-.") + "-for-games"


def post_json(url: str, body: dict[str, Any], timeout: float = CREATE_TIMEOUT_S) -> Any:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def more_room(base_url: str, model: str, post: Callable[[str, dict[str, Any]], Any] = post_json) -> str:
    """Make the same model with ``ROOM`` tokens in Ollama and return its name."""
    root, name = base_url.removesuffix("/v1"), roomy_name(model)
    try:
        answer = post(f"{root}/api/create", {"model": name, "from": model, "parameters": {"num_ctx": ROOM}, "stream": False})
    except urllib.error.HTTPError as exc:
        raise RoomError(f"Ollama refused (error {exc.code}). Update Ollama, then try again.") from None
    except (OSError, ValueError):
        raise RoomError("Ollama did not answer. Is it still running?") from None
    if isinstance(answer, dict) and answer.get("error"):
        raise RoomError(f"Ollama said: {str(answer['error'])[:200]}")
    return name
