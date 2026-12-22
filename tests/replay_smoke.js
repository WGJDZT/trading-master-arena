// node tests/replay_smoke.js · 使用 Playwright 和本地 Chrome，完全离线。
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

async function check() {
  const web = path.join(__dirname, '..', 'web');
  const html = fs.readFileSync(path.join(web, 'index.html'), 'utf8');
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    const page = await browser.newPage({offline: true});
    page.setDefaultTimeout(5000);
    await page.setContent(html.match(/<details[^>]+id="replays"[\s\S]*?<\/details>/)[0]);
    await page.addStyleTag({path: path.join(web, 'app.css')});
    await page.evaluate(() => {
      window.fetch = async url => {
        if (url !== '/api/replays') throw Error('unexpected URL');
        return {ok: true, json: async () => [
          {day: '2026-12-21', table: true, video: true, table_end: 690, end: 652,
            missing_minutes: 4, missing_cells: 9, agent_count: 12},
          {day: '2026-12-18', table: true, video: true, table_end: 900, end: 900,
            missing_minutes: 0, missing_cells: 0, agent_count: 12},
          {day: '2026-12-17', table: false, video: true, end: 607},
          {day: '2026-12-16', table: true, video: false, table_end: 710, missing_minutes: 2}
        ]};
      };
    });
    await page.addScriptTag({path: path.join(web, 'replays.js')});
    await page.locator('#replays summary').click();
    const rows = page.locator('#replayList > div');
    await rows.last().waitFor();
    assert.equal(await rows.count(), 4);
    assert.match(await page.locator('.replay-schedule').innerText(), /15:10.*16:10/);
    assert.match(await rows.first().textContent(), /个体数 12.*分钟表至 11:30.*视频至 10:52/);
    assert.match(await rows.first().locator('small').innerText(), /4 分钟.*9 个数据点/);
    assert.match(await rows.nth(1).textContent(), /15:00.*收盘/);
    assert.match(await rows.nth(2).textContent(), /截至 10:07/);
    assert.doesNotMatch(await rows.nth(2).textContent(), /个体数|未知|undefined|NaN/);
    assert.equal(await rows.locator('small').count(), 2);
    assert.match(await rows.last().locator('small').innerText(), /2 分钟采样不全$/);
    assert.deepEqual(await rows.first().locator('a').evaluateAll(links =>
      links.map(a => [a.getAttribute('href'), a.download])), [
      ['/api/replays/2026-12-21.csv', '资金曲线_2026-12-21.csv'],
      ['/api/replays/2026-12-21.mp4', '资金曲线_2026-12-21.mp4']
    ]);
    for (const width of [830, 390, 320]) {
      await page.setViewportSize({width, height: 820});
      assert.ok(await rows.evaluateAll(nodes => nodes.every(n => n.scrollWidth <= n.clientWidth)));
    }
    console.log('OK: archive times, sampling gaps, legacy rows, downloads and narrow screens');
  } finally {
    await browser.close();
  }
}

check().catch(err => { console.error(err); process.exitCode = 1; });
