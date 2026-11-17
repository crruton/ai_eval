// Приложение AI Eval: проекты, мастер, отчёты, пакеты, аккаунт.
import { loc, tr, lang, translateTree, langToggle, api, h, clear, pct, when, plural, toast, errorNote, copy, actionBtn, statusBadge, themeToggle,
  bars, packGraph, summaryBlocks, resultsTable } from "./ui.js";

const main = document.getElementById("main");
const topbar = document.getElementById("topbar");
const S = { user: null, meta: null, timer: null };
const go = (hash) => { location.hash = hash; };
const catTitle = (id) => (S.meta.categories.find((c) => c.id === id) || { title: id }).title;

// ---------------------------------------------------------------- оболочка
function shell(active) {
  clear(topbar).append(h("div", { class: "in" },
    h("a", { class: "brand", href: S.user ? "#/" : "/" }, h("img", { src: "/static/icon.svg", width: 22, height: 22, alt: "" }), "AI Eval"),
    S.user ? h("nav", { class: "nav", "aria-label": "Разделы" },
      [["#/", "Проекты", "projects"], ["#/packs", "Доменные пакеты", "packs"], ["#/account", "Аккаунт и API", "account"],
        S.meta && S.meta.billing && !S.user.is_guest ? ["#/billing", "Тариф", "billing"] : null].filter(Boolean)
        .map(([href, label, id]) => h("a", { href, "aria-current": active === id ? "page" : null }, label)),
      h("a", { href: "/help", target: "_blank", rel: "noopener" }, "Справка")) : h("span", { class: "grow" }),
    S.user && S.user.is_guest ? h("a", { class: "btn sm", href: "#/account" }, "Гость · сохранить работу") : null,
    S.user && !S.user.is_guest ? h("span", { class: "small muted nowrap" }, S.user.email) : null,
    langToggle(), themeToggle(),
    S.user ? h("button", { class: "btn sm ghost", type: "button", onclick: async () => { await api("/auth/logout", { method: "POST" }); S.user = null; location.href = "/"; } }, "Выйти") : null));
}
function page(active, ...kids) { shell(active); clear(main).append(...kids); window.scrollTo(0, 0); }
const head = (title, crumbs, ...actions) => h("div", { class: "pagehead" },
  h("div", {}, crumbs ? h("div", { class: "crumbs" }, crumbs) : null, h("h1", {}, title)), h("div", { class: "row" }, actions));
const confirmDo = async (text, fn) => { if (confirm(tr(text))) await fn(); };

// ------------------------------------------------------------------- вход
function viewLogin() {
  let mode = S.meta.allow_registration ? "register" : "login";
  const box = h("div", { class: "auth stack" });
  const draw = (err) => {
    const email = h("input", { type: "email", autocomplete: "email", required: true, placeholder: "you@company.ru" });
    const pass = h("input", { type: "password", autocomplete: mode === "login" ? "current-password" : "new-password", required: true, minlength: 8 });
    const submit = async (e) => {
      e.preventDefault();
      try {
        S.user = (await api("/auth/" + mode, { method: "POST", body: { email: email.value, password: pass.value } })).user;
        go(sessionStorage.getItem("aieval-next") || "#/"); sessionStorage.removeItem("aieval-next");
        if (location.hash === "#/login") route();
      } catch (ex) { draw(ex); }
    };
    clear(box).append(
      h("h1", {}, mode === "login" ? "Вход" : "Регистрация"),
      err ? errorNote(err) : null,
      h("form", { class: "card stack", onsubmit: submit },
        h("label", { class: "field" }, "Почта", email),
        h("label", { class: "field" }, "Пароль", pass, mode === "register" ? h("span", { class: "hint" }, "Не короче 8 символов") : null),
        h("button", { class: "btn primary", type: "submit" }, mode === "login" ? "Войти" : "Создать аккаунт")),
      h("div", { class: "row spread small" },
        S.meta.allow_registration ? h("a", { href: "#", onclick: (e) => { e.preventDefault(); mode = mode === "login" ? "register" : "login"; draw(); } },
          mode === "login" ? "Нет аккаунта? Зарегистрироваться" : "Уже есть аккаунт? Войти") : h("span"),
        S.meta.allow_guests ? h("a", { href: "#/start" }, "Попробовать без регистрации →") : null),
      mode === "login" ? h("a", { class: "small", href: "#/forgot" }, "Забыли пароль?") : null,
      mode === "register" && (S.meta.terms_url || S.meta.privacy_url) ? h("div", { class: "small muted" }, "Создавая аккаунт, вы принимаете ",
        S.meta.terms_url ? h("a", { href: S.meta.terms_url, target: "_blank", rel: "noopener" }, "условия использования") : null,
        S.meta.terms_url && S.meta.privacy_url ? " и " : null,
        S.meta.privacy_url ? h("a", { href: S.meta.privacy_url, target: "_blank", rel: "noopener" }, "политику конфиденциальности") : null, ".") : null);
    email.focus();
  };
  page(null, box);
  draw();
}

// UJ-1: гость одним нажатием получает отчёт по демо-RAG
async function viewQuickStart() {
  page(null, h("div", { class: "empty" }, h("h2", {}, "Готовим демонстрацию…"), h("p", {}, "Создаём проект на пакете Core и запускаем наивный RAG.")));
  try {
    if (!S.user) S.user = (await api("/auth/guest", { method: "POST" })).user;
    const projects = await api("/projects");
    const demo = lang === "en" ? "core_en" : "core";
    const p = projects.find((x) => x.pack_id === demo) || await api("/projects", { method: "POST", body: { pack_id: demo, name: tr("Демо: Core") } });
    const targets = await api(`/projects/${p.id}/targets`);
    const t = targets.find((x) => x.kind === "demo_naive") || await api(`/projects/${p.id}/targets`, { method: "POST", body: { kind: "demo_naive", name: tr("Демо: наивный RAG") } });
    const run = await api(`/projects/${p.id}/runs`, { method: "POST", body: { target_id: t.id } });
    location.replace("#/r/" + run.id);
  } catch (e) { page(null, errorNote(e), h("p", { style: { marginTop: "12px" } }, h("a", { class: "btn", href: "#/login" }, "Войти или зарегистрироваться"))); }
}

// ---------------------------------------------------------------- проекты
async function viewProjects() {
  const projects = await api("/projects");
  const cards = projects.map((p) => {
    const lr = p.last_run;
    return h("a", { class: "card pick", href: "#/p/" + p.id, style: { display: "block", color: "inherit", textDecoration: "none" } },
      h("div", { class: "row spread" }, h("h3", {}, p.name), lr ? statusBadge(lr.status) : h("span", { class: "badge" }, "нет прогонов")),
      h("div", { class: "small muted" }, p.pack_name, p.team_name ? h("span", { class: "badge", style: { marginLeft: "6px" }, title: "Проект открыт команде" }, "👥 " + p.team_name) : null),
      lr && lr.graph_score !== null && lr.graph_score !== undefined
        ? h("div", { style: { marginTop: "12px" } }, h("span", { style: { fontSize: "28px", fontWeight: 700 } }, String(lr.graph_score)),
          h("span", { class: "muted small" }, ` из 100 · Pass Rate ${pct(lr.pass_rate)} · ${lr.target_name}`))
        : h("div", { class: "muted small", style: { marginTop: "12px" } }, "Запустите первый прогон, чтобы увидеть балл"),
      h("div", { class: "small muted", style: { marginTop: "6px" } }, plural(p.runs, "прогон", "прогона", "прогонов")));
  });
  page("projects", head("Проекты", null, h("a", { class: "btn primary", href: "#/new" }, "+ Новый проект")),
    projects.length ? h("div", { class: "grid cols-3" }, cards)
      : h("div", { class: "card empty" }, h("h2", {}, "Проектов пока нет"),
        h("p", {}, "Проект — это домен, его настройки и подключения к вашему RAG. Создайте первый: это четыре коротких шага."),
        h("div", { class: "row", style: { justifyContent: "center" } }, h("a", { class: "btn primary", href: "#/new" }, "Создать проект"),
          h("a", { class: "btn", href: "#/start" }, "Сначала посмотреть демо"))));
}

// ----------------------------------------------- формы, общие для мастера и проекта
/** Настройки домена: категории, глубина, строгость, веса и расширение пакета. */
function settingsForm(project, { compact = false, onSaved }) {
  const st = JSON.parse(JSON.stringify(project.settings));
  const text = { ...project.overlay_text };
  const off = new Set(st.disabled_categories);
  const out = h("div", { class: "stack" });
  const status = h("div", { class: "row" });
  let dirty = false, seq = 0;
  const body = () => ({ settings: { ...st, disabled_categories: [...off] }, aliases_text: text.aliases || "", triples_text: text.triples || "" });
  const preview = async () => {
    dirty = true;
    const my = ++seq;
    try {
      const p = await api(`/projects/${project.id}/preview`, { method: "POST", body: body() });
      if (my !== seq) return;
      clear(status).append(h("span", { class: "badge warn" }, "● не сохранено"), h("strong", {}, "Будет кейсов: " + p.cases),
        p.added_by_extension > 0 ? h("span", { class: "badge good" }, `+${p.added_by_extension} из расширения`) : null,
        h("span", { class: "small muted" }, `документов в корпусе: ${p.documents}`));
    } catch (e) { if (my === seq) clear(status).append(errorNote(e)); }
  };
  const save = actionBtn("Сохранить настройки", "primary", async () => {
    try {
      const saved = await api(`/projects/${project.id}`, { method: "PUT", body: body() });
      dirty = false; toast("Настройки сохранены"); onSaved && onSaved(saved);
    } catch (e) { clear(status).append(errorNote(e)); }
  });
  const cats = Object.keys(project.available).sort((a, b) => S.meta.categories.findIndex((c) => c.id === a) - S.meta.categories.findIndex((c) => c.id === b));
  const catRow = (id) => {
    const meta = S.meta.categories.find((c) => c.id === id);
    const w = h("input", { type: "number", min: 0, max: 10, step: 0.5, value: st.weights[id] ?? 1, style: { width: "70px" }, "aria-label": "Вес: " + meta.title,
      oninput: (e) => { st.weights[id] = Number(e.target.value) || 0; preview(); } });
    return h("label", { class: "row", style: { padding: "8px 0", borderBottom: "1px solid var(--line)", flexWrap: "nowrap", alignItems: "flex-start" } },
      h("input", { type: "checkbox", checked: !off.has(id), style: { marginTop: "4px" }, onchange: (e) => { e.target.checked ? off.delete(id) : off.add(id); preview(); } }),
      h("span", { class: "grow" }, h("strong", {}, meta.title), " ", h("span", { class: "badge" }, plural(project.available[id], "кейс", "кейса", "кейсов")),
        h("div", { class: "small muted" }, meta.about)),
      compact ? null : h("span", { class: "small muted nowrap" }, "вес ", w));
  };
  const num = (key, label, hint, min, max) => h("label", { class: "field" }, label,
    h("input", { type: "number", min, max, value: st[key], oninput: (e) => { st[key] = Number(e.target.value) || min; preview(); } }), h("span", { class: "hint" }, hint));
  out.append(
    h("div", { class: "card" }, h("h3", {}, "Какие графовые способности проверять"),
      h("p", { class: "hint" }, "Отключите то, что нерелевантно вашему продукту. " + (compact ? "" : "Вес влияет на итоговый балл.")), cats.map(catRow)),
    h("div", { class: "card grid cols-3" },
      num("max_hops", "Максимальная глубина", "Кейсы с более длинной цепочкой связей исключаются", 1, 12),
      h("label", { class: "field" }, "Строгость сопоставления",
        h("select", { onchange: (e) => { st.strictness = e.target.value; preview(); } },
          [["strict", "Точно — слово в слово"], ["stem", "По основам слов (рекомендуется)"], ["fuzzy", "Нечётко — прощает опечатки"]]
            .map(([v, t]) => h("option", { value: v, selected: st.strictness === v }, t))),
        h("span", { class: "hint" }, "Как искать факты эталона в ответе RAG")),
      compact ? null : h("label", { class: "field" }, "Порог прохождения, %",
        h("input", { type: "number", min: 10, max: 100, step: 5, value: Math.round(st.pass_recall * 100), oninput: (e) => { st.pass_recall = (Number(e.target.value) || 100) / 100; preview(); } }),
        h("span", { class: "hint" }, "Какая доля обязательных фактов нужна, чтобы кейс считался пройденным")),
      compact ? null : num("per_category_limit", "Лимит кейсов на категорию", "Если кейсов больше — берётся детерминированная выборка", 1, 500),
      compact ? null : num("seed", "Зерно генерации", "Одинаковое зерно — одинаковый набор", 0, 999999),
      compact ? null : h("label", { class: "row", style: { alignSelf: "center" } },
        h("input", { type: "checkbox", checked: st.negation_aware, onchange: (e) => { st.negation_aware = e.target.checked; preview(); } }),
        h("span", {}, "Учитывать отрицания", h("div", { class: "hint" }, "«не безопасно» не считается утверждением «безопасно»")))));
  if (!compact) {
    out.append(h("div", { class: "card stack" },
      h("div", {}, h("h3", {}, "Расширение пакета своими данными"),
        h("p", { class: "hint" }, "Добавьте свои сущности и связи поверх пакета — по ним автоматически появятся новые кейсы. После сохранения скачайте обновлённый корпус и переиндексируйте RAG.")),
      h("label", { class: "field" }, "Синонимы", h("textarea", { placeholder: "Сущность из пакета = синоним 1, синоним 2", oninput: (e) => { text.aliases = e.target.value; preview(); } }, text.aliases || ""),
        h("span", { class: "hint" }, "По одной сущности в строке. Синоним засчитывается в ответе наравне с основным названием.")),
      h("label", { class: "field" }, "Свои связи", h("textarea", { style: { minHeight: "120px" }, placeholder: "субъект; СВЯЗЬ; объект; текст документа", oninput: (e) => { text.triples = e.target.value; preview(); } }, text.triples || ""),
        h("span", { class: "hint" }, "По одной связи в строке. Текст документа необязателен, если у связи есть шаблон.")),
      h("details", {}, h("summary", { class: "small" }, "Доступные связи пакета"),
        h("div", { class: "row", style: { marginTop: "8px" } }, project.relations.map((r) => h("span", { class: "badge", title: r.needs_text ? "нужен текст документа" : "текст сформируется по шаблону" },
          h("code", {}, r.id), " — " + r.label + (r.needs_text ? " *" : "")))), h("div", { class: "hint", style: { marginTop: "6px" } }, "* для этой связи текст документа обязателен"))));
  }
  out.append(h("div", { class: "row spread" }, status, save));
  clear(status).append(h("strong", {}, "Кейсов в наборе: " + project.cases));
  return Object.assign(out, { isDirty: () => dirty });
}

