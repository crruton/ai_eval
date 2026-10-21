/* AI Eval — страница документации (вид GitBook).
   Источник: /content/SUMMARY.md — оглавление; страницы — .md из arch_docs, отдаются web-службой по /content/.
   Маршрут в адресе: #/путь/к/файлу.md. Markdown рендерится здесь же, без внешних библиотек. */
'use strict';

const CONTENT = '/content/';
const THEME_KEY = 'aieval-theme';

const $ = (s) => document.querySelector(s);

/* ---------- Тема ---------- */
(function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  document.documentElement.dataset.theme = saved || 'dark';
  $('#docs-theme').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem(THEME_KEY, next);
  });
})();

/* ---------- Пути ---------- */
// Возвращает null, если путь выходит за пределы arch_docs (ссылка на код репозитория).
function resolvePath(base, href) {
  // base — путь текущей страницы (например user-guide/README.md), href — относительная ссылка.
  const dir = base.includes('/') ? base.slice(0, base.lastIndexOf('/') + 1) : '';
  const parts = (dir + href).split('/');
  const out = [];
  for (const p of parts) {
    if (p === '' || p === '.') continue;
    if (p === '..') { if (out.length === 0) return null; out.pop(); }
    else out.push(p);
  }
  return out.join('/');
}

/* ---------- Оглавление из SUMMARY.md ---------- */
function parseSummary(md) {
  const sections = [];
  let current = { title: '', items: [] };
  sections.push(current);
  for (const raw of md.split('\n')) {
    const line = raw.trim();
    const h = line.match(/^##\s+(.+)$/);
    if (h) { current = { title: h[1], items: [] }; sections.push(current); continue; }
    const m = line.match(/^[*-]\s+\[([^\]]+)\]\(([^)]+)\)/);
    if (m) current.items.push({ title: m[1], path: resolvePath('', m[2]) });
  }
  return sections.filter(s => s.items.length > 0);
}

let NAV = [];
let FLAT = [];

/* ---------- Markdown ---------- */
function escapeHtml(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function slugify(text) {
  return text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '') || 'section';
}

