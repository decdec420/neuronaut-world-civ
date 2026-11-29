// The dashboard check: opens /app in Chromium and visits every tab of a running
// server. It fails on:
//   - a console error or an uncaught page error
//   - "undefined", "NaN", "[object Object]" or "Infinity" shown as text, or a
//     raw id where a name belongs
//   - a tab still saying "Loading…" after it has had time to load
//   - a tab over 60,000 characters (nobody reads it; it is heavy to redraw)
//   - the first thing on a tab that promises to open (data-kind/data-id) not
//     opening in the panel
//   - the day/tick not moving while the world runs
//
//   node scripts/dashboard_check.js [http://localhost:8000]
//
// Needs Node with Playwright (npm install playwright; npx playwright install chromium).
// Start the server first, ideally carrying on a world with some history
// (python3 scripts/make_world.py --days 3, then start the server).

const { chromium } = require('playwright');

const BASE = process.argv[2] || 'http://localhost:8000';
const BAD_TEXT = /\b(undefined|NaN)\b|\[object Object\]|\bInfinity\b/;
const MAX_TAB_CHARS = 60000;
// An id shown where a name belongs: a whole uuid, or the 8-character start of
// one with letters and digits ("39206cd3"; Events showed these for people)
const RAW_ID = /\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{8}\b/;

(async () => {
    const browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
    const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
    const errors = [];
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
    page.on('pageerror', e => errors.push(String(e)));
    const failures = [];
    const fail = (where, what) => failures.push(`${where}: ${what}`);

    await page.goto(`${BASE}/app`);
    await page.waitForTimeout(3000);
    const tickAt = async () => (await (await page.request.get(`${BASE}/health`)).json()).tick;
    const firstTick = await tickAt();

    const tabs = await page.$$eval('.nav-tab[data-tab]', els => els.map(e => ({ id: e.dataset.tab, label: e.innerText.trim() })));
    for (const tab of tabs) {
        await page.click(`.nav-tab[data-tab="${tab.id}"]`);
        await page.waitForTimeout(2500);
        const text = await page.$eval(`#${tab.id}`, el => el.innerText).catch(() => null);
        if (text === null) { fail(tab.label, 'no panel'); continue; }
        const bad = text.match(BAD_TEXT);
        if (bad) {
            const at = text.indexOf(bad[0]);
            fail(tab.label, `shows "${bad[0]}" in "…${text.slice(Math.max(0, at - 60), at + 30).replace(/\s+/g, ' ')}…"`);
        }
        if (/Loading…|Loading\.\.\./.test(text)) fail(tab.label, 'still says Loading');
        const id = text.match(RAW_ID);
        if (id) fail(tab.label, `shows an id where a name belongs: "${id[0]}"`);
        // A tab nobody could read through, and a page heavy to redraw: show the
        // most telling and fold the rest (Knowledge rendered 151,000 characters)
        if (text.length > MAX_TAB_CHARS) fail(tab.label, `${text.length} characters: too long to read; show the most telling and fold the rest`);
        // The first thing that promises to open must open. Panels refresh every
        // few seconds, so an element can be replaced between finding and
        // clicking it: find it again and retry rather than fail on the race.
        let opener = null, kind = null, clicked = false;
        for (let attempt = 0; attempt < 3 && !clicked; attempt++) {
            opener = await page.$(`#${tab.id} [data-kind][data-id]`);
            if (!opener || !(await opener.isVisible().catch(() => false))) { opener = null; break; }
            try {
                kind = await opener.getAttribute('data-kind');
                await opener.click({ timeout: 3000 });
                clicked = true;
            } catch (e) {
                await page.waitForTimeout(400);
            }
        }
        if (opener && !clicked) fail(tab.label, 'something that promises to open could not be clicked');
        if (clicked) {
            await page.waitForTimeout(1200);
            const body = await page.$eval('#detail-body', el => el.innerText).catch(() => '');
            if (!body || /isn't in the world any more|Could not load|restart it to open/.test(body)) {
                fail(tab.label, `a ${kind} didn't open: "${body.slice(0, 80)}"`);
            } else if (BAD_TEXT.test(body)) {
                fail(tab.label, `the ${kind} panel shows "${body.match(BAD_TEXT)[0]}"`);
            } else if (RAW_ID.test(body)) {
                fail(tab.label, `the ${kind} panel shows an id where a name belongs: "${body.match(RAW_ID)[0]}"`);
            }
            await page.keyboard.press('Escape');
            await page.waitForTimeout(300);
        }
        console.log(`  ${tab.label.padEnd(22)} ${text.length} characters${opener ? ', opens' : ''}`);
    }
    const lastTick = await tickAt();
    if (!(lastTick > firstTick)) fail('world', `the tick didn't move (${firstTick} -> ${lastTick})`);
    errors.forEach(e => fail('console', e.slice(0, 200)));

    await browser.close();
    if (failures.length) {
        console.log(`\nDASHBOARD: FAIL (${failures.length})`);
        failures.forEach(f => console.log('  - ' + f));
        process.exit(1);
    }
    console.log(`\nDASHBOARD: PASS (${tabs.length} tabs, tick ${firstTick} -> ${lastTick})`);
})().catch(e => { console.error(e); process.exit(1); });
