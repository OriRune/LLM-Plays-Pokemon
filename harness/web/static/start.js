// The start page (WP8.63): the person's game file, the AI that plays, how much help it gets, Play. And "My games"
// (WP8.64, /games): what was played so far, to go on with. /start?go_on=GAME is the same AI and help steps for a game
// that goes on (&same=1: with the AI it has).
// Everything shown comes from GET /api/app/state; every button is one POST /api/app/... Text from outside (model and
// file names) only ever becomes a text node.
"use strict";
(() => {
const token = document.querySelector('meta[name="llmplays-token"]').content;
const main = document.getElementById("main"), going = document.getElementById("going"), told = document.getElementById("told");
let S = null;                                   // the server's state
const onGames = location.pathname === "/games", asked = new URLSearchParams(location.search);
const goOn = { id: asked.get("go_on"), same: asked.get("same") === "1", game: null };   // the game that goes on, if any
document.querySelector(`nav a[href="${onGames ? "/games" : "/start"}"]`).setAttribute("aria-current", "page");
const U = { step: 0, way: "here", found: null, looking: false, pick: null, models: null, model: null, more: false, filter: "",
            browse: null, error: null, busy: "", why: false, newKey: false, wrong: null, level: null, start: null,
            monologue: null, limit: null, starting: false, games: null, spend: {}, asks: null };

// ------------------------------------------------------------------------------------------------ small things

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(9)) if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
  return el;
}
function svg(kind) {
  const t = document.createElement("template");
  t.innerHTML = {
    tick: '<svg class="tick" viewBox="0 0 20 20" aria-hidden="true"><path d="M3 11l5 5L17 5" fill="none" stroke="#68d878" stroke-width="4"/></svg>',
    dash: '<svg class="tick" viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10h10" fill="none" stroke="#a3aecb" stroke-width="3"/></svg>',
    good: '<svg viewBox="0 0 34 34" aria-hidden="true"><circle cx="17" cy="17" r="16" fill="#68d878"/><path d="M9 18l6 6 11-13" fill="none" stroke="#080810" stroke-width="4"/></svg>',
    bad: '<svg viewBox="0 0 34 34" aria-hidden="true"><path d="M17 2l16 29H1z" fill="#f8b840"/><path d="M17 12v10m0 3v4" stroke="#080810" stroke-width="4"/></svg>',
    note: '<svg viewBox="0 0 34 34" aria-hidden="true"><circle cx="17" cy="17" r="16" fill="#68d8d0"/><path d="M17 14v12m0-18v3" stroke="#080810" stroke-width="4"/></svg>',
  }[kind];
  return t.content.firstChild;
}
const msg = (kind, title, ...text) => h("div", { class: "msg", role: kind === "bad" ? "alert" : kind === "note" ? "status" : null }, svg(kind),
  h("div", {}, h("h3", {}, title), text.filter(Boolean).map(t => h("p", {}, t))));
const button = (text, on, cls, attrs) => h("button", { type: "button", class: cls, onclick: on, "data-key": text, ...attrs }, text);
const tag = (text, cls) => h("span", { class: "tag " + (cls || "") }, text);
const check = (text, ok = true) => h("li", {}, svg(ok ? "tick" : "dash"), h("span", {}, ok ? null : h("span", { class: "sr" }, "Not: "), text));
const progress = (p, label) => h("div", { class: "road" }, h("div", { role: "progressbar", "aria-label": label, "aria-valuemin": 0,
  "aria-valuemax": 100, "aria-valuenow": p }, h("i", { style: `width:${p}%` })));
const part = job => Math.max(3, Math.min(100, Math.round(100 * (job.step || 0) / (job.steps || 1))));
const money = v => { const c = Math.round(v * 100);   // 0.9996 is $1, never "100 cents"
  return c >= 100 ? "$" + (c % 100 ? (c / 100).toFixed(2) : c / 100) : c >= 1 ? `${c} cent${c === 1 ? "" : "s"}` : "less than 1 cent"; };