/** Подключение RAG: HTTP с пресетами и проверкой, либо демо. */
function targetForm(project, { onSaved, existing }) {
  const kinds = [["http", "Мой RAG по HTTP", "Сервис отправляет вопросы на ваш endpoint"],
    ["demo_naive", "Демо: наивный RAG", "Поиск top-k по корпусу пакета — точка отсчёта"],
    ["demo_graph", "Демо: эталонный граф", "Отвечает результатом графовой операции — верхняя граница"]];
  let kind = existing ? existing.kind : "http";
  let preset = S.meta.presets[0];
  const cfg = existing ? { ...existing.config } : { body: preset.body, answer_path: preset.answer_path, contexts_path: preset.contexts_path, timeout: 30, concurrency: 2, preset: preset.id };
  const box = h("div", { class: "stack" });
  const result = h("div");
  const draw = () => {
    const name = h("input", { value: existing ? existing.name : "", placeholder: kinds.find((k) => k[0] === kind)[1] });
    const fields = [];
    let headersEl = null;
    if (kind === "http") {
      const inp = (key, attrs) => h("input", { value: cfg[key] ?? "", oninput: (e) => { cfg[key] = e.target.value; }, ...attrs });
      const bodyEl = h("textarea", { oninput: (e) => { cfg.body = e.target.value; } }, cfg.body);
      const ans = inp("answer_path", { placeholder: "answer" }), ctx = inp("contexts_path", { placeholder: "contexts — необязательно" });
      headersEl = h("textarea", { style: { minHeight: "60px" }, placeholder: "Authorization: Bearer …" });
      const hint = h("span", { class: "hint" }, preset.hint);
      fields.push(
        h("label", { class: "field" }, "URL вашего RAG", inp("url", { type: "url", placeholder: "https://rag.example.com/ask", required: true })),
        h("label", { class: "field" }, "Формат запроса",
          h("select", { onchange: (e) => { preset = S.meta.presets.find((p) => p.id === e.target.value); Object.assign(cfg, { body: preset.body, answer_path: preset.answer_path, contexts_path: preset.contexts_path, preset: preset.id });
            bodyEl.value = cfg.body; ans.value = cfg.answer_path; ctx.value = cfg.contexts_path; hint.textContent = preset.hint; } },
            S.meta.presets.map((p) => h("option", { value: p.id, selected: cfg.preset === p.id }, p.name))), hint),
        h("label", { class: "field" }, "Заголовки авторизации", headersEl,
          h("span", { class: "hint" }, existing && existing.config.header_names && existing.config.header_names.length
            ? `Сохранены: ${existing.config.header_names.join(", ")}. Оставьте поле пустым, чтобы не менять; значения не показываются.`
            : "По одному в строке: «Имя: значение». Хранятся зашифрованными и не показываются после сохранения.")),
        h("details", { open: cfg.preset === "custom" }, h("summary", {}, "Дополнительно: тело запроса, пути к полям, таймаут"),
          h("div", { class: "stack", style: { marginTop: "10px" } },
            h("label", { class: "field" }, "Шаблон тела (JSON)", bodyEl, h("span", { class: "hint" }, "Переменные: {{question}}, {{case_id}}, {{role}}")),
            h("div", { class: "grid cols-2" },
              h("label", { class: "field" }, "Путь к ответу", ans, h("span", { class: "hint" }, "Например: choices.0.message.content")),
              h("label", { class: "field" }, "Путь к контекстам", ctx, h("span", { class: "hint" }, "Например: sources.*.text. Без него не считается Context Recall")),
              h("label", { class: "field" }, "URL для загрузки корпуса", inp("ingest_url", { type: "url", placeholder: "https://rag.example.com/ingest — необязательно" }),
                h("span", { class: "hint" }, 'Если задан, корпус пакета можно отправить в RAG одной кнопкой: POST {"documents": [{"id", "text"}]} пачками по 50')),
              h("label", { class: "field" }, "Таймаут, с", inp("timeout", { type: "number", min: 1, max: 120 })),
              h("label", { class: "field" }, "Параллельных запросов", inp("concurrency", { type: "number", min: 1, max: 8 }))))),
        S.meta.allow_private_targets ? null : h("div", { class: "hint" }, "Адреса внутренней сети (localhost, 10.x, 192.168.x) недоступны из публичного сервиса — используйте офлайн-режим или self-hosted установку."));
    } else if (kind === "demo_naive") {
      fields.push(h("label", { class: "field" }, "Сколько фрагментов достаёт поиск (top-k)",
        h("input", { type: "number", min: 1, max: 10, value: cfg.top_k || 2, oninput: (e) => { cfg.top_k = Number(e.target.value) || 2; } }),
        h("span", { class: "hint" }, "Наивный RAG отвечает текстом найденных фрагментов. Удобно, чтобы увидеть, где ломается обычный поиск.")));
    } else fields.push(h("div", { class: "note" }, "Эталонный пайплайн отвечает результатом графовой операции. Он показывает потолок: каким был бы отчёт у системы, которая умеет ходить по графу."));
    const payload = () => {
      const config = kind === "http" ? { ...cfg } : { top_k: cfg.top_k };
      delete config.header_names;
      if (kind === "http") {
        const lines = headersEl.value.split("\n").map((l) => l.trim()).filter(Boolean);
        if (lines.length || !existing) config.headers = Object.fromEntries(lines.map((l) => { const i = l.indexOf(":"); return [l.slice(0, i).trim(), l.slice(i + 1).trim()]; }));
      }
      return { kind, name: name.value.trim() || tr(kinds.find((k) => k[0] === kind)[1]), config };
    };
    const test = actionBtn("Проверить подключение", "", async () => {
      clear(result).append(h("div", { class: "note" }, "Отправляем пробный вопрос…"));
      try {
        const r = await api(`/projects/${project.id}/targets/probe`, { method: "POST", body: payload() });
        clear(result).append(r.ok
          ? h("div", { class: "note ok stack", style: { gap: "6px" } }, h("strong", {}, `✓ Подключение работает · ${Math.round(r.latency_ms)} мс`),
            h("div", { class: "small" }, "Вопрос: " + r.question), h("div", { class: "answer" }, r.answer || "— пустой ответ —"),
            h("div", { class: "small" }, r.contexts_found ? `Контексты найдены: ${r.contexts.length}` : "Контексты не найдены — Context Recall считаться не будет. Укажите путь к контекстам, если RAG их отдаёт."))
          : h("div", { class: "note err stack", style: { gap: "6px" } }, h("strong", {}, "✕ " + r.error),
            r.raw ? h("details", {}, h("summary", {}, "Что ответил сервер"), h("pre", { class: "code" }, r.raw)) : null));
      } catch (e) { clear(result).append(errorNote(e)); }
    });
    const save = actionBtn(existing ? "Сохранить" : "Сохранить подключение", "primary", async () => {
      try {
        const t = existing ? await api(`/targets/${existing.id}`, { method: "PUT", body: payload() })
          : await api(`/projects/${project.id}/targets`, { method: "POST", body: payload() });
        toast("Подключение сохранено"); onSaved && onSaved(t);
      } catch (e) { clear(result).append(errorNote(e)); }
    });
    clear(box).append(
      existing ? null : h("div", { class: "grid cols-3", role: "radiogroup", "aria-label": "Тип подключения" }, kinds.map(([id, title, sub]) =>
        h("button", { class: "card pick", type: "button", role: "radio", "aria-checked": String(kind === id), onclick: () => { kind = id; clear(result); draw(); } },
          h("strong", {}, title), h("div", { class: "small muted" }, sub)))),
      h("div", { class: "card stack" }, h("label", { class: "field" }, "Название подключения", name), fields, result,
        h("div", { class: "row" }, kind === "http" ? test : null, save)));
  };
  draw();
  return box;
}

function uploadForm(project, onDone) {
  const ta = h("textarea", { style: { minHeight: "140px" }, placeholder: '{"case_id": "c13-latest-…", "answer": "Актуальный лимит — 9 млн", "contexts": ["…"]}' });
  const file = h("input", { type: "file", accept: ".jsonl,.ndjson,.txt,application/json", onchange: async (e) => { if (e.target.files[0]) ta.value = await e.target.files[0].text(); } });
  const name = h("input", { placeholder: "Например: RAG v2, закрытый контур" });
  const out = h("div");
  return h("div", { class: "card stack" },
    h("div", {}, h("h3", {}, "Офлайн-режим: загрузить ответы файлом"),
      h("p", { class: "hint" }, "Для RAG, недоступного из интернета. Скачайте вопросы, прогоните у себя и загрузите ответы — по строке JSON на кейс: case_id, answer и, если есть, contexts.")),
    h("div", { class: "row" }, h("a", { class: "btn sm", href: `/v1/projects/${project.id}/questions` }, "↓ Вопросы (JSONL)"),
      h("a", { class: "btn sm", href: `/v1/projects/${project.id}/corpus` }, "↓ Корпус (JSONL)")),
    h("label", { class: "field" }, "Название прогона", name),
    h("label", { class: "field" }, "Файл ответов", file), h("label", { class: "field" }, "…или вставьте JSONL", ta), out,
    h("div", {}, actionBtn("Оценить ответы", "primary", async () => {
      try {
        const run = await api(`/projects/${project.id}/runs/upload`, { method: "POST", body: { jsonl: ta.value, name: name.value } });
        const u = run.upload;
        if (u.unknown_case_ids || u.bad_lines || u.missing) toast(`Сопоставлено ${u.matched}; без ответа ${u.missing}; неизвестных ${u.unknown_case_ids}; нечитаемых строк ${u.bad_lines}`);
        onDone(run);
      } catch (e) { clear(out).append(errorNote(e)); }
    })));
}

