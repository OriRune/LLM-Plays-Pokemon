/* LLM Plays: the display (WP8.32). It only draws what the server's view model says (harness/web/view.py);
   every choice of what to show is made there. Text from the run is always set with textContent. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const TOKEN = document.querySelector('meta[name="llmplays-token"]').content;
  const params = new URLSearchParams(location.search);
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (params.get("layout") === "stream") document.body.classList.add("stream");

  const state = {};
  let lastToast = null;      // the newest toast seq already handled (null until the first view)
  let bubbleText = null, typer = null;
  let gameW = 240, gameH = 160;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const fmt = (n) => (typeof n === "number" ? n.toLocaleString("en-US") : "-");
  const iconUrl = (key) => `/icon/${encodeURIComponent(key)}`;

  /* ------------------------------------------------------------------ server */

  async function post(action, body) {
    try {
      const r = await fetch(`/api/${action}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN }, body: JSON.stringify(body || {}) });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data.ok) { notice(data.error || `could not ${action} (${r.status})`, true); return null; }
      if (data.said) notice(data.said);
      return data;
    } catch (e) { notice(`could not reach the viewer: ${e}`, true); return null; }
  }

  function connect() {
    const es = new EventSource(`/events?token=${encodeURIComponent(TOKEN)}`);
    es.addEventListener("view", (e) => { const v = JSON.parse(e.data); for (const k of Object.keys(v)) state[k] = v[k]; renderAll(); $("#liveDot").classList.remove("off"); });
    es.addEventListener("patch", (e) => { const p = JSON.parse(e.data); for (const k of Object.keys(p)) { state[k] = p[k]; render(k); } });
    es.addEventListener("frame", (e) => { const g = $("#game"); g.src = "data:image/png;base64," + e.data; if (g.hidden) { g.hidden = false; renderLink(); } });
    es.onopen = () => $("#liveDot").classList.remove("off");
    es.onerror = () => { $("#liveDot").classList.add("off"); };
  }

  /* ------------------------------------------------------------------ render */

  const renderers = { link: renderLink, top: renderTop, control: renderControl, place: renderPlace, goals: renderGoals,
    now: renderNow, party: renderParty, story: renderStory, toast: renderToast, end: renderEnd, cards: renderCards,
    inspect: renderLook };
  function render(k) { const f = renderers[k]; if (f) f(); }
  function renderAll() { for (const k of Object.keys(renderers)) render(k); fitGame(); }

  function renderLink() {
    const link = state.link || {}, g = $("#game");
    const showPic = !g.hidden && link.state !== "waiting";
    $("#nogame").hidden = showPic;
    if (!showPic) {
      $("#nogameHead").textContent = link.state === "waiting" ? "NO LIVE RUN" : link.state === "attached" ? "WAITING FOR THE GAME" : "RUN ENDED";
      $("#nogameText").textContent = link.message || (link.state === "attached" ? `Attached to ${link.run}: the picture comes with the next frame.` : "");
    }
    if (link.state === "waiting") g.hidden = true;
  }

  function renderTop() {
    const t = state.top || {};
    $("#model").textContent = t.model || "-";
    $("#where").textContent = t.where ? `· ${t.where}` : "";
    $("#turnNo").textContent = t.turn ? fmt(t.turn) : "-";
    $("#endsWrap").hidden = !(typeof t.budget === "number");
    $("#ends").textContent = fmt(t.budget);
    $("#costWrap").hidden = !(typeof t.cost_usd === "number");
    if (typeof t.cost_usd === "number") $("#cost").textContent = "$" + t.cost_usd.toFixed(t.cost_usd < 1 ? 4 : 2);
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
      t2.appendChild(document.createTextNode(`${now.status || "thinking…"} ${secs} s `));
      if (now.ticker) t2.appendChild(el("i", null, `· ${now.ticker}`));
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
    grp("THE MODEL'S");
    if ((g.goals || []).length) g.goals.forEach((p, i) => add(ul, "model", String(i + 1), p));
    else ul.appendChild(el("li", "none", g.knowledge ? "none written" : "this run keeps no goals"));
    if ((g.side_goals || []).length) {
      const li = el("li"); li.style.display = "block";
      const det = el("details"); det.appendChild(el("summary", null, `SIDE GOALS (${g.side_goals.length})`));
      const inner = el("ul"); g.side_goals.forEach((p) => add(inner, "side", "·", p)); det.appendChild(inner); li.appendChild(det); ul.appendChild(li);
    }
    if (g.hint) {
      grp("HINT");
      const sub = g.hint.queued ? "goes into the next prompt" : typeof g.hint.left === "number" ? (g.hint.left > 0 ? `shown for ${g.hint.left} more turn${g.hint.left === 1 ? "" : "s"}` : "shown for the last time") : "";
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
    $("#thinks").textContent = n.reasoning || (n.invalid ? `(the reply could not be used: ${n.invalid})` : "");
    $("#does").textContent = n.actions || "";
    $("#result").textContent = n.result || "";
    if (!n.thinking) $("#ticker").textContent = n.status_kind === "pressing" ? "pressing buttons…" : "";
    else tickClock();
    const b = n.bubble, box = $("#bubble");
    const text = b ? b.text : "";
    box.className = "bubble" + (b ? (b.kind === "reasoning" ? " reasoning" : "") : " empty");
    if (text === bubbleText) return;
    bubbleText = text; clearInterval(typer);
    if (!b) { box.textContent = "…"; return; }
    if (reduce) { box.textContent = text; return; }
    let i = 0; box.textContent = "";
    typer = setInterval(() => { i += 2; box.textContent = text.slice(0, i); if (i >= text.length) clearInterval(typer); }, 40);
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

  function renderStory() {
    const s = state.story || {}, box = $("#story"), line = $("#storyLine");
    box.classList.toggle("nostory", !s.latest);
    line.textContent = "";
    if (!s.latest) { line.textContent = "No story yet: it is written every few dozen turns when the run has [story] on."; return; }
    const l = s.latest;
    line.appendChild(el("em", null, `Turns ${fmt(l.first_turn)}–${fmt(l.last_turn)}${(l.places || []).length ? " · " + l.places.slice(0, 2).join(", ") : ""}: `));
    line.appendChild(document.createTextNode(l.text));
  }

  function renderToast() {
    const list = state.toast || [];
    const newest = list.length ? list[list.length - 1].seq : 0;
    if (lastToast === null) { lastToast = newest; return; }
    for (const t of list) if (t.seq > lastToast) toast(`${t.title}!\n${t.text}`);
    lastToast = Math.max(lastToast, newest);
  }

  function renderEnd() {
    const e = state.end, band = $("#endband");
    band.hidden = !e;
    if (e) { band.className = "endband" + (e.ok ? "" : " bad"); $("#endHead").textContent = e.head; $("#endText").textContent = e.text; }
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
      ? `Put back exactly after ${n} press${n === 1 ? "" : "es"}: memory, picture and the run's memories match. Not counted as help.`
      : `The game could NOT be put back exactly (${Object.entries(r.checks || {}).filter(([, v]) => !v).map(([k]) => k).join(", ") || r.error || "unknown"}): this game now counts as assisted.`));
    clearTimeout(lookT); lookT = setTimeout(() => { if (!(state.inspect || {}).active && !(state.inspect || {}).wanted) $("#look").hidden = true; }, r.restored ? 8000 : 30000);
  }

  let cardsOpen = false;
  function cardsBody(s) {
    const c = state.cards;
    s.appendChild(el("h2", null, "Info cards"));
    const p = el("p");
    p.textContent = !c ? "Asking the run for them: they come at the end of this turn, or at once while paused."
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

  function fitGame() {
    const box = $("#screen").getBoundingClientRect();
    const availW = Math.max(gameW, box.width - 36);
    const availH = Math.max(gameH, innerHeight - 150);
    const k = Math.max(1, Math.min(8, Math.floor(Math.min(availW / gameW, innerWidth > 1100 ? availH / gameH : 99))));
    const g = $("#game"); g.style.width = (gameW * k) + "px"; g.style.height = (gameH * k) + "px";
    $("#scaleCap").textContent = `game picture, ${gameW}×${gameH} shown at ${k}×`;
  }
  addEventListener("resize", fitGame);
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
      s.appendChild(el("h2", null, "Save and stop the run?"));
      s.appendChild(el("p", null, "A kept checkpoint is written at the next turn boundary (at once while paused), then the trial ends as stopped and the run with it. The run prints the command to continue it. This does not count as help."));
      const row = el("div", "row");
      row.append(button("Save and stop", "go", async () => { if (await post("quit", { confirm: true })) close(); }), button("Cancel"));
      s.appendChild(row);
    });
  }
  $("#speed").addEventListener("change", (e) => post("speed", { speed: parseFloat(e.target.value) }));

  $("#hintBtn").addEventListener("click", () => sheet((s) => {
    s.appendChild(el("h2", null, "A hint for the model"));
    s.appendChild(el("p", "warn", "Hints count as help: this game's results will say it was assisted."));
    const ta = el("textarea"); ta.setAttribute("aria-label", "Hint text"); s.appendChild(ta);
    const row = el("div", "row"); const lab = el("label", null, "SHOW FOR"); lab.htmlFor = "hintTurns";
    const n = el("input"); n.type = "number"; n.id = "hintTurns"; n.min = "1"; n.max = "500"; n.value = "3"; n.style.width = "90px";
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
    p1.appendChild(document.createTextNode(" stay until you take them off; the model cannot change them. One per line, at most 5. Changing them counts as help.")); s.appendChild(p1);
    const pinned = el("textarea"); pinned.setAttribute("aria-label", "Your goals, one per line"); pinned.value = (g.pinned || []).join("\n"); s.appendChild(pinned);
    const p2 = el("p"); p2.appendChild(el("b", null, "The model's")); p2.firstChild.style.color = "var(--teal)";
    p2.appendChild(document.createTextNode(" are its own; edit them only to steer it. This also counts as help.")); s.appendChild(p2);
    const model = el("textarea"); model.setAttribute("aria-label", "The model's goals, one per line"); model.value = (g.goals || []).join("\n"); s.appendChild(model);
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
        b.append(el("b", null, title), el("span", null, text), el("span", "tag" + (help ? " help" : ""), tag));
        if (act) b.addEventListener("click", act); ch.appendChild(b);
      };
      choice("Just pause", "The model stops after this turn. Nothing in the game changes.", "Not counted as help", false, async () => { if (await post("control", { mode: "pause" })) close(); });
      choice("Look around", "Open the bag, the party or a summary page in a copy of the game: same keys as playing by hand. Done puts the game back exactly (checked), and the model never sees it. The info cards (≡ menu) need no presses at all.", "Not counted as help if put back exactly", false, async () => { if (await post("inspect", { mode: "start" })) close(); });
      choice("Play by hand", "Your presses go into the game and are logged as yours, until you give the controls back. Keys: arrows, Z (A), X (B), Enter (START), Backspace (SELECT); Esc gives them back.", "Counts as help", true, async () => { if (await post("control", { mode: "play" })) close(); });
      s.appendChild(ch); const row = el("div", "row"); row.append(button("Cancel")); s.appendChild(row);
    });
  });
  $("#giveBack").addEventListener("click", () => { if ((state.control || {}).looking) post("inspect", { mode: "end" }); else post("control", { mode: "release" }); });
  $("#cardsBtn").addEventListener("click", openCards);
  $("#pad").addEventListener("click", (e) => { const b = e.target.closest("[data-btn]"); if (b) post("press", { button: b.dataset.btn }); });

  function openStory() {
    sheet(async (s) => {
      s.appendChild(el("h2", null, "The story so far"));
      s.appendChild(el("p", null, "Written by the model every few dozen turns from the game's log."));
      const list = el("div", "chapters"); list.appendChild(el("p", null, "Loading…")); s.appendChild(list);
      const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
      try {
        const r = await fetch("/api/story", { headers: { "X-Token": TOKEN } });
        const data = await r.json();
        list.textContent = "";
        if (!(data.entries || []).length) list.appendChild(el("p", null, "No story yet."));
        for (const e of (data.entries || []).slice().reverse()) {
          const a = el("article");
          a.appendChild(el("h3", null, `Turns ${fmt(e.first_turn)}–${fmt(e.last_turn)}${(e.places || []).length ? " · " + e.places.join(", ") : ""}`));
          a.appendChild(document.createTextNode(e.text)); list.appendChild(a);
        }
      } catch (err) { list.textContent = `Could not load the story: ${err}`; }
    }, true);
  }
  $("#story").addEventListener("click", () => { if ((state.story || {}).latest) openStory(); });
  $("#story").addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && (state.story || {}).latest) { e.preventDefault(); openStory(); } });

  function keysSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, "Keys"));
      const k = el("div", "keys");
      for (const [a, b] of [["Space", "pause or resume"], ["N", "while paused: play one turn, then hold again"], ["Arrows, Z, X, Enter, Backspace", "the game's buttons, while you play by hand or look around"], ["Esc", "give the controls back, end a look-around (the game is put back), or close a sheet"], ["S", "in the stream layout: bring the controls back"]]) { k.append(el("b", null, a), el("span", null, b)); }
      s.appendChild(k); const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
    });
  }

  $("#menuBtn").addEventListener("click", (e) => { const m = $("#menu"); m.hidden = !m.hidden; e.currentTarget.setAttribute("aria-expanded", String(!m.hidden)); });
  $("#menu").addEventListener("click", (e) => {
    const a = e.target.dataset.act; if (!a) return; $("#menu").hidden = true;
    if (a === "story") openStory();
    if (a === "cards") openCards();
    if (a === "keys") keysSheet();
    if (a === "save") post("save");
    if (a === "quit") quitSheet();
    if (a === "console") window.open("/console", "_blank", "noopener");
    if (a === "settings") window.open("/settings", "_blank", "noopener");
    if (a === "stream") { document.body.classList.toggle("stream"); notice(document.body.classList.contains("stream") ? "Stream layout: press S to bring the controls back" : "Controls shown"); }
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
    if (document.body.classList.contains("stream")) { if (e.key === "s" || e.key === "S") { document.body.classList.remove("stream"); notice("Controls shown"); } return; }
    if (e.key === " " && !(e.target.closest && e.target.closest("button"))) { e.preventDefault(); if (c.can_send) togglePause(); }
    if ((e.key === "n" || e.key === "N") && c.can_send && c.paused && !c.playing && !c.stepping) post("step");
  });

  let toastT, noticeT;
  function toast(text) {
    const t = $("#toast"); t.textContent = "";
    text.split("\n").forEach((l, i) => { if (i) t.appendChild(el("br")); t.appendChild(document.createTextNode(l)); });
    t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 4000);
  }
  function notice(text, bad) {
    const n = $("#notice"); n.textContent = text; n.className = "notice" + (bad ? " bad" : ""); n.hidden = false;
    clearTimeout(noticeT); noticeT = setTimeout(() => { n.hidden = true; }, bad ? 6000 : 3500);
  }

  setInterval(tickClock, 250);
  renderAll();
  connect();
})();
