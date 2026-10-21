/* AI Eval — команды, наборы кейсов, форма прогона и курс первого входа.
   Подключается после app.js и использует его функции: $, $$, api, toast, show, state, fmtDate. */
'use strict';

/* ---------- Общие помощники ---------- */
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

const ROLE_RU = { admin: 'админ', user: 'участник' };

/* ---------- Команды ---------- */
let myTeams = [];

async function refreshTeams() {
  myTeams = await api('/v1/tenants');
  return myTeams;
}

function fillTeamSelect(select, selectedId) {
  if (!myTeams.length) {
    select.innerHTML = '<option value="">нет команд: создайте в разделе «Команды»</option>';
    select.disabled = true;
    return;
  }
  select.disabled = false;
  select.innerHTML = myTeams.map(t =>
    `<option value="${esc(t.id)}">${esc(t.name)}</option>`).join('');
  if (selectedId && myTeams.some(t => t.id === selectedId)) select.value = selectedId;
}

async function loadTeamsView() {
  const teams = await refreshTeams();
  $('#teams-empty').classList.toggle('hidden', teams.length > 0);
  $('#teams-body').innerHTML = teams.map(t => `
    <tr class="clickable" data-team="${esc(t.id)}">
      <td>${esc(t.name)}</td>
      <td>${t.my_role === 'admin' ? '<span class="badge accent">админ</span>' : '<span class="badge">участник</span>'}</td>
      <td>${t.member_count}</td>
      <td><button class="btn ghost" data-open-team="${esc(t.id)}">Участники</button></td>
    </tr>`).join('');
  $$('#teams-body [data-open-team]').forEach(b =>
    b.addEventListener('click', () => openTeam(b.dataset.openTeam)));
}

async function openTeam(id) {
  const team = myTeams.find(t => t.id === id);
  if (!team) return;
  const members = await api(`/v1/tenants/${encodeURIComponent(id)}/members`);
  $('#team-title').textContent = `Участники: ${team.name}`;
  $('#members-body').innerHTML = members.map(m => `
    <tr><td>${esc(m.email)}</td>
    <td>${esc(ROLE_RU[m.role] || m.role)}</td>
    <td>${team.my_role === 'admin'
      ? `<button class="btn ghost" data-remove-member="${esc(m.email)}">Убрать</button>` : ''}</td></tr>`).join('');
  $('#member-form').classList.toggle('hidden', team.my_role !== 'admin');
  $('#team-card').classList.remove('hidden');
  $('#team-card').dataset.team = id;
  $$('#members-body [data-remove-member]').forEach(b => b.addEventListener('click', async () => {
    try {
      await api(`/v1/tenants/${encodeURIComponent(id)}/members/${encodeURIComponent(b.dataset.removeMember)}`, { method: 'DELETE' });
      toast('Участник удалён', 'ok');
      openTeam(id);
    } catch (e) { toast(e.message, 'bad'); }
  }));
}

async function createTeam() {
  const name = $('#team-name').value.trim();
  if (!name) return toast('Введите название команды', 'bad');
  try {
    await api('/v1/tenants', { method: 'POST', body: JSON.stringify({ name }) });
    $('#team-name').value = '';
    toast('Команда создана', 'ok');
    loadTeamsView();
  } catch (e) { toast(e.message, 'bad'); }
}

async function addMember() {
  const id = $('#team-card').dataset.team;
  const email = $('#member-email').value.trim();
  if (!id || !email) return toast('Укажите почту участника', 'bad');
  try {
    await api(`/v1/tenants/${encodeURIComponent(id)}/members`, {
      method: 'POST', body: JSON.stringify({ email, role: $('#member-role').value }),
    });
    $('#member-email').value = '';
    toast('Участник добавлен', 'ok');
    openTeam(id);
  } catch (e) { toast(e.message, 'bad'); }
}

/* ---------- Наборы ---------- */
let suitesCache = [];

async function refreshSuites(tenantId) {
  const q = tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : '';
  suitesCache = await api('/v1/suites' + q);
  return suitesCache;
}

const SOURCE_RU = { builtin: 'встроенный', custom: 'команды' };

