// Общий модуль: API-клиент, DOM-помощники, графики, граф, компонент отчёта.
// Используется приложением, публичным отчётом и виджетами.

import { tr, plural, lang, locale, LANGS, setLang, translateTree } from "./i18n.js";
export { tr, plural, lang, translateTree };

/** Название, описание и домен пакета на языке интерфейса, если пакет их даёт. */
export const loc = (pack, field) => (pack.i18n && pack.i18n[lang] && pack.i18n[lang][field]) || pack[field];

let bearer = null;
export function setToken(t) { bearer = t; }

export async function api(path, { method = "GET", body, raw = false } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (bearer) headers["Authorization"] = "Bearer " + bearer;
  headers["Accept-Language"] = lang;   // сервер отвечает на языке интерфейса, а не браузера
  let resp;
  try {
    resp = await fetch("/v1" + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "same-origin" });
  } catch (e) {
    throw Object.assign(new Error("Нет связи с сервером. Проверьте соединение и повторите."), { status: 0 });
  }
  if (raw && resp.ok) return resp.text();
  let data = null;
  try { data = await resp.json(); } catch (e) { /* пустой ответ */ }
  if (!resp.ok) {
    const msg = (data && (data.message || (Array.isArray(data.detail) ? "Проверьте заполнение формы" : data.detail))) || `Ошибка ${resp.status}`;
    throw Object.assign(new Error(msg), { status: resp.status, errors: (data && data.errors) || [], upgrade: data && data.upgrade });
  }
  return data;
}

// --- DOM ------------------------------------------------------------------
// Собственный append: раскрывает вложенные массивы и пропускает null/false,
// чтобы условные фрагменты можно было писать прямо в списке детей.
function put(el, kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    Node.prototype.appendChild.call(el, kid.nodeType ? kid : document.createTextNode(tr(String(kid))));
  }
}
Element.prototype.append = function (...kids) { put(this, kids); };
const TRANSLATED_ATTRS = new Set(["placeholder", "title", "aria-label"]);
export function h(tag, attrs, ...kids) {
  const svg = ["svg", "g", "line", "circle", "rect", "text", "path", "title", "polygon"].includes(tag);
  const el = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.setAttribute("class", v);
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "value" && !svg) el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : TRANSLATED_ATTRS.has(k) ? tr(String(v)) : v);
  }
  put(el, kids);
  return el;
}
export const clear = (el) => { el.replaceChildren(); return el; };
export const pct = (v, d = 0) => (v === null || v === undefined ? "—" : (v * 100).toFixed(d) + "%");
export const ms = (v) => (v === null || v === undefined ? "—" : v < 10 ? v.toFixed(1) + " мс" : v < 1000 ? Math.round(v) + " мс" : (v / 1000).toFixed(1) + " с");
export const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");

export function toast(text) {
  document.querySelectorAll(".toast").forEach((t) => t.remove());
  const el = h("div", { class: "toast", role: "status" }, text);
  document.body.append(el);
  setTimeout(() => el.remove(), 3200);
}
export function errorNote(e) {
  return h("div", { class: "note err", role: "alert" }, e.message,
    e.errors && e.errors.length ? h("ul", {}, e.errors.map((x) => h("li", {}, x))) : null,
    e.upgrade ? h("div", {}, h("a", { href: "/app#/billing" }, "Посмотреть тарифы →")) : null);
}
export async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Скопировано"); }
  catch (e) { prompt(tr("Скопируйте вручную:"), text); }
}
/** Кнопка, которая блокируется на время асинхронного действия. */
export function actionBtn(label, cls, fn) {
  const b = h("button", { class: "btn " + (cls || ""), type: "button" }, label);
  b.addEventListener("click", async () => {
    if (b.disabled) return;
    b.disabled = true;
    try { await fn(b); } finally { b.disabled = false; }
  });
  return b;
}

export const STATUS = {
  queued: ["В очереди", ""], running: ["Выполняется", "warn"], done: ["Готов", "good"],
  failed: ["Ошибка", "bad"], cancelled: ["Отменён", ""],
};
export const statusBadge = (s) => h("span", { class: "badge " + (STATUS[s] || ["", ""])[1] }, (STATUS[s] || [s])[0]);
export const verdict = (ok) => h("span", { class: "badge " + (ok ? "good" : "bad") }, ok ? "✓ пройден" : "✕ не пройден");