// ------------------------------------------------------------------ мастер
const byLang = (packs) => packs.sort((a, b) => (b.language === lang) - (a.language === lang));
async function viewWizard(pid, stepArg) {
  const packs = byLang(await api("/packs"));
  let project = pid ? await api("/projects/" + pid) : null;
  let step = project ? Number(stepArg) || 2 : 1;
  const names = ["Домен", "Настройки", "Подключение RAG", "Запуск"];
  const body = h("div");
  const stepper = h("ol", { class: "steps", "aria-label": "Шаги" });
  const draw = async () => {
    clear(stepper).append(names.map((n, i) => h("li", { class: i + 1 < step ? "done" : "", "aria-current": i + 1 === step ? "step" : null }, n)));
    clear(body);
    if (step === 1) {
      let chosen = project ? project.pack_id : packs[0].id;
      const name = h("input", { placeholder: "Например: Поддержка клиентов, RAG v2" });
      const cards = h("div", { class: "grid cols-3", role: "radiogroup", "aria-label": "Доменный пакет" });
      const drawCards = () => clear(cards).append(packs.map((p) => h("button", { class: "card pick", type: "button", role: "radio", "aria-checked": String(chosen === p.id), onclick: () => { chosen = p.id; drawCards(); } },
        h("div", { class: "row spread" }, h("strong", {}, loc(p, "name")), h("span", { class: "row", style: { gap: "4px" } }, h("span", { class: "badge", title: "Язык пакета" }, p.language.toUpperCase()), h("span", { class: "badge" }, p.builtin ? loc(p, "domain") : "мой пакет"))),
        h("p", { class: "small muted", style: { margin: "6px 0" } }, loc(p, "description")),
        h("div", { class: "small" }, `${plural(p.cases, "кейс", "кейса", "кейсов")} · ${plural(Object.keys(p.categories).length, "категория", "категории", "категорий")} · ${plural(p.documents, "документ", "документа", "документов")}`))));
      drawCards();
      const err = h("div");
      body.append(h("div", { class: "stack" }, h("p", { class: "muted" }, "Пакет задаёт граф знаний, корпус документов и вопросы. Свой пакет можно загрузить в разделе «Доменные пакеты»."), cards,
        h("div", {}, h("a", { href: "#/extract" }, "Нужен свой домен? Соберите пакет из своих документов →")),
        h("label", { class: "field", style: { maxWidth: "420px" } }, "Название проекта", name, h("span", { class: "hint" }, "Необязательно — по умолчанию возьмём название пакета")), err,
        h("div", {}, actionBtn("Далее →", "primary", async () => {
          try { project = await api("/projects", { method: "POST", body: { pack_id: chosen, name: name.value } }); history.replaceState(null, "", `#/new/${project.id}/2`); step = 2; draw(); }
          catch (e) { clear(err).append(errorNote(e)); }
        }))));
    } else if (step === 2) {
      body.append(h("p", { class: "muted" }, "Значения по умолчанию рабочие — шаг можно пропустить и донастроить домен позже."),
        settingsForm(project, { compact: true, onSaved: (p) => { project = p; step = 3; draw(); } }),
        h("div", { style: { marginTop: "12px" } }, h("button", { class: "btn", type: "button", onclick: () => { step = 3; draw(); } }, "Пропустить →")));
    } else if (step === 3) {
      const targets = await api(`/projects/${project.id}/targets`);
      body.append(h("div", { class: "stack" },
        h("div", { class: "note" }, h("strong", {}, "Чтобы результат был осмысленным, ваш RAG должен знать корпус пакета. "),
          h("a", { href: `/v1/projects/${project.id}/corpus` }, `Скачайте корпус (${project.documents} документов, JSONL)`), " и проиндексируйте его. Для демо-подключений это не нужно."),
        targets.length ? h("div", { class: "note ok" }, "Уже подключено: " + targets.map((t) => t.name).join(", ") + ". ",
          h("a", { href: "#", onclick: (e) => { e.preventDefault(); step = 4; draw(); } }, "Перейти к запуску →")) : null,
        targetForm(project, { onSaved: () => { step = 4; draw(); } }),
        h("details", {}, h("summary", {}, "Мой RAG недоступен из интернета — загружу ответы файлом"),
          h("div", { style: { marginTop: "10px" } }, uploadForm(project, (run) => go("#/r/" + run.id))))));
    } else {
      const targets = await api(`/projects/${project.id}/targets`);
      if (!targets.length) { step = 3; return draw(); }
      const sel = h("select", {}, targets.map((t) => h("option", { value: t.id }, `${t.name} — ${t.kind_name}`)));
      sel.value = targets[targets.length - 1].id;
      const err = h("div");
      body.append(h("div", { class: "card stack", style: { maxWidth: "640px" } }, h("h2", {}, "Всё готово к запуску"),
        h("div", {}, h("div", {}, "Домен: ", h("strong", {}, project.pack_name)), h("div", {}, "Кейсов: ", h("strong", {}, String(project.cases)),
          ` в ${plural(Object.keys(project.categories).length, "категории", "категориях", "категориях")}`)),
        h("label", { class: "field" }, "Подключение", sel), err,
        h("div", { class: "row" }, actionBtn("Запустить прогон", "primary lg", async () => {
          try { const run = await api(`/projects/${project.id}/runs`, { method: "POST", body: { target_id: sel.value } }); go("#/r/" + run.id); }
          catch (e) { clear(err).append(errorNote(e)); }
        }), h("a", { class: "btn", href: "#/p/" + project.id }, "Открыть проект"))));
    }
  };
  page("projects", head("Новый проект", h("a", { href: "#/" }, "← Проекты")), stepper, body);
  await draw();
}