const bytes = n => n >= 1e6 ? `${Math.round(n / 1048576)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;

function choices(label, items, chosen, on) {       // a group of cards, one of which is chosen: arrows move, as in any radio group
  const group = h("div", { class: "stack", role: "radiogroup", "aria-label": label });
  const open = items.filter(i => !i.off);
  for (const item of items) {
    const is = item.value === chosen;
    group.append(h("button", { type: "button", class: "pick", role: "radio", "aria-checked": String(is), disabled: item.off,
      tabindex: is || (!open.some(i => i.value === chosen) && item === open[0]) ? 0 : -1, "data-key": `${label}:${item.value}`,
      onclick: () => on(item.value),
      onkeydown: e => {
        const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
        if (!step) return;
        e.preventDefault();
        const next = open[(open.indexOf(item) + step + open.length) % open.length];
        on(next.value);
        main.querySelector(`[data-key="${CSS.escape(`${label}:${next.value}`)}"]`)?.focus();
      } },
      h("i", { class: "dot" }), h("span", {}, h("b", { class: item.plain ? "plain" : null }, item.name), item.tags,
        item.lead && h("span", { class: "lead" }, item.lead), h("span", {}, item.about))));
  }
  return group;
}

async function ask(what, body) {
  let answer;
  try {
    const r = await fetch("/api/app/" + what, { method: body ? "POST" : "GET",
      headers: { "X-Token": token, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    answer = await r.json();
  } catch {
    throw { title: "LLM Plays Pokemon is not answering", text: "It was closed, or it is starting again. Start it, then load this page again." };
  }
  if (!answer.ok) throw { title: answer.title || answer.error || "Something went wrong", text: answer.text || "" };
  return answer;
}
async function act(busy, run) {                    // one button's work: no second press while it goes, its error on the page
  if (U.busy) return;
  U.busy = busy; U.error = null; draw();
  try { await run(); } catch (e) { U.error = e && e.title ? e : { title: "Something went wrong on this page", text: "Load it again." }; if (!e.title) console.error(e); }
  U.busy = ""; draw();
  if (U.error) { tell(`${U.error.title}. ${U.error.text}`); main.querySelector('[role="alert"]')?.scrollIntoView({ block: "nearest" }); }
}
const tell = text => { told.textContent = text; };
const errorBox = (at = null) => U.error && (U.error.at ?? null) === at && msg("bad", U.error.title, U.error.text);  // `at`: shown beside its field

// ------------------------------------------------------------------------------------------------ the steps

const gameReady = () => S.game?.ok && S.points.state === "ready";
const aiReady = () => gameReady() && (goOn.game && goOn.same || !!S.ai?.result?.ok && !busyTrying());
const busyTrying = () => S.practice?.state === "going";
function goTo(step) {
  U.step = step; U.error = null; U.browse = null; draw();
  scrollTo(0, 0); main.querySelector("h1")?.focus();
  if (step === 2 && !U.found && !U.looking && U.way === "here") look();
  if (step === 2 && U.way === "online" && S.key && !U.models) loadModels();
}
function stepBar() {
  const open = [true, gameReady(), aiReady()], done = [gameReady(), aiReady(), false];
  return h("ol", { class: "steps" }, ["Your game", "Your AI", goOn.game ? "Go on" : "Play"].map((name, i) => h("li", {}, h("button", {
    type: "button", "data-key": "step" + i, class: done[i] ? "done" : null, "aria-current": U.step === i + 1 ? "step" : null,
    disabled: !open[i], onclick: () => goTo(i + 1) }, (done[i] && U.step !== i + 1 ? "✓ " : "") + name))));
}
const title = (text, under) => [h("h1", { tabindex: -1 }, text), h("p", {}, under)];

// ---------------------------------------------------------------------------------- step 1: your copy of the game

const chooseGame = (what, body) => act("game", async () => {
  const game = (await ask(what, body)).game;
  U.browse = null; U.another = false; U.wrong = game.ok ? null : game; U.why = false;
  await refresh(false);
  poll();
  tell(`${game.title}. ${game.text}`);
});
const openFolder = folder => act("folder", async () => { U.browse = await ask("game/browse", { folder: folder || null }); U.wrong = null; });

function fileList() {
  const b = U.browse;
  return [h("h2", {}, "Choose your game file"),
    b.places.length > 1 && h("div", { class: "bar", style: "margin-top:0" }, b.places.map(p => button(p.name, () => openFolder(p.path)))),
    h("p", { class: "where" }, "In ", h("b", {}, b.name)),
    h("ul", { class: "files" },
      b.parent && h("li", {}, button("↑ Up one folder", () => openFolder(b.parent))),
      b.files.map(f => h("li", {}, h("button", { type: "button", class: "game", "data-key": f.path, onclick: () => chooseGame("game/check", { path: f.path }) }, `${f.name} (${bytes(f.size)})`))),
      b.folders.map(f => h("li", {}, h("button", { type: "button", "data-key": f.path, onclick: () => openFolder(f.path) }, "▸ " + f.name))),
      !b.files.length && !b.folders.length && h("li", { class: "none" }, "Nothing to choose in this folder.")),
    h("p", { class: "small", style: "margin-top:10px" }, b.files.length ? "Game files are shown first." : "No game file here. Open a folder to look in it. If yours is still packed (it ends in .zip), unpack it first.",
      b.cut ? " This folder is very full: only its first 500 entries are shown." : ""),
    h("div", { class: "bar" }, button("Cancel", () => { U.browse = null; draw(); }))];
}
function dropBox() {
  const box = h("div", { class: "drop" }, h("h2", {}, "Drop your game file here"), h("p", {}, "It usually ends in ", h("b", {}, ".gba")),
    button(U.busy ? "One moment…" : "Choose a file", () => openFolder(null), "go", { disabled: !!U.busy }));
  box.addEventListener("dragover", e => { e.preventDefault(); box.classList.add("over"); });
  box.addEventListener("dragleave", () => box.classList.remove("over"));
  box.addEventListener("drop", e => {
    e.preventDefault(); box.classList.remove("over");
    const address = (e.dataTransfer.getData("text/uri-list") || "").split(/\r?\n/).find(l => l.startsWith("file://"));
    const file = e.dataTransfer.files[0];
    if (address) chooseGame("game/check", { path: address });
    else if (file) chooseGame("game/dropped", { name: file.name, size: file.size });
  });
  const typed = h("input", { type: "text", id: "path", "data-key": "path", autocomplete: "off", spellcheck: "false", placeholder: "/home/you/Games/game.gba" });
  return [box, h("details", {}, h("summary", {}, "Type where it is instead"), h("form", { onsubmit: e => { e.preventDefault(); if (typed.value.trim()) chooseGame("game/check", { path: typed.value }); } },
    h("label", { for: "path", class: "small" }, "The file’s address on this computer"), h("div", { class: "row" }, typed, h("button", { type: "submit" }, "Check"))))];
}
function gameBox() {
  const game = U.wrong || S.game;
  if (U.browse) return fileList();
  if (!game || U.another) return dropBox();
  if (!game.ok) return [msg("bad", game.title, game.text), h("p", { class: "small where" }, game.path),
    h("div", { class: "bar" }, button("Choose another file", () => openFolder(null), "go"),
      game.kind === "other_version" && !U.why && button("How do I tell which version I have?", () => { U.why = true; draw(); }, "link"),
      S.game?.ok && button("Keep the one I had", () => { U.wrong = null; draw(); }, "link")),
    U.why && h("p", { class: "small", style: "margin-top:12px" }, "Some emulators show it in the game’s details. The check here tells you too: choose a file and we say what it is.")];
  const p = S.points, ready = p.state === "ready";
  return [msg("good", game.title, game.text), h("p", { class: "small where" }, game.path),
    p.state === "going" ? h("div", { style: "margin-top:16px" }, h("h3", {}, "Making your starting points"), progress(part(p), "Making your starting points"),
        h("p", { class: "small" }, "We play the first minutes of the game from your file, so every game can start in a second. About 15 seconds, only this once."))
      : ready ? h("ul", { class: "checks" }, check("Game file checked"), check("Pictures read from your file"), check("Starting points made"))
      : h("div", { style: "margin-top:16px" }, msg("bad", p.state === "failed" ? "The starting points could not be made" : "The starting points are not made yet",
          p.state === "failed" ? "Your file is right, so this is our mistake. Try once more." : "It takes about 15 seconds, only this once."),
          button("Make them now", () => act("points", async () => { S = await ask("points/make", {}); poll(); }), "go")),
    h("div", { class: "bar" }, button("Next: choose your AI", () => goTo(2), "go", { disabled: !ready }),
      p.state !== "going" && button("Use a different file", () => { U.another = true; draw(); }, "link"))];
}
const stepGame = () => [title("First, your copy of the game", "You need your own game file, because we can’t give you one. It stays on this computer and is never changed."),
  h("div", { class: "two" }, h("section", { class: "frame" }, errorBox(), gameBox()),
    h("aside", { class: "frame" }, h("h2", {}, "What you’ll see"), scene(),
      h("p", { style: "margin-top:14px" }, "An AI plays the whole game by itself. You can watch it think, give it hints, or take the controls at any time.")))];

// ------------------------------------------------------------------------------------------ step 2: the AI

const look = () => { U.looking = true; return act("look", async () => {
  try { U.found = (await ask("ai/look", {})).found; } finally { U.looking = false; }
  if (!U.found.some(f => f.id === U.pick)) U.pick = U.found.find(f => !f.cloud)?.id ?? null;
}); };
const addAddress = address => act("address", async () => {
  const before = new Set((U.found || []).map(f => f.id));
  try { U.found = (await ask("ai/address", { address })).found; } catch (e) { throw { ...e, at: "address" }; }
  U.pick = U.found.find(f => !before.has(f.id))?.id ?? U.pick;
});
const loadModels = () => act("models", async () => { U.models = (await ask("online/models", {})).models; U.model = U.model || U.models[0]?.id || null; });
const tryOut = body => act("try", async () => { S = await ask("ai/try", body); U.again = false; poll(); });

function startHelp() {                          // a program shows only while its server runs: llama.cpp's offers just the model it started with
  const cmd = text => h("pre", { class: "cmd" }, h("code", {}, text));
  return h("details", {}, h("summary", {}, "How to start llama.cpp or LM Studio so they show here"),
    h("p", { class: "small", style: "margin-top:8px" }, "We see a program only while its server is running. llama.cpp’s server offers just the one model you start it with, so start it first, then press “Look again”."),
    h("h3", {}, "llama.cpp"),
    h("p", { class: "small" }, "Start its server with your model file. If the model can see pictures, add the picture file that comes with it (its name starts with mmproj):"),
    cmd("llama-server -m your-model.gguf --mmproj mmproj-your-model.gguf -c 32768 --port 8080"),
    h("p", { class: "small" }, "The number after -c is the room the model gets: 32768 fits a whole turn. With less, the practice turns tell you it only got part of what we sent. We look on ports 8080 and 8081; for any other port, type its address under “My program is not listed”."),
    h("h3", {}, "LM Studio"),
    h("p", { class: "small" }, "Load a model with its context length set to 32768 (in the settings you see when you load it), then switch on its local server in the Developer tab. We look on port 1234."),
    h("h3", {}, "Ollama"),
    h("p", { class: "small" }, "It runs by itself once it is installed, and every model you have downloaded shows here. Models marked as running in the cloud are not on this computer."));
}
function later() {
  const typed = h("input", { type: "text", id: "address", "data-key": "address", autocomplete: "off", spellcheck: "false", placeholder: "127.0.0.1:5000",
    value: U.address || "", oninput: e => { U.address = e.target.value; } });
  return [startHelp(), h("details", {}, h("summary", {}, "My program is not listed"), h("form", { onsubmit: e => { e.preventDefault(); addAddress(typed.value); } },
      h("label", { for: "address", class: "small" }, "Its address on this computer. The program shows it where you switch its server on."),
      h("div", { class: "row" }, typed, h("button", { type: "submit", disabled: !!U.busy }, U.busy === "address" ? "Looking…" : "Look there")), U.error?.at === "address" && h("div", { style: "margin-top:10px" }, errorBox("address")))),
    h("div", { class: "later" }, ["Get a model for me", "Use a model file I have"].map(t => h("div", {}, h("span", {}, t), tag("Coming later", "quiet"))))];
}
function localBox() {
  if (U.looking || (!U.found && U.busy)) return [h("h2", {}, "Looking for your models…"), h("p", {}, "We ask LM Studio, Ollama, llama.cpp and Strata what they have.")];
  if (!U.found?.length) return [U.error ? null : msg("bad", "No model is running yet", "We looked for LM Studio, Ollama, llama.cpp and Strata."),
    h("p", {}, "Open one of these programs, load a model in it, then look again. In LM Studio, also switch on its local server. llama.cpp has to be started with a model first: see how below."),
    h("div", { class: "bar" }, button("Look again", look, "go"), button("Use an online model instead", () => setWay("online"), "link")), later()];
  const seen = f => f.pictures === true ? "Can see pictures" : f.pictures === false ? "Plays from text, without the picture" : "We find out what it can do";
  const onlyCloud = U.found.every(f => f.cloud);
  return [h("h2", {}, "Which model?"), h("p", {}, onlyCloud ? "We found no model on this computer itself, only ones that run elsewhere. A llama.cpp or LM Studio model shows here once its server is running: see how below."
      : "We found these on your computer. Their own app keeps its settings; we only talk to it."),
    choices("Model", U.found.map(f => ({ value: f.id, name: f.name, plain: true, tags: [tag(f.program, "quiet"), f.cloud && [" ", tag("Runs in the cloud, not on this computer", "warn")]], about: seen(f) })),
      U.pick, v => { U.pick = v; draw(); }),
    U.found.find(f => f.id === U.pick)?.cloud && h("p", { class: "small", style: "margin-top:12px" }, "The game’s pictures and text go to the company behind it, and it counts toward your account there."),
    h("div", { class: "bar" }, button("Try it out", () => tryOut({ way: "here", id: U.pick }), "go", { disabled: !U.pick || !!U.busy }), button("Look again", look, "link")), later()];
}
function onlineBox() {
  if (!S.key || U.newKey) {
    const key = h("input", { type: "password", id: "key", "data-key": "key", autocomplete: "off", spellcheck: "false" });
    return [h("form", { onsubmit: e => { e.preventDefault(); const value = key.value; if (value.trim()) act("key", async () => { await ask("key/save", { key: value }); U.newKey = false; await refresh(false); U.models = (await ask("online/models", {})).models; U.model = U.models[0]?.id || null; }); } },
        h("label", { for: "key" }, "Your OpenRouter key"), key,
        h("p", { class: "small", style: "margin-top:6px" }, "Kept on this computer and sent only to OpenRouter. OpenRouter is a shop for AI models: you make an account, put a few dollars in, and make a key under “Keys”. ",
          h("a", { href: "https://openrouter.ai/keys", target: "_blank", rel: "noreferrer noopener" }, "Open openrouter.ai")),
        h("div", { class: "bar" }, h("button", { type: "submit", class: "go", disabled: !!U.busy }, U.busy === "key" ? "Checking…" : "Save the key"),
          U.newKey && button("Keep the old one", () => { U.newKey = false; draw(); }, "link")))];
  }
  const head = h("p", {}, svgInline(), " Your OpenRouter key is saved", S.credit !== null && S.credit !== undefined ? `, with $${S.credit.toFixed(2)} of credit left. ` : ". ",
    button("Use another key", () => { U.newKey = true; draw(); }, "link"), " ", button("Forget it", () => act("forget", async () => { S = await ask("key/forget", {}); U.models = null; }), "link"));
  if (!U.models) return [head, U.busy ? h("p", {}, "Asking OpenRouter for its models…") : button("Show the models", loadModels, "go")];
  const picks = U.models.filter(m => m.pick !== null);
  const others = U.models.filter(m => !U.filter || (m.name + " " + m.id).toLowerCase().includes(U.filter.toLowerCase()));
  if ((U.more || !picks.length) && !others.some(m => m.id === U.model)) U.model = others[0]?.id ?? null;   // what is tried is what the box shows
  const chosen = U.models.find(m => m.id === U.model);
  const option = m => h("option", { value: m.id }, m.name);
  const list = U.more || !picks.length;
  const select = h("select", { id: "model", "data-key": "model", onchange: e => { if (e.target.value === "") { U.more = true; } else U.model = e.target.value; draw(); } },
    list ? others.slice(0, 400).map(option) : [picks.map((m, i) => h("option", { value: m.id }, m.name + (i === 0 ? ", our pick to start with" : ""))), h("option", { value: "" }, "Another model…")]);
  if (!chosen) select.prepend(h("option", { value: "none", disabled: true }, "Nothing fits these words"));
  select.value = chosen ? U.model : "none";
  return [head, list && h("div", { class: "field" }, h("label", { for: "filter" }, "Search"), h("input", { type: "text", id: "filter", "data-key": "filter", autocomplete: "off", value: U.filter, oninput: e => { U.filter = e.target.value; draw(); } })),
    h("div", { class: "field" }, h("label", { for: "model" }, "Model"), select),
    chosen && h("p", { class: "small", style: "margin-top:8px" }, `${chosen.per_100 > 0 ? `About ${money(chosen.per_100)} for 100 turns` : "Free, but free models are often busy"}. ${chosen.pictures ? "Can see pictures." : "Plays from text, without the picture."}`),
    h("div", { class: "bar" }, button("Try it out", () => tryOut({ way: "online", id: U.model }), "go", { disabled: !chosen || !!U.busy }),
      list && picks.length > 0 && button("Back to our picks", () => { U.more = false; U.filter = ""; U.model = picks[0].id; draw(); }, "link")),
    h("p", { class: "small", style: "margin-top:10px" }, chosen && chosen.per_100 / 3 > 0.25 ? "This is an expensive model: 10 practice turns may cost more than 25 cents, and there we stop."
      : `It plays 10 practice turns${chosen && chosen.per_100 > 0 ? `, for about ${money(chosen.per_100 / 3)}` : ""}. We stop at 25 cents whatever happens.`)];
}
function svgInline() { const t = svg("tick"); t.style.verticalAlign = "-4px"; return t; }
const setWay = way => { U.way = way; U.error = null; draw(); if (way === "here" && !U.found) look(); if (way === "online" && S.key && !U.models) loadModels(); };

function tryingBox() {
  const p = S.practice, slow = !p.turn && p.seconds > 20;
  return [h("h2", {}, "Playing 10 practice turns"), h("p", {}, "These are real moments from the game, so we see whether it can play and how fast it is."),
    progress(part(p), "Practice turns"), h("p", { "aria-live": "polite" }, (p.text || "Starting") + (slow ? " Still working." : "")),
    p.picture && h("img", { class: "shot", src: `/api/app/practice.png?n=${p.picture}`, alt: `The game in practice turn ${p.turn || ""}` }),
    p.picture && h("p", { class: "small" }, p.thought ? `It thought: “${p.thought}”` : p.happened ? "" : "It is thinking…"),
    p.picture && p.happened && h("p", { class: "small" }, p.happened),
    p.picture && !p.thought && !p.happened && p.last_thought && h("p", { class: "small" }, `On the turn before, it thought: “${p.last_thought}”`),
    p.picture && !p.thought && !p.happened && p.last_happened && h("p", { class: "small" }, p.last_happened),
    h("div", { class: "bar" }, button("Stop", () => act("stop", async () => { S = await ask("ai/stop", {}); }), "link"))];
}
function resultBox() {
  const ai = S.ai, r = ai.result, bad = r.problems || [];
  const again = button("Try again", () => tryOut({ way: ai.way, id: ai.id }), r.ok ? null : "go", { disabled: !!U.busy });
  const other = button("Choose a different model", () => { U.again = true; U.error = null; draw(); if (U.way === "here" && !U.found) look(); if (U.way === "online" && !U.models) loadModels(); }, "link");
  const room = r.more_room && button(U.busy === "room" ? "One moment…" : "Give it more room", () => act("room", async () => { S = await ask("ai/more-room", {}); U.found = null; poll(); }), "go", { disabled: !!U.busy });
  const problems = bad.map(p => [msg("bad", p.title, p.text, p.fix)]);
  const about = `${ai.name} ${ai.way === "online" ? "on OpenRouter" : "in " + ai.program}`;
  if (!r.ok) return [problems, h("p", { class: "small where" }, about), h("div", { class: "bar", style: "margin-top:4px" }, room, room ? null : again, other)];
  const [low, high] = r.turns_an_hour || [0, 0];
  return [msg("good", r.title, about), problems,
    h("ul", { class: "checks" }, check(`Gave a usable move ${r.usable} times out of ${r.played}`),
      check(r.pictures ? "Can see the game picture" : "Cannot see the game picture: it plays from our words", r.pictures),
      check(r.room === "whole" ? "Has room for the longest turns" : "Has no room for the longest turns", r.room === "whole")),
    h("dl", { class: "sum" }, r.turns_an_hour && [h("dt", {}, "Speed"), h("dd", {}, `About ${low.toLocaleString("en")} to ${high.toLocaleString("en")} turns an hour`)],
      h("dt", {}, "Cost"), h("dd", {}, costText(false))),
    h("p", { class: "small" }, "A first estimate: some moments of the game take longer than others.", r.cost ? ` The practice cost ${money(r.cost)}.` : ""),
    r.example && [h("p", { class: "small", style: "margin:0 0 4px" }, "What it thought in one of them:"), h("blockquote", {}, r.example)],
    h("div", { class: "bar", style: "margin-top:4px" }, room && h("span", {}, room), again, other)];
}
function costText(withLimit) {
  const ai = S.ai, per = ai.result?.cost_a_turn;
  if (ai.way !== "online") return ai.cloud ? `Counts toward your ${ai.program} account` : "Free";
  const limit = U.limit ?? S.chosen.limit;
  const said = per > 0 ? `About ${money(per * 100)} for 100 turns` : "Nothing so far";
  return withLimit ? `${said}, ${limit > 0 ? `stops at $${limit}` : "no limit"}` : said;
}
function stepAI() {
  const trying = busyTrying(), result = S.ai?.result && !U.again;
  const way = trying || result ? S.ai.way : U.way;
  const broke = !trying && S.practice?.state === "failed" && !result && !U.again;
  return [title("Who should play?", goOn.game ? "The new AI takes over where the last one stopped. We try it out first, so you know whether it can play."
      : "Any AI model can be the player. We try it out first, so you know whether it can."),
    h("div", { class: "two" }, choices("Where the AI runs", [
        { value: "here", name: "On this computer", tags: tag("Free and private"), about: "Uses a model running on your own graphics card.", off: trying },
        { value: "online", name: "Online", tags: tag("Quickest to set up"), about: "Uses a strong model over the internet through your own OpenRouter account. You pay for what it uses.", off: trying },
        { value: "plan", name: "A subscription you already have", tags: tag("Coming later", "quiet"), about: "Will use the Codex app with your ChatGPT plan.", off: true },
      ], way, v => { U.again = true; setWay(v); }),
      h("section", { class: "frame" }, errorBox(),
        broke && msg("bad", "The practice turns broke off", "That is our mistake, not the model’s. Try it once more."),
        trying ? tryingBox() : result ? resultBox() : U.way === "here" ? localBox() : onlineBox(),
        result && S.ai.result.ok && !trying && h("div", { class: "bar" }, button(goOn.game ? "Next: go on with the game" : "Next: get ready to play", () => goTo(3), "go"))))];
}

// ------------------------------------------------------------------------------------------ step 3: help and play

function stepPlay() {
  if (goOn.game) return stepGoOn();
  const c = S.chosen, level = U.level ?? c.level, start = U.start ?? c.start, monologue = U.monologue ?? c.monologue, limit = U.limit ?? c.limit;
  const character = monologue !== "off";
  const rank = S.rank[level], online = S.ai.way === "online";
  const set = (k, v) => { U[k] = v; draw(); };
  const tags = { full: tag("Recommended"), own: tag("Experiment", "quiet") };
  const starting = U.starting || U.busy === "play";
  return [title("How much help should it get?", "The more help, the further it gets. You can change it later under My games."),
    h("div", { class: "two" }, h("section", { class: "stack" },
        levelCards(S.ai, tags, level, set),
        level === "own" && ownWarning(online), aboutLink(), testTable(level)),
      h("section", { class: "stack" },
        getsBox(rank, character, S.ai.pictures),
        h("div", { class: "frame" },
          talking(monologue, level, set),
          h("div", { class: "field" }, h("label", { for: "start" }, "Start from"), h("select", { id: "start", "data-key": "start", onchange: e => set("start", e.target.value) },
            h("option", { value: "beginning", selected: start === "beginning" }, "The very beginning, it picks its own name"), h("option", { value: "bedroom", selected: start === "bedroom" }, "The bedroom, skipping the introduction"))),
          online && h("div", { class: "field" }, h("label", { for: "limit" }, "Stop when this game has spent"), h("select", { id: "limit", "data-key": "limit", onchange: e => set("limit", +e.target.value) },
            S.limits.map(v => h("option", { value: v, selected: v === limit }, v > 0 ? `$${v}${turnsFor(v)}` : "No limit"))),
            h("p", { class: "small", style: "margin:6px 0 0" }, limit > 0 ? "Then the game saves and stops by itself." : "It goes on until you stop it or your credit is used up."))),
        h("div", { class: "frame" }, errorBox(), !U.error && S.playing.title && !starting && msg("bad", S.playing.title, S.playing.text),
          h("dl", { class: "sum" }, h("dt", {}, "Player"), h("dd", {}, `${S.ai.name}${online ? ", online" : S.ai.cloud ? `, in ${S.ai.program}’s cloud` : ` in ${S.ai.program}`}`), h("dt", {}, "Cost"), h("dd", {}, costText(true))),
          button(starting ? "Starting the game…" : "Play", () => play(level, start, monologue, limit), "go big", { disabled: starting || S.playing.going, "data-key": "play" }),
          S.playing.going && !starting && h("p", { class: "small", style: "margin:12px 0 0" }, "A game is going on already. To start a new one, watch it and choose “Save and stop” in its menu (≡)."),
          starting && h("p", { class: "small", style: "margin:12px 0 0" }, "This takes a few seconds. Then you see the game."))))];
}
// The three levels (S.levels, from harness/app/levels): cards to choose from, the warning on "On its own", what the AI
// gets, and how far the tested model got with each.
const NO_PICTURES = "Not for this AI: it cannot see the picture, so nothing would be left.";
const levelCards = (ai, tags, level, set) => choices("How much help", S.levels.map(l => ({ value: l.key, name: l.name, tags: tags[l.key],
  lead: l.key === "own" && !ai.pictures ? null : l.for_what, about: l.key === "own" && !ai.pictures ? NO_PICTURES : l.about,
  off: l.key === "own" && !ai.pictures })), level, v => set("level", v));
const ownWarning = online => msg("note", "An experiment, not much to watch", S.levels.find(l => l.key === "own").warning,
  online ? null : "Models on your own computer have done much less than large online ones with the same help.",
  "Full help is much more fun to watch.");
const aboutLink = () => h("p", { class: "small", style: "margin:0" },
  h("a", { href: "/static/help.html", target: "_blank", rel: "noopener", "data-key": "about-help" }, "What the help does, and what our tests show"), " (opens in a new tab)");
function getsBox(rank, character, pictures) {
  const gets = S.gets.map(g => ({ ...g, on: (g.from <= rank || (g.memory && character)) && !(g.from === 0 && !pictures)
    && !(g.notepad && character && rank < S.rank.full) }));  // below full help the personality's memory takes the notepad's place
  const missing = gets.filter(g => !g.on).map(g => {
    const li = check(g.from === 0 && !pictures ? `${g.text} (this AI cannot see pictures)` : g.text, false); li.className = "off"; return li; });
  return h("div", { class: "frame" }, h("h2", {}, "What the AI gets"), h("ul", { class: "sees" }, gets.filter(g => g.on).map(g => check(g.text))),
    missing.length > 0 && [h("h3", { class: "less" }, "Not at this level"), h("ul", { class: "sees" }, missing)]);
}
function testTable(chosen) {
  const now = S.levels.find(l => l.key === chosen);
  const cell = (l, ok) => h("td", { class: l.key === chosen ? "on" : null }, svg(ok ? "tick" : "dash"), h("span", { class: "sr" }, ok ? "reached" : "not reached"));
  return h("div", { class: "frame" }, h("h3", {}, "How far a strong model got in our test"),
    h("table", { class: "reached" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Step"), S.levels.map(l => h("th", { scope: "col", class: l.key === chosen ? "on" : null }, l.name)))),
      h("tbody", {}, S.steps.map((step, i) => h("tr", {}, h("th", { scope: "row" }, `${i + 1}. ${step}`), S.levels.map(l => cell(l, i < l.reached)))),
        h("tr", { class: "turns" }, h("th", { scope: "row" }, "Turns played"), S.levels.map(l => h("td", { class: l.key === chosen ? "on" : null }, String(l.turns)))))),
    now && h("p", { style: "margin:12px 0 6px" }, `With ${now.name}, it ${now.result}.`),
    h("p", { class: "small", style: "margin:0" }, `${S.tested}. One game says little: another game can go much better or worse, and yours will differ.`));
}
// How much it talks (S.chosen.monologue; harness/app/gameconfig MONOLOGUES): off is no personality at all. A personality
// needs a memory of its own: with less than full help, it brings one (the notepad's place).
const TALK = [
  { value: "off", name: "Off", about: "Plays quietly, no personality." },
  { value: "low", name: "Low", about: "Speaks up at the big moments." },
  { value: "high", name: "High", about: "Comments on battles, new places, people and finds.", tag: "Recommended" },
  { value: "always", name: "Always", about: "Talks through nearly every move." },
];
const talking = (monologue, level, set) => h("fieldset", { class: "talk" },
  h("legend", {}, "How much it talks"),
  h("p", { class: "small" }, "With a personality it makes up a character for itself and comments as it plays."),
  TALK.map(t => h("label", { class: "opt" },
    h("input", { type: "radio", name: "monologue", value: t.value, "data-key": "monologue:" + t.value, checked: monologue === t.value,
      onchange: () => set("monologue", t.value) }),
    h("span", {}, h("b", {}, t.name), t.tag ? [" ", tag(t.tag)] : null, h("span", {}, t.about)))),
  monologue !== "off" && level !== "full" && h("p", { class: "small" }, "To remember who it is, it also keeps a memory of its own, which helps it a little."));
function turnsFor(v) {
  const per = S.ai.result?.cost_a_turn;
  if (!(per > 0)) return "";
  const n = v / per, step = n >= 2000 ? 500 : n >= 200 ? 100 : 10;
  return `, about ${Math.max(1, Math.round(n / step) * step).toLocaleString("en")} turns`;
}
const play = (level, start, monologue, limit) => act("play", async () => { S = await ask("play", { level, start, monologue, limit }); U.starting = true; poll(); });

// ------------------------------------------------------------------------------------------ going on with a game

const MORE = [1, 2, 5, 10, 0];                   // dollars it may spend from now on; 0: no limit
const moreOptions = (chosen, keep) => [keep && h("option", { value: "keep", selected: chosen === "keep" }, keep),
  MORE.map(v => h("option", { value: v, selected: v === chosen }, v > 0 ? `$${v} more` : "No limit"))];
const moreOf = e => e.target.value === "keep" ? "keep" : +e.target.value;
const left = g => g.limit > 0 ? `Keep the limit: $${Math.max(0, g.limit - g.spent).toFixed(2)} left of $${+g.limit.toFixed(2)}` : "No limit, as before";

function goOnWith(body) { return act("play", async () => { S = await ask("games/continue", body); U.starting = true; poll(); }); }
function stepGoOn() {
  const g = goOn.game, ai = goOn.same ? g.ai : S.ai, online = ai.way === "online";
  const level = U.level ?? g.level ?? "full", monologue = U.monologue ?? g.monologue ?? (g.character ? "high" : "off");
  const character = monologue !== "off";
  const keep = goOn.same && !g.limit_reached, more = U.limit ?? (keep ? "keep" : 1);
  const starting = U.starting || U.busy === "play", less = S.rank[level] < S.rank[g.level ?? "full"]
    || (g.character && !character && level !== "full");  // below full help its memory came with the personality
  const set = (k, v) => { U[k] = v; draw(); };
  return [title("Go on with this game", "It goes on from its last save. You can change how much help it gets first."),
    h("div", { class: "two" }, h("section", { class: "stack" },
        levelCards(ai, g.level ? { [g.level]: tag("As before", "quiet") } : {}, level, set),
        level === "own" && ownWarning(online), aboutLink(),
        less && msg("bad", "It will forget what it wrote down", "Its goals and its memory belong to the help it has now. They do not come back if you choose more help again later.")),
      h("section", { class: "stack" },
        h("div", { class: "frame" }, gameHead(g)),
        h("div", { class: "frame" },
          talking(monologue, level, set),
          online && h("div", { class: "field" }, h("label", { for: "more" }, "How much may it spend from now on?"),
            h("select", { id: "more", "data-key": "more", onchange: e => set("limit", moreOf(e)) }, moreOptions(more, keep && left(g))),
            h("p", { class: "small", style: "margin:6px 0 0" }, more === 0 ? "It goes on until you stop it or your credit is used up." : "Then the game saves and stops by itself."))),
        h("div", { class: "frame" }, errorBox(), !U.error && S.playing.title && !starting && msg("bad", S.playing.title, S.playing.text),
          h("dl", { class: "sum" }, h("dt", {}, "Player"), h("dd", {}, aiWords(ai)),
            h("dt", {}, "Cost"), h("dd", {}, !online ? (ai.cloud ? `Counts toward your ${ai.program} account` : "Free")
              : (goOn.same ? g.ai.cost_a_turn : S.ai.result?.cost_a_turn) > 0 ? `About ${money((goOn.same ? g.ai.cost_a_turn : S.ai.result.cost_a_turn) * 100)} for 100 turns` : "Not known yet")),
          button(starting ? "Starting the game…" : "Go on", () => goOnWith({ id: g.id, other: !goOn.same, level, ...(U.monologue ? { monologue } : {}), ...(online && more !== "keep" ? { more } : {}) }),
            "go big", { disabled: starting || S.playing.going, "data-key": "play" }),
          S.playing.going && !starting && h("p", { class: "small", style: "margin:12px 0 0" }, "A game is going on already. Watch it and save and stop it there first."),
          starting && h("p", { class: "small", style: "margin:12px 0 0" }, "This takes a few seconds. Then you see the game."))))];
}

// ---------------------------------------------------------------------------------------------------- my games

const aiWords = ai => `${ai.name}${ai.way === "online" ? ", online" : ai.cloud ? `, in ${ai.program}’s cloud` : ai.program ? ` in ${ai.program}` : ""}`;
function since(seconds) {
  const gone = Date.now() / 1000 - seconds, day = d => new Date(d * 1000).toDateString();
  if (gone < 90) return "just now";
  if (gone < 3600) return `${Math.round(gone / 60)} minutes ago`;
  const clock = new Date(seconds * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (day(seconds) === day(Date.now() / 1000)) return `today at ${clock}`;
  if (day(seconds) === day(Date.now() / 1000 - 86400)) return `yesterday at ${clock}`;
  return new Date(seconds * 1000).toLocaleDateString([], { day: "numeric", month: "long", year: "numeric" });
}
const gameHead = g => [g.picture && h("img", { class: "shot", src: g.picture, width: 240, height: 160, alt: `The game’s last picture, in ${g.place}` }),
  h("h2", {}, g.place), h("p", { style: "margin:0" }, `Turn ${g.turn.toLocaleString("en")}, `,
    g.badges ? `${g.badges} badge${g.badges === 1 ? "" : "s"}` : `no badge yet (${g.steps[0]} of ${g.steps[1]} steps to the first)`)];
function gameCard(g) {
  const asks = U.asks === g.id, starting = U.starting || U.busy === "play", more = U.spend[g.id] ?? 1;
  return h("article", { class: "frame game", "aria-label": `Game in ${g.place}` }, h("div", {}, gameHead(g)),
    h("dl", { class: "sum" }, h("dt", {}, "Player"), h("dd", {}, aiWords(g.ai)),
      h("dt", {}, "Help"), h("dd", {}, (g.level_name || "Its own mix") + (g.character ? ", with a personality" : "")),
      h("dt", {}, "Spent"), h("dd", {}, g.ai.way === "online" ? `${g.spent > 0 ? money(g.spent) : "Nothing"}${g.limit > 0 ? `, limit $${+g.limit.toFixed(2)}` : ""}` : g.ai.cloud ? `Counts toward your ${g.ai.program} account` : "Free"),
      h("dt", {}, "Last played"), h("dd", {}, g.going ? "now" : since(g.played))),
    g.going ? h("p", {}, h("b", {}, "It is being played right now.")) : h("p", { class: "small" }, g.why),
    asks && h("div", { class: "field", style: "margin:0 0 14px" }, h("label", { for: "more-" + g.id }, "How much may it spend from now on?"),
      h("select", { id: "more-" + g.id, "data-key": "more:" + g.id, onchange: e => { U.spend[g.id] = moreOf(e); draw(); } }, moreOptions(more))),
    U.error?.game === g.id && msg("bad", U.error.title, U.error.text),
    h("div", { class: "bar" }, g.going ? h("a", { class: "btn go", href: "/display" }, "Watch it")
      : [button(starting && U.goes === g.id ? "Starting the game…" : asks ? "Go on" : "Continue", () => {
            if (g.limit_reached && !asks) { U.asks = g.id; U.error = null; draw(); main.querySelector(`[data-key="${CSS.escape("more:" + g.id)}"]`)?.focus(); return; }
            U.goes = g.id; goOnWith({ id: g.id, ...(asks ? { more } : {}) }).then(() => { if (U.error) { U.error.game = g.id; draw(); } });
          }, "go", { disabled: starting || S.playing.going, "data-key": "go:" + g.id }),
         h("a", { class: "btn", href: `/start?go_on=${encodeURIComponent(g.id)}` }, "Continue with a different AI"),
         h("a", { class: "link", href: `/start?go_on=${encodeURIComponent(g.id)}&same=1` }, "Change its help first")]));
}
function gamesPage() {
  const stray = U.error && !U.error.game && errorBox();
  return [title("My games", "Every game is saved as it goes. Pick one up where it stopped."), stray,
    !U.error && S.playing.title && !U.starting && msg("bad", S.playing.title, S.playing.text),
    S.playing.going && !U.games.some(g => g.going) && h("div", { class: "frame" }, h("h2", {}, "A game has just started"), h("p", {}, "It shows up here after its first turn. The introduction can take a minute or two."), h("a", { class: "btn go", href: "/display" }, "Watch it")),
    U.games.length ? h("div", { class: "games" }, U.games.map(gameCard))
      : !S.playing.going && h("div", { class: "frame" }, h("h2", {}, "No game yet"), h("p", {}, "Games you start show up here."), h("a", { class: "btn go", href: "/start" }, "Start a new game"))];
}
const loadGames = async () => { U.games = (await ask("games")).games; goOn.game = goOn.id ? U.games.find(g => g.id === goOn.id) || null : null; };

// ------------------------------------------------------------------------------------------------- the picture

const C = { g: "#78c860", g2: "#68b850", p: "#e8d898", p2: "#d8c480", t: "#287848", t2: "#48a058", tr: "#805838", w: "#f0f0e8", r1: "#e05848", r2: "#b03838", b1: "#5888d8", b2: "#3860a8", k: "#202030" };
let canvas = null, pos = [7, 6], goal = 0, tick = 0;
const ROUTE = [[7, 6], [7, 8], [12, 6], [4, 6], [4, 5], [4, 6], [7, 6], [7, 5]];
function scene() {                               // our own drawing, nothing from the game
  canvas = canvas || h("canvas", { width: 240, height: 160, role: "img", "aria-label": "A drawing: a small pixel town with a player walking" });
  paint(...pos);
  return canvas;
}
function paint(px, py) {
  const g = canvas.getContext("2d"), R = (f, x, y, w, hh) => { g.fillStyle = f; g.fillRect(x, y, w, hh); };
  R(C.g, 0, 0, 240, 160);
  for (let y = 0; y < 10; y++) for (let x = 0; x < 15; x++) if ((x * 7 + y * 5) % 4 === 0) { R(C.g2, x * 16 + 5, y * 16 + 6, 2, 3); R(C.g2, x * 16 + 8, y * 16 + 5, 2, 4); }
  for (let y = 5; y < 10; y++) R(C.p, 112, y * 16, 16, 16);
  for (let x = 2; x < 14; x++) R(C.p, x * 16, 96, 16, 16);
  R(C.p2, 32, 110, 192, 2); R(C.p, 64, 80, 16, 16); R(C.p, 176, 80, 16, 16);
  const house = (x, y, a, b) => { R("#00000030", x + 4, y + 46, 64, 6); R(a, x, y, 64, 22); R(b, x, y + 16, 64, 6); R("#ffffff50", x, y, 64, 3); R(C.w, x + 2, y + 22, 60, 26); R("#c8c8c0", x + 2, y + 44, 60, 4);
    R(C.k, x + 24, y + 30, 14, 18); R("#a87848", x + 26, y + 32, 10, 16); for (const d of [7, 45]) { R(C.k, x + d, y + 28, 12, 10); R("#a8e0f0", x + d + 1, y + 29, 10, 8); } };
  house(40, 32, C.r1, C.r2); house(152, 32, C.b1, C.b2);
  const tree = (x, y) => { R("#00000030", x + 1, y + 13, 15, 4); R(C.tr, x + 6, y + 11, 5, 5); R(C.t, x, y + 2, 16, 10); R(C.t, x + 3, y - 2, 10, 4); R(C.t2, x + 3, y, 7, 5); R("#78c878", x + 4, y + 1, 3, 2); };
  for (let x = 0; x < 15; x++) if (x !== 7) tree(x * 16, 0);
  for (let y = 1; y < 10; y++) { tree(0, y * 16); tree(224, y * 16); }
  for (const x of [1, 2, 3, 4, 10, 11, 12, 13]) tree(x * 16, 146);
  for (let y = 7; y < 9; y++) for (let x = 2; x < 6; x++) { const X = x * 16, Y = y * 16; R("#48a048", X, Y, 16, 16); for (let i = 0; i < 4; i++) { R("#309038", X + i * 4, Y + 6, 2, 10); R("#88d868", X + i * 4 + 1, Y + 3, 2, 6); } }
  for (const [a, b] of [[9, 5], [10, 5], [12, 8], [11, 8]]) { R("#f06878", a * 16 + 4, b * 16 + 5, 4, 4); R("#f8f070", a * 16 + 5, b * 16 + 6, 2, 2); }
  R(C.tr, 166, 132, 3, 8); R("#b88858", 160, 122, 16, 11); R(C.w, 162, 125, 12, 2); R(C.w, 162, 129, 8, 2);
  const X = Math.round(px * 16), Y = Math.round(py * 16) - 5, st = Math.floor(tick / 8) % 2;
  R("#00000040", X + 3, Y + 18, 11, 3); R("#283060", X + 4, Y + 15, 3, st ? 5 : 4); R("#283060", X + 9, Y + 15, 3, st ? 4 : 5); R("#68d8d0", X + 3, Y + 9, 10, 7);
  R("#f8c8a0", X + 1, Y + 10, 2, 4); R("#f8c8a0", X + 13, Y + 10, 2, 4); R("#f8c8a0", X + 4, Y + 3, 8, 6); R("#f8b840", X + 3, Y, 10, 4); R("#b87818", X + 3, Y + 3, 10, 1); R(C.k, X + 5, Y + 5, 1, 2); R(C.k, X + 10, Y + 5, 1, 2);
}
if (!matchMedia("(prefers-reduced-motion: reduce)").matches) setInterval(() => {
  if (!canvas?.isConnected || document.hidden) return;
  tick++;
  const to = ROUTE[goal];
  for (const k of [0, 1]) { const d = to[k] - pos[k]; if (Math.abs(d) > .01) { pos[k] += Math.sign(d) * Math.min(.07, Math.abs(d)); paint(...pos); return; } }
  if (tick % 60 === 0) goal = (goal + 1) % ROUTE.length;
}, 33);

// ---------------------------------------------------------------------------------------------------- drawing

function draw() {
  const at = document.activeElement, key = at && main.contains(at) ? at.getAttribute("data-key") : null;
  const caret = key && at.tagName === "INPUT" && !["checkbox", "radio"].includes(at.type) ? [at.value, at.selectionStart] : null;
  const opened = [...main.querySelectorAll("details")].map(d => d.open), scroll = main.querySelector(".files")?.scrollTop || 0;
  if (!S) { main.replaceChildren(errorBox() || h("p", {}, "One moment…")); return; }
  const page = onGames ? gamesPage() : [null, stepGame, stepAI, stepPlay][U.step]();
  const banner = !onGames && goOn.game && U.step < 3 && h("p", { class: "goon" }, `You are choosing who goes on with your game in ${goOn.game.place.replace(/^The /, "the ")}. `, h("a", { href: "/games" }, "Leave it as it is"));
  main.replaceChildren(...[!onGames && stepBar(), banner, page].flat(9).filter(Boolean));
  going.replaceChildren(...(S.playing.going && !U.starting && !onGames ? [h("span", {}, "A game is going on."), h("a", { class: "btn go", href: "/display" }, "Watch it")] : []));
  main.querySelectorAll("details").forEach((d, i) => { d.open = !!opened[i]; });
  const list = main.querySelector(".files"); if (list && U.busy !== "folder") list.scrollTop = 0; else if (list) list.scrollTop = scroll;
  if (key) {
    const el = main.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (el && !el.disabled) { if (caret && el.tagName === "INPUT") { el.value = caret[0]; } el.focus({ preventScroll: true }); if (caret && !["checkbox", "radio"].includes(el.type)) el.setSelectionRange(caret[1], caret[1]); }
  }
}
let last = "", timer = 0;
async function refresh(redraw = true) {
  S = await ask("state");
  const now = JSON.stringify(S);
  if (redraw && now !== last) draw();
  last = now;
}
function poll() {                                // only while something is going on
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const was = S, wasTrying = busyTrying();
    try { if (!U.busy) await refresh(); } catch (e) { U.error = e; U.starting = false; draw(); return; }
    if (U.starting) {
      if (S.playing.state === "running") { location.href = "/display"; return; }
      if (["failed", "ended"].includes(S.playing.state)) { U.starting = false; draw(); }
    }
    if (onGames && (was.playing.going || S.playing.going) && !U.starting) {
      const before = JSON.stringify(U.games);
      try { await loadGames(); if (JSON.stringify(U.games) !== before || was.playing.going !== S.playing.going) draw(); } catch { /* the next look */ }
    }
    if (was.points.state === "going" && S.points.state !== "going") tell(S.points.state === "ready" ? "Starting points made." : "The starting points could not be made.");
    if (wasTrying && !busyTrying()) tell(S.ai?.result?.title || "The practice turns have ended.");
    if (S.points.state === "going" || busyTrying() || U.starting || S.playing.going) poll();
  }, S.points.state === "going" || busyTrying() || U.starting ? 700 : 5000);
}
(async () => {
  try { await refresh(false); } catch (e) { U.error = e; draw(); return; }
  if (onGames || goOn.id) {
    try { await loadGames(); } catch (e) { U.error = e; U.games = []; }
    if (onGames) { draw(); poll(); return; }
    if (!goOn.game) U.error = { title: "This game is not there any more", text: "You can start a new one here." };
  }
  if (S.ai) U.way = S.ai.way;
  if (goOn.game && !goOn.same && !busyTrying()) U.again = true;   // another AI is wanted: show the lists, not the last result
  U.step = goOn.game && !goOn.same && gameReady() ? 2 : aiReady() ? 3 : gameReady() ? 2 : 1;
  draw(); poll();
  if (U.step === 2 && (!S.ai?.result || U.again) && !busyTrying()) { const e = U.error; setWay(U.way); U.error = e; draw(); }
})();
})();
