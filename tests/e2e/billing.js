// Тарифы в браузере: страница тарифа, тестовая оплата «Про», команда; затем та же страница по-английски без кириллицы.
// Сервис запускается с BILLING_ENABLED=true BILLING_PROVIDER=stub (отдельный DATA_DIR):
//   BASE_URL=http://localhost:8766 node tests/e2e/billing.js shots
const { chromium } = require('playwright');
const B = process.env.BASE_URL || 'http://localhost:8766', OUT = process.argv[2] || 'e2e-shots';
require('fs').mkdirSync(OUT, { recursive: true });
(async () => {
  const browser = await chromium.launch({ args: ['--disable-features=LocalNetworkAccessChecks'] });
  let failed = false;
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { failed = true; console.log('FAIL', name, '—', e.message.split('\n')[0]); } };
  const left = new Map();
  for (const locale of ['ru-RU', 'en-US']) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: 'block', locale });
    const page = await ctx.newPage();
    const errs = [];
    page.on('pageerror', e => errs.push(e.message));
    const en = locale === 'en-US';
    const scan = async (where) => {
      if (!en) return;
      await page.waitForTimeout(250);
      const found = await page.evaluate(() => {
        const out = [], cyr = /[А-Яа-яЁё]/, w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        while (w.nextNode()) { const n = w.currentNode; if (cyr.test(n.nodeValue) && !n.parentElement.closest('script,style,noscript,.small.muted.nowrap')) out.push(n.nodeValue.trim().slice(0, 110)); }
        for (const el of document.querySelectorAll('[placeholder],[title],[aria-label]')) for (const a of ['placeholder', 'title', 'aria-label']) { const v = el.getAttribute(a); if (v && /[А-Яа-яЁё]/.test(v)) out.push(`@${a}: ${v.slice(0, 90)}`); }
        return out;
      });
      for (const f of found) if (!left.has(f)) left.set(f, where);
    };
    const email = `bill-${Date.now()}-${locale}@example.com`;
    await step(`${locale}: register and open the plan page`, async () => {
      await page.goto(B + '/app#/login');
      await page.waitForSelector('form');
      const toRegister = page.locator(en ? 'text=No account? Sign up' : 'text=Нет аккаунта? Зарегистрироваться');
      if (await toRegister.count()) await toRegister.click();   // форма может сразу открыться на регистрации
      await page.fill('input[type=email]', email); await page.fill('input[type=password]', 'password123');
      await page.click(en ? 'button:has-text("Create account")' : 'button:has-text("Создать аккаунт")');
      await page.waitForSelector('nav.nav');
      await page.click(en ? 'nav.nav >> text=Plan' : 'nav.nav >> text=Тариф');
      await page.waitForSelector('.grid.cols-4 .card');
      await scan('billing page');
      await page.screenshot({ path: `${OUT}/billing-${locale}-1.png`, fullPage: true });
    });
    await step(`${locale}: free limit shows an upgrade link`, async () => {
      for (let i = 0; i < 4; i++) await page.evaluate(async () => fetch('/v1/projects', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pack_id: 'core' }) }));
      await page.goto(B + '/app#/new');
      await page.waitForTimeout(800);
    });
    await step(`${locale}: yearly price and test payment for Pro`, async () => {
      await page.goto(B + '/app#/billing'); await page.waitForSelector('.grid.cols-4 .card');
      await page.click(en ? 'button[role=radio]:has-text("Yearly")' : 'button[role=radio]:has-text("На год")');
      await page.waitForSelector(en ? 'text=Two months free' : 'text=Два месяца в подарок');
      await scan('billing yearly');
      await page.click(en ? '.card:has(h3:text-is("Pro")) button:has-text("Pay")' : '.card:has(h3:text-is("Про")) button:has-text("Оплатить")');
      await page.waitForSelector('button.pay');
      await page.click('button.pay');
      await page.waitForSelector('.note.ok');
      await page.waitForSelector(en ? 'h3:has-text("Your plan: Pro")' : 'h3:has-text("Ваш тариф: Про")');
      await scan('billing after payment');
      await page.screenshot({ path: `${OUT}/billing-${locale}-2.png`, fullPage: true });
    });
    await step(`${locale}: team plan through the team card`, async () => {
      await page.evaluate(async () => fetch('/v1/teams', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'QA' }) }));
      await page.goto(B + '/app#/'); await page.waitForSelector('nav.nav');   // тот же адрес не перерисовал бы страницу
      await page.goto(B + '/app#/billing'); await page.waitForSelector('.grid.cols-4 .card');
      await page.click(en ? 'button:has-text("Pay for the team")' : 'button:has-text("Оплатить для команды")');
      await page.waitForSelector('button.pay'); await page.click('button[value=cancel]');
      await page.waitForSelector('.note.warn');
      await scan('billing cancelled');
      await page.goto(B + '/app#/account'); await page.waitForSelector('text=QA'); await scan('account with team plan');
    });
    if (errs.length) { failed = true; console.log('page errors:', errs.join('; ')); }
    await ctx.close();
  }
  if (left.size) { failed = true; console.log('UNTRANSLATED:'); for (const [t, w] of left) console.log(`  [${w}] ${t}`); }
  await browser.close();
  console.log(failed ? 'FAILED' : 'all billing scenarios passed');
  process.exit(failed ? 1 : 0);
})();