// ------------------------------------------------------------------ проект
async function viewProject(pid, tab = "runs") {
  let project = await api("/projects/" + pid);
  const tabs = [["runs", "Прогоны"], ["suite", "Набор тестов"], ["targets", "Подключения"], ["settings", "Настройки домена"], ["integrate", "Интеграция"], ["history", "История"]];
  const body = h("div");
  const render = {
    async runs() {
      const [runs, targets] = await Promise.all([api(`/projects/${pid}/runs`), api(`/projects/${pid}/targets`)]);
      const picked = new Set();
      const cmp = h("button", { class: "btn sm", type: "button", disabled: true, onclick: () => { const [a, b] = [...picked]; go(`#/cmp/${b}/${a}`); } }, "Сравнить выбранные (2)");
      const err = h("div");
      const sel = h("select", { style: { width: "auto", minWidth: "220px" }, "aria-label": "Подключение" }, targets.map((t) => h("option", { value: t.id }, `${t.name} — ${t.kind_name}`)));
      const reps = h("select", { style: { width: "auto" }, "aria-label": "Повторы", title: "Сколько раз задать каждый вопрос: повторы показывают, стабильно ли отвечает RAG" },
        [[1, "1 попытка"], [3, "3 попытки"], [5, "5 попыток"]].map(([v, t]) => h("option", { value: v }, t)));
      const judge = h("input", { type: "checkbox" });
      const judgeKey = h("input", { type: "password", autocomplete: "off", placeholder: "Ключ Anthropic API для судьи", style: { width: "240px" }, class: "hidden" });
      judge.addEventListener("change", () => judgeKey.classList.toggle("hidden", !judge.checked || S.meta.server_llm));
      const launch = targets.length
        ? h("div", { class: "card stack", style: { gap: "10px" } }, h("div", { class: "row spread" }, h("div", { class: "row" }, h("strong", {}, "Новый прогон:"), sel, reps,
          actionBtn("Запустить", "primary", async () => {
            try {
              const body = { target_id: sel.value, repeats: Number(reps.value), judge: judge.checked };
              if (judge.checked && judgeKey.value) body.judge_api_key = judgeKey.value;
              const run = await api(`/projects/${pid}/runs`, { method: "POST", body }); go("#/r/" + run.id);
            } catch (e) { clear(err).append(errorNote(e)); }
          })), h("div", { class: "small muted" }, `${plural(project.cases, "кейс", "кейса", "кейсов")} в наборе`)),
          h("label", { class: "row small" }, judge, h("span", {}, "Перепроверить непройденные ответы LLM-судьёй",
            h("span", { class: "hint" }, " — засчитывает верные ответы, сформулированные другими словами; строгая оценка не меняется")), judgeKey))
        : h("div", { class: "card empty" }, h("h2", {}, "Сначала подключите RAG"), h("p", {}, "Без подключения прогон запускать не на чем."),
          h("a", { class: "btn primary", href: `#/p/${pid}/targets` }, "Добавить подключение"));
      const table = runs.length ? h("div", { class: "card pad0" }, h("div", { class: "row spread", style: { padding: "12px" } }, h("h3", {}, "История прогонов"), cmp),
        h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "Когда"), h("th", {}, "Подключение"), h("th", {}, "Статус"),
          h("th", { class: "num" }, "Балл"), h("th", { class: "num" }, "Pass Rate"), h("th", { class: "num" }, "Кейсов"))),
        h("tbody", {}, runs.map((r) => h("tr", { class: "click", tabindex: "0", onclick: () => go("#/r/" + r.id), onkeydown: (e) => e.key === "Enter" && go("#/r/" + r.id) },
          h("td", { onclick: (e) => e.stopPropagation() }, h("input", { type: "checkbox", "aria-label": "Выбрать для сравнения", disabled: r.status !== "done", onchange: (e) => {
            e.target.checked ? picked.add(r.id) : picked.delete(r.id); cmp.disabled = picked.size !== 2; } })),
          h("td", { class: "nowrap" }, when(r.created_at)), h("td", {}, r.target_name), h("td", {}, statusBadge(r.status)),
          h("td", { class: "num" }, r.summary ? h("strong", {}, String(r.summary.graph_score)) : "—"),
          h("td", { class: "num" }, r.summary ? pct(r.summary.pass_rate) : "—"), h("td", { class: "num" }, r.total))))))) : null;
      body.append(h("div", { class: "stack" }, launch, err, table,
        h("details", {}, h("summary", {}, "Офлайн-режим: загрузить ответы файлом"), h("div", { style: { marginTop: "10px" } }, uploadForm(project, (run) => go("#/r/" + run.id))))));
    },
    async suite() {
      const [suite, graph] = await Promise.all([api(`/projects/${pid}/suite`), api(`/projects/${pid}/graph`)]);
      const total = suite.cases.length || 1;
      body.append(h("div", { class: "stack" },
        h("div", { class: "row" }, h("a", { class: "btn", href: `/v1/projects/${pid}/corpus` }, `↓ Корпус: ${plural(suite.documents, "документ", "документа", "документов")} (JSONL)`),
          h("a", { class: "btn", href: `/v1/projects/${pid}/questions` }, "↓ Вопросы (JSONL)"),
          h("span", { class: "hint" }, "Проиндексируйте корпус в своём RAG перед прогоном.")),
        h("div", { class: "grid cols-2" },
          h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, "Состав набора: доля кейсов по категориям"),
            bars(Object.entries(suite.categories).map(([c, n]) => ({ label: catTitle(c), value: n / total, note: String(n), tip: `${catTitle(c)}: ${plural(n, "кейс", "кейса", "кейсов")}` })))),
          h("div", { class: "card" }, h("h3", { style: { marginBottom: "6px" } }, "Как строится эталон"),
            h("p", { class: "small" }, "Каждый вопрос порождён шаблоном над графом знаний пакета. Правильный ответ вычисляется графовой операцией — обходом пути, пересечением соседей, разностью множеств, агрегацией, выбором последней версии или центральностью."),
            h("p", { class: "small muted" }, "Эталон не показывается до прогона. После прогона в разборе кейса видно, какие факты найдены, а какие нет."))),
        h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, `Граф знаний · ${graph.nodes.length} узлов, ${graph.edges.length} связей`), packGraph(graph)),
        h("div", { class: "card pad0" }, h("h3", { style: { padding: "12px" } }, `Вопросы (${suite.cases.length})`),
          h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Вопрос"), h("th", {}, "Категория"), h("th", { class: "num" }, "Глубина"), h("th", {}, "Графовая операция"))),
            h("tbody", {}, suite.cases.map((c) => h("tr", {}, h("td", {}, c.question), h("td", { class: "nowrap" }, h("span", { class: "badge" }, c.category)),
              h("td", { class: "num" }, c.hops), h("td", { class: "small muted" }, c.operation)))))))));
    },
    async targets() {
      const targets = await api(`/projects/${pid}/targets`);
      const form = h("div");
      const add = () => { clear(form).append(targetForm(project, { onSaved: () => go(`#/p/${pid}/targets?${Date.now()}`) })); form.scrollIntoView({ behavior: "smooth" }); };
      body.append(h("div", { class: "stack" },
        targets.length ? h("div", { class: "grid cols-2" }, targets.map((t) => {
          const out = h("div");
          return h("div", { class: "card stack", style: { gap: "8px" } }, h("div", { class: "row spread" }, h("h3", {}, t.name), h("span", { class: "badge" }, t.kind_name)),
            t.kind === "http" ? h("div", { class: "small mono muted", style: { wordBreak: "break-all" } }, t.config.url) : null,
            t.kind === "http" ? h("div", { class: "small muted" }, `ответ: ${t.config.answer_path} · контексты: ${t.config.contexts_path || "нет"} · заголовки: ${(t.config.header_names || []).join(", ") || "нет"}`) : null,
            out,
            h("div", { class: "row" },
              actionBtn("Проверить", "sm", async () => {
                try { const r = await api(`/targets/${t.id}/test`, { method: "POST" });
                  clear(out).append(h("div", { class: "note " + (r.ok ? "ok" : "err") }, r.ok ? `✓ Работает · ${Math.round(r.latency_ms)} мс · ответ: ${(r.answer || "").slice(0, 120)}` : "✕ " + r.error)); }
                catch (e) { clear(out).append(errorNote(e)); }
              }),
              t.kind === "http" && t.config.ingest_url ? actionBtn("Отправить корпус в RAG", "sm", async () => {
                clear(out).append(h("div", { class: "note" }, "Отправляем корпус…"));
                try { const r = await api(`/targets/${t.id}/ingest`, { method: "POST" }); clear(out).append(h("div", { class: "note ok" }, `✓ Корпус отправлен: ${r.sent} документов.`)); }
                catch (e) { clear(out).append(errorNote(e)); }
              }) : null,
              t.kind !== "demo_graph" ? h("button", { class: "btn sm", type: "button", onclick: () => { clear(form).append(targetForm(project, { existing: t, onSaved: () => go(`#/p/${pid}/targets?${Date.now()}`) })); form.scrollIntoView({ behavior: "smooth" }); } }, "Изменить") : null,
              actionBtn("Удалить", "sm danger", () => confirmDo(`Удалить подключение «${t.name}»? Прошлые прогоны останутся.`, async () => { await api(`/targets/${t.id}`, { method: "DELETE" }); go(`#/p/${pid}/targets?${Date.now()}`); }))));
        })) : h("div", { class: "card empty" }, h("h2", {}, "Подключений нет"), h("p", {}, "Подключите свой RAG по HTTP или начните с демо-цели.")),
        h("div", {}, h("button", { class: "btn primary", type: "button", onclick: add }, "+ Добавить подключение")), form));
      if (!targets.length) add();
    },
    async settings() {
      if (project.role === "owner" && !S.user.is_guest) {
        const teams = (await api("/teams")).filter((t) => t.role !== "viewer");
        const sel = h("select", { style: { width: "auto", minWidth: "220px" }, "aria-label": "Доступ к проекту" },
          h("option", { value: "" }, "Только я"), teams.map((t) => h("option", { value: t.id, selected: t.id === project.team_id }, "Команда: " + t.name)));
        body.append(h("div", { class: "card row spread", style: { marginBottom: "14px" } },
          h("div", {}, h("h3", {}, "Доступ к проекту"), h("div", { class: "hint" }, teams.length ? "Откройте проект команде — участники увидят прогоны и смогут работать с ним согласно своим ролям." : "Чтобы открыть проект коллегам, создайте команду в разделе «Аккаунт и API».")),
          h("div", { class: "row" }, sel, actionBtn("Применить", "", async () => {
            try { project = await api(`/projects/${pid}`, { method: "PUT", body: { team_id: sel.value } }); toast(sel.value ? "Проект открыт команде" : "Проект снова личный"); route(); }
            catch (e) { toast(e.message); } }))));
        const team = teams.find((t) => t.id === project.team_id);
        const heirs = team ? team.members.filter((m) => !m.me && m.role !== "viewer") : [];
        if (heirs.length) {
          const who = h("select", { style: { width: "auto", minWidth: "220px" }, "aria-label": "Новый владелец" }, heirs.map((m) => h("option", { value: m.email }, m.email)));
          body.append(h("div", { class: "card row spread", style: { marginBottom: "14px" } },
            h("div", {}, h("h3", {}, "Передать проект"), h("div", { class: "hint" }, "Новый владелец сможет переносить и удалять проект. Вы останетесь участником команды.")),
            h("div", { class: "row" }, who, actionBtn("Передать", "", () => confirmDo(`Передать проект «${project.name}» пользователю ${who.value}?`, async () => {
              try { await api(`/projects/${pid}`, { method: "PUT", body: { owner_email: who.value } }); toast("Проект передан"); route(); } catch (e) { toast(e.message); } })))));
        }
      } else if (project.role !== "owner") {
        body.append(h("div", { class: "note", style: { marginBottom: "14px" } }, `Проект команды «${project.team_name}», создатель — ${project.owner_email}. Ваша роль: ${project.role}.`));
      }
      body.append(settingsForm(project, { onSaved: (p) => { project = p; } }),
        h("div", { class: "card row spread", style: { marginTop: "22px" } }, h("div", {}, h("h3", {}, "Удалить проект"), h("div", { class: "hint" }, "Вместе с подключениями и всеми прогонами. Отменить нельзя.")),
          actionBtn("Удалить проект", "danger", () => confirmDo(`Удалить проект «${project.name}» со всеми прогонами?`, async () => { await api("/projects/" + pid, { method: "DELETE" }); go("#/"); }))));
    },
    async history() {
      body.append(h("div", { class: "card pad0" }, h("div", { style: { padding: "12px" } }, h("h3", {}, "Журнал действий"),
        h("div", { class: "hint" }, "Кто запускал прогоны, менял настройки и подключения. Хранится год.")), eventList(await api(`/projects/${pid}/events`))));
    },
    async integrate() {
      const targets = await api(`/projects/${pid}/targets`);
      const base = S.meta.public_url || location.origin, tid = targets[0] ? targets[0].id : "TARGET_ID";
      const ci = `# 1. ${tr("Запустить прогон")}\nRID=$(curl -s -X POST ${base}/v1/projects/${pid}/runs \\\n  -H "Authorization: Bearer $AIEVAL_KEY" -H "Content-Type: application/json" \\\n  -d '{"target_id": "${tid}"}' | jq -r .id)\n\n# 2. ${tr("Дождаться завершения")}\nwhile :; do\n  RUN=$(curl -s ${base}/v1/runs/$RID -H "Authorization: Bearer $AIEVAL_KEY")\n  S=$(echo "$RUN" | jq -r .status)\n  [ "$S" = done ] || [ "$S" = failed ] || [ "$S" = cancelled ] && break\n  sleep 3\ndone\n\n# 3. ${tr("Упасть, если балл ниже порога")}\nSCORE=$(echo "$RUN" | jq -r '.summary.graph_score // 0')\necho "${tr("Графовый балл")}: $SCORE — ${base}/app#/r/$RID"\nawk "BEGIN { exit !($SCORE >= 70) }"`;
      body.append(h("div", { class: "stack" },
        h("div", { class: "card stack" }, h("h3", {}, "Проверка в CI"), h("p", { class: "hint" }, "Создайте API-ключ в разделе «Аккаунт и API», положите его в секрет AIEVAL_KEY и добавьте шаг в пайплайн. Он падает, если графовый балл ниже порога."),
          h("pre", { class: "code" }, ci), h("div", { class: "row" }, h("button", { class: "btn sm", type: "button", onclick: () => copy(ci) }, "Скопировать"), h("a", { class: "btn sm", href: "#/account" }, "API-ключи"),
            h("a", { class: "btn sm", href: "/v1/docs", target: "_blank", rel: "noopener" }, "Справочник API ↗"))),
        h("div", { class: "card stack" }, h("h3", {}, "Виджет «Проверь свой RAG» для вашего сайта"), h("p", { class: "hint" }, "Посетитель вводит адрес своего RAG и получает краткий отчёт на домене этого проекта."),
          h("pre", { class: "code" }, `<script src="${base}/embed.js" data-widget="check" data-pack="${project.pack_id}"></script>`),
          h("p", { class: "hint" }, "Виджет «карточка отчёта» берётся со страницы прогона: кнопка «Поделиться»."))));
    },
  };
  page("projects", head(project.name, [h("a", { href: "#/" }, "Проекты"), " / " + project.pack_name],
    h("span", { class: "badge" }, plural(project.cases, "кейс", "кейса", "кейсов"))),
  h("nav", { class: "tabs", "aria-label": "Разделы проекта" }, tabs.map(([id, label]) => h("a", { href: `#/p/${pid}/${id}`, "aria-current": tab === id ? "page" : null }, label))), body);
  await (render[tab] || render.runs)();
}

// ------------------------------------------------------------------- отчёт
function reportBody(run, results, { readonly }) {
  const s = run.summary;
  if (!s || !s.total) return h("div", { class: "card empty" }, h("h2", {}, "Результатов нет"), h("p", {}, run.error || "Прогон не дал ни одного результата."));
  const b = summaryBlocks(s);
  return h("div", { class: "stack" },
    run.status === "failed" ? h("div", { class: "note err" }, h("strong", {}, "Прогон завершился ошибкой. "), run.error || "") : null,
    run.status === "cancelled" ? h("div", { class: "note warn" }, `Прогон отменён: оценено ${s.total} из ${run.total} кейсов.`) : null,
    run.status === "done" && run.error ? h("div", { class: "note warn" }, run.error) : null,
    s.stability && s.stability.flaky_cases.length ? h("div", { class: "note warn" }, `RAG отвечает нестабильно: по ${plural(s.stability.flaky_cases.length, "кейсу", "кейсам", "кейсам")} из ${s.stability.cases} разные попытки дали разный итог. Такие кейсы отмечены в таблице.`) : null,
    s.total < 30 ? h("div", { class: "note small" }, `В наборе ${plural(s.total, "кейс", "кейса", "кейсов")} — это ориентир, а не статистически устойчивая оценка: смотрите на доверительный интервал Pass Rate.`) : null,
    b.kpis, h("div", { class: "grid cols-2" }, b.cats, h("div", { class: "stack" }, b.hops, b.fails)), resultsTable(results),
    readonly ? null : h("p", { class: "hint" }, `Настройки прогона: строгость «${run.settings.strictness}», порог ${pct(run.settings.pass_recall)}, глубина до ${run.settings.max_hops}, зерно ${run.settings.seed}.`));
}

