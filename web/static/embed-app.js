// Виджеты для чужих сайтов. Работают в iframe: cookie недоступны, поэтому гостевой токен живёт в памяти страницы.
import { loc, tr, lang, translateTree, api, setToken, h, clear, pct, plural, errorNote, actionBtn, bars, ring } from "./ui.js";

translateTree();
const main = document.getElementById("main");
const params = new URLSearchParams(location.search);
const origin = location.origin;
new ResizeObserver(() => parent.postMessage({ type: "aieval:height", height: document.documentElement.scrollHeight }, "*")).observe(document.body);

const frame = (...kids) => clear(main).append(h("div", { class: "card stack", style: { gap: "12px" } }, ...kids,
  h("div", { class: "small muted" }, "Графовое тестирование RAG · ", h("a", { href: origin + "/", target: "_blank", rel: "noopener" }, "AI Eval"))));

function scorecard(run, link) {
  const s = run.summary, ci = s.pass_rate_ci;
  return [
    h("div", { class: "row", style: { flexWrap: "nowrap" } }, ring(s.graph_score, 76),
      h("div", {}, h("div", { class: "small muted" }, `${run.pack_name} · ${run.target_name}`),
        h("div", {}, h("span", { style: { fontSize: "30px", fontWeight: 700 } }, String(s.graph_score)), h("span", { class: "muted" }, " из 100 — графовый балл")),
        h("div", { class: "small" }, `Pass Rate ${pct(s.pass_rate)} (${s.passed} из ${s.total}; ДИ ${pct(ci[0])}–${pct(ci[1])})`))),
    bars(s.categories.map((c) => ({ label: c.title, value: c.pass_rate, note: `${c.passed}/${c.total}`, tip: `${c.title}: пройдено ${c.passed} из ${c.total}` }))),
    link ? h("div", {}, h("a", { class: "btn sm", href: link, target: "_blank", rel: "noopener" }, "Открыть полный отчёт ↗")) : null];
}

async function report(token) {
  try {
    const { run } = await api("/public/runs/" + encodeURIComponent(token));
    frame(...scorecard(run, `${origin}/share/${token}`));
  } catch (e) { frame(h("div", { class: "note err" }, "Отчёт недоступен: " + e.message)); }
}

async function check() {
  let packs = [], meta;
  try {
    meta = await api("/meta");
    setToken((await api("/auth/guest", { method: "POST" })).token);
    packs = await api("/packs");
  } catch (e) { return frame(errorNote(e)); }
  packs.sort((a, b) => (b.language === lang) - (a.language === lang));
  const pack = h("select", {}, packs.map((p) => h("option", { value: p.id, selected: p.id === params.get("pack") }, `${loc(p, "name")} · ${plural(p.cases, "кейс", "кейса", "кейсов")}`)));
  const url = h("input", { type: "url", placeholder: "https://rag.example.com/ask" });
  const out = h("div");
  const form = () => frame(
    h("div", {}, h("h3", {}, "Проверьте свой RAG графовыми тестами"), h("div", { class: "hint" }, "Цепочки, иерархии, отрицание, агрегация, версии во времени — где ваш RAG ошибается?")),
    h("label", { class: "field" }, "Домен", pack),
    h("label", { class: "field" }, "URL вашего RAG", url,
      h("span", { class: "hint" }, 'Ждём POST {"question": "…"} → {"answer": "…", "contexts": […]}. Оставьте пустым, чтобы посмотреть на демо-RAG.')),
    out,
    h("div", {}, actionBtn("Запустить проверку", "primary", run)));
  async function run() {
    clear(out).append(h("div", { class: "note" }, "Запускаем…"));
    try {
      const project = await api("/projects", { method: "POST", body: { pack_id: pack.value } });
      const target = await api(`/projects/${project.id}/targets`, { method: "POST",
        body: url.value.trim() ? { kind: "http", name: tr("RAG посетителя"), config: { url: url.value.trim(), ...meta.presets[0] } } : { kind: "demo_naive", name: tr("Демо: наивный RAG") } });
      let r = await api(`/projects/${project.id}/runs`, { method: "POST", body: { target_id: target.id, limit: 30 } });
      while (r.status === "queued" || r.status === "running") {
        clear(out).append(h("div", { class: "stack", style: { gap: "6px" } }, h("div", { class: "progress" }, h("i", { style: { width: (r.total ? (r.done / r.total) * 100 : 0) + "%" } })),
          h("div", { class: "small muted" }, `${r.done} из ${r.total} вопросов`)));
        await new Promise((res) => setTimeout(res, 900));
        r = await api("/runs/" + r.id);
      }
      if (!r.summary || !r.summary.total || r.status === "failed") throw new Error(r.error || "Прогон не дал результатов");
      const share = await api(`/runs/${r.id}/share`, { method: "POST", body: { enabled: true } });
      frame(...scorecard(r, `${origin}/share/${share.share_token}`),
        r.summary.failures.length ? h("div", { class: "note small" }, h("strong", {}, tr("Слабое место: ") + tr(r.summary.failures[0].title) + ". "), r.summary.failures[0].advice) : null,
        h("div", {}, h("button", { class: "btn sm ghost", type: "button", onclick: form }, "← Проверить ещё раз")));
    } catch (e) { clear(out).append(errorNote(e)); }
  }
  form();
}

const parts = location.pathname.split("/").filter(Boolean);
if (parts[1] === "report") report(parts[2] || ""); else check();
