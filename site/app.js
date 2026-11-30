"use strict";
const $ = (s, el = document) => el.querySelector(s);
const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k.nodeType ? k : document.createTextNode(k));
  return el;
};

const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem("inadle:" + k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem("inadle:" + k, JSON.stringify(v)); } catch {} },
};

let C, DX, ctx, L, day;   // day = index of the puzzle on screen within its mode's list
const APP_VERSION = "3";
const fmt = n => "#" + (n + 1);

/* Catalogue: every puzzle is playable any time. Each mode keeps its own place. */
const keyOf = {
  case: c => "case:" + c.id,
  groups: g => "groups:" + g.map(x => x.dx + x.tiles.join("|")).join(",").length + ":" + g.map(x => x.dx).join(","),
  duel: r => "duel:" + r.map(x => x.id || x.answer + "-" + x.other).join(","),
};
const isDone = {
  case: c => store.get(keyOf.case(c), {}).done,
  groups: g => { const s = store.get(keyOf.groups(g), {}); return (s.found || []).length === 4 || s.miss >= 4; },
  duel: r => (store.get(keyOf.duel(r), {}).cur || 0) >= r.length,
};
function nextUnplayed(mode, from) {
  const list = L[mode];
  for (let k = 1; k <= list.length; k++) { const i = (from + k) % list.length; if (!isDone[mode](list[i])) return i; }
  return -1;
}
function position(mode) {
  const p = store.get("pos:" + mode, null);
  if (p != null && p < L[mode].length) return p;
  const i = nextUnplayed(mode, -1);
  return i < 0 ? 0 : i;
}
function advance(mode) {
  const i = nextUnplayed(mode, position(mode));
  if (i >= 0) store.set("pos:" + mode, i);
  render();
}
function nextButton(mode, label) {
  const i = nextUnplayed(mode, position(mode));
  if (i < 0) return h("p", { class: "stats" }, "That was the last one. You've played them all.");
  return h("button", { class: "btn primary", onclick: () => advance(mode) }, label + " →");
}

async function boot() {
  try { C = await (await fetch("content.json", { cache: "no-cache" })).json(); }
  catch { $("#app").append(h("p", { class: "empty" }, "The first puzzles are still being written. Check back soon.")); return; }
  DX = Object.fromEntries(C.dx.map(d => [d.id, d]));
  L = {
    case: C.days.map(d => d.case),
    groups: C.days.map(d => d.groups).filter(g => g?.length === 4),
    duel: C.days.map(d => d.duel).filter(r => r?.length),
  };
  addEventListener("hashchange", render);
  $("#fb-open").onclick = openFeedback;
  $("#fb-cancel").onclick = () => $("#fb").close();
  $("#fb").addEventListener("close", () => rec?.stop());
  setupMic();
  render();
}

function render() {
  const has = { case: L.case.length > 0, groups: L.groups.length > 0, duel: L.duel.length > 0 };
  let tab = (location.hash || "#case").slice(1);
  if (!has[tab]) tab = "case";
  document.querySelectorAll("nav a").forEach(a => { a.classList.toggle("on", a.dataset.tab === tab); a.hidden = !has[a.dataset.tab]; });
  ctx = { mode: tab, items: [], state: {} };
  day = position(tab);
  store.set("pos:" + tab, day);   // stay on this puzzle (result included) until "Next" is pressed
  const played = L[tab].filter(x => isDone[tab](x)).length;
  $("#count").textContent = `${played} of ${L[tab].length} played`;
  const app = $("#app");
  app.replaceChildren();
  ({ case: renderCase, groups: renderGroups, duel: renderDuel }[tab])(app, L[tab][day]);
  window.scrollTo(0, 0);
}