export function themeToggle() {
  return h("button", {
    class: "btn ghost sm", type: "button", "aria-label": "Переключить тему", title: "Светлая / тёмная тема",
    onclick: () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("aieval-theme", next); } catch (e) { /* приватный режим */ }
    },
  }, "Тема");
}

/** Переключатель языка: RU / EN. Выбор запоминается в браузере. */
export function langToggle() {
  return h("select", { "aria-label": "Язык", style: { width: "auto", padding: "4px 6px", fontSize: "13px" }, onchange: (e) => setLang(e.target.value) },
    Object.keys(LANGS).map((id) => h("option", { value: id, selected: id === lang }, id.toUpperCase())));
}

// --- подсказка при наведении -----------------------------------------------
let tipEl = null;
function tip(target, text) {
  const show = (e) => {
    if (!tipEl) { tipEl = h("div", { class: "tip", role: "tooltip" }); document.body.append(tipEl); }
    tipEl.textContent = tr(typeof text === "function" ? text() : text);
    tipEl.classList.remove("hidden");
    const r = target.getBoundingClientRect();
    const x = e && e.clientX ? e.clientX : r.left + r.width / 2;
    tipEl.style.left = Math.max(8, Math.min(window.innerWidth - tipEl.offsetWidth - 8, x + 12)) + "px";
    tipEl.style.top = Math.max(8, r.top - tipEl.offsetHeight - 6) + "px";
  };
  const hide = () => tipEl && tipEl.classList.add("hidden");
  target.addEventListener("mousemove", show);
  target.addEventListener("focus", show);
  target.addEventListener("mouseleave", hide);
  target.addEventListener("blur", hide);
}

// --- графики --------------------------------------------------------------
/** Горизонтальные полосы доли (0..1). items: {label, value, note, tip, value2} */
export function bars(items, { pair = false } = {}) {
  return h("div", { class: "bars", role: "list" }, items.map((it) => {
    const row = h("div", { class: "bar" + (pair ? " pair" : ""), role: "listitem", tabindex: "0",
      "aria-label": `${tr(it.label)}: ${pct(it.value)}${it.note ? ", " + it.note : ""}` },
      h("span", { class: "name" }, it.label),
      h("span", {},
        h("div", { class: "track" }, h("div", { class: "fill", style: { width: Math.max(0, (it.value || 0) * 100) + "%" } })),
        pair ? h("div", { class: "track" }, h("div", { class: "fill b", style: { width: Math.max(0, (it.value2 || 0) * 100) + "%" } })) : null),
      h("span", { class: "val" }, pair ? `${pct(it.value)} → ${pct(it.value2)}` : `${pct(it.value)}${it.note ? " · " + it.note : ""}`));
    if (it.tip) tip(row, it.tip);
    return row;
  }));
}

/** Кольцо итогового балла: одна величина, подпись внутри. */
export function ring(score, size = 92) {
  const r = size / 2 - 7, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, score || 0));
  return h("svg", { class: "ring", width: size, height: size, viewBox: `0 0 ${size} ${size}`, role: "img", "aria-label": `Графовый балл ${v} из 100` },
    h("circle", { cx: size / 2, cy: size / 2, r, fill: "none", stroke: "var(--track)", "stroke-width": 8 }),
    h("circle", { cx: size / 2, cy: size / 2, r, fill: "none", stroke: "var(--series)", "stroke-width": 8, "stroke-linecap": "round",
      "stroke-dasharray": `${(c * v) / 100} ${c}`, transform: `rotate(-90 ${size / 2} ${size / 2})` }));
}