async function viewRun(rid) {
  const body = h("div");
  const actions = h("div", { class: "row" });
  const title = h("h1", {}, "Прогон");
  const crumbs = h("div", { class: "crumbs" });
  page("projects", h("div", { class: "pagehead" }, h("div", {}, crumbs, title), actions), body);
  const sharePanel = (run) => {
    const base = S.meta.public_url || location.origin;
    const box = h("div", { class: "card stack" });
    const draw = (token) => clear(box).append(h("div", { class: "row spread" }, h("h3", {}, "Публичная ссылка и виджет"),
      h("button", { class: "btn sm", type: "button", onclick: () => box.remove() }, "Закрыть ✕")),
    token ? [h("div", { class: "note ok" }, "Отчёт открыт по ссылке всем, у кого она есть."),
      h("div", { class: "row" }, h("input", { class: "grow", readonly: true, value: `${base}/share/${token}`, style: { width: "auto" }, "aria-label": "Ссылка" }),
        h("button", { class: "btn sm", type: "button", onclick: () => copy(`${base}/share/${token}`) }, "Скопировать")),
      h("div", { class: "small muted" }, "Код карточки для сайта:"),
      h("pre", { class: "code" }, `<script src="${base}/embed.js" data-widget="report" data-token="${token}"></script>`),
      h("div", { class: "row" }, h("button", { class: "btn sm", type: "button", onclick: () => copy(`<script src="${base}/embed.js" data-widget="report" data-token="${token}"></script>`) }, "Скопировать код"),
        actionBtn("Закрыть доступ", "sm danger", () => confirmDo("Закрыть доступ по ссылке? Ссылка и виджет перестанут работать.", async () => { await api(`/runs/${rid}/share`, { method: "POST", body: { enabled: false } }); run.share_token = null; draw(null); })))]
      : [h("p", { class: "hint" }, "Ссылка откроет этот отчёт без входа — удобно показать коллегам или встроить карточку на сайт. Доступ можно закрыть в любой момент."),
        h("div", {}, actionBtn("Открыть доступ по ссылке", "primary", async () => { const r = await api(`/runs/${rid}/share`, { method: "POST", body: { enabled: true } }); run.share_token = r.share_token; draw(r.share_token); }))]);
    draw(run.share_token);
    return box;
  };
  const tick = async () => {
    const run = await api("/runs/" + rid);
    clear(crumbs).append(h("a", { href: "#/" }, "Проекты"), " / ", h("a", { href: "#/p/" + run.project_id }, run.pack_name), " / " + when(run.created_at));
    clear(title).append(run.target_name + " ", statusBadge(run.status));
    const live = run.status === "queued" || run.status === "running";
    clear(actions);
    if (live) {
      actions.append(actionBtn("Отменить", "", async () => { await api(`/runs/${rid}/cancel`, { method: "POST" }); }));
      clear(body).append(h("div", { class: "card stack" }, h("h2", {}, run.status === "queued" ? "Прогон в очереди" : "Опрашиваем RAG…"),
        h("div", { class: "progress", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": run.total, "aria-valuenow": run.done }, h("i", { style: { width: (run.total ? (run.done / run.total) * 100 : 0) + "%" } })),
        h("div", { class: "muted" }, `${run.done} из ${run.total} кейсов. Страница обновится сама.`)));
      S.timer = setTimeout(() => tick().catch(() => {}), 1200);
      return;
    }
    const results = await api(`/runs/${rid}/results`);
    const slot = h("div");
    actions.append(
      h("button", { class: "btn", type: "button", onclick: () => { clear(slot).append(sharePanel(run)); } }, run.share_token ? "Поделиться ●" : "Поделиться"),
      h("select", { style: { width: "auto" }, "aria-label": "Экспорт", onchange: (e) => { if (e.target.value) location.href = `/v1/runs/${rid}/export?format=${e.target.value}`; e.target.value = ""; } },
        h("option", { value: "" }, "Экспорт…"), h("option", { value: "md" }, "Markdown"), h("option", { value: "csv" }, "CSV"), h("option", { value: "json" }, "JSON")),
      run.target_id ? actionBtn("Повторить", "", async () => { try { const r = await api(`/projects/${run.project_id}/runs`, { method: "POST", body: { target_id: run.target_id, repeats: run.repeats } }); go("#/r/" + r.id); } catch (e) { toast(e.message); } }) : null,
      S.user.is_guest ? h("a", { class: "btn primary", href: "#/new" }, "Подключить свой RAG →") : null);
    clear(body).append(slot, reportBody(run, results, {}));
  };
  await tick();
}

async function viewCompare(a, b) {
  const c = await api(`/runs/compare?a=${a}&b=${b}`);
  const sa = c.a.summary, sb = c.b.summary, d = (sb.graph_score - sa.graph_score).toFixed(1);
  const list = (items, cls, emptyText) => items.length ? h("ul", { class: "facts" }, items.map((x) => h("li", {}, h("span", { class: "badge " + cls }, x.category), h("span", {}, x.question))))
    : h("div", { class: "muted small" }, emptyText);
  page("projects", head("Сравнение прогонов", [h("a", { href: "#/p/" + c.a.project_id }, "← К проекту")]),
    h("div", { class: "stack" },
      c.only_a || c.only_b ? h("div", { class: "note warn" }, `Наборы прогонов различаются: сравнение идёт по ${c.common} общим кейсам (только в A: ${c.only_a}, только в B: ${c.only_b}).`) : null,
      h("div", { class: "kpis" },
        h("div", { class: "kpi" }, h("div", { class: "l" }, "A · " + when(c.a.created_at)), h("div", { class: "v" }, String(sa.graph_score)), h("div", { class: "s" }, h("a", { href: "#/r/" + c.a.id }, c.a.target_name))),
        h("div", { class: "kpi" }, h("div", { class: "l" }, "B · " + when(c.b.created_at)), h("div", { class: "v" }, String(sb.graph_score)), h("div", { class: "s" }, h("a", { href: "#/r/" + c.b.id }, c.b.target_name))),
        h("div", { class: "kpi" }, h("div", { class: "l" }, "Изменение балла"), h("div", { class: "v" }, (d > 0 ? "▲ +" : d < 0 ? "▼ " : "") + d), h("div", { class: "s" }, `Pass Rate ${pct(sa.pass_rate)} → ${pct(sb.pass_rate)}`)),
        h("div", { class: "kpi" }, h("div", { class: "l" }, "Починилось / сломалось"), h("div", { class: "v" }, `${c.fixed.length} / ${c.broken.length}`), h("div", { class: "s" }, "кейсов"))),
      h("div", { class: "card" }, h("div", { class: "row spread", style: { marginBottom: "10px" } }, h("h3", {}, "Pass Rate по категориям: A → B"),
        h("div", { class: "legend" }, h("span", {}, h("i", { class: "sw", style: { background: "var(--series)" } }), "A · " + c.a.target_name), h("span", {}, h("i", { class: "sw", style: { background: "var(--t2)" } }), "B · " + c.b.target_name))),
        bars(c.categories.map((x) => ({ label: x.title, value: x.a || 0, value2: x.b || 0, tip: `${x.title}: A ${pct(x.a)}, B ${pct(x.b)}` })), { pair: true })),
      h("div", { class: "grid cols-2" },
        h("div", { class: "card" }, h("h3", { style: { marginBottom: "8px" } }, `✓ Починилось в B (${c.fixed.length})`), list(c.fixed, "good", "Ничего не починилось.")),
        h("div", { class: "card" }, h("h3", { style: { marginBottom: "8px" } }, `✕ Сломалось в B (${c.broken.length})`), list(c.broken, "bad", "Регрессий нет.")))));
}

// ------------------------------------------------------------------ пакеты
async function viewPacks() {
  const packs = byLang(await api("/packs"));
  const ta = h("textarea", { style: { minHeight: "160px" }, placeholder: "Вставьте YAML или JSON пакета" });
  const file = h("input", { type: "file", accept: ".yaml,.yml,.json", onchange: async (e) => { if (e.target.files[0]) ta.value = await e.target.files[0].text(); } });
  const out = h("div");
  page("packs", head("Доменные пакеты"),
    h("div", { class: "stack" },
      h("a", { class: "card pick row spread", href: "#/extract", style: { color: "inherit", textDecoration: "none" } },
        h("div", {}, h("h3", {}, "Собрать пакет из своих документов"), h("div", { class: "small muted" }, "Загрузите PDF, DOCX или текст — сервис сам извлечёт граф знаний и составит вопросы на рассуждение.")),
        h("span", { class: "btn primary" }, "Начать →")),
      h("p", { class: "muted", style: { maxWidth: "50em" } }, "Пакет — это граф знаний домена, корпус документов и шаблоны вопросов. Новый домен добавляется файлом, без изменения кода."),
      h("div", { class: "grid cols-3" }, packs.map((p) => h("a", { class: "card pick", href: "#/packs/" + p.id, style: { display: "block", color: "inherit", textDecoration: "none" } },
        h("div", { class: "row spread" }, h("h3", {}, loc(p, "name")), h("span", { class: "row", style: { gap: "4px" } }, h("span", { class: "badge", title: "Язык пакета" }, p.language.toUpperCase()), h("span", { class: "badge" }, p.builtin ? loc(p, "domain") : "мой пакет"))),
        h("p", { class: "small muted", style: { margin: "6px 0" } }, loc(p, "description")),
        h("div", { class: "small" }, `${plural(p.cases, "кейс", "кейса", "кейсов")} · ${p.nodes} узлов · ${p.edges} связей`)))),
      h("div", { class: "card stack" }, h("div", {}, h("h3", {}, "Загрузить собственный пакет"),
        h("p", { class: "hint" }, "Опишите онтологию, граф, документы и генераторы вопросов. Проверка покажет ошибки с путём до поля. Пакет виден только вам.")),
        h("div", { class: "row" }, h("a", { class: "btn sm", href: "/v1/packs/template", download: "pack-template.yaml" }, "↓ Скачать шаблон пакета"), file), ta, out,
        h("div", {}, actionBtn("Проверить и загрузить", "primary", async () => {
          try { const p = await api("/packs", { method: "POST", body: { source: ta.value } }); toast(`Пакет «${p.name}» загружен: ${p.cases} кейсов`); go("#/packs/" + p.id); }
          catch (e) { clear(out).append(errorNote(e)); }
        })))));
}

async function viewPack(id) {
  const p = await api("/packs/" + encodeURIComponent(id));
  const total = p.cases || 1;
  page("packs", head(loc(p, "name"), [h("a", { href: "#/packs" }, "← Доменные пакеты")],
    p.builtin ? null : actionBtn("Удалить пакет", "danger", () => confirmDo(`Удалить пакет «${p.name}»?`, async () => { try { await api("/packs/" + encodeURIComponent(id), { method: "DELETE" }); go("#/packs"); } catch (e) { toast(e.message); } })),
    h("a", { class: "btn primary", href: "#/new" }, "Создать проект")),
  h("div", { class: "stack" }, h("p", { style: { maxWidth: "52em" } }, loc(p, "description")),
    h("div", { class: "kpis" }, [["Кейсов", p.cases], ["Категорий", Object.keys(p.categories).length], ["Узлов графа", p.nodes], ["Связей", p.edges], ["Документов", p.documents]]
      .map(([l, v]) => h("div", { class: "kpi" }, h("div", { class: "l" }, l), h("div", { class: "v" }, String(v))))),
    h("div", { class: "grid cols-2" },
      h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, "Доля кейсов по категориям"),
        bars(Object.entries(p.categories).map(([c, n]) => ({ label: catTitle(c), value: n / total, note: String(n), tip: `${catTitle(c)}: ${plural(n, "кейс", "кейса", "кейсов")}` })))),
      h("div", { class: "card pad0" }, h("h3", { style: { padding: "12px" } }, "Онтология: связи"),
        h("div", { class: "tablewrap", style: { maxHeight: "330px", overflowY: "auto" } }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Связь"), h("th", {}, "Смысл"), h("th", {}, "Субъект → объект"))),
          h("tbody", {}, p.ontology.relations.map((r) => h("tr", {}, h("td", {}, h("code", {}, r.id)), h("td", {}, r.label), h("td", { class: "small muted" }, `${r.domain || "любой"} → ${r.range || "любой"}`)))))))),
    h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, "Граф знаний"), packGraph(p.graph))));
}

