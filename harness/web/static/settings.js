/* LLM Plays Pokemon: the settings page (WP8.40). It draws what the server's checks say (harness/web/settings.py, models.py,
   launcher.py) and decides nothing itself: every value is checked by the harness's own config loader on the server.
   Text from files and runs is always set with textContent. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const TOKEN = document.querySelector('meta[name="llmplays-token"]').content;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const q = (o) => Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

  const st = { info: null, form: { base: "", preset: "baseline", switches: {}, values: {} }, check: null, timer: null,
               regKey: null, trial: null, checkpoint: null, launch: null };

  async function get(path) {
    const r = await fetch(path, { headers: { "X-Token": TOKEN } });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) throw Object.assign(new Error(data.error || `${r.status}`), { status: r.status });
    return data;
  }
  async function post(path, body, quiet) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN }, body: JSON.stringify(body || {}) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) {
      const err = Object.assign(new Error(data.error || `${r.status}`), { status: r.status, data });
      if (!quiet) notice(err.message, true);
      throw err;
    }
    if (data.said && !quiet) notice(data.said);
    return data;
  }
  let noticeTimer = null;
  function notice(text, bad) {
    const n = $("#notice"); n.textContent = text; n.className = "notice" + (bad ? " bad" : ""); n.hidden = false;
    clearTimeout(noticeTimer); noticeTimer = setTimeout(() => { n.hidden = true; }, bad ? 9000 : 5000);
  }
  function copyButton(text) {
    const b = el("button", "", "Copy");
    b.type = "button";
    b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(text); notice("Copied."); }
      catch { notice("The browser would not copy; select the text instead.", true); }
    });
    return b;
  }
  function cmdBlock(text) { const d = el("div", "cmd"); d.append(el("pre", "pre", text), copyButton(text)); return d; }
  function table(cols, rows, onPick, selected) {
    const t = el("table", "tbl"); const h = el("tr");
    cols.forEach((c) => h.appendChild(el("th", "", c))); t.appendChild(h);
    rows.forEach((r, i) => {
      const tr = el("tr", onPick ? "pick" : ""); if (selected === i) tr.classList.add("sel");
      r.forEach((c) => tr.appendChild(el("td", "", c == null ? "" : String(c))));
      if (onPick) tr.addEventListener("click", () => onPick(i));
      t.appendChild(tr);
    });
    return t;
  }

  /* ------------------------------------------------------------------ tabs */
  function showTab(name) {
    document.querySelectorAll("[data-pane]").forEach((p) => { p.hidden = p.dataset.pane !== name; });
    document.querySelectorAll("#tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
    history.replaceState(null, "", `#${name}`);
    if (name === "model") loadModels();
    if (name === "launch") loadLaunch();
  }
  $("#tabs").addEventListener("click", (e) => { if (e.target.dataset.tab) showTab(e.target.dataset.tab); });

  /* ------------------------------------------------------------------ switches and values */
  async function loadInfo() {
    st.info = await get("/api/settings/info");
    const presets = $("#presetBtns"); presets.textContent = "";
    for (const name of Object.keys(st.info.presets)) {
      const b = el("button", "", name); b.type = "button"; b.dataset.preset = name;
      b.addEventListener("click", () => applyPreset(name)); presets.appendChild(b);
    }
    const configs = await get("/api/settings/configs");
    fillConfigs($("#baseSel"), configs.configs, "(none: the defaults)");
    buildGroups(); buildFields();
    await loadBase("");
  }
  function fillConfigs(sel, configs, emptyLabel, keep) {
    const was = keep ? sel.value : null; sel.textContent = "";
    if (emptyLabel != null) sel.appendChild(new Option(emptyLabel, ""));
    for (const c of configs) sel.appendChild(new Option(c.name, c.name));
    if (was && [...sel.options].some((o) => o.value === was)) sel.value = was;
  }
  $("#loadBase").addEventListener("click", () => loadBase($("#baseSel").value));
  async function loadBase(name) {
    let data;
    try { data = await get(`/api/settings/base?${q({ name })}`); } catch (e) { notice(e.message, true); return; }
    st.form = { base: data.base || "", preset: data.preset, switches: { ...data.switches }, values: { ...data.values } };
    $("#carried").textContent = (data.carried.length ? `Carried from the base as they are: [${data.carried.join("], [")}]. ` : "")
      + (data.problem ? `The base does not load: ${data.problem}` : "");
    if (name) $("#newName").value = name.replace(/^.*\//, "").replace(/\.toml$/, "") + "_edit.toml";
    drawForm(); scheduleCheck(0);
  }
  function applyPreset(name) {
    st.form.preset = name;
    for (const [k, v] of Object.entries(st.info.presets[name])) st.form.switches[k] = v;
    drawForm(); scheduleCheck();
  }
  function buildGroups() {
    const root = $("#groups"); root.textContent = "";
    for (const g of st.info.groups) {
      const box = el("div", "group"); box.appendChild(el("h3", "label", g.title));
      for (const s of st.info.switches.filter((x) => x.group === g.key)) {
        const row = el("div", "sw"); row.dataset.name = s.name; if (!s.built) row.classList.add("unbuilt");
        const cb = el("input"); cb.type = "checkbox"; cb.disabled = !s.built; cb.id = `sw_${s.name}`;
        cb.addEventListener("change", () => { st.form.switches[s.name] = cb.checked; drawForm(); scheduleCheck(); });
        const name = el("label", "name", s.name); name.htmlFor = cb.id;
        if (s.opt_in) name.appendChild(el("span", "tag optin", "opt-in"));
        if (s.strong) name.appendChild(el("span", "tag strong", "strong help"));
        if (!s.built) name.appendChild(el("span", "tag unbuilt", "not built"));
        const needs = [];
        if (s.needs.length) needs.push("needs " + s.needs.join(", "));
        if (s.conflicts.length) needs.push("not with " + s.conflicts.join(", "));
        if (s.presets.length) needs.push("on in " + s.presets.join(", "));
        row.append(cb, name, el("div", "meaning", s.meaning), el("div", "cost", s.cost_text));
        if (needs.length) row.appendChild(el("div", "needs", needs.join(" · ")));
        row.appendChild(el("div", "err"));
        box.appendChild(row);
      }
      root.appendChild(box);
    }
    if (st.info.costs.turns) root.appendChild(el("p", "muted small",
      `Costs: median tokens of the prompt parts each switch added, over ${st.info.costs.turns} logged turns of ${st.info.costs.trials.length} recent trial(s). The rules text a switch adds is not counted.`));
  }
  function fieldInput(f) {
    let input;
    if (f.kind === "bool") { input = el("input"); input.type = "checkbox"; }
    else if (f.choices) { input = el("select"); f.choices.forEach((c) => input.appendChild(new Option(c, c))); }
    else if (f.kind === "tips") { input = el("textarea"); input.placeholder = "one tip a line; text || Place A, Place B"; }
    else { input = el("input"); input.type = (f.kind === "int" || f.kind === "float") ? "number" : "text";
           if (f.kind === "float") input.step = "any"; input.spellcheck = false; input.autocomplete = "off";
           if (f.suggest) { const id = `dl_${f.id.replace(".", "_")}`; const dl = el("datalist"); dl.id = id;
             f.suggest.forEach((s) => dl.appendChild(new Option(s, s))); input.setAttribute("list", id); input._dl = dl; } }
    input.id = `f_${f.id}`;
    input.addEventListener("change", () => { st.form.values[f.id] = readField(f, input); scheduleCheck(); });
    return input;
  }
  function readField(f, input) {
    if (f.kind === "bool") return input.checked;
    if (f.kind === "list") return input.value.split(",").map((s) => s.trim()).filter(Boolean);
    if (f.kind === "tips") return input.value;
    if ((f.kind === "int" || f.kind === "float") && input.value !== "" && !isNaN(Number(input.value))) return Number(input.value);
    return input.value;
  }
  function showField(f, input, value) {
    if (f.kind === "bool") input.checked = !!value;
    else if (f.kind === "list") input.value = (value || []).join(", ");
    else if (f.kind === "tips") input.value = (value || []).map((t) => typeof t === "string" ? t : `${t.text} || ${(t.places || []).join(", ")}`).join("\n");
    else input.value = value == null ? "" : String(value);
  }
  function buildFields() {
    for (const [section, root] of [["model", $("#modelFields")], ["prompt", $("#promptFields")]]) {
      root.textContent = "";
      for (const f of st.info.fields.filter((x) => x.section === section)) {
        const box = el("div", "fld"); box.dataset.id = f.id;
        const lab = el("label", "k", f.key); const input = fieldInput(f); lab.htmlFor = input.id;
        box.append(lab, input); if (input._dl) box.appendChild(input._dl);
        box.appendChild(el("div", "doc", f.doc)); box.appendChild(el("div", "err"));
        root.appendChild(box);
      }
    }
  }
  function drawForm() {
    $("#baseSel").value = st.form.base || "";
    document.querySelectorAll("#presetBtns button").forEach((b) => b.classList.toggle("on", b.dataset.preset === st.form.preset));
    $("#presetNow").textContent = `(preset ${st.form.preset}; switches that differ from it are written)`;
    for (const s of st.info.switches) {
      const cb = document.getElementById(`sw_${s.name}`); if (!cb) continue;
      cb.checked = !!st.form.switches[s.name];
      cb.closest(".sw").classList.toggle("off", !cb.checked);
    }
    for (const f of st.info.fields) { const input = document.getElementById(`f_${f.id}`); if (input) showField(f, input, st.form.values[f.id]); }
  }
  function scheduleCheck(ms) { clearTimeout(st.timer); st.timer = setTimeout(runCheck, ms == null ? 400 : ms); }
  async function runCheck() {
    $("#checkState").textContent = "checking…";
    let data;
    try { data = await post("/api/settings/check", { form: st.form }, true); }
    catch (e) { $("#checkState").textContent = ""; $("#generalErrors").textContent = e.message; return; }
    st.check = data;
    document.querySelectorAll(".sw .err, .fld .err").forEach((e) => { e.textContent = ""; });
    document.querySelectorAll(".fld.bad").forEach((e) => e.classList.remove("bad"));
    const general = [...data.general];
    for (const [id, msg] of Object.entries(data.errors)) {
      let target = null;
      if (id.startsWith("help.")) target = document.querySelector(`.sw[data-name="${CSS.escape(id.slice(5))}"] .err`);
      else { const box = document.querySelector(`.fld[data-id="${CSS.escape(id)}"]`); if (box) { box.classList.add("bad"); target = box.querySelector(".err"); } }
      if (target) target.textContent = msg; else general.push(msg);
    }
    $("#generalErrors").textContent = general.join("\n");
    $("#notes").textContent = data.notes.join("\n");
    $("#tomlPreview").textContent = data.toml;
    const diff = $("#diff"); diff.textContent = "";
    if (data.diff) {
      const rows = Object.entries(data.diff).map(([k, v]) => [k, JSON.stringify(v.from), JSON.stringify(v.to)]);
      diff.appendChild(rows.length ? table(["value", "base", "this form"], rows) : el("p", "muted small", "Nothing differs from the base."));
    }
    const n = Object.keys(data.errors).length + data.general.length;
    $("#checkState").textContent = data.ok ? "the config loads" : `${n} problem${n === 1 ? "" : "s"}`;
    $("#checkState").className = data.ok ? "ok" : "bad";
    $("#writeBtn").disabled = !data.ok;
  }
  $("#checkBtn").addEventListener("click", () => runCheck());
  $("#writeBtn").addEventListener("click", () => writeConfig(false));
  async function writeConfig(overwrite) {
    const name = $("#newName").value.trim();
    if (!name) { notice("Give the new file a name, like my_run.toml.", true); return; }
    try {
      await post("/api/settings/write", { form: st.form, name, overwrite });
      const configs = await get("/api/settings/configs");
      fillConfigs($("#baseSel"), configs.configs, "(none: the defaults)", true);
    } catch (e) {
      if (e.status === 409 && !overwrite && confirm(`${e.message}\n\nOverwrite configs/${name}?`)) writeConfig(true);
    }
  }

  /* ------------------------------------------------------------------ model */
  let modelsLoaded = false;
  async function loadModels() {
    if (modelsLoaded) return; modelsLoaded = true;
    loadStrata(); loadRegistry(); loadOpenRouter();
  }
  function useModel(values) {
    Object.assign(st.form.values, values); drawForm(); scheduleCheck(0);
    notice("Set in the form (Switches and values); check it and write a config.");
  }
  async function loadStrata() {
    const box = $("#strata"); box.textContent = "loading…";
    let d; try { d = await get("/api/models/strata"); } catch (e) { box.textContent = e.message; return; }
    box.textContent = "";
    box.appendChild(el("p", d.listening ? "ok" : "muted", d.listening ? `Something listens on port ${d.port} (Strata's).` : `Nothing listens on port ${d.port} now.`));
    if (d.commands.length) { box.appendChild(el("div", "label", "Start it (presets the configs name)")); d.commands.forEach((c) => box.appendChild(cmdBlock(c))); }
    if (d.registry_profiles.length) box.appendChild(el("p", "muted small", `Registry Strata profiles: ${d.registry_profiles.join(", ")}`));
    box.appendChild(el("div", "label", "Stop it")); box.appendChild(cmdBlock(d.stop));
    box.appendChild(el("p", "muted small", d.note));
    if (d.configs.length) box.appendChild(el("p", "muted small", `${d.configs.length} configs use it, for example ${d.configs.slice(0, 4).join(", ")}.`));
    const ask = el("button", "", "Ask the server which models it serves"); ask.type = "button";
    const out = el("div", "result");
    ask.addEventListener("click", async () => {
      out.textContent = "asking…";
      try { const r = await post("/api/models/probe", { base_url: `http://127.0.0.1:${d.port}/v1` }, true);
            out.textContent = r.ok ? `It answers: ${r.models.join(", ") || "(no models listed)"} (${r.seconds} s)` : r.error; }
      catch (e) { out.textContent = e.message; }
    });
    const use = el("button", "", "Use Strata in the form"); use.type = "button";
    use.addEventListener("click", () => useModel({ "model.base_url": `http://127.0.0.1:${d.port}/v1`, "model.allow_remote_url": false, "model.api_key_env": "" }));
    const row = el("div", "row wrap"); row.append(ask, use); box.append(row, out);
  }
  async function loadRegistry() {
    const box = $("#registry"); box.textContent = "loading…";
    let d; try { d = await get("/api/models/registry"); } catch (e) { box.textContent = e.message; return; }
    box.textContent = "";
    const rows = d.models.map((m) => [m.key, m.name, m.size, m.present ? "present" : "MISSING", m.strata ? "Strata" : m.runtimes.join(", "), m.about]);
    const draw = (sel) => { box.textContent = ""; box.appendChild(table(["key", "model", "size", "file", "runtime", "about"], rows, pick, sel)); };
    const pick = (i) => { st.regKey = d.models[i].key; draw(i); showRegistry(); };
    draw(null);
  }
  ["#regCtx", "#regPort", "#regPar"].forEach((s) => $(s).addEventListener("change", () => { if (st.regKey) showRegistry(); }));
  async function showRegistry() {
    const box = $("#regShow"); box.textContent = "working out the command and checking memory…";
    let d;
    try { d = await get(`/api/models/registry/show?${q({ key: st.regKey, ctx: $("#regCtx").value, port: $("#regPort").value, parallel: $("#regPar").value })}`); }
    catch (e) { box.textContent = e.message; return; }
    box.textContent = "";
    if (!d.ok) { box.appendChild(el("p", "bad", d.error)); return; }
    box.appendChild(el("p", d.can_start ? "ok" : "bad", d.can_start ? "Checks passed: the files exist, the port is free and the memory looks sufficient." : "It would not start now:"));
    d.problems.forEach((p) => box.appendChild(el("div", "bad", `- ${p}`)));
    d.warnings.forEach((w) => box.appendChild(el("div", "muted small", `warning: ${w}`)));
    box.appendChild(el("div", "label", "Start it through the tool (checks again first)")); box.appendChild(cmdBlock(d.tool_command));
    box.appendChild(el("div", "label", "The exact command")); box.appendChild(cmdBlock(d.command_line));
    const det = el("details"); det.appendChild(el("summary", "label", "Everything the tool says")); det.appendChild(el("pre", "pre", d.text)); box.appendChild(det);
    const use = el("button", "", "Use this server in the form"); use.type = "button";
    use.addEventListener("click", () => useModel({ "model.base_url": d.base_url, "model.allow_remote_url": false, "model.api_key_env": "" }));
    box.appendChild(use);
  }
  async function loadOpenRouter() {
    const box = $("#openrouter"); box.textContent = "loading…";
    let d; try { d = await get("/api/models/openrouter"); } catch (e) { box.textContent = e.message; return; }
    box.textContent = "";
    box.appendChild(el("p", "muted small", d.note));
    box.appendChild(el("p", d.key_set ? "ok" : "muted", d.key_set ? `${d.key_env} is set in the viewer's environment (never shown).` : `${d.key_env} is not set in the viewer's environment: hosted runs started here would be refused.`));
    const bal = el("button", "", "Show the balance"); bal.type = "button"; const balOut = el("span", "result");
    bal.addEventListener("click", async () => { balOut.textContent = "asking OpenRouter…";
      try { const r = await post("/api/models/openrouter/balance", {}, true); balOut.textContent = `remaining $${r.remaining} (of $${r.total_credits}, used $${r.total_usage})`; }
      catch (e) { balOut.textContent = e.message; } });
    const row = el("div", "row wrap"); row.append(bal, balOut); box.appendChild(row);
    if (d.prices.length) {
      box.appendChild(el("div", "label", "Cost from the logs"));
      box.appendChild(table(["model", "provider", "runs", "calls", "$ a call", "$ a turn", "$ per 100 turns"],
        d.prices.map((p) => [p.model, p.provider.join(", ") || "(any)", p.runs, p.calls, p.per_call, p.per_turn, p.per_100_turns])));
    } else box.appendChild(el("p", "muted small", "No hosted call cost in the logs read."));
    box.appendChild(el("div", "label", "Model ids the configs use"));
    const provider = el("input"); provider.placeholder = "provider pin, e.g. featherless (empty: any)"; provider.spellcheck = false;
    const pf = el("label", "field"); pf.append(el("span", "label", "Provider"), provider); box.appendChild(pf);
    const useId = (id) => useModel({ "model.base_url": "https://openrouter.ai/api/v1", "model.name": id, "model.allow_remote_url": true,
      "model.api_key_env": d.key_env, "model.provider": provider.value.split(",").map((s) => s.trim()).filter(Boolean) });
    box.appendChild(table(["id (click to use in the form)"], d.ids.map((i) => [i]), (i) => useId(d.ids[i])));
    const list = el("div");
    const refresh = el("button", "", d.cache ? "Refresh the model list" : "Fetch the model list"); refresh.type = "button";
    refresh.addEventListener("click", async () => { try { const r = await post("/api/models/openrouter/refresh", {}); drawCache(r.cache); } catch { /* said */ } });
    const filter = el("input"); filter.type = "search"; filter.placeholder = "filter the list"; filter.addEventListener("input", () => drawCache(st.orCache));
    const lr = el("div", "row wrap"); lr.append(refresh, filter); box.append(el("div", "label", "OpenRouter's model list (cached)"), lr, list);
    function drawCache(cache) {
      st.orCache = cache; list.textContent = "";
      if (!cache) { list.appendChild(el("p", "muted small", "Not fetched yet; Fetch reads it once and keeps it.")); return; }
      const f = filter.value.trim().toLowerCase();
      const models = cache.models.filter((m) => !f || m.id.toLowerCase().includes(f) || m.name.toLowerCase().includes(f)).slice(0, 200);
      list.appendChild(el("p", "muted small", `Fetched ${cache.fetched}; ${cache.models.length} models, ${models.length} shown. Prices per million tokens.`));
      list.appendChild(table(["id", "context", "$ in", "$ out", "images"],
        models.map((m) => [m.id, m.context, m.prompt_per_m, m.completion_per_m, m.images ? "yes" : "no"]), (i) => useId(models[i].id)));
    }
    drawCache(d.cache);
  }

  /* ------------------------------------------------------------------ launch */
  function runOptions(root) {
    root.textContent = "";
    const add = (html) => { root.appendChild(html); return html; };
    const num = (label, key, ph) => { const f = el("label", "field"); const i = el("input"); i.type = "number"; i.dataset.key = key; i.placeholder = ph || ""; f.append(el("span", "label", label), i); return add(f); };
    const chk = (label, key) => { const f = el("label", "chk"); const i = el("input"); i.type = "checkbox"; i.dataset.key = key; f.append(i, document.createTextNode(label)); return add(f); };
    num("Budget (turns)", "budget", "scenario's"); num("Speed", "watch_speed", "2"); num("Reading (chars/s)", "read_speed", "25");
    chk("pygame window too (--watch)", "watch"); chk("story", "story"); chk("start paused", "paused");
  }
  function readOptions(root) {
    const out = {};
    root.querySelectorAll("[data-key]").forEach((i) => {
      if (i.type === "checkbox") { if (i.checked) out[i.dataset.key] = true; }
      else if (i.value !== "") out[i.dataset.key] = Number(i.value);
    });
    return out;
  }
  document.querySelectorAll(".runopts").forEach(runOptions);
  async function loadLaunch() {
    let d; try { d = await get("/api/launch/state"); } catch (e) { notice(e.message, true); return; }
    st.launch = d;
    for (const s of ["#startConfig", "#resConfig", "#chgConfig"]) fillConfigs($(s), d.configs, s === "#resConfig" ? "(the run's own config)" : null, true);
    for (const s of ["#startScenario", "#resScenario"]) {
      const sel = $(s); const was = sel.value; sel.textContent = "";
      sel.appendChild(new Option(s === "#startScenario" ? "(the config's)" : "(none: go on to the budget)", ""));
      d.scenarios.forEach((n) => sel.appendChild(new Option(n, n))); if (was) sel.value = was;
    }
    drawLive(d);
    const trials = await get("/api/launch/trials").catch(() => ({ trials: [] }));
    const sel = $("#resTrial"); const was = sel.value; sel.textContent = "";
    sel.appendChild(new Option("(choose a trial)", ""));
    trials.trials.forEach((t) => sel.appendChild(new Option(t.path, t.path)));
    if (d.saves.length) d.saves.forEach((s) => sel.appendChild(new Option(`save: ${s.name} (turn ${s.turn})`, `save:${s.name}`)));
    if (was) sel.value = was;
  }
  function drawLive(d) {
    const live = $("#liveRuns"); live.textContent = "";
    if (!d.live.length) live.appendChild(el("p", "muted", "No run is going on."));
    else {
      live.appendChild(table(["run (click to show it on the display)", "how", "pid", "model server"],
        d.live.map((r) => [r.name || r.run, r.how, r.pid || "", r.server || "hosted"]), (i) => watch(d.live[i].name || undefined)));
      const newest = el("button", "", "Show the newest live run"); newest.type = "button";
      newest.addEventListener("click", () => watch(null)); live.appendChild(newest);
    }
    const ls = $("#launches"); ls.textContent = "";
    if (d.launches.length) {
      ls.appendChild(el("div", "label", "Started from this page"));
      ls.appendChild(table(["started", "kind", "status", "run", "config", "changed", "message", "log"],
        d.launches.map((l) => [l.started.slice(11, 19), l.kind, l.status, l.run || "", l.config, l.changed.join(", "), l.message, l.log])));
    }
    if (d.watching) live.appendChild(el("p", "muted small", `The display follows ${d.watching}.`));
  }
  async function watch(name) {
    if (name === undefined) { notice("That run is not under the folder this viewer was given.", true); return; }
    try { await post("/api/launch/watch", { run: name }); } catch { /* said */ }
  }
  setInterval(() => { if (!$('[data-pane="launch"]').hidden) get("/api/launch/state").then(drawLive).catch(() => {}); }, 3000);

  $("#startBtn").addEventListener("click", async () => {
    const body = { config: $("#startConfig").value, scenario: $("#startScenario").value || null, ...readOptions(document.querySelector('.runopts[data-for="start"]')) };
    if ($("#startTrials").value) body.trials = Number($("#startTrials").value);
    if ($("#startSeed").value) body.seed = Number($("#startSeed").value);
    try { await post("/api/launch/start", body); loadLaunch(); } catch { /* said */ }
  });
  $("#resTrial").addEventListener("change", async (e) => {
    const v = e.target.value; const box = $("#resCheckpoints"); box.textContent = ""; st.checkpoint = null; st.trial = v;
    if (!v) return;
    if (v.startsWith("save:")) { st.checkpoint = { save: v.slice(5) }; box.appendChild(el("p", "muted", "A named save: choose the config to resume it with.")); return; }
    let d; try { d = await get(`/api/launch/checkpoints?${q({ trial: v })}`); } catch (err) { box.textContent = err.message; return; }
    if (d.config && !d.config.startsWith("run:")) $("#resConfig").value = d.config;
    const draw = (sel) => {
      box.textContent = "";
      if (!d.checkpoints.length) { box.appendChild(el("p", "muted", "This trial has no checkpoint.")); return; }
      box.appendChild(table(["turn", "kind", "place", "milestones", "party", "file"],
        d.checkpoints.map((c) => [c.turn, c.kind, c.place || "", (c.milestones || []).slice(-3).join(", ") + ((c.milestones || []).length > 3 ? ` (+${c.milestones.length - 3})` : ""), c.party || "", c.file]),
        (i) => { st.checkpoint = { checkpoint: d.checkpoints[i].checkpoint }; draw(i); }, sel));
    };
    draw(null);
  });
  $("#resumeBtn").addEventListener("click", async () => {
    if (!st.checkpoint) { notice("Choose a checkpoint first.", true); return; }
    const body = { ...st.checkpoint, config: $("#resConfig").value || null, scenario: $("#resScenario").value || null,
                   fresh_memory: $("#resFresh").checked || null, ...readOptions(document.querySelector('.runopts[data-for="resume"]')) };
    try { const r = await post("/api/launch/resume", body); if (r.launch.changed.length) notice(`${r.said} Changed: ${r.launch.changed.join(", ")}`); loadLaunch(); }
    catch { /* said */ }
  });
  $("#changeBtn").addEventListener("click", async () => {
    const cfg = $("#chgConfig").value;
    if (!confirm(`The live trial saves and stops after this turn, then a new run goes on from its checkpoint with configs/${cfg}. Go on?`)) return;
    try { await post("/api/launch/change", { config: cfg, ...readOptions(document.querySelector('.runopts[data-for="change"]')) }); loadLaunch(); }
    catch { /* said */ }
  });

  showTab(["switches", "model", "launch"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "switches");
  loadInfo().catch((e) => notice(`could not load the settings: ${e.message}`, true));
})();