// --- граф -----------------------------------------------------------------
function forceLayout(n, links, W, H) {
  // Детерминированная силовая раскладка одной связной компоненты в прямоугольнике W×H.
  const pos = Array.from({ length: n }, (_, i) => {
    const a = (2 * Math.PI * i) / Math.max(1, n);
    return { x: W / 2 + Math.cos(a) * W * 0.3, y: H / 2 + Math.sin(a) * H * 0.3 };
  });
  if (n === 1) return [{ x: W / 2, y: H / 2 }];
  const padX = Math.min(84, W / 4), k = Math.sqrt(((W - padX * 2) * (H - 50)) / n) * 0.8, steps = 240;
  for (let it = 0; it < steps; it++) {
    const disp = pos.map(() => ({ x: 0, y: 0 }));
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      let dx = pos[i].x - pos[j].x, dy = pos[i].y - pos[j].y;
      const d = Math.max(0.5, Math.hypot(dx, dy)), f = (k * k) / d;
      dx /= d; dy /= d;
      disp[i].x += dx * f; disp[i].y += dy * f; disp[j].x -= dx * f; disp[j].y -= dy * f;
    }
    for (const [a, b] of links) {
      let dx = pos[a].x - pos[b].x, dy = pos[a].y - pos[b].y;
      const d = Math.max(0.5, Math.hypot(dx, dy)), f = (d * d) / k;
      dx /= d; dy /= d;
      disp[a].x -= dx * f; disp[a].y -= dy * f; disp[b].x += dx * f; disp[b].y += dy * f;
    }
    const t = (1 - it / steps) * Math.min(W, H) * 0.12;
    for (let i = 0; i < n; i++) {
      const d = Math.max(0.01, Math.hypot(disp[i].x, disp[i].y));
      pos[i].x = Math.max(padX, Math.min(W - padX, pos[i].x + (disp[i].x / d) * Math.min(d, t)));
      pos[i].y = Math.max(20, Math.min(H - 30, pos[i].y + (disp[i].y / d) * Math.min(d, t)));
    }
  }
  return pos;
}

function layout(nodes, edges, W, minH) {
  // Каждая связная компонента раскладывается в своей ячейке; ячейки укладываются строками.
  const idx = new Map(nodes.map((nd, i) => [nd.id, i]));
  const links = edges.map((e) => [idx.get(e.s), idx.get(e.o)]).filter(([a, b]) => a !== undefined && b !== undefined && a !== b);
  const comp = nodes.map((_, i) => i);
  const find = (i) => (comp[i] === i ? i : (comp[i] = find(comp[i])));
  links.forEach(([a, b]) => { comp[find(a)] = find(b); });
  const groups = new Map();
  nodes.forEach((_, i) => { const r = find(i); groups.set(r, [...(groups.get(r) || []), i]); });
  const cells = [...groups.values()].sort((a, b) => b.length - a.length || a[0] - b[0]).map((members) => {
    const n = members.length;
    return { members, w: groups.size === 1 ? W : Math.min(W, n === 1 ? 150 : 130 + 82 * Math.sqrt(n)), h: n === 1 ? 64 : 70 + 58 * Math.sqrt(n) };
  });
  const pos = new Array(nodes.length);
  let x = 0, y = 0, rowH = 0, row = [];
  const flush = () => {  // растягиваем строку на всю ширину, чтобы не оставалось пустого поля справа
    const scale = row.length ? W / row.reduce((sum, c) => sum + c.w, 0) : 1;
    let cx = 0;
    for (const c of row) {
      const w = c.w * scale, local = new Map(c.members.map((m, i) => [m, i]));
      const p = forceLayout(c.members.length, links.filter(([a]) => local.has(a)).map(([a, b]) => [local.get(a), local.get(b)]), w, rowH);
      c.members.forEach((m, i) => { pos[m] = { x: cx + p[i].x, y: y + p[i].y }; });
      cx += w;
    }
  };
  for (const c of cells) {
    if (x + c.w > W + 1 && row.length) { flush(); y += rowH; x = 0; rowH = 0; row = []; }
    row.push(c); x += c.w; rowH = Math.max(rowH, groups.size === 1 ? Math.max(c.h, minH) : c.h);
  }
  flush();
  return { pos, H: Math.max(minH, y + rowH) };
}
const short = (s, n = 22) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function drawGraph(nodes, edges, { W, H: minH, nodeEl, edgeLabels, labelAll }) {
  const { pos, H } = layout(nodes, edges, W, minH);
  const idx = new Map(nodes.map((nd, i) => [nd.id, i]));
  const svg = h("svg", { class: "graph", viewBox: `0 0 ${W} ${H}`, role: "img" });
  const eEls = [], nEls = [];
  const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
  defs.innerHTML = '<marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="var(--line-strong)"/></marker>';
  svg.append(defs);
  for (const e of edges) {
    const a = pos[idx.get(e.s)], b = pos[idx.get(e.o)];
    if (!a || !b) continue;
    const d = Math.max(1, Math.hypot(b.x - a.x, b.y - a.y)), ux = (b.x - a.x) / d, uy = (b.y - a.y) / d;
    const g = h("g", {},
      h("line", { x1: a.x + ux * 11, y1: a.y + uy * 11, x2: b.x - ux * 13, y2: b.y - uy * 13, "marker-end": "url(#arr)",
        "stroke-dasharray": e.ext ? "4 3" : null }),
      edgeLabels ? h("text", { class: "elabel", x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 3, "text-anchor": "middle" }, e.r) : null);
    eEls.push([g, e]);
    svg.append(g);
  }
  nodes.forEach((nd, i) => {
    const g = h("g", { tabindex: "0", "aria-label": `${nd.name} (${nd.type})` }, nodeEl(nd, pos[i]),
      h("text", { x: pos[i].x, y: pos[i].y + 23, "text-anchor": "middle", class: labelAll ? "" : "lbl hidden" }, short(nd.name)));
    tip(g, `${nd.name} — ${nd.type}`);
    const focus = (on) => {
      const near = new Set([nd.id]);
      for (const [, e] of eEls) { if (e.s === nd.id) near.add(e.o); if (e.o === nd.id) near.add(e.s); }
      nEls.forEach(([el, x]) => { el.classList.toggle("dim", on && !near.has(x.id)); if (!labelAll) el.querySelector("text").classList.toggle("hidden", !(on && near.has(x.id))); });
      eEls.forEach(([el, e]) => el.classList.toggle("dim", on && e.s !== nd.id && e.o !== nd.id));
    };
    g.addEventListener("mouseenter", () => focus(true));
    g.addEventListener("mouseleave", () => focus(false));
    g.addEventListener("focus", () => focus(true));
    g.addEventListener("blur", () => focus(false));
    nEls.push([g, nd]);
    svg.append(g);
  });
  return svg;
}

