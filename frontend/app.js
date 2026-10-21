/* AI Eval — фронтенд без сборки: нативный ES, fetch, простой роутинг по видам. */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const state = { view: 'landing', runId: null, pipeline: '', me: null };

/* ---------- Тема ---------- */
const THEME_KEY = 'aieval-theme';

function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  localStorage.setItem(THEME_KEY, t);
}
function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  const prefersLight = window.matchMedia('(prefers-color-scheme: light)').matches;
  applyTheme(saved || (prefersLight ? 'light' : 'dark'));
  $$('#theme-toggle, #theme-toggle-2, #theme-toggle-3').forEach(b =>
    b.addEventListener('click', () =>
      applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark')));
}

/* ---------- Виды ---------- */
function show(name) {
  state.view = name;
  const app = ['landing', 'login', 'app'].includes(name) ? name : 'app';
  $$('#landing, #login, #app').forEach(el => el.classList.add('hidden'));
  $('#' + app).classList.remove('hidden');
  if (app === 'app') {
    $$('[data-view]').forEach(v => v.classList.toggle('hidden', v.dataset.view !== name));
    $$('[data-nav]').forEach(b => b.classList.toggle('accent', b.dataset.nav === name));
    if (name === 'runs') loadRuns();
    if (name === 'users') loadUsers();
    if (name === 'new') window.loadNewRunForm && window.loadNewRunForm();
    if (name === 'suites') window.loadSuitesView && window.loadSuitesView();
    if (name === 'teams') window.loadTeamsView && window.loadTeamsView();
  }
}

/* ---------- Уведомления ---------- */
let toastTimer;
function toast(msg, kind = '') {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast show ' + kind;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 3200);
}

/* ---------- API ---------- */
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    ...opts,
  });
  if (res.status === 401 && state.view !== 'login') {
    state.me = null;
    show('login');
    throw new Error('Требуется вход');
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* пустой ответ */ }
  if (!res.ok) {
    const err = new Error((data && (data.detail || data.title)) || res.statusText);
    if (data && Array.isArray(data.problems)) err.problems = data.problems;
    throw err;
  }
  return data;
}

/* ---------- Анимации первой страницы ---------- */
function startTyping() {
  const words = ['по многоскачкам', 'на отрицании', 'на агрегации', 'во времени', 'и в причинности'];
  const el = $('#typed');
  let w = 0, i = 0, dir = 1;
  (function tick() {
    const word = words[w];
    el.textContent = word.slice(0, i);
    if (i === word.length) dir = -1;
    else if (i === 0) dir = 1;
    i += dir;
    if (i === 0) w = (w + 1) % words.length;
    setTimeout(tick, i === 0 || i === word.length ? 1200 : 70);
  })();
}

function countUp() {
  $$('.stat .num').forEach(el => {
    const target = +el.dataset.count;
    let cur = 0;
    const step = Math.max(1, Math.round(target / 18));
    const t = setInterval(() => {
      cur += step;
      if (cur >= target) { cur = target; clearInterval(t); }
      el.textContent = cur;
    }, 34);
  });
}

function initReveal() {
  const io = new IntersectionObserver(entries => {
    entries.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } });
  }, { threshold: 0.15 });
  $$('.reveal').forEach(el => io.observe(el));
}

const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/* ---------- Вход ---------- */
function initLogin() {
  $('#cta-open').addEventListener('click', async () => {
    if (state.me) return show('runs');
    try { state.me = await api('/v1/auth/me'); show('runs'); }
    catch (_) { show('login'); }
  });
  $('#to-landing').addEventListener('click', () => show('landing'));

  // Вход: POST /v1/auth/login {email, password} -> cookie сессии.
  $('#login-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const email = $('#email').value.trim();
    const password = $('#password').value;
    if (!email || !password) return toast('Введите почту и пароль', 'bad');
    $('#btn-login').disabled = true;
    try {
      await api('/v1/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) });
      $('#password').value = '';
      state.me = await api('/v1/auth/me');
      $('#whoami').textContent = `${state.me.email} · ${state.me.role}`;
      toast(`Вход выполнен: ${state.me.role}`, 'ok');
      show('runs');
      window.maybeStartTour && window.maybeStartTour();
    } catch (e) { toast(e.message, 'bad'); }
    finally { $('#btn-login').disabled = false; }
  });

  $('#btn-logout').addEventListener('click', async () => {
    await api('/v1/auth/logout', { method: 'POST' });
    state.me = null;
    show('login');
  });

  $$('[data-nav]').forEach(b => b.addEventListener('click', () => show(b.dataset.nav)));
}

