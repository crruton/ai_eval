// Сквозные сценарии в браузере на русском интерфейсе. Запуск: BASE_URL=http://localhost:8080 node tests/e2e/walk.js [каталог для скриншотов]
const { chromium } = require('playwright');
const B = process.env.BASE_URL || 'http://localhost:8765', OUT = process.argv[2] || 'e2e-shots';
require('fs').mkdirSync(OUT, { recursive: true });
let failed = 0;
(async () => {
  const browser = await chromium.launch({ args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests'] });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: 'block', locale: 'ru-RU' });
  const page = await ctx.newPage();
  const errs = [];
  page.on('console', m => m.type() === 'error' && errs.push('console: ' + m.text()));
  page.on('pageerror', e => errs.push('pageerror: ' + e.message));
  page.on('response', r => r.status() >= 400 && !r.url().includes('/auth/me') && errs.push(r.status() + ' ' + r.url()));
  const shot = (n) => page.screenshot({ path: `${OUT}/${n}.png`, fullPage: true });
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { failed++; console.log('FAIL', name, e.message.split('\n').slice(0, 3).join(' | ')); await shot('fail-' + name.replace(/\W+/g, '-')); } };

  await step('landing', async () => { await page.goto(B + '/'); await page.waitForSelector('#caps .card'); await shot('01-landing'); });
  await step('help page', async () => {
    await page.goto(B + '/help'); await page.waitForSelector('#doc h2'); await page.waitForSelector('#toc a');
    if ((await page.locator('#doc table').count()) < 5) throw new Error('в справке не отрисовались таблицы');
    await shot('00-help'); await page.goto(B + '/');
  });
  await step('quick start → report', async () => {
    await page.click('text=Попробовать без регистрации');
    await page.waitForSelector('.kpi.hero', { timeout: 20000 }); await shot('02-report');
  });
  await step('case drawer', async () => {
    await page.selectOption('select[aria-label="Итог"]', 'fail');
    await page.click('tbody tr.click >> nth=0'); await page.waitForSelector('.drawer svg.graph'); await shot('03-case');
    await page.keyboard.press('Escape'); await page.waitForSelector('.drawer', { state: 'detached' });
  });
  await step('share panel', async () => {
    await page.click('button:has-text("Поделиться")'); await page.click('text=Открыть доступ по ссылке');
    await page.waitForSelector('input[aria-label="Ссылка"]');
    global.shareUrl = await page.inputValue('input[aria-label="Ссылка"]');
  });
  await step('wizard', async () => {
    await page.goto(B + '/app#/new'); await page.waitForSelector('[role=radio]');
    await page.click('[role=radio]:has-text("Industrial")'); await shot('04-wizard-1');
    await page.click('text=Далее →'); await page.waitForSelector('text=Какие графовые способности проверять');
    await page.locator('label:has-text("Центральность") input[type=checkbox]').uncheck();
    await page.waitForSelector('text=Будет кейсов: 30'); await shot('05-wizard-2');
    await page.click('text=Сохранить настройки'); await page.waitForSelector('text=Мой RAG по HTTP');
    await page.fill('input[type=url]', 'http://127.0.0.1:1/ask'); await page.click('text=Проверить подключение');
    await page.waitForSelector('.note.err'); await shot('06-wizard-3');
    await page.click('[role=radio]:has-text("эталонный граф")'); await page.click('text=Сохранить подключение');
    await page.waitForSelector('text=Всё готово к запуску'); await shot('07-wizard-4');
    await page.click('text=Запустить прогон'); await page.waitForSelector('.kpi.hero', { timeout: 20000 }); await shot('08-report-graph');
  });
  let pid;
  await step('project tabs', async () => {
    await page.click('.crumbs a >> nth=1'); await page.waitForSelector('text=История прогонов');
    pid = page.url().match(/#\/p\/(\w+)/)[1]; await shot('09-project-runs');
    for (const [tab, sel] of [['suite', 'svg.graph'], ['targets', 'text=Добавить подключение'], ['settings', 'text=Расширение пакета'], ['integrate', 'text=Проверка в CI'], ['history', 'text=Журнал действий']]) {
      await page.goto(`${B}/app#/p/${pid}/${tab}`); await page.waitForSelector(sel); await shot('10-project-' + tab);
    }
  });
  await step('extension adds a case', async () => {
    await page.goto(`${B}/app#/p/${pid}/settings`); await page.waitForSelector('text=Расширение пакета');
    await page.fill('textarea >> nth=1', 'Насос Н-30; MAINTAINED_BY; Бригада РМЦ-9\nБригада РМЦ-9; LED_BY; Мастер Белов');
    await page.waitForSelector('text=+1 из расширения'); await page.click('text=Сохранить настройки'); await page.waitForSelector('.toast');
    await page.fill('textarea >> nth=1', 'a; НЕТ_ТАКОЙ; b'); await page.waitForSelector('.note.err li'); await shot('11-extension-error');
  });
  await step('second run + compare', async () => {
    await page.goto(`${B}/app#/p/${pid}/targets`); await page.waitForSelector('text=Добавить подключение');
    await page.click('button:has-text("+ Добавить подключение")'); await page.click('[role=radio]:has-text("наивный RAG")'); await page.click('text=Сохранить подключение');
    await page.waitForSelector('h3:has-text("Демо: наивный RAG")');
    await page.goto(`${B}/app#/p/${pid}/runs`); await page.waitForSelector('text=История прогонов');
    await page.selectOption('select[aria-label="Подключение"]', { index: 1 }); await page.click('button:has-text("Запустить")');
    await page.waitForSelector('.kpi.hero', { timeout: 20000 });
    await page.goto(`${B}/app#/p/${pid}/runs`); await page.waitForSelector('text=История прогонов');
    await page.locator('tbody input[type=checkbox]').nth(0).check(); await page.locator('tbody input[type=checkbox]').nth(1).check();
    await page.click('text=Сравнить выбранные'); await page.waitForSelector('text=Починилось в B'); await shot('12-compare');
  });
  await step('repeats show stability', async () => {
    await page.goto(`${B}/app#/p/${pid}/runs`); await page.waitForSelector('text=История прогонов');
    await page.selectOption('select[aria-label="Повторы"]', '3'); await page.click('button:has-text("Запустить")');
    await page.waitForSelector('.kpi:has-text("Стабильность")', { timeout: 30000 }); await shot('22-repeats');
    await page.click('tbody tr.click >> nth=0'); await page.waitForSelector('.drawer h3:has-text("Попытки")'); await page.keyboard.press('Escape');
  });
  await step('packs', async () => {
    await page.goto(B + '/app#/packs'); await page.waitForSelector('text=Загрузить собственный пакет'); await shot('13-packs');
    await page.click('a.card:has-text("Legal Tech")'); await page.waitForSelector('svg.graph'); await shot('14-pack-legal');
    await page.goto(B + '/app#/packs'); await page.waitForSelector('textarea');
    const tpl = await (await page.request.get(B + '/v1/packs/template')).text();
    await page.fill('textarea', tpl.replace('    kind: set_difference', '    kind: nope')); await page.click('text=Проверить и загрузить'); await page.waitForSelector('.note.err li');
    await page.fill('textarea', tpl); await page.click('text=Проверить и загрузить'); await page.waitForSelector('h1:has-text("Мой домен")');
  });
  await step('documents → graph → pack → run', async () => {
    await page.goto(B + '/app#/packs'); await page.click('text=Собрать пакет из своих документов'); await page.waitForSelector('text=Какая модель читает документы');
    await page.click('[role=radio]:has-text("Без модели")'); await page.waitForSelector('.note.warn');
    await page.fill('input[placeholder*="Регламенты"]', 'Мой завод');
    await page.fill('textarea', "Насос Н-7 входит в состав Блок Б-2. Блок Б-2 входит в состав Установка У-1. Установка У-1 расположена в городе Тобольск.\n\nМастер Орлов руководит Блок Б-2.");
    await page.click('text=Построить граф и собрать пакет'); await page.waitForSelector('text=Проверьте пакет перед сохранением', { timeout: 20000 }); await shot('20-extraction');
    await page.click('text=Сохранить как пакет'); await page.waitForSelector('h1:has-text("Мой завод")'); await page.waitForSelector('svg.graph'); await shot('21-extracted-pack');
    await page.click('text=Создать проект'); await page.click('[role=radio]:has-text("Мой завод")'); await page.click('text=Далее →');
    await page.click('text=Пропустить →'); await page.click('[role=radio]:has-text("эталонный граф")'); await page.click('text=Сохранить подключение');
    await page.click('text=Запустить прогон'); await page.waitForSelector('.kpi.hero', { timeout: 20000 });
    if (!(await page.textContent('.kpi.hero .v')).startsWith('100')) throw new Error('эталонный пайплайн не набрал 100 на извлечённом пакете');
  });
  await step('account upgrade + api key', async () => {
    await page.goto(B + '/app#/account'); await page.waitForSelector('text=Сохраните свою работу');
    await page.fill('input[type=email]', `u${Date.now()}@example.com`); await page.fill('input[type=password]', 'password123');
    await page.click('text=Завершить регистрацию'); await page.waitForSelector('text=API-ключи');
    await page.fill('input[placeholder*="GitHub"]', 'CI'); await page.click('text=Создать ключ'); await page.waitForSelector('code:has-text("ak_")'); await shot('15-account');
  });
  await step('teams: create and share a project', async () => {
    await page.goto(B + '/app#/account'); await page.waitForSelector('h3:has-text("Команды")');
    await page.fill('input[placeholder*="Платформа RAG"]', 'Команда качества'); await page.click('text=Создать команду'); await page.waitForSelector('strong:has-text("Команда качества")');
    await page.fill('input[placeholder="почта коллеги"]', 'nobody@example.com'); await page.click('text=Добавить участника'); await page.waitForSelector('.badge:has-text("приглашён")');
    await page.goto(`${B}/app#/p/${pid}/settings`); await page.waitForSelector('h3:has-text("Доступ к проекту")');
    await page.selectOption('select[aria-label="Доступ к проекту"]', { index: 1 }); await page.click('text=Применить'); await page.waitForSelector('.toast');
    await page.goto(B + '/app#/'); await page.waitForSelector('.badge:has-text("Команда качества")'); await shot('23-team-project');
  });
  await step('account security + password reset pages', async () => {
    await page.goto(B + '/app#/account'); await page.waitForSelector('text=Смена пароля');
    await page.fill('input[autocomplete="current-password"]', 'wrong-password'); await page.fill('input[autocomplete="new-password"]', 'new-password-1');
    await page.click('text=Изменить пароль'); await page.waitForSelector('.note.err');
    await page.fill('input[autocomplete="current-password"]', 'password123'); await page.click('text=Изменить пароль'); await page.waitForSelector('.toast');
    const anon = await (await browser.newContext({ serviceWorkers: 'block', locale: 'ru-RU' })).newPage();
    await anon.goto(B + '/app#/login'); await anon.waitForSelector('form'); await anon.click('text=Уже есть аккаунт? Войти'); await anon.click('text=Забыли пароль?'); await anon.waitForSelector('h1:has-text("Сброс пароля")');
    await anon.fill('input[type=email]', 'nobody@example.com'); await anon.click('text=Отправить ссылку'); await anon.waitForSelector('.note', { timeout: 8000 }).catch(async (e) => { await anon.screenshot({ path: OUT + '/fail-forgot.png' }); throw e; });
    await anon.goto(B + '/app#/reset/bad-token'); await anon.waitForSelector('h1:has-text("Новый пароль")'); await anon.fill('input[type=password]', 'new-password-2'); await anon.click('text=Сохранить пароль'); await anon.waitForSelector('.note.err');
    await anon.goto(B + '/app#/verify/bad-token'); await anon.waitForSelector('text=Не удалось подтвердить почту');
  });
  await step('dark + mobile report', async () => {
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto(B + '/app#/'); await page.waitForSelector('a.card'); await page.click('button[aria-label="Переключить тему"]');
    await page.click('a.card >> nth=0'); await page.waitForSelector('text=История прогонов'); await page.click('tbody tr.click >> nth=0');
    await page.waitForSelector('.kpi.hero'); await shot('16-mobile-dark-report');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (overflow > 1) throw new Error('горизонтальная прокрутка страницы: ' + overflow + 'px');
    await page.click('tbody tr.click >> nth=0'); await page.waitForSelector('.drawer svg.graph'); await shot('17-mobile-dark-case');
    await page.setViewportSize({ width: 1280, height: 900 });
  });
  await step('public share page (no session)', async () => {
    const anon = await (await browser.newContext({ serviceWorkers: 'block', locale: 'ru-RU' })).newPage();
    anon.on('pageerror', e => errs.push('share pageerror: ' + e.message));
    await anon.goto(global.shareUrl); await anon.waitForSelector('.kpi.hero'); await anon.screenshot({ path: `${OUT}/18-share.png`, fullPage: true });
    await anon.goto(B + '/share/' + 'x'.repeat(24)); await anon.waitForSelector('text=Отчёт недоступен');
  });
  await step('embed widgets on a foreign page', async () => {
    const token = global.shareUrl.split('/').pop();
    const host = await (await browser.newContext({ serviceWorkers: 'block', locale: 'ru-RU' })).newPage();
    host.on('pageerror', e => errs.push('embed pageerror: ' + e.message));
    host.on('console', m => m.type() === 'error' && errs.push('embed console: ' + m.text()));
    await host.route('' + B.replace('localhost', '127.0.0.1') + '/host-test', r => r.fulfill({ contentType: 'text/html', body:
      `<body style="font-family:sans-serif;max-width:560px;margin:30px auto"><h2>Чужой сайт</h2>
       <script src="${B}/embed.js" data-widget="report" data-token="${token}"></script><hr>
       <script src="${B}/embed.js" data-widget="check" data-pack="legal" data-theme="dark"></script></body>` }));
    await host.goto('' + B.replace('localhost', '127.0.0.1') + '/host-test');
    const f1 = host.frameLocator('iframe >> nth=0'), f2 = host.frameLocator('iframe >> nth=1');
    await f1.locator('text=графовый балл').waitFor();
    await f2.locator('text=Запустить проверку').click();
    await f2.locator('text=Открыть полный отчёт').waitFor({ timeout: 20000 });
    await host.waitForTimeout(300);
    const hs = await host.$$eval('iframe', fs => fs.map(f => f.style.height));
    console.log('     iframe heights', hs.join(', '));
    await host.screenshot({ path: `${OUT}/19-embed.png`, fullPage: true });
  });
  console.log(errs.length ? 'ERRORS:\n' + [...new Set(errs)].join('\n') : 'no console/page errors');
  await browser.close();
  process.exit(failed || errs.some((e) => /pageerror/.test(e)) ? 1 : 0);
})();
