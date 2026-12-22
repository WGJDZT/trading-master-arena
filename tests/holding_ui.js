/* 仅测试 HTML 生成函数。无浏览器、网络或持久化请求。 */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(path.join(__dirname,'../web/reviews.js'),'utf8');
const section = source.split('  const dialog =')[0];
const render = vm.runInNewContext(section + '\nreturn holding; })();');
const day = '2026-12-21';
const empty = {count:0, groups:[], open:[], closed:[], timed:[], follow_count:0};
assert.equal(render(null,day),'');
assert.match(render(empty,day),/暂无完整平仓/);
const lot = {name:'银行<测试>', code:'000001', entry:'2026-12-18', days:1,
             start_minute:890, end_minute:575, high:1200, low:-530, points:7, expected:15};
const active = render({...empty,open:[lot]},day);
assert.match(active,/收盘持仓与股龄/);
assert.match(active,/银行&lt;测试&gt;/);
assert.match(active,/1 日/);
assert.match(active,/7 \/ 15/);
assert.match(active,/\+12\.00/);
assert.match(active,/−5\.30/);
const group = {label:'不足 5 分钟',count:2,wins:1,net:398,mean_pct:1.4};
const observed = [
  {offset:1, count:1, up:1, mean_pct:2.7, pending:0, missing:1},
  {offset:3, count:0, up:0, mean_pct:null, pending:2, missing:0}
];
const history = render({...empty, count:3, avg_days:0, intraday:true, avg_minutes:12.42,
    groups:[group,{...group,label:'30 分钟以上',count:1,net:-849,mean_pct:-2.8}],
    closed:[{...lot,high:null,low:null,points:0}],today_count:1,
    best:group, timed:[{...group,label:'持仓超时'}],
    follow_count:3, follow_total:3, follow_days:2, after:observed, after_timed:observed},day);
for (const word of ['12.42 交易分钟','持仓超时','时间退出','平均净收益率','不足 5 轮',
                    '缺数据','待观察','+2.70%','后 3 日','rv-hold-scroll','tabindex="0"']) {
  assert(history.includes(word),word);
}
assert(!/undefined|NaN|<测试>|Infinity/.test(history));
console.log('PASS · 持仓周期、样本提示、时间退出、浮盈亏覆盖与缺数、滚动和转义');