/* ---------------- Case ---------------- */
function renderCase(app, c) {
  const ans = DX[c.dx];
  const key = keyOf.case(c);
  const s = store.get(key, { tries: [], done: false, won: false });
  const shown = s.done ? 6 : Math.min(6, s.tries.length + 1);
  ctx.ref = `case=${c.id} dx=${c.dx} model=${c.model || "?"}`;
  ctx.state = { guesses: s.tries.map(t => DX[t].name), finished: s.done, won: s.won, cluesShown: shown };
  ctx.items = c.clues.slice(0, shown).map((t, i) => ({ label: `Clue ${i + 1}`, text: t }));
  if (s.done) ctx.items.unshift({ label: "Answer and explanation", text: ans.name + ": " + c.why });

  if (!s.tries.length) app.append(h("p", { class: "lede" }, "Name the diagnosis. Each wrong guess reveals another clue, up to six."));
  const list = h("ol", { class: "clues" });
  c.clues.forEach((txt, i) => {
    if (i < shown) list.append(h("li", { class: "clue" + (i === shown - 1 && !s.done ? " new" : "") }, h("span", { class: "n" }, i + 1), h("span", {}, txt),
      s.done && c.notes ? h("span", { class: "why" }, c.notes[i]) : null));
  });
  app.append(list);

  if (s.tries.length) {
    app.append(h("ul", { class: "tries" }, s.tries.filter(t => t !== c.dx).map(t => {
      const near = DX[t].cat === ans.cat;
      return h("li", { class: near ? "near" : "" }, h("span", {}, DX[t].name), h("span", {}, near ? "right chapter" : ""));
    })));
  }

  if (!s.done) {
    app.insertBefore(guessBox(s.tries, id => {
      s.tries.push(id);
      if (id === c.dx) { s.done = true; s.won = true; }
      else if (s.tries.length >= 6) s.done = true;
      store.set(key, s);
      if (s.done) record("case", s.won, s.tries.length);
      render();
      setTimeout(() => $("#guess")?.focus(), 0);
    }), app.querySelector(".tries"));
    return;
  }

  const res = h("section", { class: "result" + (s.won ? " win" : "") },
    h("h2", {}, ans.name),
    h("div", { class: "sub" }, s.won ? `Got it in ${s.tries.length} of 6` : "Out of guesses", " · ", ans.cat),
    h("p", {}, c.why),
    c.key ? h("p", { class: "key" }, c.key) : null,
    h("div", { class: "row" },
      nextButton("case", "Next case"),
      h("button", { class: "btn", onclick: e => share(e.target, caseShare(c, s)) }, "Copy result")),
    statsLine("case"));
  app.prepend(res);
  app.querySelector(".tries")?.remove();
}

function caseShare(c, s) {
  const squares = s.tries.map(t => t === c.dx ? "🟩" : DX[t].cat === DX[c.dx].cat ? "🟨" : "⬜").join("");
  return `inadle case ${fmt(day)} · ${s.won ? s.tries.length : "X"}/6\n${squares}`;
}

