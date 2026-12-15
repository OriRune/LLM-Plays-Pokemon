/* LLM Plays Pokemon: the display (WP8.32). It only draws what the server's view model says (harness/web/view.py);
   every choice of what to show is made there. Text from the run is always set with textContent.

   WP8.44 adds what only the page can decide: how long each comment stays (the viewer's settings, kept in this
   browser's localStorage and overridable in the URL), the queue of milestone cards, the story sheet's chapters,
   and the layouts: ?layout=stream (no controls), obs (a fixed 1920x1080 screen), obs-game (the picture alone),
   obs-chat (the model's words alone), each with &bg=transparent|solid|rrggbb. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const TOKEN = document.querySelector('meta[name="llmplays-token"]').content;
  const params = new URLSearchParams(location.search);
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const LAYOUT = params.get("layout") || "";
  const OBS = ["obs", "obs-game", "obs-chat"].includes(LAYOUT);
  if (LAYOUT === "stream" || OBS) document.body.classList.add("stream");
  if (OBS) document.body.classList.add("obs", `layout-${LAYOUT}`);
  const BG = params.get("bg") || "";
  if (BG === "transparent") { document.documentElement.classList.add("clear"); document.body.classList.add("clear"); }
  else if (/^#?[0-9a-fA-F]{6}$/.test(BG)) { document.documentElement.style.background = document.body.style.background = "#" + BG.replace("#", ""); document.body.style.backgroundImage = "none"; }

  // Served by the app (WP8.64, `python -m harness app`): the same page in plain words. `W(usual, plain)` is every text
  // that differs; nothing else about the page does, and without the app nothing changes.
  const APP = (document.querySelector('meta[name="llmplays-app"]') || {}).content === "1" && !OBS;
  const W = (usual, plain) => (APP ? plain : usual);
  // what the page says after a button, in the app; a button without an entry says nothing
  const PLAIN_SAID = { pause: "It pauses after this turn.", resume: "The AI plays on.", step: "One turn, then it waits again.",
    hint: "Your hint is on its way. The AI reads it on its next turn.", goals: "The goals change before the next turn.", pinned: "The goals change before the next turn.",
    save: "It saves at the end of this turn.", quit: "It finishes this turn, saves and stops.", cards: "They come at the end of this turn.",
    "control pause": "It pauses after this turn.", "control play": "You have the controls: arrows, Z (A), X (B), Enter (START), Backspace (SELECT).",
    "control release": "The AI has the controls again.", "inspect start": "Look around as you like. “Done” puts the game back.", "inspect end": "The game is put back as it was." };

  const state = {};
  let viewed = false;        // the server's whole view has arrived at least once (cards and comments count from it)
  let lastToast = null;      // the newest toast seq already handled (null until the first view)
  let bubbleText = null, typer = null;
  let gameW = 240, gameH = 160;

  /* ------------------------------------------------------- the viewer's settings */
  // Per browser (localStorage, which may be missing or refuse: every use is wrapped), and per URL for OBS sources,
  // which have no controls: dwell_min, dwell_max, cps, extra, wait, typing (0/1), cards (0/1), card_s.
  const VIEWER_KEY = "llmplays.viewer.v1";
  const SETTINGS = {
    dwellMin: { def: 4, min: 1, max: 60, url: "dwell_min", label: "Shortest time a comment stays (seconds)" },
    dwellMax: { def: 20, min: 2, max: 120, url: "dwell_max", label: "Longest time a comment stays (seconds)" },
    cps: { def: 15, min: 3, max: 60, url: "cps", label: "Reading speed (characters a second)" },
    extra: { def: 1.5, min: 0, max: 10, url: "extra", label: "Extra time for every comment (seconds)" },
    maxWaiting: { def: 5, min: 0, max: 30, url: "wait", label: "Comments that may wait their turn (older ones are dropped; 0: always the newest)" },
    typing: { def: true, url: "typing", label: "Type comments out" },
    cards: { def: true, url: "cards", label: "Show a card when a milestone or badge is reached" },
    cardS: { def: 5, min: 1, max: 30, url: "card_s", label: "How long a milestone card stays (seconds)" },
  };
  function settle(key, v) {
    const d = SETTINGS[key];
    if (typeof d.def === "boolean") return v === true || v === "1" || v === "true" ? true : v === false || v === "0" || v === "false" ? false : d.def;
    const n = typeof v === "number" ? v : parseFloat(v);
    return Number.isFinite(n) ? Math.max(d.min, Math.min(d.max, n)) : d.def;
  }
  function readSaved() {
    try { const v = JSON.parse(localStorage.getItem(VIEWER_KEY) || "{}"); return v && typeof v === "object" ? v : {}; } catch (e) { return {}; }
  }
  function loadSettings() {
    const saved = readSaved(), out = {};
    for (const k of Object.keys(SETTINGS)) out[k] = settle(k, k in saved ? saved[k] : SETTINGS[k].def);
    for (const k of Object.keys(SETTINGS)) if (params.has(SETTINGS[k].url)) out[k] = settle(k, params.get(SETTINGS[k].url));
    if (out.dwellMax < out.dwellMin) out.dwellMax = out.dwellMin;
    return out;
  }
  function saveSettings(values) {
    try { localStorage.setItem(VIEWER_KEY, JSON.stringify(values)); return true; } catch (e) { return false; }
  }
  let S = loadSettings();
  const clamp = (lo, hi, x) => Math.max(lo, Math.min(hi, x));
  const dwellMs = (text) => 1000 * clamp(S.dwellMin, S.dwellMax, S.extra + String(text || "").length / S.cps);

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const fmt = (n) => (typeof n === "number" ? n.toLocaleString("en-US") : "-");
  const iconUrl = (key) => `/icon/${encodeURIComponent(key)}`;

  /* ------------------------------------------------------------------ server */

  async function post(action, body) {
    try {
      const r = await fetch(`/api/${action}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN }, body: JSON.stringify(body || {}) });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data.ok) {
        if (APP) console.warn(action, data.error || r.status);
        notice(W(data.error || `could not ${action} (${r.status})`, "That did not work just now. Try it again in a moment."), true); return null;
      }
      const said = W(data.said, PLAIN_SAID[body && body.mode ? `${action} ${body.mode}` : action]);
      if (said) notice(said);
      return data;
    } catch (e) { notice(W(`could not reach the viewer: ${e}`, "LLM Plays Pokemon does not answer. Is it still open on your computer?"), true); return null; }
  }

  function connect() {
    const es = new EventSource(`/events?token=${encodeURIComponent(TOKEN)}`);
    es.addEventListener("view", (e) => { const v = JSON.parse(e.data); for (const k of Object.keys(v)) state[k] = v[k]; viewed = true; renderAll(); $("#liveDot").classList.remove("off"); });
    es.addEventListener("patch", (e) => { const p = JSON.parse(e.data); for (const k of Object.keys(p)) { state[k] = p[k]; render(k); } });
    es.addEventListener("frame", (e) => { const g = $("#game"); g.src = "data:image/png;base64," + e.data; if (g.hidden) { g.hidden = false; renderLink(); } });
    es.onopen = () => $("#liveDot").classList.remove("off");
    es.onerror = () => { $("#liveDot").classList.add("off"); };
  }

  /* ------------------------------------------------------------------ render */

  const renderers = { link: renderLink, top: renderTop, control: renderControl, place: renderPlace, goals: renderGoals,
    now: renderNow, party: renderParty, story: renderStory, toast: renderToast, end: renderEnd, cards: renderCards,
    inspect: renderLook, milestones: renderMilestones, comments: renderComments, turns: renderFeed, thinking: renderLiveThinking };
  function render(k) { const f = renderers[k]; if (f) f(); }
  function renderAll() { for (const k of Object.keys(renderers)) render(k); fitGame(); }

  function renderLink() {
    const link = state.link || {}, g = $("#game");
    const showPic = !g.hidden && link.state !== "waiting";
    $("#nogame").hidden = showPic;
    if (!showPic) {
      $("#nogameHead").textContent = link.state === "waiting" ? W("NO LIVE RUN", "NO GAME IS GOING ON") : link.state === "attached" ? "WAITING FOR THE GAME" : W("RUN ENDED", "THE GAME HAS STOPPED");
      $("#nogameText").textContent = W(link.message || (link.state === "attached" ? `Attached to ${link.run}: the picture comes with the next frame.` : ""),
        link.state === "waiting" ? "Start a new one, or go on with one of yours." : link.state === "attached" ? "The picture comes in a moment." : "");
      if (APP) { $("#nogameLinks").hidden = link.state === "attached"; if (link.state === "waiting") askWhy(); }
    }
    if (link.state === "waiting") g.hidden = true;
    const nothing = APP && link.state === "waiting";
    if (nothing !== document.body.classList.contains("nothing")) {
      document.body.classList.toggle("nothing", nothing);   // nothing to show: no empty panels
      fitGame();
    }
  }

  // the app knows more than "no run yet": a game that is just starting, or why it could not start
  let askT = null;
  function askWhy() {
    if (askT) return;
    askT = setTimeout(() => { askT = null; if ((state.link || {}).state === "waiting") askWhy(); }, 2000);
    fetch("/api/app/state", { headers: { "X-Token": TOKEN } }).then((r) => r.json()).then((s) => {
      if ((state.link || {}).state !== "waiting" || !s.playing) return;
      const p = s.playing;
      $("#nogameHead").textContent = p.going ? "THE GAME IS STARTING" : p.title ? p.title.toUpperCase() : "NO GAME IS GOING ON";
      $("#nogameText").textContent = p.going ? "This takes a few seconds." : p.text || "Start a new one, or go on with one of yours.";
      $("#nogameLinks").hidden = !!p.going;
    }).catch(() => {});
  }

  function renderTop() {
    const t = state.top || {};
    $("#model").textContent = W(t.model, String(t.model || "").split("/").pop()) || "-";
    $("#where").textContent = W(t.where ? `· ${t.where}` : "", t.where === "hosted" ? "· online" : "");
    $("#turnNo").textContent = t.turn ? fmt(t.turn) : "-";
    $("#endsWrap").hidden = APP || !(typeof t.budget === "number");
    $("#ends").textContent = fmt(t.budget);
    if (APP && t.spend) {   // the meter's count against the limit: every call of the whole game, as the limit counts
      $("#costWrap").firstChild.textContent = "spent ";
      $("#costWrap").hidden = false;
      $("#cost").textContent = `$${t.spend.spent.toFixed(2)} of $${+t.spend.limit.toFixed(2)}`;
    } else {
      if (APP) $("#costWrap").firstChild.textContent = "cost this time ";   // My games shows the whole game's
      $("#costWrap").hidden = !(typeof t.cost_usd === "number");
      if (typeof t.cost_usd === "number") $("#cost").textContent = "$" + t.cost_usd.toFixed(t.cost_usd < 1 && !(APP && t.cost_usd >= 0.01) ? 4 : 2);
    }
    const sel = $("#speed");
    if (typeof t.speed === "number" && document.activeElement !== sel) {
      const v = String(t.speed === 0 ? 0 : t.speed);
      if (![...sel.options].some((o) => o.value === v)) sel.appendChild(new Option(`x${v}`, v));
      sel.value = v;
    }
    tickClock();
  }

  function hms(s) { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60; return `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`; }
  function tickClock() {
    const t = state.top || {}, ended = state.end;
    $("#clockWrap").hidden = !(typeof t.started_at === "number") || !!ended;
    if (typeof t.started_at === "number") $("#clock").textContent = hms(Date.now() / 1000 - t.started_at);
    const now = state.now || {};
    if (now.thinking && typeof now.status_since === "number") {
      const secs = Math.max(0, Date.now() / 1000 - now.status_since).toFixed(1);
      const t2 = $("#ticker"); t2.textContent = "";
      t2.appendChild(document.createTextNode(`${W(now.status, String(now.status || "").replace(/ the prompt/, "").replace(/^(thinking back): .*/, "$1")) || "thinking…"} ${secs} s `));
      if (now.ticker && !liveShown()) t2.appendChild(el("i", null, `· ${now.ticker}`));
    }
  }

  function renderControl() {
    const c = state.control || {}, b = $("#band"), ended = !!state.end;
    if (c.looking && !ended) { b.hidden = false; b.className = "band look"; b.textContent = c.look_live ? "LOOKING AROUND · put back exactly after" : "LOOKING AROUND AFTER THIS TURN"; }
    else if (c.playing) { b.hidden = false; b.className = "band play"; b.textContent = "YOU ARE PLAYING · arrows, Z, X, Enter"; }
    else if (c.stepping) { b.hidden = false; b.className = "band step"; b.textContent = "ONE TURN, THEN PAUSED"; }
    else if (c.paused && !ended) { b.hidden = false; b.className = "band"; b.textContent = c.held ? "PAUSED" : "PAUSING AFTER THIS TURN"; }
    else b.hidden = true;
    $("#pauseBtn").textContent = c.paused || c.playing || c.looking ? "▶ Resume" : "❚❚ Pause";
    $("#takeBtn").textContent = c.looking ? "Done looking" : c.playing ? "Back to the AI" : "Take control";
    $("#pad").classList.toggle("on", !!(c.playing || c.looking));
    $("#giveBack").textContent = c.looking ? "Done" : "Give back";
    $("#cardsBtn").hidden = !c.looking;
    $("#stepBtn").hidden = !(c.paused && !c.playing && c.can_send);
    $("#stepBtn").disabled = !!c.stepping;
    for (const id of ["#pauseBtn", "#hintBtn", "#goalsBtn", "#takeBtn"]) $(id).disabled = !c.can_send;
    $("#quitBtn").disabled = !c.can_send;
    for (const b of document.querySelectorAll("#menu .needs-run")) b.disabled = !c.can_send;
  }

  function splitPlace(text) {
    const m = /^(.*?)\s*\(([^()]*part)\)$/.exec(text || "");
    return m ? [m[1], m[2]] : [text || "", ""];
  }
  function renderPlace() {
    const p = state.place || {};
    const [name, part] = splitPlace(p.place);
    $("#place").textContent = name || "-";
    $("#part").textContent = part;
    const box = $("#badges"); box.textContent = "";
    const badges = p.badges || [];
    box.setAttribute("aria-label", `Badges: ${badges.filter((x) => x.have).length} of ${badges.length}`);
    badges.forEach((bd, i) => {
      let node;
      if (bd.icon) { node = el("img", "badge" + (bd.have ? "" : " missing")); node.src = iconUrl(bd.icon); node.alt = bd.have ? bd.name : `${bd.name}: not won yet`; }
      else node = el("span", "pip" + (bd.have ? " have" : ""), String(i + 1));
      node.title = bd.have ? bd.name : `${bd.name}: not won yet`;
      box.appendChild(node);
    });
    const cs = $("#counters"); cs.textContent = "";
    for (const c of p.counters || []) { const d = el("div"); d.appendChild(el("span", null, c.label + " ")); d.appendChild(document.createTextNode(c.text)); cs.appendChild(d); }
  }

  function renderGoals() {
    const g = state.goals || {}, ul = $("#goalList"); ul.textContent = "";
    const add = (parent, cls, mark, text, sub) => {
      const li = el("li", cls); li.appendChild(el("span", "mark", mark));
      const body = el("span", null, text); if (sub) body.appendChild(el("div", "sub", sub)); li.appendChild(body); parent.appendChild(li);
    };
    const grp = (text) => ul.appendChild(el("li", "group", text));
    if ((g.pinned || []).length) { grp("YOURS"); g.pinned.forEach((p) => add(ul, "yours", "★", p)); }
    grp(W("THE MODEL'S", "THE AI'S"));
    if ((g.goals || []).length) g.goals.forEach((p, i) => add(ul, "model", String(i + 1), p));
    else ul.appendChild(el("li", "none", g.knowledge ? W("none written", "none yet") : W("this run keeps no goals", "it keeps no goals with this much help")));
    if ((g.side_goals || []).length) {
      const li = el("li"); li.style.display = "block";
      const det = el("details"); det.appendChild(el("summary", null, `SIDE GOALS (${g.side_goals.length})`));
      const inner = el("ul"); g.side_goals.forEach((p) => add(inner, "side", "·", p)); det.appendChild(inner); li.appendChild(det); ul.appendChild(li);
    }
    if (g.hint) {
      grp("HINT");
      const sub = g.hint.queued ? W("goes into the next prompt", "the AI reads it on its next turn") : typeof g.hint.left === "number" ? (g.hint.left > 0 ? `shown for ${g.hint.left} more turn${g.hint.left === 1 ? "" : "s"}` : "shown for the last time") : "";
      add(ul, "hint", "!", g.hint.text, sub);
    }
    if ((g.tips || []).length) {
      const more = g.tips.length > 1 ? ` (+${g.tips.length - 1} more)` : "";
      add(ul, "tip", "i", `Tip: ${g.tips[0]}${more}`);
    }
  }

  function renderNow() {
    const n = state.now || {};
    $("#nowTurn").textContent = n.turn ? `turn ${fmt(n.turn)}` : "";
    $("#thinks").textContent = n.reasoning || (n.invalid ? W(`(the reply could not be used: ${n.invalid})`, "(it gave an answer we could not use)") : "");
    $("#does").textContent = n.actions || "";
    // the words the model is told when its reply could not be read are about its reply format: not for this page
    $("#result").textContent = APP && n.result && (n.invalid || /\bJSON\b/.test(n.result))
      ? "Nothing was pressed: its answer could not be used. It tries again." : n.result || "";
    if (!n.thinking) $("#ticker").textContent = n.status_kind === "pressing" ? "pressing buttons…" : "";
    else tickClock();
    if (!state.comments && n.bubble) showBubble(n.bubble);   // a server without the comments section
    saidLine();
  }

  /* --------------------------------------------- comments, held long enough to read (WP8.44) */
  // Each comment (or, in a trial without comments, the reasoning's first sentence) waits its turn in a queue and
  // stays for its own reading time: S.extra + length / S.cps, between S.dwellMin and S.dwellMax. Comments the bus
  // replayed to this page are history: only the newest of them is shown, at once. A queue longer than
  // S.maxWaiting loses its oldest; a comment drops the reasoning sentences still waiting.
  let lastComment = null, showing = null, showUntil = 0;
  const waiting = [];
  function showBubble(item) {
    const box = $("#bubble"), text = item ? String(item.text || "") : "";
    showing = item || null;
    showUntil = item ? Date.now() + dwellMs(text) : 0;
    box.className = "bubble" + (item ? (item.kind === "reasoning" ? " reasoning" : "") : " empty");
    if (text === bubbleText) { saidLine(); return; }
    bubbleText = text; clearInterval(typer);
    saidLine();
    if (!item) { box.textContent = "…"; return; }
    if (reduce || !S.typing) { box.textContent = text; return; }
    let i = 0; box.textContent = "";
    typer = setInterval(() => { i += 2; box.textContent = text.slice(0, i); if (i >= text.length) clearInterval(typer); }, 40);
  }
  function saidLine() {
    const parts = [], n = state.now || {};
    if (showing && typeof showing.turn === "number" && showing.turn !== n.turn) parts.push(`said on turn ${fmt(showing.turn)}`);
    if (waiting.length) parts.push(`${waiting.length} more waiting`);
    $("#bubbleSaid").textContent = parts.join(" · ");
  }
  function pumpBubble() {
    if (showing && Date.now() < showUntil) return;
    const next = waiting.shift();
    if (next) showBubble(next); else saidLine();
  }
  function renderComments() {
    if (!viewed) return;   // before the server's first view there is nothing to compare with
    const list = state.comments || [];
    const newest = list.length ? list[list.length - 1].seq : 0;
    if (lastComment === null || newest < lastComment) {    // the first view, or a server that started again
      lastComment = newest;
      if (list.length && !showing) showBubble(list[list.length - 1]);
      return;
    }
    let replayed = null;
    for (const c of list) {
      if (c.seq <= lastComment) continue;
      if (c.replay) { replayed = c; continue; }
      if (c.kind === "comment") for (let i = waiting.length - 1; i >= 0; i--) if (waiting[i].kind === "reasoning") waiting.splice(i, 1);
      waiting.push(c);
    }
    lastComment = newest;
    if (replayed && !waiting.length) showBubble(replayed);
    if (S.maxWaiting === 0 && waiting.length) { const last = waiting.pop(); waiting.length = 0; showBubble(last); return; }
    while (waiting.length > S.maxWaiting) waiting.shift();
    pumpBubble();
  }
  setInterval(pumpBubble, 200);


  /* ------------------------------------------- the turns and the thinking (the Now column) */
  // The column beside the game: the comment bubble and the status line on top, then the thinking as it streams (a
  // block that follows the newest text unless the person has scrolled up in it), then the turns, newest first, each
  // with what the model said, did and got, and its thinking folded under "Thinking (N words)". Entries are kept by key
  // and only redrawn when they change, so a fold someone opened, and where they had scrolled to, stay put.
  const feedNodes = new Map();   // key -> { node, sig }
  const feedChoice = new Map();  // key -> open or folded, as the person chose
  let streamedKey = null;        // the entry whose thinking streamed on this page (its fold starts open while newest)
  let followLive = true;         // the thinking box keeps to its newest text until the person scrolls up in it
  const liveShown = () => !OBS && !$("#thinkLive").hidden;
  const words = (n) => `${fmt(n)} word${n === 1 ? "" : "s"}`;

  function atEnd(box) { return box.scrollHeight - box.scrollTop - box.clientHeight < 28; }
  function renderLiveThinking() {
    const t = state.thinking, box = $("#thinkLive"), txt = $("#thinkLiveText");
    if (!t || OBS) { box.hidden = true; $("#thinkFollow").hidden = true; tickClock(); return; }
    if (box.hidden || t.key !== streamedKey) followLive = true;   // a new thinking starts at its newest text
    streamedKey = t.key;
    box.hidden = false;
    $("#thinkLiveInfo").textContent = `${t.kind === "reflection" ? W("looking back", "thinking back") : `turn ${fmt(t.turn)}`} · ${words(t.words)}${t.cut ? W(" · only the newest part is here", " · only the newest part") : ""}`;
    if (txt.textContent !== t.text) txt.textContent = t.text;
    if (followLive) txt.scrollTop = txt.scrollHeight;
    $("#thinkFollow").hidden = followLive;
    tickClock();
  }
  // only the person's own scrolling decides (a resize or new text moving the end away does not stop the following)
  let userScroll = 0;
  for (const ev of ["wheel", "touchmove", "keydown", "pointerdown"]) $("#thinkLiveText").addEventListener(ev, () => { userScroll = Date.now(); }, { passive: true });
  $("#thinkLiveText").addEventListener("scroll", () => {
    if (Date.now() - userScroll > 1000) return;
    followLive = atEnd($("#thinkLiveText")); $("#thinkFollow").hidden = followLive;
  });
  $("#thinkFollow").addEventListener("click", () => { const t = $("#thinkLiveText"); followLive = true; t.scrollTop = t.scrollHeight; $("#thinkFollow").hidden = true; });

  const isEmpty = (t) => t.pending && !t.comment && !t.reasoning && !t.actions && !t.result && !(t.problems || []).length && !t.thinking_words && !t.sheet;
  function entryHead(t) {
    if (t.kind === "reflection") return [W("LOOKING BACK", "THINKING BACK"), `after turn ${fmt(t.turn)}${t.trigger ? " · " + t.trigger : ""}`];
    if (t.kind === "character") return [W("CHARACTER SHEET", "ITS CHARACTER"), t.trigger === "start" ? "before turn 1" : `turn ${fmt(t.turn)}`];
    if (t.kind === "manual") return [`TURN ${fmt(t.turn)}`, "played by hand"];
    const bits = [];
    if (t.skipped) bits.push("skipped");
    else if (t.pending) bits.push(t.reasoning || t.actions ? "pressing…" : "thinking…");
    if (typeof t.latency_s === "number") bits.push(`${t.latency_s.toFixed(1)} s`);
    return [`TURN ${fmt(t.turn)}`, bits.join(" · ")];
  }
  function line(cls, label, text, code) {
    const d = el("div", cls); d.appendChild(el("b", null, label)); d.appendChild(el(code ? "code" : "span", null, text)); return d;
  }
  function plainResult(t) {
    // the words the model is told when its reply could not be read are about its reply format: not for this page
    return APP && t.result && ((t.problems || []).length || /\bJSON\b/.test(t.result)) ? "Nothing was pressed: its answer could not be used. It tries again." : t.result;
  }
  function buildEntry(t, open) {
    const a = el("article", `entry is-${t.kind}${t.pending ? " pending" : ""}${t.skipped ? " skipped" : ""}`);
    const [head, sub] = entryHead(t), h = el("div", "ehead");
    h.appendChild(el("b", null, head)); if (sub) h.appendChild(el("span", "t", sub)); a.appendChild(h);
    if (t.comment) a.appendChild(el("p", "ecomment", `“${t.comment}”`));
    if (t.thinking) {
      const det = el("details", "thought"); det.open = open;
      const sum = el("summary", null, `Thinking (${words(t.thinking_words)})`);
      sum.addEventListener("click", () => feedChoice.set(t.key, !det.open));
      const body = el("div", "ttext", t.thinking + (t.thinking_cut ? W("\n\n… (the rest is in the console)", "\n\n… (it went on)") : ""));
      body.tabIndex = 0;
      det.append(sum, body); a.appendChild(det);
    } else if (t.thinking_words) a.appendChild(el("div", "thoughtnote", W(`Thinking: ${words(t.thinking_words)} (only the newest turns keep it here; the console has it all)`, `Thinking: ${words(t.thinking_words)}`)));
    if (t.sheet) { const p = el("p", "sheettext", t.sheet); a.appendChild(p); }
    if (t.reasoning) a.appendChild(line("thinks", t.kind === "reflection" ? "SEES" : "THINKS", t.reasoning));
    if (t.actions) a.appendChild(line("does", "DOES", t.actions, true));
    const result = plainResult(t);
    if (result && t.kind !== "reflection") a.appendChild(line("result", "RESULT", result));
    for (const c of t.changes || []) a.appendChild(el("div", "echange", `✎ ${c}`));
    for (const pr of t.problems || []) a.appendChild(el("div", "eproblem", APP ? "It gave an answer we could not use." : pr));
    return a;
  }
  function renderFeed() {
    const feed = $("#feed"), list = (state.turns || []).filter((t) => !isEmpty(t));
    const keep = new Set();
    for (const p of feed.querySelectorAll(":scope > p.none")) p.remove();
    list.forEach((t, i) => {
      keep.add(t.key);
      const open = feedChoice.has(t.key) ? feedChoice.get(t.key) : i === 0 && t.key === streamedKey;
      const sig = JSON.stringify(t) + (open ? "|o" : "|c");
      let item = feedNodes.get(t.key);
      if (!item || item.sig !== sig) {
        const node = buildEntry(t, open);
        if (item) {   // keep where the person had scrolled to inside its thinking
          const old = item.node.querySelector(".ttext"), fresh = node.querySelector(".ttext");
          if (old && fresh) requestAnimationFrame(() => { fresh.scrollTop = old.scrollTop; });
          item.node.replaceWith(node);
        }
        item = { node, sig }; feedNodes.set(t.key, item);
      }
      if (feed.children[i] !== item.node) feed.insertBefore(item.node, feed.children[i] || null);
    });
    for (const [key, item] of feedNodes) if (!keep.has(key)) { item.node.remove(); feedNodes.delete(key); feedChoice.delete(key); }
    if (!list.length) feed.appendChild(el("p", "none", "No turns yet."));
  }

  function hpColor(f) { return f > 0.5 ? "var(--hp-good)" : f > 0.2 ? "var(--hp-mid)" : "var(--hp-low)"; }
  function hpRow(m, foe) {
    const f = m.hp_max > 0 ? Math.max(0, Math.min(1, m.hp / m.hp_max)) : 0;
    const row = el("div", "hp"); row.appendChild(el("i", null, "HP"));
    const bar = el("div", "bar"), fill = el("div"); fill.style.width = (f * 100) + "%"; fill.style.background = hpColor(f); bar.appendChild(fill); row.appendChild(bar);
    row.appendChild(el("span", null, foe ? `${Math.round(f * 100)}%` : `${m.hp}/${m.hp_max}`));
    return row;
  }
  function nameRow(m) {
    const n = el("div", "name"); n.appendChild(el("span", null, m.name));
    const right = el("span", "lv", `Lv${m.level}`);
    for (const s of m.status || []) { right.appendChild(document.createTextNode(" ")); right.appendChild(el("span", "status", s.slice(0, 3))); }
    n.appendChild(right); return n;
  }
  function iconNode(m) { if (!m.icon) return el("div", "noicon"); const i = el("img"); i.src = iconUrl(m.icon); i.alt = ""; return i; }
  function renderParty() {
    const p = state.party || {}, team = $("#team"), foes = $("#foes");
    team.textContent = ""; foes.textContent = "";
    const members = p.team || [];
    const slots = Math.max(3, members.length);
    for (let i = 0; i < slots; i++) {
      const m = members[i];
      if (!m) { const e = el("div", "mon empty"); e.appendChild(el("div", "noicon")); e.appendChild(el("div", "name", "— empty —")); team.appendChild(e); continue; }
      const e = el("div", "mon" + (m.fainted ? " fainted" : ""));
      e.appendChild(iconNode(m)); e.appendChild(nameRow(m)); e.appendChild(hpRow(m, false)); team.appendChild(e);
    }
    for (const m of p.foe || []) {
      const e = el("div", "foe"); e.appendChild(el("span", "vs", "VS")); e.appendChild(iconNode(m)); e.appendChild(nameRow(m)); e.appendChild(hpRow(m, true)); foes.appendChild(e);
    }
    $("#party").classList.toggle("nofoe", !(p.foe || []).length);
  }

  /* ------------------------------------------------------ the story strip and sheet (WP8.44) */
  // The strip shows the newest entry, labelled with its book chapter when a book of this game exists. The sheet
  // (GET /api/story) lists the sections: a book's chapters (written text, else the digest's gist) with the run's
  // entries under them, or parts of the run cut at milestones; each folds, the newest open.
  let storyData = null, storyCount = null, storyLoading = false;
  async function loadStory() {
    if (storyLoading) return storyData;
    storyLoading = true;
    try {
      const r = await fetch("/api/story", { headers: { "X-Token": TOKEN } });
      if (r.ok) storyData = await r.json();
    } catch (e) { /* the strip keeps what it has */ } finally { storyLoading = false; }
    renderStoryLine();
    return storyData;
  }
  const hasStory = () => !!((state.story || {}).latest || (storyData && (storyData.sections || []).some((s) => s.written || s.gist || (s.entries || []).length)));
  function renderStory() {
    const s = state.story || {};
    const key = `${s.count || 0}|${(state.top || {}).trial || ""}|${(state.link || {}).run || ""}`;
    if (key !== storyCount) { storyCount = key; loadStory(); }
    renderStoryLine();
  }
  function renderStoryLine() {
    const s = state.story || {}, box = $("#story"), line = $("#storyLine");
    const ch = storyData && storyData.latest_chapter;
    box.classList.toggle("nostory", !hasStory());
    if (APP) box.hidden = $('#menu [data-act="story"]').hidden = !hasStory();
    line.textContent = "";
    const chLabel = ch ? `Ch. ${ch.number}${ch.title ? ` "${ch.title}"` : ""}` : "";
    if (!s.latest) {
      if (ch) { line.appendChild(el("em", null, `${chLabel}: `)); line.appendChild(document.createTextNode("the book of this game so far (open to read).")); return; }
      line.textContent = "No story yet: it is written every few dozen turns when the run has [story] on."; return;
    }
    const l = s.latest;
    const turns = `Turns ${fmt(l.first_turn)}–${fmt(l.last_turn)}`;
    line.appendChild(el("em", null, `${chLabel ? chLabel + " · " : ""}${turns}${!chLabel && (l.places || []).length ? " · " + l.places.slice(0, 2).join(", ") : ""}: `));
    line.appendChild(document.createTextNode(l.text));
  }

  /* --------------------------------------------------- milestone cards and the strip (WP8.44) */
  // A card for every milestone or badge the run reached while this page was open (the server never makes cards for
  // replayed history), one after another, each for S.cardS seconds.
  const cardQueue = [];
  let cardBusy = false, cardT = null;
  function renderToast() {
    if (!viewed) return;
    const list = state.toast || [];
    const newest = list.length ? list[list.length - 1].seq : 0;
    if (lastToast === null || newest < lastToast) { lastToast = newest; return; }
    for (const t of list) if (t.seq > lastToast) cardQueue.push(t);
    lastToast = newest;
    pumpCards();
  }
  function pumpCards() {
    if (!S.cards) { cardQueue.length = 0; return; }
    if (cardBusy || !cardQueue.length) return;
    const t = cardQueue.shift(), card = $("#mcard"), icon = $("#mcardIcon");
    cardBusy = true;
    card.className = "mcard" + (t.kind === "badge" ? " is-badge" : "");
    $("#mcardLabel").textContent = t.kind === "badge" ? "BADGE WON" : "MILESTONE";
    $("#mcardTitle").textContent = t.title + "!";
    $("#mcardSub").textContent = t.text || (typeof t.turn === "number" ? `turn ${fmt(t.turn)}` : "");
    if (t.icon) { icon.src = iconUrl(t.icon); icon.hidden = false; } else { icon.hidden = true; icon.removeAttribute("src"); }
    card.hidden = false;
    requestAnimationFrame(() => card.classList.add("show"));
    clearTimeout(cardT);
    cardT = setTimeout(() => {
      card.classList.remove("show");
      setTimeout(() => { card.hidden = true; cardBusy = false; pumpCards(); }, reduce ? 0 : 450);
    }, S.cardS * 1000);
  }

  const CHIPS = 4;
  function chip(m, cls) {
    const li = el("li", "chip" + (m.kind === "badge" ? " is-badge" : "") + (cls ? " " + cls : ""));
    if (m.icon) { const i = el("img"); i.src = iconUrl(m.icon); i.alt = ""; li.appendChild(i); } else li.appendChild(el("span", "star", "★"));
    li.appendChild(el("span", "t", m.title));
    li.appendChild(el("span", "n", typeof m.turn === "number" ? `t${fmt(m.turn)}` : "earlier"));
    li.title = `${m.title}${typeof m.turn === "number" ? `, turn ${fmt(m.turn)}` : ", before this trial"}${m.place ? ` · ${m.place}` : ""}`;
    return li;
  }
  function renderMilestones() {
    const list = state.milestones || [], box = $("#milesList");
    box.textContent = "";
    $("#milesCount").textContent = list.length ? String(list.length) : "";
    $("#miles").classList.toggle("nomiles", !list.length);
    if (!list.length) { box.appendChild(el("li", "none", "none yet in this game")); return; }
    if (list.length > CHIPS) box.appendChild(el("li", "more", `+${list.length - CHIPS} earlier`));
    list.slice(-CHIPS).forEach((m, i, a) => box.appendChild(chip(m, i === a.length - 1 && !m.earlier ? "newest" : "")));
  }
  function openMilestones() {
    sheet((s) => {
      s.appendChild(el("h2", null, W("Milestones", "Steps so far")));
      s.appendChild(el("p", null, APP ? "Read from the game itself, never from what the AI says. “Earlier” means before you last pressed Continue." : "Read from the game's memory as they latch, never from what the model says. \"Earlier\": reached before this trial began, or before this page could see it."));
      const list = state.milestones || [];
      if (!list.length) s.appendChild(el("p", null, "None yet in this game."));
      const ol = el("ol", "mlist");
      for (const m of list.slice().reverse()) {
        const li = el("li", m.kind === "badge" ? "is-badge" : null);
        if (m.icon) { const i = el("img"); i.src = iconUrl(m.icon); i.alt = ""; li.appendChild(i); } else li.appendChild(el("span", "star", "★"));
        const body = el("div"); body.appendChild(el("b", null, m.title));
        body.appendChild(el("span", null, [typeof m.turn === "number" ? `turn ${fmt(m.turn)}` : "earlier", m.place || ""].filter(Boolean).join(" · ")));
        li.appendChild(body); ol.appendChild(li);
      }
      s.appendChild(ol);
      const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
    }, true);
  }

  function renderEnd() {
    const e = state.end, band = $("#endband");
    band.hidden = !e;
    if (e) {
      band.className = "endband" + (e.ok ? "" : " bad");
      $("#endHead").textContent = W(e.head, /^STOPPED: /.test(e.head) ? e.head : "THE GAME HAS STOPPED"); $("#endText").textContent = e.text;
      $("#endLink").hidden = !APP;
    }
    renderControl(); tickClock();
  }

  /* ---------------------------------------------------- looking around (WP8.36) */

  let lookResultShown = null, lookT;
  function renderLook() {
    const l = state.inspect || {}, box = $("#look");
    box.textContent = "";
    if (l.active) {
      box.hidden = false;
      box.appendChild(el("div", "said", `${l.count || 0} press${l.count === 1 ? "" : "es"} in a copy of the game · Done puts it back`));
      if (l.feedback) box.appendChild(el("div", null, l.feedback));
      if (l.screen) box.appendChild(el("pre", null, l.screen));
      return;
    }
    if (l.wanted) { box.hidden = false; box.appendChild(el("div", "said", "Looking around starts when this turn ends.")); return; }
    const r = l.result, key = r ? JSON.stringify(r) : null;
    if (!r || key === lookResultShown) { if (!r) box.hidden = true; return; }
    lookResultShown = key; box.hidden = false;
    const n = (r.presses || []).length;
    box.appendChild(el("div", r.restored ? "done" : "bad", r.restored
      ? `Put back exactly after ${n} press${n === 1 ? "" : "es"}${W(": memory, picture and the run's memories match. Not counted as help.", ".")}`
      : APP ? "The game could not be put back exactly. It goes on from where it is now." : `The game could NOT be put back exactly (${Object.entries(r.checks || {}).filter(([, v]) => !v).map(([k]) => k).join(", ") || r.error || "unknown"}): this game now counts as assisted.`));
    clearTimeout(lookT); lookT = setTimeout(() => { if (!(state.inspect || {}).active && !(state.inspect || {}).wanted) $("#look").hidden = true; }, r.restored ? 8000 : 30000);
  }

  let cardsOpen = false;
  function cardsBody(s) {
    const c = state.cards;
    s.appendChild(el("h2", null, W("Info cards", "Team and bag")));
    const p = el("p");
    p.textContent = APP ? (c ? `As it was before turn ${fmt(c.turn)}. Looking here changes nothing in the game.` : "One moment: they come at the end of this turn.")
      : !c ? "Asking the run for them: they come at the end of this turn, or at once while paused."
      : `As of the boundary before turn ${fmt(c.turn)}${c.sandbox ? ", in the copy of the game you are looking around in" : ""}. Looking at cards changes nothing in the game.${c.error ? " " + c.error : ""}`;
    s.appendChild(p);
    const wrap = el("div", "cards");
    for (const card of (c && c.cards) || []) {
      const det = el("details"); det.open = card.key !== "place";
      det.appendChild(el("summary", null, card.title || card.key));
      for (const g of card.groups || []) {
        const gd = el("div", "cgroup"); if (g.title) gd.appendChild(el("b", null, g.title));
        const ul = el("ul"); for (const line of g.lines || []) ul.appendChild(el("li", null, line)); gd.appendChild(ul); det.appendChild(gd);
      }
      wrap.appendChild(det);
    }
    s.appendChild(wrap);
    const row = el("div", "row"); row.append(button("Refresh", "go", () => post("cards")), button("Close", null, () => { cardsOpen = false; close(); })); s.appendChild(row);
  }
  function openCards() {
    sheet((s) => cardsBody(s), true);
    cardsOpen = true;  // after sheet(), which says no other sheet is the cards
    post("cards");
  }
  function renderCards() {
    if (!cardsOpen || scrim.hidden) { cardsOpen = false; return; }
    const s = scrim.querySelector(".sheet"); if (!s) return;
    const open = [...s.querySelectorAll("details")].map((d) => d.open), y = s.scrollTop;
    s.textContent = ""; cardsBody(s);
    [...s.querySelectorAll("details")].forEach((d, i) => { if (i < open.length) d.open = open[i]; });
    s.scrollTop = y;
  }

  /* --------------------------------------------------------------- the frame */

  const SCREEN_EDGE_WIDE = 24;   // side by side: the screen's padding (8 a side), its frame (2) and the picture's border (2)
  function fitGame() {
    const g = $("#game"), screen = $("#screen");
    if (OBS) {
      // fixed layouts: the largest whole-number scale the screen's fixed box holds (5x in layout=obs at 1920x1080)
      const pad = LAYOUT === "obs-game" ? 0 : 16;
      const w = LAYOUT === "obs-game" ? innerWidth : screen.clientWidth, h = LAYOUT === "obs-game" ? innerHeight : screen.clientHeight;
      const k = Math.max(1, Math.floor(Math.min((w - pad) / gameW, (h - pad) / gameH)));
      g.style.width = (gameW * k) + "px"; g.style.height = (gameH * k) + "px";
      return;
    }
    if (innerWidth > 1100 && !document.body.classList.contains("nothing")) {
      // side by side: the Now column takes the room beside the game and the whole height under the top bar; the game
      // is the largest whole-number scale that leaves the column at least 40% of the width (380 px at the least) and
      // leaves 100 px of the height for the panels under it (the column stays in sight when the page scrolls to them)
      const wrap = $(".wrap"), ws = getComputedStyle(wrap);
      const stageW = wrap.clientWidth - parseFloat(ws.paddingLeft) - parseFloat(ws.paddingRight);
      const stageTop = $(".top").getBoundingClientRect().bottom + scrollY + 12;
      const availH = Math.max(320, innerHeight - stageTop - parseFloat(ws.paddingBottom));
      const roomW = stageW - 12 - Math.max(380, stageW * 0.4) - SCREEN_EDGE_WIDE;
      let k = 1;
      while (k < 8 && gameW * (k + 1) <= roomW && gameH * (k + 1) + SCREEN_EDGE_WIDE <= availH - 100) k++;
      g.style.width = (gameW * k) + "px"; g.style.height = (gameH * k) + "px";
      const root = document.documentElement.style;
      root.setProperty("--left-w", (gameW * k + SCREEN_EDGE_WIDE) + "px");
      document.body.classList.toggle("leftnarrow", gameW * k + SCREEN_EDGE_WIDE < 900);   // the milestones go under the place
      root.setProperty("--col-h", Math.round(availH) + "px");
      $("#scaleCap").textContent = g.title = `game picture, ${gameW}×${gameH} shown at ${k}×`;   // the caption itself is hidden here
      return;
    }
    const cs = getComputedStyle(screen);
    // the room inside the screen's padding, less the picture's own 2px border on each side
    const roomW = screen.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 4;
    if (roomW < gameW * 2) {
      // a phone: the picture fills the width (not a whole-number scale, so a few pixels are wider than others)
      const w = Math.max(120, Math.floor(roomW));
      g.style.width = w + "px"; g.style.height = Math.round(w * gameH / gameW) + "px";
      $("#scaleCap").textContent = `game picture, ${gameW}×${gameH} fitted to the width`;
      return;
    }
    const availH = Math.max(gameH, innerHeight - 150);
    const k = Math.max(1, Math.min(8, Math.floor(Math.min(roomW / gameW, innerWidth > 1100 ? availH / gameH : 99))));
    g.style.width = (gameW * k) + "px"; g.style.height = (gameH * k) + "px";
    $("#scaleCap").textContent = `game picture, ${gameW}×${gameH} shown at ${k}×`;
  }
  addEventListener("resize", fitGame);
  // the top bar can grow a line (a button that comes and goes): the column under it follows
  if (window.ResizeObserver) new ResizeObserver(() => fitGame()).observe($(".top"));
  $("#game").addEventListener("load", () => { const g = $("#game"); if (g.naturalWidth && (g.naturalWidth !== gameW || g.naturalHeight !== gameH)) { gameW = g.naturalWidth; gameH = g.naturalHeight; fitGame(); } });

  /* ------------------------------------------------------------- the controls */

  const scrim = $("#scrim");
  function sheet(build, side) {
    cardsOpen = false;
    scrim.textContent = ""; scrim.className = "scrim" + (side ? " side" : "");
    const s = el("div", "frame sheet"); s.setAttribute("role", "dialog"); s.setAttribute("aria-modal", "true");
    build(s); scrim.appendChild(s); scrim.hidden = false;
    const f = s.querySelector("textarea, input, button"); if (f) f.focus();
  }
  function close() { scrim.hidden = true; scrim.textContent = ""; }
  scrim.addEventListener("click", (e) => { if (e.target === scrim || (e.target.dataset && e.target.dataset.close !== undefined)) close(); });
  const button = (text, cls, onclick) => { const b = el("button", cls, text); b.type = "button"; if (onclick) b.addEventListener("click", onclick); else b.dataset.close = ""; return b; };

  function togglePause() {
    const c = state.control || {};
    if (c.playing || c.paused) post("resume"); else post("pause");
  }
  $("#pauseBtn").addEventListener("click", togglePause);
  $("#stepBtn").addEventListener("click", () => post("step"));
  function quitSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, W("Save and stop the run?", "Save and stop?")));
      s.appendChild(el("p", null, APP ? "The AI finishes this turn, then the game is saved and stops. You can go on with it under My games whenever you like." : "A kept checkpoint is written at the next turn boundary (at once while paused), then the trial ends as stopped and the run with it. The run prints the command to continue it. This does not count as help."));
      const row = el("div", "row");
      row.append(button("Save and stop", "go", async () => { if (await post("quit", { confirm: true })) close(); }), button("Cancel"));
      s.appendChild(row);
    });
  }
  $("#quitBtn").addEventListener("click", quitSheet);
  $("#speed").addEventListener("change", (e) => post("speed", { speed: parseFloat(e.target.value) }));

  $("#hintBtn").addEventListener("click", () => sheet((s) => {
    s.appendChild(el("h2", null, W("A hint for the model", "A hint for the AI")));
    s.appendChild(APP ? el("p", null, "Write what you would tell it, like “Go back and heal first”. It reads your hint, but decides for itself.") : el("p", "warn", "Hints count as help: this game's results will say it was assisted."));
    const ta = el("textarea"); ta.setAttribute("aria-label", "Hint text"); s.appendChild(ta);
    const row = el("div", "row"); const lab = el("label", null, "SHOW FOR"); lab.htmlFor = "hintTurns";
    const n = el("input"); n.type = "number"; n.id = "hintTurns"; n.min = "1"; n.max = "500"; n.value = "10"; n.style.width = "90px";
    row.append(lab, n, el("span", "muted", "turns")); s.appendChild(row);
    const row2 = el("div", "row");
    row2.append(button("Send hint", "go", async () => {
      const text = ta.value.trim(); if (!text) { ta.focus(); return; }
      const turns = Math.max(1, parseInt(n.value, 10) || 3);
      if (await post("hint", { text, turns })) close();
    }), button("Cancel")); s.appendChild(row2);
  }));

  function lines(ta) { return ta.value.split("\n").map((l) => l.trim()).filter(Boolean).slice(0, 5); }
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  $("#goalsBtn").addEventListener("click", () => sheet((s) => {
    const g = state.goals || {};
    s.appendChild(el("h2", null, "Goals"));
    const p1 = el("p"); p1.appendChild(el("b", null, "Yours")); p1.firstChild.style.color = "var(--rose)";
    p1.appendChild(document.createTextNode(W(" stay until you take them off; the model cannot change them. One per line, at most 5. Changing them counts as help.", " stay until you take them off; the AI cannot change them. One per line, at most 5."))); s.appendChild(p1);
    const pinned = el("textarea"); pinned.setAttribute("aria-label", "Your goals, one per line"); pinned.value = (g.pinned || []).join("\n"); s.appendChild(pinned);
    const p2 = el("p"); p2.appendChild(el("b", null, W("The model's", "The AI's"))); p2.firstChild.style.color = "var(--teal)";
    p2.appendChild(document.createTextNode(W(" are its own; edit them only to steer it. This also counts as help.", " are its own. You can change them too; it may change them back."))); s.appendChild(p2);
    const model = el("textarea"); model.setAttribute("aria-label", W("The model's goals, one per line", "The AI's goals, one per line")); model.value = (g.goals || []).join("\n"); s.appendChild(model);
    const row = el("div", "row");
    row.append(button("Save goals", "go", async () => {
      let ok = true;
      if (!same(lines(pinned), g.pinned || [])) ok = !!(await post("pinned", { goals: lines(pinned) })) && ok;
      if (!same(lines(model), g.goals || [])) ok = !!(await post("goals", { goals: lines(model) })) && ok;
      if (ok) close();
    }), button("Cancel")); s.appendChild(row);
  }));

  $("#takeBtn").addEventListener("click", () => {
    if ((state.control || {}).looking) { post("inspect", { mode: "end" }); return; }
    if ((state.control || {}).playing) { post("control", { mode: "release" }); return; }
    sheet((s) => {
      s.appendChild(el("h2", null, "Take control"));
      const ch = el("div", "choices");
      const choice = (title, text, tag, help, act, disabled) => {
        const b = el("button", "choice"); b.type = "button"; b.disabled = !!disabled;
        b.append(el("b", null, title), el("span", null, text)); if (!APP) b.append(el("span", "tag" + (help ? " help" : ""), tag));
        if (act) b.addEventListener("click", act); ch.appendChild(b);
      };
      choice("Just pause", W("The model stops after this turn. Nothing in the game changes.", "The AI waits after this turn until you press Resume."), "Not counted as help", false, async () => { if (await post("control", { mode: "pause" })) close(); });
      choice("Look around", APP ? "Open the bag, the team or a menu yourself. When you press Done, the game is exactly as before and the AI never knows." : "Open the bag, the party or a summary page in a copy of the game: same keys as playing by hand. Done puts the game back exactly (checked), and the model never sees it. The info cards (≡ menu) need no presses at all.", "Not counted as help if put back exactly", false, async () => { if (await post("inspect", { mode: "start" })) close(); });
      choice("Play by hand", APP ? "You play until you give the controls back. Keys: arrows, Z (A), X (B), Enter (START), Backspace (SELECT); Esc gives them back." : "Your presses go into the game and are logged as yours, until you give the controls back. Keys: arrows, Z (A), X (B), Enter (START), Backspace (SELECT); Esc gives them back.", "Counts as help", true, async () => { if (await post("control", { mode: "play" })) close(); });
      s.appendChild(ch); const row = el("div", "row"); row.append(button("Cancel")); s.appendChild(row);
    });
  });
  $("#giveBack").addEventListener("click", () => { if ((state.control || {}).looking) post("inspect", { mode: "end" }); else post("control", { mode: "release" }); });
  $("#cardsBtn").addEventListener("click", openCards);
  $("#pad").addEventListener("click", (e) => { const b = e.target.closest("[data-btn]"); if (b) post("press", { button: b.dataset.btn }); });

  // a written chapter's paragraphs, with *game text* in italics (the writer's only Markdown besides the title)
  function prose(parent, text) {
    for (const para of String(text || "").split(/\n\s*\n/)) {
      const t = para.replace(/\s+/g, " ").trim(); if (!t) continue;
      const p = el("p", "prose");
      for (const bit of t.split(/(\*[^*\n]+\*)/)) {
        if (/^\*[^*]+\*$/.test(bit)) p.appendChild(el("em", null, bit.slice(1, -1))); else if (bit) p.appendChild(document.createTextNode(bit));
      }
      parent.appendChild(p);
    }
  }
  const turnsLabel = (a, b) => (typeof a === "number" ? `turns ${fmt(a)}–${fmt(b)}` : "");
  function storySection(sec, open) {
    const det = el("details", "chapter"); det.open = open;
    const sum = el("summary");
    sum.appendChild(el("b", null, sec.title));
    const sub = [turnsLabel(sec.first, sec.last), (sec.places || []).slice(0, 3).join(", ")].filter(Boolean).join(" · ");
    if (sub) sum.appendChild(el("span", "sub", sub));
    det.appendChild(sum);
    if ((sec.milestones || []).length) {
      const ul = el("ul", "chips mini"); for (const m of sec.milestones) ul.appendChild(el("li", "chip", "★ " + m)); det.appendChild(ul);
    }
    const w = sec.written;
    if (w && w.body) prose(det, w.body);
    else if (w && w.summary) prose(det, w.summary);
    else if (sec.gist) { const p = el("p", "gist"); p.append(el("b", null, "Not written yet. "), document.createTextNode(sec.gist)); det.appendChild(p); }
    const entries = sec.entries || [];
    if (entries.length) {
      if (w || sec.gist) det.appendChild(el("div", "label entries-head", "Written during the run"));
      for (const e of entries) {
        const a = el("article");
        a.appendChild(el("h3", null, `Turns ${fmt(e.first_turn)}–${fmt(e.last_turn)}${(e.places || []).length ? " · " + e.places.join(", ") : ""}`));
        prose(a, e.text); det.appendChild(a);
      }
    } else if (!w && !sec.gist) det.appendChild(el("p", "gist", "Nothing written for this part yet."));
    return det;
  }
  function openStory() {
    sheet(async (s) => {
      s.classList.add("story-sheet");
      s.appendChild(el("h2", null, "The story so far"));
      const intro = el("p", null, "Written by the model every few dozen turns from the game's log.");
      s.appendChild(intro);
      const row0 = el("div", "row");
      const openAll = button("Open all", null, () => s.querySelectorAll("details.chapter").forEach((d) => { d.open = true; }));
      const closeAll = button("Fold all", null, () => s.querySelectorAll("details.chapter").forEach((d) => { d.open = false; }));
      row0.append(openAll, closeAll, button("Close")); s.appendChild(row0);
      const list = el("div", "chapters"); list.appendChild(el("p", null, "Loading…")); s.appendChild(list);
      const data = await loadStory();
      list.textContent = "";
      if (!data) { list.appendChild(el("p", null, "Could not load the story.")); return; }
      if (data.book) intro.textContent = `Chapters from the book "${data.book.name}" (${data.book.chapters} chapters${data.book.model ? `, ${data.book.model}` : ""}), with what the model wrote during the run under each.`;
      const secs = (data.sections || []).filter((x) => x.written || x.gist || (x.entries || []).length);
      if (!secs.length) { list.appendChild(el("p", null, "No story yet: it is written every few dozen turns when the run has [story] on.")); return; }
      secs.slice().reverse().forEach((sec, i) => list.appendChild(storySection(sec, i === 0)));
    }, true);
  }
  $("#story").addEventListener("click", () => { if (hasStory()) openStory(); });
  $("#story").addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && hasStory()) { e.preventDefault(); openStory(); } });
  $("#miles").addEventListener("click", openMilestones);
  $("#miles").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openMilestones(); } });

  /* ------------------------------------------------------------- the viewer's settings sheet */
  function viewerSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, W("Viewer settings", "How this page looks")));
      s.appendChild(el("p", null, APP ? "These change only this page, never the game." : "For this browser only: they change how the page shows the run, never the run. A setting given in the address (for an OBS source) wins over these."));
      const form = el("div", "settings"), inputs = {};
      for (const [k, d] of Object.entries(SETTINGS)) {
        const lab = el("label"); lab.htmlFor = `vs_${k}`;
        const inp = el("input"); inp.id = `vs_${k}`;
        if (typeof d.def === "boolean") { inp.type = "checkbox"; inp.checked = S[k]; lab.append(inp, document.createTextNode(" " + d.label)); lab.className = "check"; }
        else { inp.type = "number"; inp.min = String(d.min); inp.max = String(d.max); inp.step = "0.5"; inp.value = String(S[k]); lab.append(el("span", null, d.label), inp); }
        inputs[k] = inp; form.appendChild(lab);
      }
      s.appendChild(form);
      const example = el("p", "muted");
      const say = () => { const v = gather(); const short = 1000 * clamp(v.dwellMin, v.dwellMax, v.extra + 40 / v.cps), long = 1000 * clamp(v.dwellMin, v.dwellMax, v.extra + 200 / v.cps);
        example.textContent = `A comment of 40 characters stays ${(short / 1000).toFixed(1)} s, one of 200 characters ${(long / 1000).toFixed(1)} s.`; };
      const gather = () => { const v = {}; for (const k of Object.keys(SETTINGS)) v[k] = settle(k, typeof SETTINGS[k].def === "boolean" ? inputs[k].checked : inputs[k].value); if (v.dwellMax < v.dwellMin) v.dwellMax = v.dwellMin; return v; };
      form.addEventListener("input", say); say(); s.appendChild(example);
      const row = el("div", "row");
      row.append(button("Save", "go", () => {
        const v = gather();
        if (!saveSettings(v)) notice("This browser would not keep the settings (private window or storage off): they hold until the page is reloaded.", true);
        S = loadSettings(); for (const k of Object.keys(v)) if (!params.has(SETTINGS[k].url)) S[k] = v[k];
        close(); notice(W("Viewer settings saved", "Saved"));
      }), button("Defaults", null, () => { for (const [k, d] of Object.entries(SETTINGS)) { if (typeof d.def === "boolean") inputs[k].checked = d.def; else inputs[k].value = String(d.def); } say(); }), button("Cancel"));
      s.appendChild(row);
    });
  }

  function obsSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, "Layouts for OBS"));
      s.appendChild(el("p", null, "Add one as a Browser source of 1920×1080 (the chat one at any size). None shows a control. The address carries this viewer's token: keep it on this computer."));
      const base = `${location.origin}/display?token=${encodeURIComponent(TOKEN)}`;
      const rows = [["Broadcast screen, 1920×1080", "obs"], ["The game picture only", "obs-game"], ["The model's words only (chat column)", "obs-chat"], ["Everything, no controls", "stream"]];
      for (const [label, layout] of rows) {
        const box = el("div", "urlrow"); box.appendChild(el("b", null, label));
        const inp = el("input"); inp.type = "text"; inp.readOnly = true; inp.value = `${base}&layout=${layout}`;
        inp.addEventListener("focus", () => inp.select());
        const copy = button("Copy", null, async () => { try { await navigator.clipboard.writeText(inp.value); notice("Copied"); } catch (e) { inp.select(); notice("Select and copy it by hand (Ctrl+C)", true); } });
        box.append(inp, copy); s.appendChild(box);
      }
      s.appendChild(el("p", "muted", "Add &bg=transparent for no background (panels stay solid), or &bg=00ff00 for a colour. Comment timing in the address: &dwell_min=4&dwell_max=20&cps=15&wait=5; milestone cards: &cards=0 or &card_s=6."));
      const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
    });
  }

  function keysSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, "Keys"));
      const k = el("div", "keys");
      for (const [a, b] of [["Space", "pause or resume"], ["N", W("while paused: play one turn, then hold again", "while paused: play one turn, then wait again")], ["Arrows, Z, X, Enter, Backspace", "the game's buttons, while you play by hand or look around"], ["Esc", "give the controls back, end a look-around (the game is put back), or close a sheet"], ["S", W("in the stream layout: bring the controls back", "bring the buttons back when they are hidden")]]) { k.append(el("b", null, a), el("span", null, b)); }
      s.appendChild(k); const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
    });
  }

  function expertsSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, "For experts"));
      s.appendChild(el("p", null, "You never need these to play. The first two open in a new tab."));
      const ch = el("div", "choices");
      for (const [title, text, go] of [["Console", "Everything the AI was sent and what it answered, turn by turn.", () => window.open("/console", "_blank", "noopener")],
        ["Settings", "Every single switch of the help, and starting a game with your own mix.", () => window.open("/settings", "_blank", "noopener")],
        ["Pictures for a stream", "This game as a source for OBS, in four layouts.", obsSheet]]) {
        const b = el("button", "choice"); b.type = "button"; b.append(el("b", null, title), el("span", null, text)); b.addEventListener("click", go); ch.appendChild(b);
      }
      s.appendChild(ch); const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
    });
  }
  if (APP) {
    document.body.classList.add("app");
    for (const id of ["#myGames", "#quitBtn"]) $(id).hidden = false;
    const item = (act) => $(`#menu [data-act="${act}"]`);
    for (const act of ["quit", "obs", "console", "settings"]) item(act).remove();
    item("experts").hidden = false;
    for (const [act, text] of [["milestones", "Steps so far"], ["cards", "Team and bag"], ["stream", "Hide the buttons"], ["viewer", "How this page looks…"]]) item(act).textContent = text;
    $("#milesLabel").textContent = "Steps so far"; $("#miles").setAttribute("aria-label", "Open the list of steps so far");
    $("#speed").title = "How fast the game runs"; $("#speed").options[5].textContent = "fastest";
    $("#liveDot").title = "Connected";
    $("#menuBtn").textContent = "≡ More";   // a bare ≡ says nothing to someone who has not met it
  }

  $("#menuBtn").addEventListener("click", (e) => { const m = $("#menu"); m.hidden = !m.hidden; e.currentTarget.setAttribute("aria-expanded", String(!m.hidden)); });
  $("#menu").addEventListener("click", (e) => {
    const a = e.target.dataset.act; if (!a) return; $("#menu").hidden = true;
    if (a === "story") openStory();
    if (a === "milestones") openMilestones();
    if (a === "viewer") viewerSheet();
    if (a === "obs") obsSheet();
    if (a === "cards") openCards();
    if (a === "keys") keysSheet();
    if (a === "save") post("save");
    if (a === "quit") quitSheet();
    if (a === "experts") expertsSheet();
    if (a === "console") window.open("/console", "_blank", "noopener");
    if (a === "settings") window.open("/settings", "_blank", "noopener");
    if (a === "stream") { document.body.classList.toggle("stream"); notice(document.body.classList.contains("stream") ? W("Stream layout: press S to bring the controls back", "Press S to bring the buttons back") : "Controls shown"); }
  });

  const GAME_KEYS = { ArrowUp: "UP", ArrowDown: "DOWN", ArrowLeft: "LEFT", ArrowRight: "RIGHT", z: "A", Z: "A", x: "B", X: "B", Enter: "START", Backspace: "SELECT" };
  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !scrim.hidden) { close(); return; }
    if (!scrim.hidden || (e.target.closest && e.target.closest("textarea, input, select"))) return;
    const c = state.control || {};
    if ((c.playing || c.looking) && GAME_KEYS[e.key] && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault(); if (!e.repeat) post("press", { button: GAME_KEYS[e.key] }); return;
    }
    if (c.looking && e.key === "Escape") { post("inspect", { mode: "end" }); return; }
    if (c.playing && e.key === "Escape") { post("control", { mode: "release" }); return; }
    if (document.body.classList.contains("stream")) { if (!OBS && (e.key === "s" || e.key === "S")) { document.body.classList.remove("stream"); notice(W("Controls shown", "Here they are again")); } return; }
    if (e.key === " " && !(e.target.closest && e.target.closest("button, summary, .tltext, .ttext"))) { e.preventDefault(); if (c.can_send) togglePause(); }
    if ((e.key === "n" || e.key === "N") && c.can_send && c.paused && !c.playing && !c.stepping) post("step");
  });

  let noticeT;
  function notice(text, bad) {
    const n = $("#notice"); n.textContent = text; n.className = "notice" + (bad ? " bad" : ""); n.hidden = false;
    clearTimeout(noticeT); noticeT = setTimeout(() => { n.hidden = true; }, bad ? 6000 : 3500);
  }

  setInterval(tickClock, 250);
  renderAll();
  showBubble(null);
  connect();
})();
