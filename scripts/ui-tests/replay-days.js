// The daily and the bridge on days past the last written board (DangoChains #28).
//   node replay-days.js <baseUrl> [shotDir] [YYYY-MM-DD ...]   (default dates: 2027-04-01 2028-02-29 2028-04-01)
// The feed and the bridge data run years ahead: past the last written board each day replays an
// earlier one (`replayOf`). For each date, with the clock pinned to it, every tier of /play/ and
// /bridge/ must mount the published board of that date and play to a win, and a ?d= link to the
// next day must show today's board instead. Exits 1 on any failure. With shotDir, saves one
// screenshot of the daily and one of the bridge (Normal, mobile) per date.
const path = require('path');
const L = require('./lib');

const base = (process.argv[2] || 'http://127.0.0.1:4012').replace(/\/$/, '');
const shotDir = process.argv[3] || null;
const dates = process.argv.slice(4).length ? process.argv.slice(4) : ['2027-04-01', '2028-02-29', '2028-04-01'];
const TIERS = ['easy', 'medium', 'hard'];
function addDays(ymd, n) { const p = ymd.split('-'); return new Date(Date.UTC(+p[0], +p[1] - 1, +p[2] + n)).toISOString().slice(0, 10); }

let failures = 0;
function check(ok, what) {
  console.log((ok ? 'ok   ' : 'FAIL ') + what);
  if (!ok) failures++;
}
// What a visitor sees first (390 x 844), the board in view.
async function viewShot(page, name) {
  await page.evaluate(function () { return document.fonts && document.fonts.ready; });
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(shotDir, name), animations: 'disabled' });
}
const sameSet = function (a, b) { return JSON.stringify(a.slice().sort()) === JSON.stringify(b.slice().sort()); };

async function daily(context, date) {
  const page = await context.newPage(), errors = [];
  L.watch(page, errors);
  // First, before today's boards are played: a link to tomorrow opens today's board.
  const tomorrow = addDays(date, 1), today = await L.dailyBoard(base, date, 'medium');
  await page.goto(base + '/play/?d=' + tomorrow + '&t=medium');
  await page.waitForSelector('.dc-grid .dc-tile');
  const heading0 = await page.locator('h1').first().textContent(), st0 = await L.boardState(page);
  const todayWords = [].concat.apply([], today.puzzle.categories.map(function (c) { return c.words; }));
  check(heading0.indexOf('#' + today.number) >= 0 && sameSet(st0.tiles, todayWords),
    `play ?d=${tomorrow}: shows today's #${today.number} board, not the future one ("${heading0.trim()}")`);
  for (const tier of TIERS) {
    const board = await L.dailyBoard(base, date, tier);
    await page.goto(base + '/play/?t=' + tier);
    await page.waitForSelector('.dc-grid .dc-tile');
    const st = await L.boardState(page);
    const heading = await page.locator('h1').first().textContent();
    const words = [].concat.apply([], board.puzzle.categories.map(function (c) { return c.words; }));
    check(sameSet(st.tiles, words) && heading.indexOf('#' + board.number) >= 0,
      `play ${date} ${tier}: "${heading.trim()}", 16 tiles of the published board (replayOf ${board.puzzle.replayOf || '-'})`);
    if (shotDir && tier === 'medium') await viewShot(page, `web-daily-${date}-normal.png`);
    await L.playSequence(page, board, L.SEQ.golden);
    await page.waitForSelector('#dc-end:not([hidden])', { timeout: 20000 });
    check(true, `play ${date} ${tier}: solved all four groups, end screen shown`);
  }
  check(errors.length === 0, `play ${date}: no console errors or failed requests ${errors.join(' | ')}`);
  await page.close();
}

async function bridge(context, date) {
  const page = await context.newPage(), errors = [];
  L.watch(page, errors);
  const tomorrow = addDays(date, 1), today = await L.bridgeBoard(base, date, 'medium');
  await page.goto(base + '/bridge/?d=' + tomorrow + '&t=medium');
  await page.waitForSelector('.br-opt');
  const notice = await page.locator('.br-notice').textContent(), meta0 = await page.locator('.br-meta').textContent();
  check(/isn.t out yet/.test(notice) && meta0.indexOf('No. ' + today.number) >= 0,
    `bridge ?d=${tomorrow}: "${notice.trim()}" and today's No. ${today.number}`);
  for (const tier of TIERS) {
    const b = await L.bridgeBoard(base, date, tier);
    await page.goto(base + '/bridge/?t=' + tier);
    await page.waitForSelector('.br-opt');
    const meta = await page.locator('.br-meta').textContent();
    const options = await page.locator('.br-opt').evaluateAll(function (els) { return els.map(function (e) { return e.dataset.k; }); });
    check(sameSet(options, b.board.options) && meta.indexOf('No. ' + b.number) >= 0,
      `bridge ${date} ${tier}: "${meta.trim()}", the published board's 8 options`);
    if (shotDir && tier === 'medium') await viewShot(page, `web-bridge-${date}-normal.png`);
    await page.locator('.br-opt[data-k=' + JSON.stringify(b.board.answer) + ']').click();
    await page.waitForSelector('.br-end:not([hidden])', { timeout: 10000 });
    const end = await page.locator('.br-end-title').textContent();
    check(true, `bridge ${date} ${tier}: picked ${b.board.answer}, end screen "${end.trim()}"`);
  }
  check(errors.length === 0, `bridge ${date}: no console errors or failed requests ${errors.join(' | ')}`);
  await page.close();
}

(async function () {
  const browser = await L.launch();
  for (const date of dates) {
    const context = await L.newContext(browser, { vp: 'mobile', now: date + 'T10:00:00-05:00' });
    await daily(context, date);
    await bridge(context, date);
    await context.close();
  }
  await browser.close();
  console.log(failures ? `${failures} FAILED` : 'all passed');
  process.exit(failures ? 1 : 0);
})().catch(function (e) { console.error(e); process.exit(1); });