// ----------------------------------------------------------------- аккаунт
const ACTIONS = {
  "project.created": "создал проект", "project.settings": "изменил настройки проекта", "project.shared": "открыл проект команде",
  "project.unshared": "вернул проект в личные", "project.transferred": "передал проект", "project.deleted": "удалил проект",
  "target.created": "добавил подключение", "target.updated": "изменил подключение", "target.deleted": "удалил подключение",
  "corpus.pushed": "отправил корпус в RAG", "run.started": "запустил прогон", "run.uploaded": "загрузил ответы файлом",
  "run.cancelled": "отменил прогон", "run.deleted": "удалил прогон", "run.shared": "открыл отчёт по ссылке", "run.unshared": "закрыл доступ к отчёту",
  "team.member_added": "добавил участника", "team.member_removed": "убрал участника", "team.member_left": "вышел из команды",
  "team.invited": "пригласил", "team.invite_revoked": "отозвал приглашение", "billing.paid": "оплатил тариф",
};
/** Журнал действий: кто, что и когда сделал. */
function eventList(events) {
  if (!events.length) return h("div", { class: "muted small" }, "Действий пока нет.");
  return h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Когда"), h("th", {}, "Кто"), h("th", {}, "Действие"), h("th", {}, "Подробности"))),
    h("tbody", {}, events.map((e) => h("tr", {}, h("td", { class: "nowrap" }, when(e.at)), h("td", {}, e.user), h("td", {}, ACTIONS[e.action] || e.action), h("td", { class: "small muted" }, e.detail))))));
}

/** Команды: общий доступ к проектам с ролями. */
function teamsCard(teams) {
  const ROLE = { admin: "администратор", editor: "редактор", viewer: "наблюдатель" };
  const name = h("input", { placeholder: "Например: Платформа RAG", style: { maxWidth: "280px" } });
  const out = h("div");
  const fail = (e) => clear(out).append(errorNote(e));
  return h("div", { class: "card stack" },
    h("div", {}, h("h3", {}, "Команды"), h("p", { class: "hint" }, "Команда открывает проекты коллегам. Редактор запускает прогоны и меняет настройки, наблюдатель только смотрит отчёты, администратор управляет составом. Проект открывается команде на вкладке «Настройки домена».")),
    out,
    teams.map((t) => {
      const email = h("input", { type: "email", placeholder: "почта коллеги", style: { maxWidth: "240px" } });
      const role = h("select", { style: { width: "auto" }, "aria-label": "Роль" }, Object.entries(ROLE).filter(([k]) => k !== "admin").concat([["admin", ROLE.admin]]).map(([k, v]) => h("option", { value: k }, v)));
      const admin = t.role === "admin";
      return h("div", { class: "stack", style: { gap: "8px", borderTop: "1px solid var(--line)", paddingTop: "12px" } },
        h("div", { class: "row spread" }, h("div", { class: "row" }, h("strong", {}, t.name), h("span", { class: "badge" }, ROLE[t.role]), h("span", { class: "small muted" }, plural(t.projects, "проект", "проекта", "проектов")),
          h("span", { class: "small muted", title: "Общий лимит прогонов по проектам команды за сутки" }, `прогонов за сутки: ${t.runs_today} из ${t.runs_per_day}`),
          t.billing ? h("a", { class: "badge" + (t.billing.plan === "free" ? "" : " ok"), href: "#/billing" }, PLAN_NAME[t.billing.plan] || t.billing.plan) : null),
          admin ? actionBtn("Удалить команду", "sm danger", () => confirmDo(`Удалить команду «${t.name}»? Проекты останутся у своих создателей, но перестанут быть общими.`, async () => { try { await api("/teams/" + t.id, { method: "DELETE" }); route(); } catch (e) { fail(e); } })) : null),
        h("ul", { class: "facts" }, t.members.map((m) => h("li", { class: "row spread" }, h("span", {}, m.email, " ", h("span", { class: "badge" }, ROLE[m.role]), m.me ? h("span", { class: "small muted" }, " это вы") : null),
          admin || m.me ? actionBtn(m.me ? "Выйти из команды" : "Убрать", "sm", () => confirmDo(m.me ? `Выйти из команды «${t.name}»? Доступ к её проектам пропадёт.` : `Убрать ${m.email} из команды?`, async () => { try { await api(`/teams/${t.id}/members/${m.user_id}`, { method: "DELETE" }); route(); } catch (e) { fail(e); } })) : null))),
        t.invites.length ? h("ul", { class: "facts" }, t.invites.map((i) => h("li", { class: "row spread" },
          h("span", {}, i.email, " ", h("span", { class: "badge warn" }, "приглашён, ждём регистрации"), " ", h("span", { class: "badge" }, ROLE[i.role])),
          admin ? actionBtn("Отозвать приглашение", "sm", async () => { try { await api(`/teams/${t.id}/invites/${encodeURIComponent(i.email)}`, { method: "DELETE" }); route(); } catch (e) { fail(e); } }) : null))) : null,
        h("details", { ontoggle: async (ev) => { if (ev.target.open && !ev.target.dataset.loaded) { ev.target.dataset.loaded = "1"; try { ev.target.append(eventList(await api(`/teams/${t.id}/events`))); } catch (e) { fail(e); } } } },
          h("summary", { class: "small" }, "Журнал действий команды")),
        admin ? h("div", { class: "row" }, email, role, actionBtn("Добавить участника", "sm", async () => {
          try {
            const r = await api(`/teams/${t.id}/members`, { method: "POST", body: { email: email.value, role: role.value } });
            if (r.invited) toast(r.mail_sent ? "Приглашение отправлено на почту" : "Приглашение сохранено: человек попадёт в команду, когда зарегистрируется с этой почтой");
            route();
          } catch (e) { fail(e); } })) : null);
    }),
    h("div", { class: "row", style: { borderTop: teams.length ? "1px solid var(--line)" : "0", paddingTop: teams.length ? "12px" : "0" } }, name,
      actionBtn("Создать команду", "", async () => { try { await api("/teams", { method: "POST", body: { name: name.value } }); route(); } catch (e) { fail(e); } })));
}

// ------------------------------------------------------------------ тариф
const PLAN_NAME = { free: "Бесплатный", pro: "Про", team: "Команда", enterprise: "Корпоративный" };
const rub = (n) => new Intl.NumberFormat(lang === "en" ? "en-US" : "ru-RU").format(n) + " ₽";
const day = (t) => new Date(t * 1000).toLocaleDateString(lang === "en" ? "en-GB" : "ru-RU");

function planFeatures(p) {
  if (p.id === "enterprise") return ["Без лимитов на проекты и прогоны", "Установка в вашем контуре или выделенный сервер",
    "Модель сервиса или своя модель", "Поддержка и соглашение об уровне сервиса"];
  return [
    plural(p.projects, "проект", "проекта", "проектов"), `${p.runs_per_day} прогонов в сутки`,
    `${plural(p.extractions_per_day, "сборка", "сборки", "сборок")} пакета из документов в сутки`,
    p.server_model ? "Модель сервиса: извлечение графа и LLM-судья" : "Модель — только со своим ключом",
    `до ${p.max_repeats} повторов прогона`,
    p.kind === "team" ? `команда до ${p.team_members} участников, ${p.team_runs_per_day} прогонов команды в сутки` : `команда до ${p.team_members} участников`,
  ];
}

async function viewBilling() {
  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  const [b, catalog] = await Promise.all([api("/billing"), api("/billing/plans")]);
  if (!b.enabled) return page("billing", head("Тариф"), h("div", { class: "card empty" }, h("p", {}, "На этом сервере тарифы не включены — все возможности доступны.")));
  let period = "month";
  const out = h("div"), grid = h("div", { class: "grid cols-4" });
  const status = h("div");
  const paymentId = params.get("payment");
  if (paymentId) {
    const show = async (tries) => {
      const p = await api("/billing/payments/" + paymentId);
      if (p.status === "succeeded") { clear(status).append(h("div", { class: "note ok" }, `Оплата прошла: тариф «${PLAN_NAME[p.plan]}» подключён.`)); if (tries < 6) route(); return; }
      if (p.status === "canceled") return clear(status).append(h("div", { class: "note warn" }, "Платёж отменён — деньги не списаны."));
      clear(status).append(h("div", { class: "note" }, "Ждём подтверждения оплаты от платёжного сервиса…"));
      if (tries > 0) setTimeout(() => show(tries - 1).catch(() => {}), 3000);
    };
    show(10).catch((e) => clear(status).append(errorNote(e)));
    history.replaceState(null, "", "#/billing");
  }
  const adminTeams = b.teams.filter((t) => t.role === "admin");
  const teamSel = h("select", { "aria-label": "Команда", style: { width: "100%" } }, adminTeams.map((t) => h("option", { value: t.id }, t.name)));
  const buy = async (plan, teamId) => {
    try {
      const r = await api("/billing/checkout", { method: "POST", body: { plan, period, team_id: teamId || undefined } });
      location.href = r.confirmation_url;
    } catch (e) { clear(out).append(errorNote(e)); }
  };
  const draw = () => {
    clear(grid).append(catalog.plans.map((p) => {
      const price = p.id === "free" ? "0 ₽" : p.id === "enterprise" ? `от ${rub(p.price_year)} в год` :
        period === "month" ? `${rub(p.price_month)} в месяц` : `${rub(p.price_year)} в год`;
      const mine = p.kind === "user" && b.plan.id === p.id;
      let action = null;
      if (p.id === "pro") action = actionBtn(mine ? "Продлить" : "Оплатить", "primary", () => buy("pro"));
      if (p.id === "team") action = adminTeams.length ? h("div", { class: "stack", style: { gap: "6px" } }, teamSel, actionBtn("Оплатить для команды", "primary", () => buy("team", teamSel.value)))
        : h("div", { class: "hint" }, "Сначала создайте команду в разделе «Аккаунт и API» — оплатить тариф может её администратор.");
      if (p.id === "enterprise") action = b.sales_email ? h("a", { class: "btn", href: `mailto:${b.sales_email}?subject=AI%20Eval%20Enterprise` }, "Написать нам")
        : h("div", { class: "hint" }, "Установка в вашем контуре, без лимитов, с поддержкой — по запросу.");
      return h("div", { class: "card stack" + (mine ? " pick" : ""), style: { alignContent: "start" }, "aria-current": mine ? "true" : null },
        h("div", {}, h("h3", {}, PLAN_NAME[p.id]), h("div", { class: "kpi-value", style: { fontSize: "22px", fontWeight: 600 } }, price),
          p.id === "pro" || p.id === "team" ? h("div", { class: "hint" }, period === "year" ? "Два месяца в подарок" : `или ${rub(p.price_year)} в год`) : null),
        h("ul", { class: "facts small" }, planFeatures(p).map((f) => h("li", {}, f))),
        mine ? h("span", { class: "badge ok", style: { justifySelf: "start" } }, "Ваш тариф") : null, action);
    }));
  };
  const periods = h("div", { class: "row", role: "radiogroup", "aria-label": "Период оплаты" });
  const drawPeriods = () => clear(periods).append([["month", "Помесячно"], ["year", "На год"]].map(([id, label]) =>
    h("button", { class: "btn sm" + (period === id ? " primary" : ""), type: "button", role: "radio", "aria-checked": String(period === id), onclick: () => { period = id; drawPeriods(); draw(); } }, label)));
  drawPeriods(); draw();
  const u = b.usage;
  const meter = (label, used, limit) => h("div", { class: "stack", style: { gap: "4px" } }, h("div", { class: "row spread small" }, h("span", {}, label), h("span", { class: "muted" }, `${used} / ${limit}`)),
    h("div", { class: "meter", role: "progressbar", "aria-valuenow": String(used), "aria-valuemax": String(limit), "aria-label": label }, h("span", { style: { width: Math.min(100, Math.round(used / Math.max(1, limit) * 100)) + "%" } })));
  const STATUS = { pending: "ожидает оплаты", succeeded: "оплачен", canceled: "отменён" };
  page("billing", head("Тариф и оплата"),
    h("div", { class: "stack" }, status,
      b.provider === "stub" ? h("div", { class: "note warn" }, "Тестовый режим оплаты: магазин ЮKassa не подключён, деньги не списываются.") : null,
      h("div", { class: "card stack" },
        h("div", { class: "row spread" }, h("h3", {}, `Ваш тариф: ${PLAN_NAME[b.plan.id]}`),
          b.paid_until ? h("span", { class: "small muted" }, `оплачен до ${day(b.paid_until)}`) : null),
        b.effective !== b.plan.id ? h("div", { class: "hint" }, `Через команду вам доступен тариф «${PLAN_NAME[b.effective]}».`) : null,
        h("div", { class: "grid cols-3" }, meter("Прогонов за сутки", u.runs_today, u.runs_per_day), meter("Проектов", u.projects, u.projects_limit),
          meter("Сборок пакета за сутки", u.extractions_today, u.extractions_per_day)),
        b.teams.length ? h("ul", { class: "facts small" }, b.teams.map((t) => h("li", {}, `Команда «${t.name}»: ${PLAN_NAME[t.plan]}`,
          t.paid_until ? ` — оплачен до ${day(t.paid_until)}` : "", ` · до ${t.members_limit} участников, ${t.runs_per_day} прогонов в сутки`))) : null),
      h("div", { class: "row spread" }, h("h2", {}, "Тарифы"), periods),
      out, grid,
      h("p", { class: "hint" }, "Оплата картой, через СБП или ЮMoney на странице ЮKassa. Тариф продлевается вручную: без автосписаний.",
        b.offer_url ? h("span", {}, " ", "Оплачивая, вы принимаете условия ", h("a", { href: b.offer_url, target: "_blank", rel: "noopener" }, "оферты"), ".") : null),
      b.payments.length ? h("div", { class: "card pad0" }, h("h3", { style: { padding: "12px" } }, "Платежи"),
        h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Когда"), h("th", {}, "Тариф"), h("th", {}, "Период"), h("th", { class: "right" }, "Сумма"), h("th", {}, "Статус"))),
          h("tbody", {}, b.payments.map((p) => h("tr", {}, h("td", { class: "nowrap" }, when(p.created_at)), h("td", {}, PLAN_NAME[p.plan]),
            h("td", {}, p.period === "month" ? "месяц" : "год"), h("td", { class: "right nowrap" }, rub(p.amount)),
            h("td", {}, h("span", { class: "badge" + (p.status === "succeeded" ? " ok" : p.status === "canceled" ? "" : " warn") }, STATUS[p.status] || p.status)))))))) : null));
}