/** Подграф рассуждения одного кейса. Статус узла кодируется формой и значком, не только цветом. */
export function caseGraph(sub, covered) {
  const cov = new Set(covered || []);
  const H = Math.max(200, Math.min(400, 130 + sub.nodes.length * 22));
  const svg = drawGraph(sub.nodes, sub.edges, {
    W: 580, H, edgeLabels: true, labelAll: true,
    nodeEl: (nd, p) => {
      if (nd.role === "forbidden") return [
        h("rect", { x: p.x - 9, y: p.y - 9, width: 18, height: 18, rx: 3, fill: "var(--bad-bg)", stroke: "var(--bad)", "stroke-width": 1.5, "stroke-dasharray": "3 2" }),
        h("text", { x: p.x, y: p.y + 4, "text-anchor": "middle", style: { stroke: "none", fill: "var(--bad)", fontWeight: 700 } }, "✕")];
      if (nd.role === "start") return h("circle", { cx: p.x, cy: p.y, r: 9, fill: "var(--surface)", stroke: "var(--ink)", "stroke-width": 2.5 });
      const ok = cov.has(nd.id);
      return [
        h("circle", { cx: p.x, cy: p.y, r: nd.role === "answer" ? 11 : 9, fill: ok ? "var(--good-bg)" : "var(--surface)",
          stroke: ok ? "var(--good)" : "var(--muted)", "stroke-width": nd.role === "answer" ? 2.5 : 1.5, "stroke-dasharray": ok ? null : "3 2" }),
        h("text", { x: p.x, y: p.y + 4, "text-anchor": "middle", style: { stroke: "none", fill: ok ? "var(--good)" : "var(--muted)", fontWeight: 700 } }, ok ? "✓" : "?")];
    },
  });
  svg.setAttribute("aria-label", tr("Подграф рассуждения кейса"));
  return h("div", {}, svg, h("div", { class: "legend", style: { marginTop: "6px" } },
    h("span", {}, "○ из вопроса"), h("span", {}, "✓ найдено в ответе или контекстах"),
    h("span", {}, "? не найдено"), h("span", {}, "✕ запрещённый ответ")));
}

