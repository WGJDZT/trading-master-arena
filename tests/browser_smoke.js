// 通过 dashboard_bench.py 启用。只连临时端口，使用全新无头浏览器和临时下载目录。
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {chromium} = require('playwright');

async function check() {
  const port = Number(process.env.ARENA_TEST_PORT);
  assert(port > 0 && port !== 8788);
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 1440, height: 1024}, acceptDownloads: true});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.setDefaultTimeout(15000);
    const capture = async (selector, name) => {
      if (process.env.ARENA_SCREEN_DIR) {
        await page.locator(selector).evaluate(el => el.scrollIntoView({block:'center', behavior:'instant'}));
        await page.locator(selector).screenshot({
          animations: 'disabled', path: path.join(process.env.ARENA_SCREEN_DIR, name + '.png')
        });
      }
    };
    await page.goto('http://127.0.0.1:' + port);
    const ranks = page.locator('#rankList .rk-row');
    await ranks.first().waitFor();
    const count = await ranks.count();
    assert(count > 0);
    await page.locator('#replays summary').click();
    await page.waitForFunction(() => !document.querySelector('#replayList').textContent.includes('正在读取'));
    const links = page.locator('#replayList a');
    const files = [];
    for (let i = 0; i < await links.count(); i++) {
      const [download] = await Promise.all([page.waitForEvent('download'), links.nth(i).click()]);
      const bytes = await fs.readFile(await download.path());
      const name = download.suggestedFilename();
      if (name.endsWith('.csv')) {
        assert(bytes.toString('utf8').startsWith('\uFEFF日期,北京时间,权益（元）'));
      } else {
        assert(name.endsWith('.mp4') && bytes.toString('ascii', 4, 8) === 'ftyp');
      }
      files.push([name, bytes.length]);
    }
    await capture('#panel-curve', 'curves');
    for (const metric of ['day','month','win','total','score']) {
      const button = page.locator('#rankTabs [data-p="' + metric + '"]');
      await button.click();
      assert.equal(await button.getAttribute('aria-pressed'), 'true');
      assert.equal(await ranks.count(), count);
      assert.doesNotMatch(await page.locator('#rankList').innerText(), /NaN|undefined/);
    }
    await capture('#panel-rank', 'scores');
    await page.setViewportSize({width: 390, height: 844});
    await capture('#replays', 'archives-mobile');
    await capture('#panel-rank', 'scores-mobile');
    await page.setViewportSize({width: 1440, height: 1024});
    await page.locator('#rankList a[href*="/low/"]').click();
    await page.locator('.incidents').first().waitFor();
    assert.match(await page.locator('body').innerText(), /持仓总市值/);
    assert.deepEqual(errors, []);
    console.log('Chrome OK', count, 'agents, 5 rankings, low profile, archive downloads', files);
  } finally {
    await browser.close();
  }
}
check().catch(e => { console.error(e); process.exitCode = 1; });
