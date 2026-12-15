// "About the help" (/static/help.html): what each level gives and how far the tested model got with each. The levels'
// words come from GET /api/app/state (harness/app/levels), the same the start page shows; the rest is in the page.
"use strict";
(() => {
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) el.setAttribute(k, v);
  for (const kid of kids.flat(9)) if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
  return el;
}
function svg(ok) {
  const t = document.createElement("template");
  t.innerHTML = ok ? '<svg class="tick" viewBox="0 0 20 20" aria-hidden="true"><path d="M3 11l5 5L17 5" fill="none" stroke="#68d878" stroke-width="4"/></svg>'
    : '<svg class="tick" viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10h10" fill="none" stroke="#a3aecb" stroke-width="3"/></svg>';
  return t.content.firstChild;
}

function levels(S) {
  return S.levels.map((l, i) => h("div", { class: "level" },
    h("h3", {}, l.name), h("p", { class: "lead" }, l.for_what),
    h("p", { class: "small", style: "margin:0 0 6px" }, i === 0 ? "It gets:" : "All of the above, and:"),
    h("ul", { class: "gets" }, S.gets.filter(g => g.from === S.rank[l.key]).map(g => h("li", {}, h("b", {}, g.text), h("span", {}, g.more))))));
}

function tests(S) {
  const cell = ok => h("td", {}, svg(ok), h("span", { class: "sr" }, ok ? "reached" : "not reached"));
  return [h("p", {}, `${S.tested}. These are the eight steps up to the first badge, in the order the game asks for them.`),
    h("table", { class: "reached" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Step"), S.levels.map(l => h("th", { scope: "col" }, l.name)))),
      h("tbody", {}, S.steps.map((step, i) => h("tr", {}, h("th", { scope: "row" }, `${i + 1}. ${step}`), S.levels.map(l => cell(i < l.reached)))),
        h("tr", { class: "turns" }, h("th", { scope: "row" }, "Turns played"), S.levels.map(l => h("td", {}, String(l.turns)))))),
    h("ul", { class: "plain", style: "margin-top:14px" }, [...S.levels].reverse().map(l => h("li", {}, h("b", {}, `${l.name}:`), ` it ${l.result}.`)))];
}

(async () => {
  const levelsBox = document.getElementById("levels"), testsBox = document.getElementById("tests");
  try {
    const r = await fetch("/api/app/state");
    const S = await r.json();
    if (!S.ok) throw new Error();
    levelsBox.replaceChildren(...levels(S));
    testsBox.replaceChildren(...tests(S));
  } catch {
    for (const box of [levelsBox, testsBox])
      box.replaceChildren(h("p", {}, "This part could not be loaded. Open this page from the start page, or load it again."));
  }
})();
})();