/** Граф пакета: цвет по типу сущности (первые 7 типов, остальные — «Другие»), легенда обязательна. */
export function packGraph(view) {
  const freq = new Map();
  view.nodes.forEach((n) => freq.set(n.type, (freq.get(n.type) || 0) + 1));
  const top = [...freq.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 7).map(([t]) => t);
  const color = (t) => (top.includes(t) ? `var(--t${top.indexOf(t) + 1})` : "var(--t0)");
  const n = view.nodes.length, W = 960, H = 200;
  const svg = drawGraph(view.nodes, view.edges, {
    W, H, edgeLabels: n <= 30, labelAll: n <= 70,
    nodeEl: (nd, p) => h("circle", { cx: p.x, cy: p.y, r: 7, fill: color(nd.type), stroke: "var(--surface)", "stroke-width": 2 }),
  });
  svg.setAttribute("aria-label", tr(`Граф знаний: ${n} узлов, ${view.edges.length} связей`));
  return h("div", {},
    h("div", { class: "legend", style: { marginBottom: "8px" } },
      top.map((t) => h("span", {}, h("i", { class: "sw", style: { background: color(t) } }), t)),
      freq.size > top.length ? h("span", {}, h("i", { class: "sw", style: { background: "var(--t0)" } }), "Другие") : null,
      view.edges.some((e) => e.ext) ? h("span", {}, "- - - связь из расширения") : null),
    svg,
    h("p", { class: "hint", style: { marginTop: "6px" } }, n > 70 ? "Наведите на узел, чтобы увидеть его название и связи." : "Наведите на узел, чтобы выделить его связи.",
      view.truncated ? " Показана часть графа." : ""));
}

// --- отчёт ----------------------------------------------------------------
const TIPS = {
  score: "Средний Pass Rate по категориям с учётом весов из настроек домена. 100 — RAG справился со всеми графовыми способностями.",
  pass: "Доля кейсов, где найдены все обязательные факты и нет запрещённых. В скобках — 95% доверительный интервал: на малом наборе он широкий.",
  recall: "Средняя доля обязательных фактов, найденных в ответе.",
  ctx: "Доля нужных документов, которые RAG вернул в контекстах. Считается, только если RAG отдаёт контексты.",
  path: "Доля узлов эталонного пути по графу, которые видны в ответе или контекстах.",
  judge: "Pass Rate, если засчитать ответы, которые строгая сверка по фактам отклонила, а модель-судья признала верными по смыслу. Строгая оценка при этом не меняется.",
  stability: "Доля кейсов, по которым все попытки дали один и тот же итог. Низкая стабильность значит, что RAG отвечает на один вопрос по-разному.",
};
function kpi(label, value, sub, hint) {
  const el = h("div", { class: "kpi", tabindex: hint ? "0" : null }, h("div", { class: "l" }, label), h("div", { class: "v" }, value), sub ? h("div", { class: "s" }, sub) : null);
  if (hint) tip(el, hint);
  return el;
}

export function summaryBlocks(s) {
  const ci = s.pass_rate_ci || [0, 0];
  const hero = h("div", { class: "kpi hero", tabindex: "0" }, ring(s.graph_score),
    h("div", {}, h("div", { class: "l" }, "Графовый балл"), h("div", { class: "v" }, String(s.graph_score)), h("div", { class: "s" }, "из 100")));
  tip(hero, TIPS.score);
  const kpis = h("div", { class: "kpis" }, hero,
    kpi("Pass Rate", pct(s.pass_rate), `${s.passed} из ${s.total} · ДИ ${pct(ci[0])}–${pct(ci[1])}`, TIPS.pass),
    kpi("Fact Recall", pct(s.fact_recall), "найдено фактов", TIPS.recall),
    kpi("Context Recall", pct(s.context_recall), s.context_recall === null ? "RAG не отдаёт контексты" : "нужных документов", TIPS.ctx),
    kpi("Path Coverage", pct(s.path_coverage), "узлов пути", TIPS.path),
    s.judge ? kpi("С учётом LLM-судьи", pct(s.judge.pass_rate), `судья засчитал ${s.judge.rescued} из ${s.judge.judged}`, TIPS.judge) : null,
    s.stability ? kpi("Стабильность", pct(s.stability.stability), `${s.stability.repeats} попытки · нестабильных кейсов: ${s.stability.flaky_cases.length}`, TIPS.stability) : null,
    kpi("Задержка p95", ms(s.latency_p95), "p50 " + ms(s.latency_p50)),
    s.errors ? kpi("Ошибки вызова", String(s.errors), "кейсов без ответа") : null);
  const cats = h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, "Pass Rate по графовым способностям"),
    bars(s.categories.map((c) => ({ label: c.title, value: c.pass_rate, note: `${c.passed}/${c.total}`,
      tip: `${c.title}: пройдено ${c.passed} из ${c.total}, Fact Recall ${pct(c.fact_recall)}${c.weight !== 1 ? `, вес ${c.weight}` : ""}` }))));
  const hops = h("div", { class: "card" }, h("h3", { style: { marginBottom: "4px" } }, "Pass Rate по глубине рассуждения"),
    h("p", { class: "hint" }, "Сколько связей графа нужно пройти, чтобы ответить."),
    bars(s.hops.map((x) => ({ label: plural(x.hops, "переход", "перехода", "переходов"), value: x.pass_rate, note: `${x.passed}/${x.total}`,
      tip: `Кейсы глубины ${x.hops}: пройдено ${x.passed} из ${x.total}` }))));
  const fails = s.failures.length
    ? h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, "Профиль отказов: что чинить в первую очередь"),
      h("div", { class: "stack" }, s.failures.map((f) => h("div", {},
        h("div", { class: "row" }, h("strong", {}, f.title), h("span", { class: "badge bad" }, `✕ ${f.failed} из ${f.total}`)),
        h("div", { class: "small muted" }, f.about), h("div", { class: "small" }, f.advice)))))
    : h("div", { class: "note ok" }, "✓ Провальных категорий нет: во всех графовых способностях Pass Rate не ниже 60%.");
  return { kpis, cats, hops, fails };
}