function guessBox(used, onPick) {
  const wrap = h("div", { class: "guess" });
  const input = h("input", { id: "guess", placeholder: "Your diagnosis…", autocomplete: "off", autocapitalize: "off", spellcheck: "false", "aria-label": "Guess a diagnosis" });
  const menu = h("ul", { role: "listbox" });
  let opts = [], on = 0;
  const all = C.dx.filter(d => !used.includes(d.id)).sort((a, b) => a.name.localeCompare(b.name));
  const draw = () => {
    menu.replaceChildren(...opts.map((d, i) => h("li", { class: i === on ? "on" : "", onmousedown: e => { e.preventDefault(); onPick(d.id); } }, d.name, h("small", {}, d.cat))));
    menu.hidden = !opts.length;
  };
  input.addEventListener("input", () => {
    const words = input.value.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    opts = words.length ? all.filter(d => { const n = (d.name + " " + (d.alt || "")).toLowerCase(); return words.every(w => n.includes(w)); }).slice(0, 8) : [];
    on = 0; draw();
  });
  input.addEventListener("keydown", e => {
    if (e.key === "ArrowDown") { on = Math.min(on + 1, opts.length - 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { on = Math.max(on - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === "Enter" && opts[on]) onPick(opts[on].id);
    else if (e.key === "Escape") { opts = []; draw(); }
  });
  input.addEventListener("blur", () => setTimeout(() => { opts = []; draw(); }, 100));
  menu.hidden = true;
  wrap.append(input, menu);
  return wrap;
}

/* ---------------- Groups ---------------- */
function renderGroups(app, g) {
  const key = keyOf.groups(g);
  const s = store.get(key, { found: [], miss: 0, sel: [], log: [] });
  const done = s.found.length === 4 || s.miss >= 4;
  const order = seededShuffle(g.flatMap((grp, gi) => grp.tiles.map(t => ({ t, gi }))), day * 7 + 1);
  const colours = ["--g0", "--g1", "--g2", "--g3"];
  ctx.ref = "groups=" + g.map(x => x.dx).join(",") + ` model=${C.models?.tiles || "?"}`;
  ctx.state = { found: s.found.map(i => DX[g[i].dx].name), mistakes: s.miss, selected: s.sel, finished: done };
  ctx.items = [{ label: "The whole board", text: "" }, ...order.map(o => ({ label: "Tile: " + o.t, text: o.t, tile: `${g[o.gi].dx}` }))];

  app.append(h("p", { class: "lede" }, "Sort the 16 features into 4 diagnoses."));
  const solved = h("div", { class: "solved" });
  const showGroups = done ? [...s.found, ...[0, 1, 2, 3].filter(i => !s.found.includes(i))] : s.found;
  showGroups.forEach(gi => solved.append(h("div", { class: "band", style: `background: var(${colours[gi]})` },
    h("b", {}, DX[g[gi].dx].name), h("span", {}, g[gi].tiles.join(" · ")))));
  app.append(solved);

  if (!done) {
    const grid = h("div", { class: "grid" });
    const toast = h("div", { class: "toast" });
    const submit = h("button", { class: "btn primary", disabled: s.sel.length !== 4 }, "Submit");
    order.filter(o => !s.found.includes(o.gi)).forEach(o => {
      const btn = h("button", { class: "tile" + (s.sel.includes(o.t) ? " sel" : "") }, o.t);
      btn.onclick = () => {
        const i = s.sel.indexOf(o.t);
        if (i >= 0) s.sel.splice(i, 1); else if (s.sel.length < 4) s.sel.push(o.t);
        btn.classList.toggle("sel", s.sel.includes(o.t));
        submit.disabled = s.sel.length !== 4;
        store.set(key, s);
      };
      grid.append(btn);
    });
    submit.onclick = () => {
      const counts = [0, 0, 0, 0];
      s.sel.forEach(t => counts[order.find(o => o.t === t).gi]++);
      const best = counts.indexOf(Math.max(...counts));
      s.log.push(s.sel.map(t => order.find(o => o.t === t).gi));
      if (counts[best] === 4) { s.found.push(best); s.sel = []; }
      else {
        s.miss++;
        toast.textContent = counts[best] === 3 ? "One away" : "Not a group";
        grid.classList.add("shake"); setTimeout(() => grid.classList.remove("shake"), 400);
      }
      store.set(key, s);
      if (s.found.length === 4 || s.miss >= 4) { record("groups", s.found.length === 4); render(); }
      else if (counts[best] === 4) render();
      else drawLives();
    };
    const lives = h("div", { class: "lives" });
    const drawLives = () => lives.replaceChildren("Mistakes left", ...[0, 1, 2, 3].map(i => h("i", { class: i < 4 - s.miss ? "" : "gone" })));
    drawLives();
    app.append(grid, h("div", { class: "bar" }, lives,
      h("div", { class: "row", style: "margin:0" },
        h("button", { class: "btn", onclick: () => { s.sel = []; store.set(key, s); render(); } }, "Clear"), submit)), toast);
  } else {
    const won = s.found.length === 4;
    const em = ["🟨", "🟦", "🟩", "🟪"];
    app.append(h("section", { class: "result" + (won ? " win" : "") },
      h("h2", {}, won ? "Solved" : "Out of mistakes"),
      h("div", { class: "sub" }, won ? `${s.miss} mistake${s.miss === 1 ? "" : "s"}` : `${s.found.length} of 4 found`),
      h("div", { class: "row" },
        nextButton("groups", "Next board"),
        h("button", { class: "btn", onclick: e => share(e.target, `inadle groups ${fmt(day)}\n` + s.log.map(r => r.map(i => em[i]).join("")).join("\n")) }, "Copy result")),
      statsLine("groups")));
  }
}

function seededShuffle(arr, seed) {
  const a = arr.slice();
  let x = seed * 9301 + 49297;
  for (let i = a.length - 1; i > 0; i--) { x = (x * 9301 + 49297) % 233280; const j = Math.floor(x / 233280 * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

/* ---------------- Duel ---------------- */
function renderDuel(app, rounds) {
  const key = keyOf.duel(rounds);
  const s = store.get(key, { picks: [], cur: 0 });
  const done = s.cur >= rounds.length;
  const r = Math.min(s.cur, rounds.length - 1);
  const answered = s.picks.length > r;

  app.append(h("div", { class: "progress" }, rounds.map((rd, i) =>
    h("i", { class: i < s.picks.length ? (s.picks[i] === rd.answer ? "ok" : "no") : i === r ? "cur" : "" }))));

  if (done) {
    ctx.ref = "duel=" + rounds.map(x => x.id || x.answer + "-" + x.other).join(",");
    ctx.state = { picks: s.picks.map(p => DX[p].name) };
    ctx.items = rounds.map((x, i) => ({ label: `Round ${i + 1}: ${DX[x.answer].name} vs ${DX[x.other].name}`, text: x.vignette }));
    const score = s.picks.filter((p, i) => p === rounds[i].answer).length;
    app.append(h("section", { class: "result" + (score >= 4 ? " win" : "") },
      h("h2", {}, `${score} of ${rounds.length}`),
      h("div", { class: "sub" }, "Differential duel"),
      ...rounds.map((rd, i) => h("p", {}, h("b", {}, (s.picks[i] === rd.answer ? "✓ " : "✗ ") + DX[rd.answer].name), " over ", DX[rd.other].name, ". ", h("span", { style: "color:var(--muted)" }, rd.disc))),
      h("div", { class: "row" },
        nextButton("duel", "Next duel"),
        h("button", { class: "btn", onclick: e => share(e.target, `inadle duel ${fmt(day)} · ${score}/${rounds.length}\n` + s.picks.map((p, i) => p === rounds[i].answer ? "🟩" : "🟥").join("")) }, "Copy result")),
      statsLine("duel")));
    return;
  }

  const rd = rounds[r];
  ctx.ref = `duel=${rd.id || rd.answer + "-" + rd.other} round=${r + 1} model=${C.models?.duel || "?"}`;
  ctx.state = { picks: s.picks.map(p => DX[p].name), round: r + 1 };
  ctx.items = [{ label: `Round ${r + 1} vignette`, text: rd.vignette }, ...(answered ? [{ label: `Round ${r + 1} explanation`, text: rd.disc }] : [])];
  const opts = seededShuffle([rd.answer, rd.other], day * 31 + r);
  app.append(h("p", { class: "lede" }, "Which diagnosis fits better?"), h("div", { class: "vignette" }, rd.vignette));
  app.append(h("div", { class: "choices" }, opts.map(id => {
    let cls = "choice";
    if (answered) cls += id === rd.answer ? " right" : s.picks[r] === id ? " wrong" : "";
    return h("button", { class: cls, disabled: answered, onclick: () => {
      s.picks[r] = id; store.set(key, s);
      if (s.picks.length >= rounds.length) record("duel", s.picks.filter((p, i) => p === rounds[i].answer).length >= 4);
      render();
    } }, DX[id].name);
  })));
  if (answered) {
    app.append(h("p", { class: "settle" }, h("b", {}, s.picks[r] === rd.answer ? "Right. " : "Not quite. "), rd.disc));
    app.append(h("div", { class: "row" }, h("button", { class: "btn primary", onclick: () => { s.cur = r + 1; store.set(key, s); render(); } },
      r + 1 < rounds.length ? "Next" : "See score")));
  }
}

/* ---------------- shared ---------------- */
function record(mode, won, n) {
  const st = store.get("stats:" + mode, { played: 0, won: 0, streak: 0, best: 0, seen: {} });
  st.seen = st.seen || {};
  const id = keyOf[mode](L[mode][day]);
  if (id in st.seen) return;
  st.seen[id] = won ? (n || 1) : 0;
  st.played++; if (won) st.won++;
  st.streak = won ? st.streak + 1 : 0;
  st.best = Math.max(st.best, st.streak);
  store.set("stats:" + mode, st);
}
function statsLine(mode) {
  const st = store.get("stats:" + mode, null);
  if (!st || !st.played) return null;
  return h("div", { class: "stats" }, `Played ${st.played} · won ${Math.round(100 * st.won / st.played)}% · streak ${st.streak}`);
}
async function share(btn, text) {
  try {
    if (navigator.share && matchMedia("(pointer: coarse)").matches) await navigator.share({ text });
    else { await navigator.clipboard.writeText(text); btn.textContent = "Copied"; setTimeout(() => btn.textContent = "Copy result", 1500); }
  } catch {}
}

/* ---------------- Feedback ---------------- */
let rec = null;
function setupMic() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const btn = $("#fb-mic"), note = $("#fb-note");
  if (!SR) return;           // unsupported: keyboard dictation still works
  btn.hidden = false;
  btn.onclick = () => {
    if (rec) { rec.stop(); return; }
    rec = new SR();
    rec.lang = navigator.language || "en-NZ";
    rec.interimResults = true;
    rec.continuous = true;
    const base = note.value ? note.value.replace(/\s*$/, " ") : "";
    let finalText = "";
    rec.onresult = e => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const t = e.results[i][0].transcript;
        if (e.results[i].isFinal) finalText += t; else interim += t;
      }
      note.value = base + finalText + interim;
    };
    const end = () => { btn.classList.remove("on"); btn.setAttribute("aria-label", "Dictate"); rec = null; };
    rec.onend = end;
    rec.onerror = e => { end(); if (e.error === "not-allowed") $("#fb-msg").textContent = "Mic blocked. Allow it in browser settings, or use the keyboard's mic."; };
    rec.start();
    btn.classList.add("on"); btn.setAttribute("aria-label", "Stop dictating");
  };
}

function openFeedback() {
  const dlg = $("#fb");
  const sel = $("#fb-about"), note = $("#fb-note"), msg = $("#fb-msg");
  const items = [{ label: "General / something else", text: "" }, ...ctx.items];
  sel.replaceChildren(...items.map((it, i) => h("option", { value: i }, it.label.length > 70 ? it.label.slice(0, 68) + "…" : it.label)));
  sel.value = items.length > 1 ? "1" : "0";
  msg.textContent = "";
  dlg.showModal();
  note.focus();
  $("#fb-send").onclick = async e => {
    e.preventDefault();
    if (!note.value.trim()) { msg.textContent = "Write a note first."; return; }
    const it = items[+sel.value];
    rec?.stop();
    const text = [
      "inadle feedback",
      `About: ${it.label}${it.text && !it.label.includes(it.text) ? `: "${it.text}"` : ""}`,
      `Note: ${note.value.trim()}`,
      "---",
      `ref: ${ctx.mode} ${fmt(day)} of ${L[ctx.mode].length} · ${ctx.ref || ""}`,
      `state: ${JSON.stringify(ctx.state)}`,
      `build: content ${C.version || "?"} (${C.built || "?"}) · app ${APP_VERSION}`,
      `screen: ${innerWidth}x${innerHeight} · ${matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"} · ${new Date().toISOString()}`,
    ].join("\n");
    const log = store.get("feedback", []); log.push(text); store.set("feedback", log);
    try {
      if (navigator.share && matchMedia("(pointer: coarse)").matches) { await navigator.share({ text }); }
      else { await navigator.clipboard.writeText(text); }
      note.value = "";
      msg.textContent = navigator.share && matchMedia("(pointer: coarse)").matches ? "Thanks!" : "Copied. Paste it to Oscar.";
      setTimeout(() => dlg.close(), 1600);
    } catch (err) {
      if (err?.name !== "AbortError") { $("#fb-fallback").value = text; $("#fb-fallback").hidden = false; msg.textContent = "Copy the text above and send it to Oscar."; }
    }
  };
}

boot();
