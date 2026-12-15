/* LLM Plays Pokemon: the console (WP8.35). It draws the blocks the server's view models give (harness/web/console.py)
   and decides nothing about what a turn means. Text from the run is always set with textContent. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const TOKEN = document.querySelector('meta[name="llmplays-token"]').content;
  const params = new URLSearchParams(location.search);
  const TABS = ["turn", "game", "memory", "model", "stuck", "text", "operator", "run", "story"];
  const POLL_MS = 1500;

  const st = {
    trial: params.get("trial") || "live",   // "live" or a path under the server's folder
    tab: TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "turn",
    rows: [], header: null, isLive: false,
    turn: null, follow: true, filter: "",
    live: null, tabKey: null, loading: false,
  };

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const fmt = (n) => (typeof n === "number" ? n.toLocaleString("en-US") : "-");
  const q = (o) => Object.entries(o).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

  async function get(path) {
    const r = await fetch(path, { headers: { "X-Token": TOKEN } });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `${r.status}`);
    return data;
  }
  async function post(action, body) {
    try {
      const r = await fetch(`/api/${action}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN }, body: JSON.stringify(body || {}) });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data.ok) { notice(data.error || `could not ${action} (${r.status})`, true); return null; }
      if (data.said) notice(data.said);
      setTimeout(poll, 300);
      return data;
    } catch (e) { notice(`could not reach the server: ${e}`, true); return null; }
  }

  /* ------------------------------------------------------------- trials and turns */

  async function loadTrials() {
    const sel = $("#trialSel");
    try {
      const data = await get("/api/console/trials");
      sel.textContent = "";
      const liveOpt = new Option(data.live ? `live: ${data.live}` : "live (none attached)", "live");
      sel.appendChild(liveOpt);
      for (const t of data.trials) sel.appendChild(new Option(t.path, t.path));
      if (st.trial !== "live" && ![...sel.options].some((o) => o.value === st.trial)) sel.appendChild(new Option(st.trial, st.trial));
      sel.value = st.trial;
    } catch (e) { notice(`could not list the trials: ${e.message}`, true); }
  }
  $("#trialSel").addEventListener("change", (e) => {
    st.trial = e.target.value;
    const p = new URLSearchParams(location.search); p.delete("token");
    if (st.trial === "live") p.delete("trial"); else p.set("trial", st.trial);
    history.replaceState(null, "", `/console${p.toString() ? "?" + p : ""}${location.hash}`);
    st.rows = []; st.turn = null; st.follow = true; $("#followBox").checked = true; st.tabKey = null;
    refreshIndex(true);
  });

  async function refreshIndex(reset) {
    let data;
    try { data = await get(`/api/console/index?${q({ trial: st.trial, since: reset ? 0 : st.rows.length })}`); }
    catch (e) {
      $("#tabBody").textContent = ""; $("#tabBody").appendChild(el("p", "empty", e.message));
      $("#turnList").textContent = ""; st.rows = []; return;
    }
    if (reset || data.since === 0) st.rows = [];
    if (data.since !== st.rows.length && !reset) return refreshIndex(true);
    const added = data.rows.length;
    st.rows.push(...data.rows); st.header = data.header; st.isLive = data.live;
    renderHeader();
    if (reset) renderList(); else if (added) appendRows(data.rows);
    if ((st.follow || st.turn === null) && st.rows.length) {
      const newest = st.rows[st.rows.length - 1].turn;
      if (st.turn !== newest) { st.turn = newest; markSelected(); loadTab(); return; }
    }
    if (reset) loadTab();
  }

  function renderHeader() {
    const h = st.header || {};
    $("#model").textContent = h.model || "-";
    $("#trialName").textContent = h.run ? `${h.run} / ${h.trial}${h.scenario ? " · " + h.scenario : ""}${h.end_reason ? " · " + h.end_reason : ""}` : "";
    $("#turnNo").textContent = st.turn != null ? fmt(st.turn) : "-";
    $("#turnOf").textContent = h.last != null ? `of ${fmt(h.first)}–${fmt(h.last)}` : "";
    $("#liveDot").classList.toggle("off", !st.isLive);
    $("#liveDot").title = st.isLive ? "the live trial" : "a trial read from disk";
    $("#listNote").textContent = `${fmt(st.rows.length)} turns${h.bad_lines ? ` · ${h.bad_lines} lines could not be read` : ""}`;
  }

  function rowNode(r) {
    const li = el("li", r.skipped ? "skipped" : ""); li.dataset.turn = r.turn;
    li.appendChild(el("span", "no", String(r.turn)));
    li.appendChild(el("span", "act", r.actions + (r.stop ? `  [${r.stop}]` : "")));
    if (r.marks.length) { const m = el("span", "marks"); r.marks.forEach((k) => m.appendChild(el("span", "mk " + k.replace(/ /g, "-"), k))); li.appendChild(m); }
    li.appendChild(el("span", "fb", r.feedback));
    li.title = `${r.turn}: ${r.actions}\n${r.feedback}`;
    return li;
  }
  const matches = (r) => !st.filter || `${r.turn} ${r.actions} ${r.feedback} ${r.marks.join(" ")} ${r.stop || ""}`.toLowerCase().includes(st.filter);
  function renderList() {
    const ol = $("#turnList"); ol.textContent = "";
    const frag = document.createDocumentFragment();
    for (const r of st.rows) if (matches(r)) frag.appendChild(rowNode(r));
    ol.appendChild(frag); markSelected();
  }
  function appendRows(rows) {
    const ol = $("#turnList"), atEnd = ol.scrollTop + ol.clientHeight >= ol.scrollHeight - 30;
    for (const r of rows) if (matches(r)) ol.appendChild(rowNode(r));
    if (atEnd || st.follow) ol.scrollTop = ol.scrollHeight;
  }
  function markSelected() {
    const ol = $("#turnList");
    for (const li of ol.querySelectorAll("li.sel")) li.classList.remove("sel");
    const li = ol.querySelector(`li[data-turn="${st.turn}"]`);
    if (li) { li.classList.add("sel"); li.scrollIntoView({ block: "nearest" }); }
    renderHeader();
  }
  $("#turnList").addEventListener("click", (e) => { const li = e.target.closest("li[data-turn]"); if (li) pick(Number(li.dataset.turn)); });
  $("#filterBox").addEventListener("input", (e) => { st.filter = e.target.value.trim().toLowerCase(); renderList(); });

  function indexOfTurn(turn) { let k = st.rows.findIndex((r) => r.turn >= turn); if (k < 0) k = st.rows.length - 1; return k; }
  function pick(turn, keepFollow) {
    if (!st.rows.length) return;
    const k = indexOfTurn(turn), r = st.rows[Math.max(0, k)];
    st.turn = r.turn;
    if (!keepFollow) { st.follow = k === st.rows.length - 1 && st.follow; $("#followBox").checked = st.follow; }
    markSelected(); loadTab();
  }
  function step(d) { if (!st.rows.length) return; const k = indexOfTurn(st.turn ?? 0); const n = Math.max(0, Math.min(st.rows.length - 1, k + d)); st.follow = false; $("#followBox").checked = false; pick(st.rows[n].turn); }
  $("#prevBtn").addEventListener("click", () => step(-1));
  $("#nextBtn").addEventListener("click", () => step(1));
  $("#firstBtn").addEventListener("click", () => { if (st.rows.length) { st.follow = false; $("#followBox").checked = false; pick(st.rows[0].turn); } });
  $("#lastBtn").addEventListener("click", () => { if (st.rows.length) pick(st.rows[st.rows.length - 1].turn, true); });
  $("#followBox").addEventListener("change", (e) => { st.follow = e.target.checked; if (st.follow && st.rows.length) pick(st.rows[st.rows.length - 1].turn, true); });
  $("#turnInput").addEventListener("keydown", (e) => { if (e.key === "Enter") { const n = parseInt(e.target.value, 10); if (!isNaN(n)) { st.follow = false; $("#followBox").checked = false; pick(n); } } });

  /* -------------------------------------------------------------------- tabs */

  for (const b of document.querySelectorAll("#tabs [data-tab]")) b.addEventListener("click", () => setTab(b.dataset.tab));
  function setTab(tab) { st.tab = tab; history.replaceState(null, "", location.pathname + location.search + "#" + tab); renderTabs(); loadTab(); }
  function renderTabs() { for (const b of document.querySelectorAll("#tabs [data-tab]")) b.setAttribute("aria-selected", String(b.dataset.tab === st.tab)); }

  async function loadTab(force) {
    if (st.turn === null) return;
    const key = `${st.trial}|${st.tab}|${st.turn}`;
    if (key === st.tabKey && !force) return;
    st.tabKey = key;
    const body = $("#tabBody");
    let data;
    try { data = await get(`/api/console/tab?${q({ trial: st.trial, tab: st.tab, turn: st.turn })}`); }
    catch (e) { if (st.tabKey === key) { body.textContent = ""; body.appendChild(el("p", "empty", e.message)); } return; }
    if (st.tabKey !== key) return;  // another turn or tab was asked for meanwhile
    const y = window.scrollY, open = new Set([...body.querySelectorAll("details[data-key]")].filter((d) => d.open).map((d) => d.dataset.key));
    const closed = new Set([...body.querySelectorAll("details[data-key]")].filter((d) => !d.open).map((d) => d.dataset.key));
    const typed = body.querySelector(".cmd input") ? body.querySelector(".cmd input").value : "";
    body.textContent = "";
    for (const b of data.blocks) { const n = block(b); if (n) body.appendChild(n); }
    for (const d of body.querySelectorAll("details[data-key]")) { if (open.has(d.dataset.key)) d.open = true; else if (closed.has(d.dataset.key)) d.open = false; }
    if (typed && body.querySelector(".cmd input")) body.querySelector(".cmd input").value = typed;
    if (force) window.scrollTo(0, y);
  }

  /* ------------------------------------------------------------------ blocks */

  function box(b, collapsible, openNow) {
    if (collapsible) {
      const d = el("details", "blk"); d.dataset.key = `${b.kind}:${b.title}`; d.open = openNow !== false;
      d.appendChild(el("summary", null, b.title || "")); return [d, d];
    }
    const d = el("div", "blk"); if (b.title) d.appendChild(el("h3", null, b.title)); return [d, d];
  }
  function block(b) {
    const fn = BLOCKS[b.kind];
    return fn ? fn(b) : null;
  }
  const BLOCKS = {
    heading(b) { const d = el("div", "hblk"); d.appendChild(el("h2", null, b.text)); if (b.note) d.appendChild(el("p", null, b.note)); return d; },
    kv(b) {
      if (!b.rows.length) return null;
      const [d] = box(b); const dl = el("dl", "kv");
      for (const [k, v] of b.rows) { dl.appendChild(el("dt", null, k)); dl.appendChild(el("dd", null, v)); }
      d.appendChild(dl); return d;
    },
    text(b) { const [d] = box(b); d.appendChild(el("div", "txt " + (b.tone || ""), b.text)); return d; },
    pre(b) { const [d] = box(b, true, true); if (b.note) d.appendChild(el("div", "note", b.note)); d.appendChild(el("pre", null, b.text)); return d; },
    json(b) { const [d] = box(b, true, b.open); d.appendChild(el("pre", null, JSON.stringify(b.value, null, 1))); return d; },
    section(b) {
      const d = el("details", "blk sect"); d.dataset.key = `section:${b.title}`; d.open = !!b.open;
      const s = el("summary"); s.appendChild(el("span", null, b.title));
      if (typeof b.tokens === "number") { s.appendChild(el("span", "tok", `~${fmt(b.tokens)} tok`)); const bar = el("span", "bar"); bar.style.width = Math.min(240, Math.round(b.tokens / 10)) + "px"; s.appendChild(bar); }
      s.appendChild(el("span", "sw", b.switch ? `switch: ${b.switch}` : ""));
      d.appendChild(s); d.appendChild(el("pre", null, b.text)); return d;
    },
    table(b) {
      const [d] = box(b);
      if (b.note) d.appendChild(el("div", "note", b.note));
      if (!b.rows.length) { d.appendChild(el("div", "empty", "(none)")); return d; }
      const wrap = el("div", "tscroll"), t = el("table", "t"), head = el("tr");
      b.columns.forEach((c) => head.appendChild(el("th", null, c))); const th = el("thead"); th.appendChild(head); t.appendChild(th);
      const tb = el("tbody");
      b.rows.forEach((r, i) => {
        const tr = el("tr"); r.forEach((c) => tr.appendChild(el("td", null, c)));
        const turn = b.turns ? b.turns[i] : null;
        if (typeof turn === "number") { tr.className = "go"; tr.title = `go to turn ${turn}`; tr.addEventListener("click", () => { st.follow = false; $("#followBox").checked = false; pick(turn); }); }
        tb.appendChild(tr);
      });
      t.appendChild(tb); wrap.appendChild(t); d.appendChild(wrap); return d;
    },
    list(b) {
      const [d] = box(b);
      if (!b.items.length) { d.appendChild(el("div", "empty", b.empty || "(none)")); return d; }
      const l = el(b.ordered ? "ol" : "ul", "l " + (b.tone || "")); b.items.forEach((x) => l.appendChild(el("li", "txt", x))); d.appendChild(l); return d;
    },
    changes(b) {
      const [d] = box(b);
      if (!b.items.length) { d.appendChild(el("div", "empty", b.empty)); return d; }
      for (const c of b.items) {
        const row = el("div", "chg"); const h = el("div"); h.appendChild(el("i", null, `t${c.turn}`)); h.appendChild(el("b", null, c.what)); row.appendChild(h);
        if (c.now != null) row.appendChild(el("div", "now", c.now));
        if (c.was != null) row.appendChild(el("div", "was", "was: " + c.was));
        d.appendChild(row);
      }
      return d;
    },
    image(b) { const [d] = box(b); d.classList.add("pic"); const i = el("img"); i.alt = b.title; i.src = `/api/console/frame?${q({ trial: st.trial, turn: b.turn })}`; d.appendChild(i); return d; },
    actions(b) {
      const [d] = box({ title: "Run controls" });
      const row = el("div", "rowbtns");
      const add = (label, cls, fn, on) => { const x = el("button", cls, label); x.type = "button"; x.disabled = !b.can_send || on === false; x.addEventListener("click", fn); row.appendChild(x); };
      add(b.paused ? "▶ Resume" : "❚❚ Pause", "", () => post(b.paused ? "resume" : "pause"));
      add("Step one turn", "", () => post("step"), b.paused);
      add("Hint…", "", hintSheet);
      add("Save now", "", () => post("save"));
      add("Save and stop…", "warn", quitSheet, !b.quit_requested);
      d.appendChild(row);
      d.appendChild(el("div", "note", b.can_send ? (b.notice || (b.paused ? "Paused: Step plays one turn." : "Running.")) : "No live trial to send to."));
      return d;
    },
    tips(b) {
      const [d] = box(b);
      d.appendChild(el("div", "note", "Tips go into the prompt from the next turn, only in their places. Tips you add count as help."));
      if (!b.items.length) d.appendChild(el("div", "empty", "(no tips)"));
      for (const t of b.items) {
        const row = el("div", "tip" + (t.on === false ? " off" : ""));
        const left = el("div");
        const bits = [t.source, t.on === false ? "off" : "on", t.turns_left != null ? `${t.turns_left} turns left` : null, t.shown_now ? "shown now" : null].filter(Boolean);
        left.appendChild(el("div", "head", `#${t.id} [${bits.join(", ")}]${(t.places || []).length ? " only in: " + t.places.join(", ") : ""}`));
        left.appendChild(el("div", "body txt", t.text));
        row.appendChild(left);
        const btns = el("div", "btns");
        const mk = (label, fn) => { const x = el("button", "sm", label); x.type = "button"; x.disabled = !b.can_send; x.addEventListener("click", fn); btns.appendChild(x); };
        mk(t.on === false ? "On" : "Off", () => post(t.on === false ? "tip_on" : "tip_off", { id: t.id }));
        mk("Edit", () => tipSheet(t));
        mk("Remove", () => confirmSheet(`Remove tip #${t.id}?`, "It is taken out of the prompt from the next turn.", "Remove", () => post("tip_remove", { id: t.id })));
        row.appendChild(btns); d.appendChild(row);
      }
      const row = el("div", "rowbtns"); row.style.marginTop = "8px";
      const addb = el("button", "sm go", "Add a tip…"); addb.type = "button"; addb.disabled = !b.can_send; addb.addEventListener("click", () => tipSheet(null)); row.appendChild(addb);
      if ((b.library || []).length) { const lib = el("button", "sm", `From the library (${b.library.length})…`); lib.type = "button"; lib.disabled = !b.can_send; lib.addEventListener("click", () => librarySheet(b.library)); row.appendChild(lib); }
      if (b.items.length) { const all = el("button", "sm", "Remove all…"); all.type = "button"; all.disabled = !b.can_send; all.addEventListener("click", () => confirmSheet("Remove every tip?", "Config tips and yours alike.", "Remove all", () => post("tip_remove", { id: "all" }))); row.appendChild(all); }
      d.appendChild(row); return d;
    },
    command(b) {
      const [d] = box(b);
      d.appendChild(el("div", "note", "The adapter's testing commands (help, give ITEM N, money N, heal, ...). They run before the next turn and count as help."));
      const f = el("form", "cmd"); const inp = el("input"); inp.type = "text"; inp.placeholder = "help"; inp.setAttribute("aria-label", "Command");
      const go = el("button", "go", "Send"); go.type = "submit"; go.disabled = !b.can_send; inp.disabled = !b.can_send;
      f.append(inp, go);
      f.addEventListener("submit", async (e) => { e.preventDefault(); const text = inp.value.trim(); if (text && await post("command", { text })) inp.value = ""; });
      d.appendChild(f);
      if ((b.result || []).length) d.appendChild(el("div", "result", b.result.join("\n")));
      return d;
    },
    look(b) {
      const [d] = box(b);
      const looking = b.active || b.wanted;
      d.appendChild(el("div", "note", "Open the bag, the party or a summary page in a copy of the game while paused. When you press Done the game is put back exactly (RAM, picture and the adapter's memories are checked), so this does not count as help; if the check fails, the trial counts as assisted. The model never sees any of it."));
      const row = el("div", "rowbtns");
      const add = (label, cls, fn, on) => { const x = el("button", cls, label); x.type = "button"; x.disabled = !b.can_send || on === false; x.addEventListener("click", fn); row.appendChild(x); return x; };
      if (!looking) add("Look around", "go", () => post("inspect", { mode: "start" }));
      else add(b.active ? "Done (put the game back)" : "Cancel (not started yet)", "go", () => post("inspect", { mode: "end" }));
      add("Refresh the cards", "", () => post("cards"));
      d.appendChild(row);
      if (looking) {
        d.appendChild(el("div", "note", b.active ? `LOOKING AROUND · ${b.count || 0} press${b.count === 1 ? "" : "es"} so far · put back exactly after` : "Asked for: it starts at the end of this turn."));
        const pad = el("div", "rowbtns");
        for (const k of ["UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"]) { const x = el("button", "sm", k); x.type = "button"; x.disabled = !b.can_send; x.addEventListener("click", () => post("press", { button: k })); pad.appendChild(x); }
        d.appendChild(pad);
        if (b.feedback) d.appendChild(el("div", "result", b.feedback));
        if (b.screen) d.appendChild(el("pre", null, b.screen));
        if ((b.presses || []).length) {
          const l = el("ol", "l"); for (const p of b.presses) l.appendChild(el("li", "txt", `${p.button}: ${p.feedback || ""}`)); d.appendChild(l);
        }
      } else if (b.result) {
        const r = b.result;
        const checks = Object.entries(r.checks || {}).map(([k, v]) => `${k} ${v ? "same" : "DIFFERENT"}`).join(", ");
        d.appendChild(el("div", "result" + (r.restored ? "" : " bad"), (r.restored ? "Put back exactly" : "NOT put back exactly: this trial now counts as assisted") +
          ` (before turn ${r.turn}, ${(r.presses || []).length} presses, ${r.why || ""})${checks ? ": " + checks : ""}${r.error ? " · " + r.error : ""}`));
      }
      return d;
    },
    cards(b) {
      const [d] = box(b);
      const c = b.cards;
      if (!c) { d.appendChild(el("div", "empty", "No cards yet: press Refresh the cards (they come at the end of this turn, or at once while paused).")); return d; }
      d.appendChild(el("div", "note", `As of the boundary before turn ${c.turn}${c.sandbox ? ", in the look-around's game" : ""}${c.error ? " · " + c.error : ""}`));
      d.appendChild(cardsNode(c.cards || []));
      return d;
    },
    checkpoints(b) {
      const [d] = box(b);
      if (!b.items.length) { d.appendChild(el("div", "empty", "(none yet)")); return d; }
      const t = el("table", "t"); const head = el("tr"); ["file", "turn", "size", ""].forEach((c) => head.appendChild(el("th", null, c))); const th = el("thead"); th.appendChild(head); t.appendChild(th);
      const tb = el("tbody");
      for (const c of b.items) {
        const tr = el("tr"); tr.append(el("td", null, c.file), el("td", null, c.turn ?? ""), el("td", null, `${Math.round(c.size / 1024)} KB`));
        const td = el("td"); const x = el("button", "sm", "Load…"); x.type = "button"; x.disabled = !b.can_send;
        x.addEventListener("click", () => confirmSheet(`Load ${c.file}?`, "The game goes back to that checkpoint before the next turn. Loading a checkpoint counts as help.", "Load", () => post("checkpoint_load", { file: c.file, confirm: true })));
        td.appendChild(x); tr.appendChild(td); tb.appendChild(tr);
      }
      t.appendChild(tb); const wrap = el("div", "tscroll"); wrap.appendChild(t); d.appendChild(wrap); return d;
    },
  };

  function cardsNode(cards) {
    const wrap = el("div", "cards");
    for (const card of cards) {
      const det = el("details", "card"); det.dataset.key = `card:${card.key}`; det.open = card.key !== "place";
      det.appendChild(el("summary", null, card.title || card.key));
      for (const g of card.groups || []) {
        const gd = el("div", "cgroup");
        if (g.title) gd.appendChild(el("b", null, g.title));
        const ul = el("ul", "l"); for (const line of g.lines || []) ul.appendChild(el("li", "txt", line)); gd.appendChild(ul);
        det.appendChild(gd);
      }
      wrap.appendChild(det);
    }
    return wrap;
  }

  /* ------------------------------------------------------------------ sheets */

  const scrim = $("#scrim");
  function sheet(build) {
    scrim.textContent = ""; scrim.className = "scrim";
    const s = el("div", "frame sheet"); s.setAttribute("role", "dialog"); s.setAttribute("aria-modal", "true");
    build(s); scrim.appendChild(s); scrim.hidden = false;
    const f = s.querySelector("textarea, input, button"); if (f) f.focus();
  }
  function closeSheet() { scrim.hidden = true; scrim.textContent = ""; }
  scrim.addEventListener("click", (e) => { if (e.target === scrim || (e.target.dataset && e.target.dataset.close !== undefined)) closeSheet(); });
  const button = (text, cls, onclick) => { const b = el("button", cls, text); b.type = "button"; if (onclick) b.addEventListener("click", onclick); else b.dataset.close = ""; return b; };

  function confirmSheet(title, text, yes, act) {
    sheet((s) => {
      s.appendChild(el("h2", null, title)); s.appendChild(el("p", null, text));
      const row = el("div", "row"); row.append(button(yes, "go", async () => { if (await act()) closeSheet(); }), button("Cancel")); s.appendChild(row);
    });
  }
  function quitSheet() {
    confirmSheet("Save and stop the run?", "A kept checkpoint is written at the next turn boundary (at once while paused), then the trial ends as stopped and the run with it. The run prints the command to continue it.", "Save and stop", () => post("quit", { confirm: true }));
  }
  function hintSheet() {
    sheet((s) => {
      s.appendChild(el("h2", null, "A hint for the model"));
      s.appendChild(el("p", "warn", "Hints count as help: this game's results will say it was assisted."));
      const ta = el("textarea"); ta.setAttribute("aria-label", "Hint text"); s.appendChild(ta);
      const row = el("div", "row"); const lab = el("label", null, "SHOW FOR"); const n = el("input"); n.type = "number"; n.min = "1"; n.max = "500"; n.value = "10"; n.style.width = "90px"; n.setAttribute("aria-label", "turns");
      row.append(lab, n, el("span", "muted", "turns")); s.appendChild(row);
      const row2 = el("div", "row");
      row2.append(button("Send hint", "go", async () => { const text = ta.value.trim(); if (!text) { ta.focus(); return; } if (await post("hint", { text, turns: Math.max(1, parseInt(n.value, 10) || 3) })) closeSheet(); }), button("Cancel"));
      s.appendChild(row2);
    });
  }
  function tipSheet(t) {
    sheet((s) => {
      s.appendChild(el("h2", null, t ? `Edit tip #${t.id}` : "Add a tip"));
      s.appendChild(el("p", "warn", "A tip from you counts as help."));
      const ta = el("textarea"); ta.setAttribute("aria-label", "Tip text"); ta.value = t ? t.text : ""; s.appendChild(ta);
      const places = el("input"); places.type = "text"; places.placeholder = "places, comma-separated (empty: everywhere)"; places.setAttribute("aria-label", "Places"); places.value = t ? (t.places || []).join(", ") : ""; s.appendChild(places);
      const row = el("div", "row"); const n = el("input"); n.type = "number"; n.min = "1"; n.style.width = "110px"; n.setAttribute("aria-label", "turns"); n.value = t && t.turns ? String(t.turns) : "";
      row.append(el("label", null, "FOR"), n, el("span", "muted", "turns (empty: until removed)")); s.appendChild(row);
      const row2 = el("div", "row");
      row2.append(button(t ? "Save tip" : "Add tip", "go", async () => {
        const body = { text: ta.value.trim(), places: places.value, turns: n.value ? parseInt(n.value, 10) : null };
        if (!body.text) { ta.focus(); return; }
        if (t) body.id = t.id;
        if (await post(t ? "tip_edit" : "tip", body)) closeSheet();
      }), button("Cancel"));
      s.appendChild(row2);
    });
  }
  function librarySheet(items) {
    sheet((s) => {
      s.appendChild(el("h2", null, "Tip library"));
      s.appendChild(el("p", null, "Ready tips from the project's tips/ folder. Adding one counts as help."));
      for (const it of items) {
        const a = el("div", "blk"); a.appendChild(el("h3", null, `${it.name}${(it.places || []).length ? " · " + it.places.join(", ") : ""}${it.turns ? ` · ${it.turns} turns` : ""}`));
        a.appendChild(el("div", "txt", it.text));
        const r = el("div", "row"); r.appendChild(button("Add", "go", async () => { if (await post("tip", { text: it.text, places: it.places, turns: it.turns })) closeSheet(); })); a.appendChild(r);
        s.appendChild(a);
      }
      const row = el("div", "row"); row.append(button("Close")); s.appendChild(row);
    });
  }

  /* -------------------------------------------------------------------- live */

  async function poll() {
    try {
      const live = await get("/api/console/live");
      const sig = JSON.stringify([live.tips, live.command_result, live.paused, live.stepping, live.quit_requested, live.notice, live.hints, live.can_send, live.cards, live.inspect]);
      const changed = st.liveSig !== undefined && sig !== st.liveSig;
      st.liveSig = sig; st.live = live; renderLive();
      if (st.trial === "live" || st.isLive) {
        const before = st.rows.length;
        await refreshIndex(false);
        if (st.tab === "operator" && changed && st.rows.length === before) loadTab(true);  // what only the live trial has changed
      }
    } catch (e) { $("#liveDot").classList.add("off"); }
  }
  function renderLive() {
    const l = st.live || {}, show = (st.trial === "live" || st.isLive) && l.link && l.link.state === "attached";
    $("#nowLine").hidden = !show;
    if (show) {
      const look = (l.inspect || {}).active ? "LOOKING AROUND · " : "";
      $("#nowStatus").textContent = `${look}${l.paused ? (l.held ? "PAUSED · " : "pausing · ") : ""}turn ${fmt(l.turn)}: ${l.status || ""}`;
      $("#nowNotice").textContent = l.notice || "";
    }
    const w = l.writing, box = $("#writing");
    box.hidden = !(show && st.follow && w && (w.thinking || w.reasoning || w.comment));
    if (!box.hidden) { $("#wThink").textContent = (w.thinking || "").slice(-1200); $("#wText").textContent = [w.comment ? `“${w.comment}”` : "", w.reasoning || "", w.writing || ""].filter(Boolean).join("\n"); }
  }

  /* -------------------------------------------------------------------- keys */

  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !scrim.hidden) { closeSheet(); return; }
    if (!scrim.hidden || (e.target.closest && e.target.closest("textarea, input, select"))) return;
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
    else if (e.key === "Home") { e.preventDefault(); $("#firstBtn").click(); }
    else if (e.key === "End") { e.preventDefault(); $("#lastBtn").click(); }
    else if (e.key === "f" || e.key === "F") { const b = $("#followBox"); b.checked = !b.checked; b.dispatchEvent(new Event("change")); }
    else if (/^[1-9]$/.test(e.key)) setTab(TABS[Number(e.key) - 1]);
  });

  let noticeT;
  function notice(text, bad) {
    const n = $("#notice"); n.textContent = text; n.className = "notice" + (bad ? " bad" : ""); n.hidden = false;
    clearTimeout(noticeT); noticeT = setTimeout(() => { n.hidden = true; }, bad ? 6000 : 3500);
  }

  renderTabs();
  loadTrials();
  refreshIndex(true);
  poll();
  setInterval(poll, POLL_MS);
})();