function inline(text, page) {
  // text уже экранирован. Порядок важен: сначала код, чтобы не трогать его содержимое.
  const codes = [];
  let s = text.replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
    const raw = href.replace(/&amp;/g, '&');
    let target = raw;
    if (!/^(https?:|mailto:|#)/.test(raw)) {
      const [file, anchor] = raw.split('#');
      if (file && file.endsWith('.md')) {
        const resolved = resolvePath(page, file);
        if (resolved === null) return `<span class="docs-ext" title="Файл вне руководства">${label}</span>`;
        target = '#/' + resolved + (anchor ? '#' + anchor : '');
      }
    }
    const ext = /^https?:/.test(target) ? ' target="_blank" rel="noopener"' : '';
    return `<a href="${target}"${ext}>${label}</a>`;
  });
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>');
  s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[+i]}</code>`);
  return s;
}

function splitRow(line) {
  let l = line.trim();
  if (l.startsWith('|')) l = l.slice(1);
  if (l.endsWith('|')) l = l.slice(0, -1);
  return l.split('|').map(c => c.trim());
}

function renderList(lines, start, page, ordered) {
  // Вложенность определяется отступом (2 пробела = уровень).
  const items = [];
  let i = start;
  const baseIndent = lines[i].match(/^\s*/)[0].length;
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; break; }
    const ind = l.match(/^\s*/)[0].length;
    const m = l.match(/^\s*([-*]|\d+\.)\s+(.*)$/);
    if (ind < baseIndent || !m) break;
    if (ind > baseIndent) { // продолжение вложенного списка уже обработано в предыдущем элементе
      i++; continue;
    }
    const item = { text: m[2], children: '' };
    i++;
    // Продолжение текста пункта (строки с большим отступом без маркера).
    while (i < lines.length && lines[i].trim() && !/^\s*([-*]|\d+\.)\s+/.test(lines[i]) && lines[i].match(/^\s*/)[0].length > baseIndent) {
      item.text += ' ' + lines[i].trim(); i++;
    }
    // Вложенный список.
    if (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i]) && lines[i].match(/^\s*/)[0].length > baseIndent) {
      const nestedOrdered = /^\s*\d+\./.test(lines[i]);
      const r = renderList(lines, i, page, nestedOrdered);
      item.children = r.html;
      i = r.next;
    }
    items.push(item);
  }
  const tag = ordered ? 'ol' : 'ul';
  const html = `<${tag}>` + items.map(it => `<li>${inline(escapeHtml(it.text), page)}${it.children}</li>`).join('') + `</${tag}>`;
  return { html, next: i };
}

function renderMarkdown(md, page) {
  const lines = md.replace(/\r\n/g, '\n').split('\n');
  const out = [];
  const headings = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Блок кода
    const fence = line.match(/^```\s*([\w-]*)/);
    if (fence) {
      const buf = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++;
      const lang = fence[1] ? `<div class="code-lang">${escapeHtml(fence[1])}</div>` : '';
      out.push(`${lang}<pre><code>${escapeHtml(buf.join('\n'))}</code></pre>`);
      continue;
    }

    // Заголовок
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      const level = h[1].length;
      const text = h[2].trim();
      const id = slugify(text.replace(/[`*_]/g, ''));
      const tag = level === 1 ? 'h1' : level === 2 ? 'h2' : level === 3 ? 'h3' : 'h4';
      if (level === 2 || level === 3) headings.push({ id, text, level });
      out.push(`<${tag} id="${id}">${inline(escapeHtml(text), page)}<a class="anchor" href="#${id}">#</a></${tag}>`);
      i++;
      continue;
    }

    // Таблица
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const head = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(splitRow(lines[i])); i++; }
      const th = head.map(c => `<th>${inline(escapeHtml(c), page)}</th>`).join('');
      const tb = rows.map(r => `<tr>${r.map(c => `<td>${inline(escapeHtml(c), page)}</td>`).join('')}</tr>`).join('');
      out.push(`<table><thead><tr>${th}</tr></thead><tbody>${tb}</tbody></table>`);
      continue;
    }

    // Цитата и подсказки GitBook: > [!NOTE], > [!WARNING], > [!DANGER]
    if (/^>/.test(line)) {
      const buf = [];
      while (i < lines.length && /^>/.test(lines[i])) { buf.push(lines[i].replace(/^>\s?/, '')); i++; }
      let cls = '';
      const first = buf[0] || '';
      const cm = first.match(/^\[!(NOTE|TIP|WARNING|DANGER|IMPORTANT)\]\s*$/i);
      if (cm) {
        const kind = cm[1].toUpperCase();
        if (kind === 'WARNING') cls = ' callout-warning';
        if (kind === 'DANGER') cls = ' callout-danger';
        buf.shift();
      }
      const inner = renderMarkdown(buf.join('\n'), page).html;
      out.push(`<blockquote class="${cls.trim()}">${inner}</blockquote>`);
      continue;
    }

    // Список
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const r = renderList(lines, i, page, ordered);
      out.push(r.html);
      i = r.next;
      continue;
    }

    // Разделитель
    if (/^\s*(---|\*\*\*|___)\s*$/.test(line)) { out.push('<hr>'); i++; continue; }

    // Пустая строка
    if (!line.trim()) { i++; continue; }

    // Абзац: собираем строки до пустой строки или начала другого блока.
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|```|>|\s*([-*]|\d+\.)\s+|\s*\|)/.test(lines[i])) {
      para.push(lines[i].trim()); i++;
    }
    if (para.length === 0) { para.push(lines[i].trim()); i++; }
    out.push(`<p>${inline(escapeHtml(para.join(' ')), page)}</p>`);
  }
  return { html: out.join('\n'), headings };
}

/* ---------- Отрисовка страницы ---------- */
const cache = new Map();

async function loadPage(path) {
  if (cache.has(path)) return cache.get(path);
  const res = await fetch(CONTENT + path, { cache: 'no-cache' });
  if (!res.ok) throw new Error(res.status === 404 ? 'Страница не найдена' : 'Ошибка загрузки: ' + res.status);
  const text = await res.text();
  cache.set(path, text);
  return text;
}

function pageTitle(md, fallback) {
  const m = md.match(/^#\s+(.+)$/m);
  return m ? m[1].trim() : fallback;
}

function renderNav(active) {
  $('#docs-nav').innerHTML = NAV.map(sec => `
    <div class="docs-nav-section">
      ${sec.title ? `<div class="docs-nav-heading">${escapeHtml(sec.title)}</div>` : ''}
      ${sec.items.map(it => `<a href="#/${it.path}" class="${it.path === active ? 'active' : ''}">${escapeHtml(it.title)}</a>`).join('')}
    </div>`).join('');
}

function renderPager(active) {
  const idx = FLAT.findIndex(f => f.path === active);
  const prev = FLAT[idx - 1];
  const next = FLAT[idx + 1];
  $('#docs-pager').innerHTML =
    (prev ? `<a href="#/${prev.path}"><div class="dir">← Назад</div>${escapeHtml(prev.title)}</a>` : '<span></span>') +
    (next ? `<a class="next" href="#/${next.path}"><div class="dir">Далее →</div>${escapeHtml(next.title)}</a>` : '<span></span>');
}

async function showPage(path) {
  if (!path) path = FLAT.length ? FLAT[0].path : 'README.md';
  const article = $('#docs-article');
  article.innerHTML = '<p class="muted">Загрузка…</p>';
  try {
    const md = await loadPage(path);
    const { html, headings } = renderMarkdown(md, path);
    article.innerHTML = html;
    const title = pageTitle(md, path);
    document.title = title + ' — Руководство AI Eval';
    const entry = FLAT.find(f => f.path === path);
    $('#docs-crumbs').textContent = entry ? (entry.section || 'Руководство') : 'Руководство';
    $('#docs-toc').innerHTML = headings.map(h =>
      `<a href="#${h.id}" class="${h.level === 3 ? 'h3' : ''}">${escapeHtml(h.text)}</a>`).join('');
    renderNav(path);
    renderPager(path);
    window.scrollTo({ top: 0 });
  } catch (e) {
    article.innerHTML = `<h1>Страница недоступна</h1><p>${escapeHtml(e.message)}</p><p><a href="#/">К началу руководства</a></p>`;
    $('#docs-toc').innerHTML = '';
  }
}

function currentPath() {
  const h = location.hash.replace(/^#\/?/, '');
  // Якорь внутри страницы: #/file.md#section
  return h.split('#')[0] || '';
}

function scrollToAnchor() {
  const m = location.hash.match(/#\/[^#]*#(.+)$/);
  if (m) {
    const el = document.getElementById(m[1]);
    if (el) el.scrollIntoView({ block: 'start' });
  }
}

window.addEventListener('hashchange', async () => {
  const p = currentPath();
  const prevPath = document.body.dataset.page;
  if (p !== prevPath) { document.body.dataset.page = p; await showPage(p || FLAT[0].path); }
  scrollToAnchor();
});

/* ---------- Поиск ---------- */
let searchIndex = null;

async function buildIndex() {
  if (searchIndex) return searchIndex;
  const entries = [];
  for (const f of FLAT) {
    try {
      const md = await loadPage(f.path);
      entries.push({ path: f.path, title: pageTitle(md, f.title), text: md.replace(/[#*`>|\[\]()]/g, ' ') });
    } catch (_) { /* пропускаем недоступные */ }
  }
  searchIndex = entries;
  return entries;
}

