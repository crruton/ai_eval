// Обход экранов в английском режиме: ищет строки интерфейса, оставшиеся без перевода.
// Обходит экраны в английском режиме и печатает всё, что осталось на кириллице.
const { chromium } = require('playwright');
const B = process.env.BASE_URL || 'http://localhost:8765', OUT = process.argv[2] || 'e2e-shots';
require('fs').mkdirSync(OUT, { recursive: true });
(async () => {
  const browser = await chromium.launch({ args: ['--disable-features=LocalNetworkAccessChecks'] });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: 'block', locale: 'en-US' });
  const page = await ctx.newPage();
  const errs = [], left = new Map();
  page.on('pageerror', e => errs.push('pageerror: ' + e.message));
  const scan = async (where, p = page) => {
    await p.waitForTimeout(250);
    const found = await p.evaluate(() => {
      const out = [], cyr = /[А-Яа-яЁё]/, w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) { const n = w.currentNode; if (cyr.test(n.nodeValue) && !n.parentElement.closest('script,style,noscript')) out.push(n.nodeValue.trim().slice(0, 110)); }
      for (const el of document.querySelectorAll('[placeholder],[title],[aria-label]')) for (const a of ['placeholder', 'title', 'aria-label']) { const v = el.getAttribute(a); if (v && cyr.test(v)) out.push(`@${a}: ${v.slice(0, 90)}`); }
      if (cyr.test(document.title)) out.push('@title: ' + document.title);
      return out;
    });
    for (const f of found) if (!left.has(f)) left.set(f, where);
    console.log('scanned', where, found.length ? `(${found.length} cyrillic)` : '');
  };
  const call = (path, body) => page.evaluate(async ([path, body]) => (await fetch('/v1' + path, { method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })).json(), [path, body]);

  await page.goto(B + '/'); await page.waitForSelector('#caps .card'); await scan('landing'); await page.screenshot({ path: OUT + '/en-01-landing.png', fullPage: true });
  await page.goto(B + '/help'); await page.waitForSelector('#doc h2'); await scan('help');
  await page.goto(B + '/app#/login'); await page.waitForSelector('form'); await scan('login');
  await page.goto(B + '/app#/start'); await page.waitForSelector('.kpi.hero', { timeout: 20000 }); await scan('report'); await page.screenshot({ path: OUT + '/en-02-report.png', fullPage: true });
  for (let i = 0; i < 3; i++) { await page.click(`tbody tr.click >> nth=${i * 5}`); await page.waitForSelector('.drawer svg.graph'); await scan('case ' + i); if (i === 0) await page.screenshot({ path: OUT + '/en-03-case.png' }); await page.keyboard.press('Escape'); }
  await page.click('button:has-text("Share")'); await scan('share closed'); await page.click('text=Enable access by link'); await page.waitForSelector('input[aria-label="Link"]'); await scan('share open');
  const share = await page.inputValue('input[aria-label="Link"]');
  const rid = page.url().split('/r/')[1];
  const run = await call('/runs/' + rid), pid = run.project_id;
  await call(`/projects/${pid}/targets`, { kind: 'demo_graph' });
  const targets = await call(`/projects/${pid}/targets`);
  const run2 = await call(`/projects/${pid}/runs`, { target_id: targets[1].id });
  await page.waitForTimeout(1500);
  const run3 = await call(`/projects/${pid}/runs`, { target_id: targets[0].id, repeats: 3 }); await page.waitForTimeout(2500);
  await page.goto(`${B}/app#/r/${run3.id}`); await page.waitForSelector('.kpi:has-text("Stability")'); await scan('report with repeats');
  await page.click('tbody tr.click >> nth=0'); await page.waitForSelector('.drawer'); await scan('case with attempts'); await page.keyboard.press('Escape');
  await page.goto(B + '/app#/'); await page.waitForSelector('a.card'); await scan('projects');
  for (const tab of ['runs', 'suite', 'targets', 'settings', 'integrate', 'history']) { await page.goto(`${B}/app#/p/${pid}/${tab}`); await page.waitForTimeout(700); await scan('project/' + tab); }
  await page.goto(`${B}/app#/p/${pid}/settings`); await page.waitForSelector('textarea'); await page.fill('textarea >> nth=1', 'a; NOPE; b'); await page.waitForSelector('.note.err li'); await scan('settings error');
  await page.fill('textarea >> nth=1', ''); await page.locator('label:has-text("Centrality") input[type=checkbox]').uncheck(); await page.waitForSelector('.badge.warn'); await scan('settings dirty'); await page.screenshot({ path: OUT + '/en-04-settings.png', fullPage: true });
  await page.goto(`${B}/app#/p/${pid}/targets`); await page.waitForSelector('text=+ Add connection'); await page.click('text=+ Add connection'); await page.waitForSelector('input[type=url]'); await scan('target form http');
  await page.fill('input[type=url]', 'http://127.0.0.1:1/x'); await page.click('text=Test connection'); await page.waitForSelector('.note.err'); await scan('probe error');
  await page.fill('input[type=url]', 'ftp://x'); await page.click('text=Test connection'); await page.waitForTimeout(500); await scan('probe validation');
  for (const k of ['naive RAG', 'graph reference']) { await page.click(`[role=radio]:has-text("${k}")`); await scan('target form ' + k); }
  await page.goto(`${B}/app#/cmp/${rid}/${run2.id}`); await page.waitForSelector('text=Fixed in B'); await scan('compare'); await page.screenshot({ path: OUT + '/en-05-compare.png', fullPage: true });
  await page.goto(B + '/app#/new'); await page.waitForSelector('[role=radio]'); await scan('wizard 1 (pack cards are pack content)');
  await page.goto(`${B}/app#/new/${pid}/2`); await page.waitForTimeout(600); await scan('wizard 2');
  await page.goto(`${B}/app#/new/${pid}/3`); await page.waitForTimeout(600); await scan('wizard 3');
  await page.goto(`${B}/app#/new/${pid}/4`); await page.waitForTimeout(600); await scan('wizard 4');
  await page.goto(B + '/app#/packs'); await page.waitForSelector('textarea'); await scan('packs (cards are pack content)');
  await page.fill('textarea', 'id: x'); await page.click('text=Validate and upload'); await page.waitForSelector('.note.err'); await scan('pack errors');
  await page.goto(B + '/app#/packs/core_en'); await page.waitForSelector('svg.graph'); await scan('pack core_en');
  await page.goto(B + '/app#/extract'); await page.waitForSelector('text=Which model reads the documents'); await scan('extract form (model)');
  await page.selectOption('select >> nth=0', 'openai_compatible').catch(() => {}); await scan('extract form (own model)');
  await page.click('[role=radio]:has-text("Without a model")'); await scan('extract form (rules)');
  await page.click('text=Build the graph and the pack'); await page.waitForSelector('.note.err'); await scan('extract validation');
  await page.fill('textarea', 'Pump P-7 is part of Block B-2. Block B-2 is part of Unit U-1. Unit U-1 is located in Tobolsk.\n\nForeman Orlov leads Block B-2.');
  await page.click('text=Build the graph and the pack'); await page.waitForSelector('text=Review the pack before saving', { timeout: 20000 }); await scan('extraction result'); await page.screenshot({ path: OUT + '/en-07-extraction.png', fullPage: true });
  await page.goto(B + '/app#/extract'); await page.waitForSelector('text=Past builds'); await scan('extract list');
  await page.goto(B + '/app#/account'); await page.waitForSelector('form'); await scan('account guest');
  await page.fill('input[type=email]', 'bad'); await page.fill('input[type=password]', 'password123');
  await page.evaluate(() => document.querySelector('form').noValidate = true); await page.click('text=Finish sign-up'); await page.waitForSelector('.note.err'); await scan('upgrade error');
  await page.fill('input[type=email]', `en${Date.now()}@example.com`); await page.click('text=Finish sign-up'); await page.waitForSelector('text=API keys'); await scan('account');
  await page.fill('input[placeholder*="RAG Platform"]', 'QA team'); await page.click('text=Create team'); await page.waitForSelector('strong:has-text("QA team")'); await scan('teams');
  await page.fill('input[placeholder="colleague\'s email"]', 'nobody@example.com'); await page.click('text=Add member'); await page.waitForSelector('.badge:has-text("invited")'); await scan('team invite');
  await page.goto(`${B}/app#/p/${pid}/settings`); await page.waitForSelector('h3:has-text("Project access")'); await scan('project access');
  await page.goto(B + '/app#/account'); await page.waitForSelector('text=API keys');
  await page.click('text=Create key'); await page.waitForSelector('code:has-text("ak_")'); await scan('key created');
  for (const r of ['forgot', 'reset/bad', 'verify/bad']) { await page.goto(B + '/app#/' + r); await page.waitForTimeout(500); await scan(r); }
  await page.goto(B + '/app#/nope'); await page.waitForTimeout(400); await scan('404');
  const anon = await (await browser.newContext({ serviceWorkers: 'block', locale: 'en-US' })).newPage();
  await anon.goto(share); await anon.waitForSelector('.kpi.hero'); await scan('public share', anon);
  await anon.goto(B + '/share/' + 'x'.repeat(24)); await anon.waitForSelector('.empty'); await scan('share missing', anon);
  await anon.goto(B + '/embed/report/' + share.split('/').pop()); await anon.waitForSelector('.bars'); await scan('embed report', anon);
  await anon.goto(B + '/embed/check?pack=core_en'); await anon.waitForSelector('button'); await scan('embed check', anon);
  await anon.click('button.primary'); await anon.waitForSelector('.bars', { timeout: 20000 }); await scan('embed check result', anon); await anon.screenshot({ path: OUT + '/en-06-embed.png', fullPage: true });
  console.log('\nLEFT IN CYRILLIC (' + left.size + '):'); for (const [s, w] of left) console.log(`  [${w}] ${s}`);
  console.log(errs.length ? 'ERRORS:\n' + errs.join('\n') : 'no page errors');
  await browser.close();
  const expected = /Демо: эталонный графовый пайплайн/;   // подключение, созданное тестом напрямую через API
  const bad = [...left.keys()].filter((s) => !expected.test(s));
  if (bad.length || errs.length) { console.log('UNTRANSLATED: ' + bad.length); process.exit(1); }
})().catch(e => { console.error('CRAWL FAILED', e.message.split('\n')[0]); process.exit(1); });
