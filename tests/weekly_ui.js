// node tests/weekly_ui.js
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const el = {addEventListener(){}, classList:{toggle(){}}};
const pending = [];
const sandbox = {
  document:{body:el, getElementById:()=>el}, window:{}, AbortController, setTimeout, clearTimeout,
  fetch:(url,opts)=>new Promise(resolve=>pending.push({url,opts,resolve}))
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../web/weekly.js'),'utf8'),sandbox);
const ui = sandbox.window.weeklyBook;
const days = ['2024-09-02','2024-09-03'];
const sample = {id:'alpha', name:'样例<甲>', wins:0, flat:0, closed:0, realized:0,
  days:days.map((day,i)=>({day,base:i?11000:10000,equity:i?8800:11000,
    pnl:i?-2200:1000,trades:0,fees:0,note:!i}))};
const data = {current:days[0],weeks:[days[0]],days,unavailable:[],agents:[sample]};
async function finish(job,body){
  job.resolve({ok:true,json:async()=>body});
  await new Promise(done=>setImmediate(done));
}
(async()=>{
  ui.route(false,'');
  assert.equal(pending.length,0);
  ui.route(true,'2024-08-26');
  ui.route(true,'latest','alpha');
  assert.equal(pending[1].url,'/api/weekly?week=');
  assert(pending[0].opts.signal.aborted);
  await finish(pending[1],data);
  await finish(pending[0],{...data,days:[]});
  const html=el.innerHTML;
  for (const s of ['20.00%','−12.00%','没有成交','无平仓样本','样例&lt;甲&gt;','data-review-day="2024-09-02"']) {
    assert(html.includes(s),s);
  }
  assert(!html.includes('data-review-day="2024-09-03"'));
  assert(!html.includes('样例<甲>'));
  ui.route(true,'');
  await finish(pending[2],{...data,agents:[sample,{...sample,id:'beta',name:'乙',days:sample.days.slice(1)}]});
  assert.match(el.innerHTML,/未计入本周合计和排名/);
  assert.match(el.innerHTML,/−12\.00</);
  ui.reload();
  await finish(pending[3],{...data,days:[]});
  assert.match(el.innerHTML,/暂无完整日结/);
  console.log('PASS · 周收益、日末回撤、零成交、缺失日结、旧请求隔离和转义');
})().catch(e=>{console.error(e);process.exitCode=1});