function snippet(text, q) {
  const i = text.toLowerCase().indexOf(q.toLowerCase());
  if (i < 0) return '';
  const from = Math.max(0, i - 50);
  return (from > 0 ? '…' : '') + text.slice(from, i + q.length + 70).replace(/\s+/g, ' ') + '…';
}

let searchTimer;
function initSearch() {
  const input = $('#docs-search');
  const box = $('#docs-search-results');
  const hide = () => box.classList.add('hidden');
  input.addEventListener('input', () => {
    clearTimeout(searchTimer);
    const q = input.value.trim();
    if (q.length < 2) return hide();
    searchTimer = setTimeout(async () => {
      const idx = await buildIndex();
      const low = q.toLowerCase();
      const hits = idx.filter(e => e.title.toLowerCase().includes(low) || e.text.toLowerCase().includes(low)).slice(0, 12);
      box.innerHTML = hits.length
        ? hits.map(h => `<a href="#/${h.path}"><div class="sr-title">${escapeHtml(h.title)}</div><div class="sr-snip">${escapeHtml(snippet(h.text, q))}</div></a>`).join('')
        : '<div class="sr-empty">Ничего не найдено</div>';
      box.classList.remove('hidden');
    }, 180);
  });
  input.addEventListener('keydown', e => { if (e.key === 'Escape') { input.value = ''; hide(); input.blur(); } });
  box.addEventListener('click', e => { if (e.target.closest('a')) { hide(); input.value = ''; } });
  document.addEventListener('click', e => { if (!e.target.closest('.docs-search')) hide(); });
}

/* ---------- Старт ---------- */
(async function start() {
  initSearch();
  try {
    const res = await fetch(CONTENT + 'SUMMARY.md', { cache: 'no-cache' });
    if (!res.ok) throw new Error('нет SUMMARY.md: ' + res.status);
    NAV = parseSummary(await res.text());
    NAV.forEach(sec => sec.items.forEach(it => FLAT.push({ ...it, section: sec.title })));
  } catch (e) {
    $('#docs-article').innerHTML = `<h1>Документация недоступна</h1><p>${escapeHtml(e.message)}</p>`;
    return;
  }
  document.body.dataset.page = currentPath();
  await showPage(currentPath());
  scrollToAnchor();
})();