async function loadSuitesView() {
  await refreshTeams();
  fillTeamSelect($('#suite-tenant'), $('#suite-tenant').value);
  const suites = await refreshSuites('');
  $('#suites-body').innerHTML = suites.map(s => `
    <tr>
      <td>${esc(s.name)}<div class="muted mono">${esc(s.id)}</div></td>
      <td>${s.case_count}</td>
      <td>${s.kg_ready ? '<span class="badge ok">да</span>' : '<span class="badge warn">нет</span>'}</td>
      <td>${esc(SOURCE_RU[s.source] || s.source)}</td>
      <td class="muted">${esc(s.owner_email || '—')}</td>
      <td class="muted">${s.created_at ? fmtDate(s.created_at) : '—'}</td>
      <td>${s.source === 'custom'
        ? `<button class="btn ghost" data-del-suite="${esc(s.id)}">Удалить</button>` : ''}</td>
    </tr>`).join('');
  $$('#suites-body [data-del-suite]').forEach(b => b.addEventListener('click', async () => {
    if (!confirm('Удалить набор? Прогоны, уже выполненные по нему, сохранятся.')) return;
    try {
      await api(`/v1/suites/${encodeURIComponent(b.dataset.delSuite)}`, { method: 'DELETE' });
      toast('Набор удалён', 'ok');
      loadSuitesView();
    } catch (e) { toast(e.message, 'bad'); }
  }));
}

function readSuiteFile(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(new Error('не удалось прочитать файл'));
    r.readAsText(file, 'utf-8');
  });
}

async function uploadSuite() {
  const tenantId = $('#suite-tenant').value;
  const name = $('#suite-name').value.trim();
  const file = $('#suite-file').files[0];
  let content = $('#suite-content').value;
  if (file) content = await readSuiteFile(file);
  const problems = $('#suite-problems');
  problems.classList.add('hidden');
  if (!tenantId) return toast('Выберите команду (или создайте её в разделе «Команды»)', 'bad');
  if (!name) return toast('Укажите название набора', 'bad');
  if (!content.trim()) return toast('Выберите файл или вставьте содержимое', 'bad');

  $('#btn-suite-upload').disabled = true;
  try {
    const suite = await api('/v1/suites', {
      method: 'POST', body: JSON.stringify({ tenant_id: tenantId, name, content }),
    });
    toast(`Набор «${suite.name}» загружен: ${suite.case_count} кейс(ов)`, 'ok');
    $('#suite-name').value = '';
    $('#suite-content').value = '';
    $('#suite-file').value = '';
    loadSuitesView();
  } catch (e) {
    if (e.problems && e.problems.length) {
      problems.textContent = 'Набор не прошёл проверку:\n• ' + e.problems.join('\n• ');
      problems.classList.remove('hidden');
    }
    toast(e.message, 'bad');
  } finally { $('#btn-suite-upload').disabled = false; }
}

/* ---------- Форма нового прогона ---------- */
async function loadNewRunForm() {
  await refreshTeams();
  const tenantSel = $('#tenant');
  const prev = tenantSel.value;
  fillTeamSelect(tenantSel, prev);
  await fillSuiteSelect();
}

async function fillSuiteSelect() {
  const tenantId = $('#tenant').value;
  const suiteSel = $('#suite');
  const hint = $('#suite-hint');
  if (!tenantId) {
    suiteSel.innerHTML = '';
    hint.textContent = 'Выберите команду.';
    return;
  }
  const suites = await refreshSuites(tenantId);
  const prev = suiteSel.value;
  suiteSel.innerHTML = suites.map(s => {
    const label = `${s.name} (${s.case_count} кейсов${s.source === 'custom' ? ', команды' : ''})`;
    return `<option value="${esc(s.id)}" data-kg="${s.kg_ready}">${esc(label)}</option>`;
  }).join('');
  if (prev && suites.some(s => s.id === prev)) suiteSel.value = prev;
  updateSuiteHint();
}

function updateSuiteHint() {
  const opt = $('#suite').selectedOptions[0];
  const hint = $('#suite-hint');
  if (!opt) { hint.textContent = ''; return; }
  const kgOk = opt.dataset.kg === 'true';
  const pipe = $('#pipelines');
  if (!kgOk && pipe.value !== 'naive') {
    hint.textContent = 'В наборе есть кейсы без kg_operation: kg_rag для них не запустится. Выберите «только naive_rag» или дополните набор.';
  } else {
    hint.textContent = '';
  }
}

/* ---------- Курс первого входа ---------- */
const TOUR_KEY = 'aieval-tour-done';