export function caseDetail(r) {
  const fact = (ok, text, cls) => h("li", {}, h("span", { class: "badge " + cls }, ok), h("span", {}, text));
  return h("div", { class: "stack" },
    h("div", {}, h("div", { class: "row" }, h("span", { class: "badge" }, r.category), verdict(r.passed),
      h("span", { class: "small muted" }, `${plural(r.hops, "переход", "перехода", "переходов")} · ${ms(r.latency_ms)}`)),
      h("h2", { style: { marginTop: "8px" } }, r.question),
      r.role ? h("div", { class: "small muted", style: { marginTop: "4px" } }, "Вопрос задан от имени роли: ", h("strong", {}, r.role)) : null),
    r.error ? h("div", { class: "note err" }, "RAG не ответил: " + r.error) : null,
    r.judge ? h("div", { class: "note " + (r.judge.passed ? "ok" : "") }, h("strong", {}, r.judge.passed ? "LLM-судья: ответ верен по смыслу. " : "LLM-судья: ответ неверен. "), r.judge.reason) : null,
    r.attempts ? h("div", {}, h("h3", { style: { marginBottom: "6px" } }, "Попытки"),
      h("ul", { class: "facts" }, r.attempts.map((a) => h("li", {}, h("span", { class: "badge " + (a.passed ? "good" : "bad") }, a.passed ? "✓" : "✕"),
        h("span", { class: "small" }, a.error || a.answer.slice(0, 220) || "— пусто —"))))) : null,
    h("div", {}, h("h3", {}, "Ответ RAG"), h("div", { class: "answer", style: { marginTop: "6px" } }, r.answer || "— пусто —")),
    h("div", {}, h("h3", { style: { marginBottom: "6px" } }, `Факты · Fact Recall ${pct(r.fact_recall)}`),
      h("ul", { class: "facts" },
        r.matched.map((m) => fact("✓ найден", m, "good")), r.missed.map((m) => fact("✕ пропущен", m, "bad")),
        r.forbidden.map((m) => fact("⚠ запрещённое", m, "warn")),
        !r.matched.length && !r.missed.length && !r.forbidden.length ? h("li", { class: "muted" }, "Нет размеченных фактов") : null)),
    r.gold_answer ? h("div", {}, h("h3", {}, "Эталон по графу"), h("p", { style: { margin: "4px 0 0" } }, r.gold_answer),
      h("div", { class: "small muted" }, "Операция: " + r.operation)) : null,
    r.subgraph ? h("div", {}, h("h3", { style: { marginBottom: "6px" } }, `Подграф рассуждения${r.path_coverage === null ? "" : " · Path Coverage " + pct(r.path_coverage)}`),
      caseGraph(r.subgraph, r.covered_nodes)) : null,
    h("div", {}, h("h3", { style: { marginBottom: "6px" } }, `Контексты RAG${r.context_recall === null ? "" : " · Context Recall " + pct(r.context_recall)}`),
      r.contexts && r.contexts.length
        ? h("div", { class: "stack", style: { gap: "6px" } }, r.contexts.map((c) => h("div", { class: "answer" }, typeof c === "string" ? c : c.text || c.content || JSON.stringify(c))))
        : h("div", { class: "muted small" }, "RAG не вернул контексты. Укажите путь к ним в подключении, чтобы видеть, что именно нашёл поиск.")));
}