async function viewAccount() {
  const [keys, teams] = await Promise.all([api("/api-keys"), api("/teams")]);
  const out = h("div");
  const upgrade = () => {
    const email = h("input", { type: "email", autocomplete: "email", required: true }), pass = h("input", { type: "password", autocomplete: "new-password", minlength: 8, required: true });
    const err = h("div");
    return h("form", { class: "card stack", style: { maxWidth: "460px" }, onsubmit: async (e) => {
      e.preventDefault();
      try { S.user = (await api("/auth/upgrade", { method: "POST", body: { email: email.value, password: pass.value } })).user; toast("Аккаунт создан, проекты сохранены"); route(); }
      catch (ex) { clear(err).append(errorNote(ex)); }
    } }, h("div", {}, h("h3", {}, "Сохраните свою работу"), h("p", { class: "hint" }, "Вы работаете как гость. Зарегистрируйтесь — проекты и прогоны останутся, лимиты вырастут, станут доступны API-ключи.")),
    h("label", { class: "field" }, "Почта", email), h("label", { class: "field" }, "Пароль", pass, h("span", { class: "hint" }, "Не короче 8 символов")), err,
    h("div", {}, h("button", { class: "btn primary", type: "submit" }, "Завершить регистрацию")));
  };
  const name = h("input", { placeholder: "Например: GitHub Actions", style: { maxWidth: "280px" } });
  page("account", head("Аккаунт и API"),
    h("div", { class: "stack" },
      S.user.is_guest ? upgrade() : h("div", { class: "card" }, h("h3", {}, S.user.email), h("div", { class: "hint" }, `Лимиты: ${S.user.limits.runs_per_day} прогонов в сутки, ${S.user.limits.projects} проектов.`)),
      S.user.is_guest ? null : teamsCard(teams),
      S.user.is_guest ? null : accountSecurity(),
      S.user.is_guest ? null : h("div", { class: "card stack" }, h("div", {}, h("h3", {}, "API-ключи"), h("p", { class: "hint" }, "Для скриптов и CI. Ключ даёт те же права, что и ваш аккаунт; секрет показывается один раз.")),
        out,
        keys.length ? h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Название"), h("th", {}, "Ключ"), h("th", {}, "Создан"), h("th", {}, "Использован"), h("th", {}, ""))),
          h("tbody", {}, keys.map((k) => h("tr", {}, h("td", {}, k.name), h("td", {}, h("code", {}, k.prefix + "…")), h("td", { class: "nowrap" }, when(k.created_at)), h("td", { class: "nowrap" }, when(k.last_used_at)),
            h("td", { class: "right" }, actionBtn("Отозвать", "sm danger", () => confirmDo(`Отозвать ключ «${k.name}»? Скрипты с ним перестанут работать.`, async () => { await api("/api-keys/" + k.id, { method: "DELETE" }); route(); }))))))))
          : h("div", { class: "muted small" }, "Ключей пока нет."),
        h("div", { class: "row" }, name, actionBtn("Создать ключ", "primary", async () => {
          try {
            const k = await api("/api-keys", { method: "POST", body: { name: name.value } });
            clear(out).append(h("div", { class: "note ok stack", style: { gap: "6px" } }, h("strong", {}, "Скопируйте ключ сейчас — больше он не будет показан."),
              h("div", { class: "row" }, h("code", { style: { wordBreak: "break-all" } }, k.key), h("button", { class: "btn sm", type: "button", onclick: () => copy(k.key) }, "Скопировать"))));
          } catch (e) { clear(out).append(errorNote(e)); }
        })), h("a", { href: "/v1/docs", target: "_blank", rel: "noopener", class: "small" }, "Справочник API ↗"))));
}

// --------------------------------------------------- пакет из своих документов
const b64 = (buf) => { let s = ""; const u = new Uint8Array(buf); for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };

async function viewExtract(eid) {
  if (eid) return viewExtraction(eid);
  const [opts, past] = await Promise.all([api("/extractions/options"), api("/extractions")]);
  const name = h("input", { placeholder: "Например: Регламенты отдела продаж" });
  const files = h("input", { type: "file", multiple: true, accept: ".txt,.md,.pdf,.docx,.csv,.json,.log,.rst" });
  const paste = h("textarea", { style: { minHeight: "140px", fontFamily: "var(--sans)" }, placeholder: "…или вставьте текст документов сюда" });
  let mode = "llm", source = opts.server_llm ? "server" : "anthropic";
  const key = h("input", { type: "password", autocomplete: "off", placeholder: "sk-ant-…" });
  const baseUrl = h("input", { type: "url", placeholder: "http://localhost:11434/v1" });
  const model = h("input", { placeholder: "qwen2.5:7b" });
  const llmBox = h("div"), err = h("div");
  const drawLlm = () => {
    clear(llmBox);
    if (mode !== "llm") return llmBox.append(h("div", { class: "note warn" }, "Без модели сервис распознаёт только явные формулировки: «входит в состав», «руководит», «расположен в», «принадлежит», «поставщик». Подходит для проверки и для закрытых контуров; для реальных документов лучше режим с моделью."));
    const srcs = [opts.server_llm ? ["server", `Модель сервиса: ${opts.server_model}` + (opts.server_llm_needs_plan ? " — на тарифе «Про»" : "")] : null, ["anthropic", "Claude — свой ключ Anthropic API"], ["openai", "OpenAI — свой ключ OpenAI API"], ["openai_compatible", "Своя модель: OpenAI-совместимый сервер (Ollama, vLLM…)"]].filter(Boolean);
    llmBox.append(h("div", { class: "stack" },
      h("label", { class: "field" }, "Какая модель читает документы",
        h("select", { onchange: (e) => { source = e.target.value; drawLlm(); } }, srcs.map(([v, t]) => h("option", { value: v, selected: v === source }, t)))),
      source === "anthropic" ? h("label", { class: "field" }, "Ключ Anthropic API", key,
        h("span", { class: "hint" }, `Используется только для этой задачи, хранится зашифрованным и удаляется после завершения. Модель: ${opts.default_claude_model}.`)) : null,
      source === "openai" ? h("div", { class: "grid cols-2" },
        h("label", { class: "field" }, "Ключ OpenAI API", key, h("span", { class: "hint" }, "Используется только для этой задачи, хранится зашифрованным и удаляется после завершения.")),
        h("label", { class: "field" }, "Название модели", model, h("span", { class: "hint" }, "Модель с поддержкой структурированного вывода (Responses API)"))) : null,
      source === "openai_compatible" ? h("div", { class: "grid cols-2" },
        h("label", { class: "field" }, "Адрес сервера модели", baseUrl, h("span", { class: "hint" }, "Адрес API, оканчивающийся на /v1")),
        h("label", { class: "field" }, "Название модели", model),
        h("label", { class: "field" }, "Ключ доступа", key, h("span", { class: "hint" }, "Необязательно — если сервер его требует"))) : null,
      source === "server" ? h("div", { class: "hint" }, "Документы будут отправлены модели, которую подключил владелец этого сервиса.") : null));
  };
  const modes = h("div", { class: "grid cols-2", role: "radiogroup", "aria-label": "Способ извлечения" });
  const drawModes = () => { clear(modes).append([["llm", "С языковой моделью", "Модель читает документы и находит сущности и связи. Рекомендуется."],
    ["rules", "Без модели", "Только явные шаблонные формулировки. Работает офлайн."]].map(([id, title, sub]) =>
    h("button", { class: "card pick", type: "button", role: "radio", "aria-checked": String(mode === id), onclick: () => { mode = id; drawModes(); drawLlm(); } }, h("strong", {}, title), h("div", { class: "small muted" }, sub)))); };
  drawModes(); drawLlm();
  const submit = actionBtn("Построить граф и собрать пакет", "primary lg", async () => {
    clear(err);
    try {
      const documents = [];
      for (const f of files.files) {
        if (/\.(pdf|docx)$/i.test(f.name)) documents.push({ name: f.name, data: b64(await f.arrayBuffer()) });
        else documents.push({ name: f.name, text: await f.text() });
      }
      if (paste.value.trim()) documents.push({ name: tr("вставленный текст"), text: paste.value });
      const body = { name: name.value, mode, documents };
      if (mode === "llm" && source !== "server") body.llm = { provider: source, api_key: key.value, base_url: baseUrl.value, model: model.value };
      const job = await api("/extractions", { method: "POST", body });
      go("#/extract/" + job.id);
    } catch (e) { clear(err).append(errorNote(e)); }
  });
  page("packs", head("Пакет из своих документов", [h("a", { href: "#/packs" }, "← Доменные пакеты")]),
    h("div", { class: "stack" },
      h("p", { class: "muted", style: { maxWidth: "52em" } }, "Загрузите свои документы — сервис извлечёт из них сущности и связи, построит граф знаний и сам составит вопросы на рассуждение: цепочки, иерархии, агрегацию, версии во времени. Эталонные ответы вычисляются по графу."),
      h("div", { class: "card stack" },
        h("label", { class: "field", style: { maxWidth: "460px" } }, "Название пакета", name),
        h("label", { class: "field" }, "Документы", files, h("span", { class: "hint" }, `PDF, DOCX и текстовые файлы; всего до ${Math.round(opts.max_chars / 1000)} тыс. символов.`)),
        paste),
      modes, llmBox, err,
      h("div", { class: "row" }, submit, h("span", { class: "hint" }, "После сборки вы увидите найденные связи и сможете поправить пакет до сохранения.")),
      past.length ? h("div", { class: "card pad0" }, h("h3", { style: { padding: "12px" } }, "Прошлые сборки"),
        h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Название"), h("th", {}, "Когда"), h("th", {}, "Статус"), h("th", { class: "num" }, "Связей"), h("th", { class: "num" }, "Кейсов"))),
          h("tbody", {}, past.map((e) => h("tr", { class: "click", tabindex: "0", onclick: () => go("#/extract/" + e.id), onkeydown: (ev) => ev.key === "Enter" && go("#/extract/" + e.id) },
            h("td", {}, e.name), h("td", { class: "nowrap" }, when(e.created_at)), h("td", {}, statusBadge(e.status)),
            h("td", { class: "num" }, e.stats ? e.stats.relations : "—"), h("td", { class: "num" }, e.stats ? e.stats.cases : "—"))))))) : null));
}