/* ---------- Прогоны ---------- */
function fmtDate(s) { return s ? new Date(s).toLocaleString('ru-RU') : '—'; }

function pct(x) { return x == null ? '—' : Math.round(x * 100) + '%'; }

function statusBadge(status) {
  const map = {
    done: ['ok', 'готово'], running: ['warn', 'выполняется'],
    queued: ['accent', 'в очереди'], failed: ['bad', 'ошибка'],
  };
  const [cls, txt] = map[status] || ['', status];
  return `<span class="badge ${cls}">${txt}</span>`;
}

async function loadRuns() {
  const runs = await api('/v1/runs');
  const isAdmin = state.me && state.me.role === 'admin';
  $('#runs-scope').textContent = isAdmin ? 'Показаны все прогоны (админ)' : 'Показаны только ваши прогоны';
  $('#nav-users').classList.toggle('hidden', !isAdmin);

  $('#runs-body').innerHTML = runs.map(r => {
    const naive = r.summary && r.summary.pipelines && r.summary.pipelines.naive_rag;
    const kg = r.summary && r.summary.pipelines && r.summary.pipelines.kg_rag;
    const uplift = r.summary && r.summary.uplift_pass_rate;
    return `<tr class="clickable" data-run="${r.id}">
      <td>${r.suite_id} <span class="muted mono">${r.pipelines.join(', ')}</span></td>
      <td>${statusBadge(r.status)}</td>
      <td class="muted">${r.owner_email || '—'}</td>
      <td>naive ${pct(naive && naive.pass_rate)} → kg ${pct(kg && kg.pass_rate)}</td>
      <td>${uplift == null ? '—' : (uplift >= 0 ? '+' : '') + pct(uplift)}</td>
      <td class="muted">${fmtDate(r.created_at)}</td>
    </tr>`;
  }).join('');

  $('#runs-empty').classList.toggle('hidden', runs.length > 0);
  $$('#runs-body tr').forEach(tr => tr.addEventListener('click', () => openRun(tr.dataset.run)));
}

async function openRun(id) {
  state.runId = id;
  const run = await api('/v1/runs/' + id);
  $('#detail-id').textContent = id;

  const p = (run.summary || {}).pipelines || {};
  const naive = p.naive_rag || {};
  const kg = p.kg_rag || {};
  const boxes = [
    ['Статус', statusBadge(run.status)],
    ['Владелец', `<span class="muted">${run.owner_email || '—'}</span>`],
    ['naive pass', pct(naive.pass_rate)],
    ['kg pass', pct(kg.pass_rate)],
    ['uplift', run.summary && run.summary.uplift_pass_rate != null
        ? (run.summary.uplift_pass_rate >= 0 ? '+' : '') + pct(run.summary.uplift_pass_rate) : '—'],
    ['fact recall (kg)', pct(kg.mean_fact_recall)],
    ['p95 (kg)', (kg.latency_p95_ms != null ? kg.latency_p95_ms + ' мс' : '—')],
    ['Модель', `<span class="mono">${run.model}</span>`],
  ];
  $('#detail-kpi').innerHTML = boxes.map(([k, v]) =>
    `<div class="box"><div class="v">${v}</div><div class="k">${k}</div></div>`).join('');

  if (run.error) toast('Прогон завершился с ошибкой: ' + run.error, 'bad');

  $('#detail-pipeline').value = '';
  state.pipeline = '';
  loadResults();
  show('detail');
}