/** Таблица результатов с фильтрами и боковой панелью разбора. */
export function resultsTable(results) {
  const cats = [...new Set(results.map((r) => r.category))];
  let cat = "", state = "";
  const body = h("tbody");
  const count = h("span", { class: "small muted" });
  const open = (r) => {
    const close = () => { scrim.remove(); drawer.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => e.key === "Escape" && close();
    const scrim = h("div", { class: "scrim", onclick: close });
    const drawer = h("aside", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-label": "Разбор кейса" },
      h("div", { class: "row spread", style: { marginBottom: "10px" } }, h("span", { class: "mono small muted" }, r.case_id),
        h("button", { class: "btn sm", type: "button", onclick: close }, "Закрыть ✕")), caseDetail(r));
    document.body.append(scrim, drawer);
    document.addEventListener("keydown", onKey);
    drawer.querySelector("button").focus();
  };
  const draw = () => {
    const rows = results.filter((r) => (!cat || r.category === cat) && (!state || (state === "pass" ? r.passed : state === "err" ? !!r.error : !r.passed)));
    count.textContent = tr(`Показано ${rows.length} из ${results.length}`);
    clear(body).append(...rows.map((r) => {
      const tr = h("tr", { class: "click", tabindex: "0", onclick: () => open(r), onkeydown: (e) => e.key === "Enter" && open(r) },
        h("td", {}, r.question, r.error ? h("div", { class: "small", style: { color: "var(--bad)" } }, r.error) : null),
        h("td", { class: "nowrap" }, h("span", { class: "badge" }, r.category)),
        h("td", { class: "num" }, r.hops),
        h("td", { class: "num" }, h("span", { class: "mini" }, h("i", { style: { width: r.fact_recall * 100 + "%" } })), pct(r.fact_recall)),
        h("td", { class: "num" }, r.forbidden_hits ? h("span", { class: "badge warn" }, "⚠ " + r.forbidden_hits) : "0"),
        h("td", { class: "nowrap" }, verdict(r.passed), r.stable === false ? h("span", { class: "badge warn", style: { marginLeft: "4px" } }, "≈ нестабилен") : null,
          r.judge && r.judge.passed ? h("span", { class: "badge", style: { marginLeft: "4px" }, title: "LLM-судья признал ответ верным по смыслу" }, "судья: верно") : null),
        h("td", { class: "num" }, ms(r.latency_ms)));
      return tr;
    }));
    if (!rows.length) body.append(h("tr", {}, h("td", { colspan: 7, class: "muted" }, "Под фильтр ничего не попало.")));
  };
  const sel = (opts, on, label) => h("select", { "aria-label": label, style: { width: "auto" }, onchange: (e) => { on(e.target.value); draw(); } },
    opts.map(([v, t]) => h("option", { value: v }, t)));
  draw();
  return h("div", { class: "card pad0" },
    h("div", { class: "row spread", style: { padding: "12px" } },
      h("div", { class: "row" }, h("h3", {}, "Результаты по кейсам"), count),
      h("div", { class: "row" },
        sel([["", "Все категории"], ...cats.map((c) => [c, c])], (v) => (cat = v), "Категория"),
        sel([["", "Любой итог"], ["fail", "Не пройдены"], ["pass", "Пройдены"], ["err", "С ошибкой вызова"]], (v) => (state = v), "Итог"))),
    h("div", { class: "tablewrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Вопрос"), h("th", {}, "Категория"), h("th", { class: "num" }, "Глубина"),
        h("th", { class: "num" }, "Fact Recall"), h("th", { class: "num" }, "Запрещённые"), h("th", {}, "Итог"), h("th", { class: "num" }, "Задержка"))),
      body)));
}