const TOUR_STEPS = [
  {
    title: 'Добро пожаловать в AI Eval',
    body: `<p>Сервис проверяет, насколько хорошо модель отвечает на вопросы по вашим документам.
    Сравниваются два способа: <b>naive RAG</b> (поиск похожих фрагментов текста) и
    <b>KG RAG</b> (ответ по графу связей между сущностями).</p>
    <p>Курс займёт минуту. Его можно пропустить и вернуться кнопкой «Курс» в меню.</p>`,
  },
  {
    title: 'Шаг 1. Команда',
    body: `<p>Прогоны и наборы принадлежат <b>команде</b>. Другие команды их не видят.</p>
    <p>Откройте раздел <b>«Команды»</b> и создайте свою, если её ещё нет. Или попросите администратора добавить вас в существующую.</p>`,
  },
  {
    title: 'Шаг 2. Набор кейсов',
    body: `<p><b>Кейс</b> — это один вопрос с документами и эталоном: какие факты обязаны быть в ответе и каких быть не должно.
    <b>Набор</b> — список таких кейсов.</p>
    <p>Во встроенном наборе есть примеры. Свой набор загрузите в разделе <b>«Наборы»</b>: скачайте шаблон,
    заполните его и загрузите файлом или вставьте текст. Ошибки покажем списком, и набор не сохранится, пока они не исправлены.</p>`,
  },
  {
    title: 'Шаг 3. Прогон',
    body: `<p>В разделе <b>«Новый прогон»</b> выберите команду, набор и пайплайны.
    Прогон встаёт в очередь, его выполняет воркер. Обычно это занимает несколько минут на кейс.</p>
    <p>Если в наборе нет <i>kg_operation</i>, выбирайте «только naive_rag».</p>`,
  },
  {
    title: 'Шаг 4. Результаты',
    body: `<p>В карточке прогона видно:</p>
    <ul>
      <li><b>Pass rate</b> — доля кейсов, где ответ содержит все обязательные факты и ни одного запрещённого;</li>
      <li><b>Fact Recall</b> — какая доля обязательных фактов найдена в ответе;</li>
      <li><b>Uplift</b> — насколько KG RAG лучше naive RAG по pass rate.</li>
    </ul>
    <p>Кнопка «Ответ» показывает, что модель ответила и какие документы использовала.</p>`,
  },
  {
    title: 'Готово',
    body: `<p>Подробное описание форматов и метрик — в документации (ссылка «Документация» в меню).</p>
    <p>Этот курс больше не появится. Открыть его снова можно кнопкой «Курс».</p>`,
  },
];

let tourIndex = 0;

function openTour(from = 0) {
  tourIndex = from;
  $('#tour').classList.remove('hidden');
  renderTour();
  $('#tour-next').focus();
}

function closeTour(markDone) {
  $('#tour').classList.add('hidden');
  if (markDone) localStorage.setItem(TOUR_KEY, '1');
}

function renderTour() {
  const step = TOUR_STEPS[tourIndex];
  $('#tour-progress').textContent = `Шаг ${tourIndex + 1} из ${TOUR_STEPS.length}`;
  $('#tour-title').textContent = step.title;
  $('#tour-body').innerHTML = step.body;
  $('#tour-prev').disabled = tourIndex === 0;
  $('#tour-next').textContent = tourIndex === TOUR_STEPS.length - 1 ? 'Завершить' : 'Далее';
}

function initTour() {
  $('#tour-next').addEventListener('click', () => {
    if (tourIndex === TOUR_STEPS.length - 1) return closeTour(true);
    tourIndex++;
    renderTour();
  });
  $('#tour-prev').addEventListener('click', () => { if (tourIndex > 0) { tourIndex--; renderTour(); } });
  $('#tour-skip').addEventListener('click', () => closeTour(true));
  $('#tour').addEventListener('keydown', e => { if (e.key === 'Escape') closeTour(true); });
  $('#btn-tour').addEventListener('click', () => openTour(0));
}

// Курс показываем один раз, после первого входа в приложение.
function maybeStartTour() {
  // ?tour=1 — явный запуск курса со страницы документации («Пройти обучение»).
  const forced = new URLSearchParams(location.search).get('tour') === '1';
  if (forced) { history.replaceState(null, '', '/'); return openTour(0); }
  if (!localStorage.getItem(TOUR_KEY)) openTour(0);
}

/* ---------- Инициализация ---------- */
function initFeatures() {
  initTour();

  $('#btn-team-create').addEventListener('click', createTeam);
  $('#btn-member-add').addEventListener('click', addMember);
  $('#btn-suite-upload').addEventListener('click', uploadSuite);
  $('#suite-file').addEventListener('change', async e => {
    const f = e.target.files[0];
    if (f) $('#suite-content').value = await readSuiteFile(f);
  });
  $('#tenant').addEventListener('change', fillSuiteSelect);
  $('#suite').addEventListener('change', updateSuiteHint);
  $('#pipelines').addEventListener('change', updateSuiteHint);
}

window.loadNewRunForm = loadNewRunForm;
window.loadSuitesView = loadSuitesView;
window.loadTeamsView = loadTeamsView;
window.maybeStartTour = maybeStartTour;
window.initFeatures = initFeatures;

// features.js подключается после app.js, поэтому инициализируем себя сами, когда DOM готов.
// Раньше app.js вызывал initFeatures до загрузки этого файла, и ни один обработчик не привязывался.
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initFeatures);
else initFeatures();