async function loadResults() {
  const rows = await api(`/v1/runs/${state.runId}/results?pipeline=${encodeURIComponent(state.pipeline)}`);
  const cases = {};
  rows.forEach(r => { (cases[r.case_number] = cases[r.case_number] || []).push(r); });

  $('#results-body').innerHTML = rows.map(r => {
    const recall = Math.round((r.fact_recall || 0) * 100);
    const cls = r.passed ? 'ok' : (recall > 0 ? '' : 'bad');
    return `<tr data-res="${r.id}">
      <td>${r.case_number}</td>
      <td class="muted">${r.pipeline}</td>
      <td class="muted">${r.repeat_idx}</td>
      <td><div class="bar"><i class="${cls}" style="width:${recall}%"></i></div><span class="muted">${recall}%</span></td>
      <td>${r.forbidden_hits ? `<span class="badge bad">${r.forbidden_hits}</span>` : '<span class="muted">0</span>'}</td>
      <td>${r.passed ? '<span class="badge ok">пройден</span>' : (r.error ? '<span class="badge bad">ошибка</span>' : '<span class="badge warn">не пройден</span>')}</td>
      <td class="muted">${r.latency_ms} мс</td>
      <td><button class="btn ghost" data-show="${r.id}">Ответ</button></td>
    </tr>`;
  }).join('');

  $$('#results-body [data-show]').forEach(b => b.addEventListener('click', async () => {
    const r = rows.find(x => x.id === b.dataset.show);
    if (!r) return;
    const detail = await api(`/v1/runs/${state.runId}/results/${r.id}`);
    const text = detail.answer || detail.error || '(пусто)';
    const title = `Кейс ${detail.case_number} · ${detail.pipeline}`;
    $('#result-title').textContent = title;
    $('#result-body').textContent = text;
    $('#result-graph').textContent = detail.graph_result ? JSON.stringify(detail.graph_result, null, 2) : '';
    $('#result-retrieved').textContent = detail.retrieved ? JSON.stringify(detail.retrieved) : '';
    $('#result-modal').classList.remove('hidden');
  }));

  // Если прогон ещё в работе — через 5 секунд подтянем результаты снова.
  const stillWorking = $('#detail-kpi').textContent.includes('в очереди') ||
                       $('#detail-kpi').textContent.includes('выполняется');
  if (stillWorking && !$('#results-body').dataset.polling) {
    $('#results-body').dataset.polling = '1';
    setTimeout(() => {
      delete $('#results-body').dataset.polling;
      if (state.view === 'detail') loadResults();
    }, 5000);
  }
}

async function loadUsers() {
  const users = await api('/v1/users');
  $('#users-body').innerHTML = users.map(u => `
    <tr><td>${u.email}</td>
    <td>${u.role === 'admin' ? '<span class="badge accent">admin</span>' : '<span class="badge">user</span>'}</td>
    <td class="muted">${fmtDate(u.created_at)}</td></tr>`).join('');
}

async function createRun() {
  const pipelinesChoice = $('#pipelines').value;
  const pipelines = pipelinesChoice === 'naive' ? ['naive_rag']
    : pipelinesChoice === 'kg' ? ['kg_rag'] : ['naive_rag', 'kg_rag'];
  const body = {
    tenant_id: $('#tenant').value,
    suite_id: $('#suite').value,
    pipelines,
    repeats: +$('#repeats').value || 1,
    model: $('#model').value,
    embed_model: $('#embed').value,
  };
  if (!body.tenant_id) return toast('Сначала создайте команду (раздел «Команды»)', 'bad');
  if (!body.suite_id) return toast('Выберите набор', 'bad');
  $('#btn-create').disabled = true;
  try {
    const res = await api('/v1/runs', { method: 'POST', body: JSON.stringify(body) });
    toast('Прогон добавлен в очередь', 'ok');
    openRun(res.id);
  } catch (e) { toast(e.message, 'bad'); }
  finally { $('#btn-create').disabled = false; }
}

/* ---------- Старт ---------- */
initTheme();
initLogin();
if (!reduceMotion) { startTyping(); countUp(); } else { $$('.stat .num').forEach(el => el.textContent = el.dataset.count); }
initReveal();

$('#btn-create').addEventListener('click', createRun);
$('#detail-pipeline').addEventListener('change', e => { state.pipeline = e.target.value; loadResults(); });
$('#result-close').addEventListener('click', () => $('#result-modal').classList.add('hidden'));
$('#result-modal').addEventListener('click', e => { if (e.target.id === 'result-modal') $('#result-modal').classList.add('hidden'); });

(async () => {
  window.initFeatures && window.initFeatures();
  try { state.me = await api('/v1/auth/me'); } catch (_) { state.me = null; }
  show(state.me ? 'runs' : 'landing');
  if (state.me) {
    $('#whoami').textContent = `${state.me.email} · ${state.me.role}`;
    window.maybeStartTour && window.maybeStartTour();
  } else $('#whoami').textContent = '';
})();