async function viewExtraction(eid) {
  const body = h("div");
  page("packs", head("Пакет из своих документов", [h("a", { href: "#/extract" }, "← Новая сборка")]), body);
  const tick = async () => {
    const e = await api("/extractions/" + eid);
    if (e.status === "queued" || e.status === "running") {
      clear(body).append(h("div", { class: "card stack" }, h("h2", {}, e.status === "queued" ? "Задача в очереди" : "Читаем документы и строим граф…"),
        h("div", { class: "progress", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": e.total || 1, "aria-valuenow": e.done }, h("i", { style: { width: (e.total ? (e.done / e.total) * 100 : 3) + "%" } })),
        h("div", { class: "muted" }, e.total ? `Обработано частей: ${e.done} из ${e.total}. Страница обновится сама.` : "Страница обновится сама.")));
      S.timer = setTimeout(() => tick().catch(() => {}), 1500);
      return;
    }
    if (e.status === "failed") {
      return clear(body).append(h("div", { class: "card empty" }, h("h2", {}, "Собрать пакет не удалось"), h("div", { class: "note err" }, e.error),
        h("div", { style: { marginTop: "12px" } }, h("a", { class: "btn primary", href: "#/extract" }, "Попробовать ещё раз"))));
    }
    const s = e.stats, total = s.cases || 1, out = h("div");
    const ta = h("textarea", { style: { minHeight: "320px" }, "aria-label": "Исходный текст пакета" }, e.source);
    clear(body).append(h("div", { class: "stack" },
      h("div", { class: "kpis" }, [["Фрагментов", s.passages], ["Сущностей", s.entities], ["Связей", s.relations], ["Видов связей", s.relation_types], ["Кейсов", s.cases]]
        .map(([l, v]) => h("div", { class: "kpi" }, h("div", { class: "l" }, l), h("div", { class: "v" }, String(v))))),
      s.coverage < 0.4 ? h("div", { class: "note warn" }, `Связи найдены только в ${pct(s.coverage)} фрагментов. ` + (s.mode === "rules" ? "Режим без модели видит лишь шаблонные формулировки — попробуйте режим с моделью." : "Остальные фрагменты останутся в корпусе как отвлекающие документы.")) : null,
      s.cases < 10 ? h("div", { class: "note small" }, "Кейсов немного: добавьте документов с цепочками связей, списками и датированными изменениями, чтобы набор стал представительнее.") : null,
      h("div", { class: "card" }, h("h3", { style: { marginBottom: "10px" } }, "Какие вопросы получились: доля кейсов по категориям"),
        bars(Object.entries(s.categories).map(([c, n]) => ({ label: catTitle(c), value: n / total, note: String(n), tip: `${catTitle(c)}: ${plural(n, "кейс", "кейса", "кейсов")}` })))),
      h("div", { class: "card stack" }, h("div", {}, h("h3", {}, "Проверьте пакет перед сохранением"),
        h("p", { class: "hint" }, "Ниже — граф и шаблоны вопросов в формате пакета. Удалите неверные связи в разделе graph.edges, поправьте формулировки в generators — и сохраните. Эталонные ответы пересчитаются по графу.")),
        ta, out,
        h("div", { class: "row" },
          actionBtn("Сохранить как пакет", "primary", async () => {
            try { const p = await api("/packs", { method: "POST", body: { source: ta.value } }); toast(`Пакет «${p.name}» загружен: ${p.cases} кейсов`); go("#/packs/" + p.id); }
            catch (ex) { clear(out).append(errorNote(ex)); }
          }),
          h("button", { class: "btn", type: "button", onclick: () => { const a = h("a", { href: URL.createObjectURL(new Blob([ta.value], { type: "text/yaml" })), download: `${e.name}.yaml` }); a.click(); } }, "↓ Скачать YAML")))));
  };
  await tick();
}

// --------------------------------------------- сброс пароля и подтверждение почты
function authCard(title, ...kids) { page(null, h("div", { class: "auth stack" }, h("h1", {}, title), ...kids)); }

function viewForgot() {
  const email = h("input", { type: "email", autocomplete: "email", required: true });
  const out = h("div");
  authCard("Сброс пароля", out, h("form", { class: "card stack", onsubmit: async (e) => {
    e.preventDefault();
    try {
      const r = await api("/auth/password/forgot", { method: "POST", body: { email: email.value } });
      clear(out).append(h("div", { class: "note " + (r.mail_enabled ? "ok" : "warn") }, r.mail_enabled
        ? "Если такой адрес зарегистрирован, мы отправили на него ссылку для сброса пароля. Она действует час."
        : "На этом сервере не настроена отправка почты. Попросите администратора задать вам новый пароль."));
    } catch (ex) { clear(out).append(errorNote(ex)); }
  } }, h("label", { class: "field" }, "Почта", email), h("button", { class: "btn primary", type: "submit" }, "Отправить ссылку")),
  h("a", { class: "small", href: "#/login" }, "← Ко входу"));
}

function viewReset(token) {
  const pass = h("input", { type: "password", autocomplete: "new-password", minlength: 8, required: true });
  const out = h("div");
  authCard("Новый пароль", out, h("form", { class: "card stack", onsubmit: async (e) => {
    e.preventDefault();
    try { await api("/auth/password/reset", { method: "POST", body: { token, password: pass.value } }); S.user = null; toast("Пароль изменён — войдите с новым паролем"); go("#/login"); }
    catch (ex) { clear(out).append(errorNote(ex)); }
  } }, h("label", { class: "field" }, "Новый пароль", pass, h("span", { class: "hint" }, "Не короче 8 символов")), h("button", { class: "btn primary", type: "submit" }, "Сохранить пароль")));
}

async function viewVerify(token) {
  try { await api("/auth/verify", { method: "POST", body: { token } }); if (S.user) S.user = await api("/auth/me"); authCard("Почта подтверждена", h("div", { class: "note ok" }, "✓ Спасибо! Адрес подтверждён."), h("a", { class: "btn primary", href: "#/" }, "К проектам")); }
  catch (e) { authCard("Не удалось подтвердить почту", errorNote(e), h("a", { class: "btn", href: "#/account" }, "Запросить новую ссылку")); }
}

/** Безопасность аккаунта: подтверждение почты, смена пароля, выход на всех устройствах, удаление. */
function accountSecurity() {
  const cur = h("input", { type: "password", autocomplete: "current-password", required: true }), next = h("input", { type: "password", autocomplete: "new-password", minlength: 8, required: true });
  const out = h("div"), verifyOut = h("div");
  return [
    !S.user.email_verified && (S.meta.mail_enabled || S.user.must_verify) ? h("div", { class: "note warn stack", style: { gap: "8px" } },
      h("div", {}, h("strong", {}, "Почта не подтверждена. "), S.user.must_verify ? "Без подтверждения нельзя подключать внешний RAG и использовать модель." : "Подтвердите адрес, чтобы можно было восстановить доступ."),
      verifyOut, h("div", {}, actionBtn("Отправить письмо ещё раз", "sm", async () => {
        try { const r = await api("/auth/verify/resend", { method: "POST" }); clear(verifyOut).append(h("div", { class: "small" }, r.sent ? "Письмо отправлено." : "На этом сервере не настроена отправка почты — обратитесь к администратору.")); }
        catch (e) { clear(verifyOut).append(errorNote(e)); }
      }))) : null,
    h("form", { class: "card stack", style: { maxWidth: "460px" }, onsubmit: async (e) => {
      e.preventDefault();
      try { await api("/auth/password/change", { method: "POST", body: { current: cur.value, password: next.value } }); cur.value = next.value = ""; clear(out); toast("Пароль изменён, другие устройства разлогинены"); }
      catch (ex) { clear(out).append(errorNote(ex)); }
    } }, h("h3", {}, "Смена пароля"), h("label", { class: "field" }, "Текущий пароль", cur), h("label", { class: "field" }, "Новый пароль", next, h("span", { class: "hint" }, "Не короче 8 символов")), out,
    h("div", {}, h("button", { class: "btn", type: "submit" }, "Изменить пароль"))),
    h("div", { class: "card row spread" }, h("div", {}, h("h3", {}, "Выйти на всех устройствах"), h("div", { class: "hint" }, "Закрывает все сессии, включая эту. API-ключи продолжат работать.")),
      actionBtn("Выйти везде", "", async () => { await api("/auth/logout-all", { method: "POST" }); S.user = null; location.href = "/"; })),
    h("div", { class: "card row spread" }, h("div", {}, h("h3", {}, "Удалить аккаунт"), h("div", { class: "hint" }, "Вместе со всеми проектами, прогонами, пакетами и ключами. Отменить нельзя.")),
      actionBtn("Удалить аккаунт", "danger", async () => {
        const password = prompt(tr("Чтобы удалить аккаунт со всеми данными, введите пароль:"));
        if (!password) return;
        try { await api("/auth/me", { method: "DELETE", body: { password } }); S.user = null; location.href = "/"; } catch (e) { toast(e.message); }
      }))];
}

// ---------------------------------------------------------- публичный отчёт
async function viewShared(token) {
  shell(null);
  try {
    const { run, results } = await api("/public/runs/" + encodeURIComponent(token));
    clear(main).append(h("div", { class: "pagehead" }, h("div", {}, h("div", { class: "crumbs" }, `Публичный отчёт · ${run.pack_name} · ${when(run.created_at)}`), h("h1", {}, run.target_name)),
      h("a", { class: "btn primary", href: "/" }, "Проверить свой RAG")), reportBody(run, results, { readonly: true }));
  } catch (e) { clear(main).append(h("div", { class: "card empty" }, h("h2", {}, "Отчёт недоступен"), h("p", {}, e.message), h("a", { class: "btn primary", href: "/" }, "На главную"))); }
}

// ------------------------------------------------------------------ роутер
async function route() {
  clearTimeout(S.timer);
  document.querySelectorAll(".drawer, .scrim").forEach((el) => el.remove());
  const [path] = (location.hash.replace(/^#\/?/, "") || "").split("?");
  const parts = path.split("/").filter(Boolean);
  try {
    if (parts[0] === "start") return await viewQuickStart();
    if (parts[0] === "forgot") return viewForgot();
    if (parts[0] === "reset" && parts[1]) return viewReset(parts[1]);
    if (parts[0] === "verify" && parts[1]) return await viewVerify(parts[1]);
    if (!S.user) {
      if (parts[0] !== "login") { if (location.hash && location.hash !== "#/") sessionStorage.setItem("aieval-next", location.hash); go("#/login"); if (parts[0] !== "login") return; }
      return viewLogin();
    }
    if (parts[0] === "login") return go("#/");
    if (!parts.length) return await viewProjects();
    if (parts[0] === "new") return await viewWizard(parts[1], parts[2]);
    if (parts[0] === "p") return await viewProject(parts[1], parts[2]);
    if (parts[0] === "r") return await viewRun(parts[1]);
    if (parts[0] === "cmp") return await viewCompare(parts[1], parts[2]);
    if (parts[0] === "packs") return parts[1] ? await viewPack(decodeURIComponent(parts[1])) : await viewPacks();
    if (parts[0] === "extract") return await viewExtract(parts[1]);
    if (parts[0] === "account") return await viewAccount();
    if (parts[0] === "billing") return await viewBilling();
    page(null, h("div", { class: "card empty" }, h("h2", {}, "Страница не найдена"), h("a", { class: "btn primary", href: "#/" }, "К проектам")));
  } catch (e) {
    if (e.status === 401) { S.user = null; sessionStorage.setItem("aieval-next", location.hash); go("#/login"); return viewLogin(); }
    page(null, h("div", { class: "card empty" }, h("h2", {}, e.status === 404 ? "Не найдено" : "Не получилось загрузить страницу"), errorNote(e),
      h("div", { class: "row", style: { justifyContent: "center", marginTop: "12px" } }, h("button", { class: "btn", type: "button", onclick: route }, "Повторить"), h("a", { class: "btn primary", href: "#/" }, "К проектам"))));
  }
}

(async function boot() {
  translateTree();
  try { S.meta = await api("/meta"); } catch (e) { clear(main).append(errorNote(e)); return; }
  if (location.pathname.startsWith("/share/")) return viewShared(location.pathname.split("/")[2]);
  try { S.user = await api("/auth/me"); } catch (e) { S.user = null; }
  window.addEventListener("hashchange", route);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  route();
})();
