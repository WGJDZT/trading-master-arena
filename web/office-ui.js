import {bosses,modelFor,styleOf} from './office-styles.js';
/* 场景界面与原看板使用同一份快照及 B/S、复盘、候选 K 线弹窗。 */
import {esc,cash,signed,price,percent,ratio,china,minute,valid,tone,meetingHours,meetingDate,sortRows,commonPositions} from './office-data.js';
import {places} from './office-floor.js';
import {canPerform,persona,stamp} from './office-personality.js';

const icons={
  exit:'M10 4H4v16h6M8 12h13m-5-5 5 5-5 5',
  people:'M3 20v-2a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v2 M9 3a3.5 3.5 0 1 0 .01 7A3.5 3.5 0 0 0 9 3 M16 4a3 3 0 0 1 0 6m1 3c3 0 4 3 4 6',
  go:'m3 11 18-8-8 18-2-8-8-2Z',
  home:'M3 9 12 3l9 6v12h-6v-8H9v8H3V9Z',
  settings:'M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10M9 4h4v4H9zm5 6h4v4h-4zM6 16h4v4H6z',
  cam:'M3 7h4l2-3h6l2 3h4v13H3V7Zm9 2.7a3.7 3.7 0 1 0 .01 7.4A3.7 3.7 0 0 0 12 9.7',
  close:'m6 6 12 12M6 18 18 6',left:'m15 5-7 7 7 7',right:'m9 5 7 7-7 7',
  map:'m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3V6Zm6-3v15m6-12v15',
  expand:'M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6',
  shrink:'M10 4v6H4m10-6v6h6M4 14h6v6m4 0v-6h6',
  check:'m4 12 5 5L20 6',
  refresh:'M5 6a9 9 0 1 1-2 9M5 2v6h6',
  voice:'M11 4 6 9H3v6h3l5 5V4Zm4 5a4 4 0 0 1 0 6m3-9a8 8 0 0 1 0 12',
  silent:'M11 4 6 9H3v6h3l5 5V4Zm5 5 6 6m-6 0 6-6',
  talk:'M6 18H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-7l-5 4v-4H6Zm1-7h.1m4.8 0h.1m4.8 0h.1',
  chart:'M4 3v17h17M7 14l4-5 4 2 6-7',
  dot:'M12 4a8 8 0 1 0 .01 16A8 8 0 0 0 12 4Zm0 6a2 2 0 1 0 .01 4A2 2 0 0 0 12 10Z',
  book:'M4 4h16v17H4zM8 2v4m8-4v4M4 9h16m-12 5h3m2 0h3',
  route:'M3 18h5a3 3 0 1 0 0-6h-1a3 3 0 1 1 0-6h11m-4-4 5 4-5 4M20 16v4h-4v-4z',
  ext:'M8 16 20 4M9 4h11v11M5 8H3v13h13v-2',
  play:'M7 4v16l13-8L7 4Z', help:'M12 21a9 9 0 1 0-.01-18A9 9 0 0 0 12 21ZM9 9a3 3 0 1 1 5 2l-2 2v1m0 3h.01',
  star:'M12 2.5 15 9l7 .8-5.2 4.9 1.4 7L12 18l-6.2 3.7 1.4-7L2 9.8 9 9z',
  chair:'M7 14V6a3 3 0 0 1 3-3h4a3 3 0 0 1 3 3v8M4 11v5h16v-5m-8 5v5m-5 0h10'
};
export const icon=k=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[k]}"/></svg>`;
const key=k=>`<kbd>${k}</kbd>`;
const tool=(k,name,title)=>`<button type="button" class="of-tool" data-act="${name}" title="${title}" aria-label="${title}">${icon(k)}</button>`;

export const shell=()=>`
  <canvas id="ofCanvas" tabindex="0" aria-label="交易大厅，可使用方向键行走，按 E 巡查附近工位"></canvas>
  <div id="ofFlat" hidden></div>
  <div class="of-vignette"></div>
  <div id="ofPins"></div>
  <header id="ofHeader">
    <div class="of-glass of-brand">
      <svg width="40" height="40" viewBox="0 0 40 40" fill="currentColor" aria-hidden="true">
        <path d="M4 20l8-5v19H4zm12-8 8-5v27h-8zM28 5l8-4v33h-8z"/>
      </svg>
      <div><b id="ofRoom">交易大厅</b><small><i id="ofDot"></i><span id="ofPhase">连接中</span><time id="ofClock"></time></small></div>
    </div>
    <button class="of-glass" id="ofTotals" data-act="hq" title="回到办公室查看全部个体"></button>
    <div class="of-glass of-system">
      ${tool('settings','settings','场景设置与操作说明')}
      ${tool('expand','full','全屏')}
      <a href="#/" title="返回看板">${icon('exit')}<span>返回看板</span></a>
    </div>
  </header>
  <div id="ofStatus" role="status" hidden></div>
  <div id="ofLoader" class="of-loading" role="status"><div class="of-glass"><i></i> 正在搭建 3D 交易大厅</div></div>
  <div id="ofPad" hidden><i></i></div>
  <div id="ofMap" class="of-glass">
    <button data-act="map">${icon('map')} <b>楼层地图</b> ${key('M')}</button>
    <canvas id="ofMini" width="388" height="294" aria-label="点击工位或房间前往"></canvas>
  </div>
  <div id="ofActions">
    <div id="ofHint" aria-live="polite"></div>
    <div class="of-glass of-dock">
      <button data-act="directory" title="打开员工名册">${icon('people')}<span>员工</span><small id="ofCount"></small></button>
      <button data-act="tour" id="ofTour">${icon('route')}<span data-short="巡查">开始巡查</span></button>
      <button data-act="hall" title="会议安排与托管" aria-pressed="false">${icon('talk')}<span>会议</span></button>
      <button data-act="hq" title="H 回办公室">${icon('home')}<span>办公室</span></button>
      <button data-act="cam" title="V 切换第一人称与跟随视角">${icon('cam')}<span id="ofCamText">第一人称</span></button>
      <button data-act="map" id="ofMapBtn" title="M 楼层全景">${icon('map')}<span>全景</span></button>
    </div>
  </div>
  <div class="of-glass" id="ofFeed" hidden></div>
  <section id="ofConference" aria-label="交易会议" hidden></section>
  <section id="ofSpeech" aria-label="员工汇报" hidden></section>
  <aside class="of-glass" id="ofPanel" aria-label="巡查详情" hidden></aside>
  <div id="ofToast" role="status" hidden></div>
  <button id="ofUnhide" data-act="photo" hidden>${icon('cam')} 恢复界面</button>`;

const stat=(title,value,sub='',color='')=>`<div><small>${title}</small><strong class="${color}">${value}</strong>${sub?`<small>${sub}</small>`:''}</div>`;
export function totals(d) {
  const watch=d.sys.watchdog;
  return stat('参赛总权益',cash(d.equity)) + stat(esc(d.period),signed(d.pnl),'',tone(d.pnl)) +
    stat('员工在线',watch?.total>0?`${watch.alive} / ${watch.total}`:'—','','of-mint');
}
const amt=n=>`<b class="${tone(n)}">${signed(n)}</b>`;
const empty=s=>`<div class="of-empty">${s}</div>`;
const title=(t,link='')=>`<div class="of-section"><b>${t}</b>${link}</div>`;
const link=(url,t)=>`<a href="${url}">${t} ${icon('ext')}</a>`;
const url=r=>'#/agent/'+encodeURIComponent(r.id);
const details=(r,tab='overview',label='完整档案')=>link(url(r)+'/'+tab,label);
const tab=(k,t,v,on)=>`<button data-${k}="${v}" aria-pressed="${on}">${t}</button>`;
const tabs=(k,rows,mode)=>`<div class="of-tabs">${rows.map(([v,t])=>tab(k,t,v,v===mode)).join('')}</div>`;
const number=r=>`<span class="of-num" style="--badge:${r.color}">${places[r.i]?.name||r.i+1}</span>`;
const star=(r,s)=>`<button data-star="${r.i}" aria-pressed="${s.stars.has(r.id)}" title="${s.stars.has(r.id)?'取消关注':'重点关注'}" aria-label="关注${esc(r.name)}">${icon('star')}</button>`;
const badge=(t,c='')=>`<span class="of-pill ${c}">${esc(t)}</span>`;
const staffName=r=>`${number(r)}<strong>${esc(r.name)}</strong>`;
const visit=(r,html,css='')=>`<button data-visit="${r.i}" class="${css}">${html}</button>`;
const note=(r,n,html)=>`<button data-review="${esc(r.id)}" data-review-day="${esc(n.day)}" data-review-name="${esc(r.name)}">${html}</button>`;
const gauge=w=>`<span class="of-bar"><i style="width:${valid(w)?Math.min(100,Math.max(0,100*w)):0}%"></i></span>`;
const status=r=>r.issue ? badge('异常','of-attn') : badge(r.a.status||'待同步');
const facts=r=>`<div class="of-facts">${stat('总权益',cash(r.ok?r.a.equity:null))}${stat(esc(r.label),signed(r.day),'',tone(r.day))}
  ${stat('累计盈亏',signed(r.total),'',tone(r.total))}${stat('持仓占比',percent(r.weight,1))}</div>`;
function points(r,x,body,latest=false) {
  return `<button class="of-point" aria-haspopup="dialog" data-agent="${esc(r.id)}" data-trader="${esc(r.name)}"
    data-point="${esc(x.code||'')}" data-ticket="${esc(x.id||'')}" ${latest?'data-today="1"':''}>${body}</button>`;
}

export function flash(f,fresh=false) {
  const side=f.side==='买入'?'up':'down';
  return `<button data-who="${esc(f.agent_id)}" title="去本人交易席">
    <span>${fresh?'新成交':'最近成交'} · ${china(f.ts).slice(5,16)}</span>
    <strong>${esc(f.agent_name)} <b class="${side}">${esc(f.side)}</b></strong>
    <span>${esc(f.name)} · ${f.qty} 股</span>${icon('right')}</button>`;
}

function fillLine(r,f,all=false) {
  const color=f.side==='买入'?'up':'down';
  const content=`<div class="of-line">
      <strong>${esc(f.name)}　<b class="${color}">${esc(f.side)}</b></strong>
      <time>${china(f.ts).slice(5)}</time></div>
    <div class="of-line"><span>${price(f.price)} × ${f.qty} 股</span><strong>${cash(f.amount)} 元</strong></div>
    <small>${esc(f.reason||'未记录原因')}</small>`;
  const net=f.side==='卖出' && valid(f.pnl) ? '本笔净盈亏 '+amt(f.pnl) : '';
  const replay=r && !all && canPerform(f) ? `<div class="of-replay">${net?`<span>${net}</span>`:''}
    <button data-replay="${f.id}" title="回放这笔历史成交的动作和表情">${icon('play')} 动作回放</button></div>` : '';
  return `<div class="of-event">${all && r ? visit(r,staffName(r)+icon('right'),'of-by') : ''}
    ${r ? points(r,f,content) : content}${replay}</div>`;
}
function positionLine(r,p,d) {
  const age=p.holding_days>0?'第 '+p.holding_days+' 个交易日':'天数待核对';
  const gain=valid(p.gain_bp) ? p.gain_bp/10000 : valid(p.value) ? ratio(p.unrealized,p.value-p.unrealized) : null;
  const body=`<div class="of-line"><strong>${esc(p.name)} <small>${esc(p.code)}</small></strong>${amt(p.unrealized)}</div>
    <div class="of-line"><span>${p.qty} 股 · ${age}</span><span>市值 ${cash(p.value)}</span></div>
    <div class="of-line"><small>成本 ${price(p.cost)}　现价 ${price(p.last)}</small><small class="${tone(gain)}">${percent(gain)}</small></div>`;
  const plan=p.plan;
  return `<div class="of-event">${r ? points(r,p,body,!d.closed) : body}
    ${plan?.reason ? `<div class="of-plan">${esc(plan.reason)}${plan.target>0?` · ${esc(plan.label||'目标')} ${price(plan.target)}`:''}${plan.stop>0?' · 止损 '+price(plan.stop):''}</div>`:''}</div>`;
}
function reviews(r) {
  return (r.a.reviews||[]).map(n=>note(r,n,`<div class="of-line"><strong>${esc(n.day)}</strong>${amt(n.day_pnl)} ${icon('right')}</div>
    <small>${valid(n.day_fills)?n.day_fills+' 笔成交':'成交待核对'}　${n.day_closed?`${n.day_wins} 胜 / ${n.day_closed} 轮`:'无完整平仓'}</small>`)).join('') || empty('还没有收盘笔记');
}

function intro(d,r,s) {
  const hb=r.latest, rule=r.profile?.rules;
  const thought=hb ? `<div class="of-quote">
    <div class="of-line">${badge(hb.action||hb.theme)}<time>${china(hb.ts)}</time></div>
    <p>${esc(hb.thought||hb.detail||hb.theme)}</p></div>` : empty('正在等待该工位的心跳');
  const f=s.detail?.fills?.[0] || d.fills.find(x=>x.agent_id===r.id);
  const latest=f ? fillLine(r,f) : s.detail ? empty('暂无成交') : s.error ? retry() : empty('核对中…');
  const pos=r.holdings && [...r.holdings].sort((a,b)=>b.value-a.value)[0];
  return facts(r)+title('最近心跳',details(r,'overview','运行档案'))+thought+
    title('最近成交',points(r,{},'B/S 买卖点'))+latest+
    (pos ? title('最大持仓',`<button data-page="hold">全部 ${r.a.positions} 只 ${icon('right')}</button>`)+positionLine(r,pos,d) : '')+
    title('策略摘要',details(r,'rules','策略与规则'))+
    `<p>${esc(rule?.summary||r.a.note||r.a.strategy)}</p>`;
}
const retry=()=>empty('<button data-act="retry">明细暂不可用，重新读取</button>');
function selection(detail,s) {
  const cur=detail.candidates||{},prev=cur.previous;
  const list=s.previous ? prev : cur;
  const opts=`<div class="of-switch">${tab('cand','当日','today',!s.previous)}
    ${prev?tab('cand','上一交易日','previous',s.previous):''}</div>`;
  if(!list || list.available===false) return opts+empty('该交易日没有留档');
  const rows=list.top||[];
  const heading=title(esc(list.day||'当日'),badge((list.partial?'记录不全 · ':'')+rows.length+' 只'));
  const body=rows.map((c,i)=>`<button class="of-cand" data-symbol="${i}">
    <div class="of-line"><strong>${esc(c.name||c.code)} <small>${esc(c.code)}</small></strong>
    <b>${valid(c.strength)?c.strength+' 分':'未评分'}</b></div>
    <div class="of-line"><span>${minute(c.last_m)} · ${c.hits??'—'} 次入选</span>
    <span>${price(c.last)}　<b class="${tone(c.chg_bp)}">${valid(c.chg_bp)?percent(c.chg_bp/10000):'—'}</b></span></div>
    <small>${esc(c.reason || c.thought || '已入选')}</small>
    </button>`).join('');
  return opts+heading+(body||empty(list.partial?'当前记录不全':'该日没有入选记录'));
}
function worker(d,r,s){
  const pos=r.holdings;
  const warning=r.issue ? `<div class="of-attn of-callout">${esc(r.issue)}</div>`:'';
  let html='';
  if(s.page==='hold') {
    html=`<div class="of-facts">${stat('持仓总市值',cash(r.ok?r.a.position_value:null))}
      ${stat('可用现金',cash(r.ok?r.a.cash:null))}</div>`;
    html+=title('持仓明细',pos?.length?'点击查看分时与买卖点':'');
    html+=!pos ? empty('持仓明细未核实，请稍后刷新') : pos.length ?
      pos.map(p=>positionLine(r,p,d)).join('') : empty('当前空仓');
  } else if(s.page==='review') {
    html=`<div class="of-facts">${stat('累计平仓胜率',percent(r.win),r.a.performance?.trades ? r.a.performance.wins+' 胜 / '+r.a.performance.trades+' 轮':'无完整平仓')}
      ${stat('累计最大回撤',valid(r.a.performance?.max_dd_bp)?percent(r.a.performance.max_dd_bp/10000):'—')}</div>`;
    html+=title('最近复盘',link('#/weekly/latest/'+encodeURIComponent(r.id),'个体周复盘'))+reviews(r);
  } else if(s.page==='summary') html=intro(d,r,s);
  else if (!s.detail) html=s.error ? retry():empty('正在读取本人档案…');
  else if (s.page==='picks') html=selection(s.detail,s)+title('选股视野',details(r,'selection','完整候选'));
  else if (s.page==='fills'){
    html=title('最近成交',details(r,'records','完整流水'))+
      ((s.detail.fills||[]).slice(0,30).map(f=>fillLine(r,f)).join('')||empty('暂无成交'));
  }
  const tabbar=tabs('page',[['summary','概况'],['hold','持仓'],['fills','成交'],['picks','候选'],['review','复盘']],s.page);
  const foot=`<button data-act="prev">${icon('left')} 上一位</button><button data-report>${icon('talk')} 汇报</button>${details(r)}
    <button data-act="next">下一位 ${icon('right')}</button>`;
  const auto=s.auto ? `<div class="of-cycle">${icon('route')} 自动巡场
    <span id="ofCounter"></span><button data-act="pause">${s.auto.paused?'继续':'暂停'}</button>
    <button data-act="skip">下一站</button><button data-act="end">结束</button></div>` : '';
  return panel(`${staffName(r)} ${star(r,s)} ${status(r)}`,auto+tabbar,warning+html,foot,s);
}
function panel(heading,head,body,foot,s){
  const framing=s.panel==='worker'&&!s.flat&&!s.wide?
    tool(s.deskWide?'people':'cam','framing',s.deskWide?'切换到人物近景':'切换到工位全景'):'';
  return `<div class="of-panelhead"><h2>${heading}</h2><div>${framing}${tool(s.wide?'shrink':'expand','wide',s.wide?'收起':'展开视图')}
    ${tool('close','close','关闭面板')}</div></div>${head}
    <div class="of-scroll" tabindex="0">${body}</div>${foot?`<div class="of-foot">${foot}</div>`:''}`;
}
function orderOptions(d,s) {
  return `<div class="of-switch">${[['i','工号'],['day',d.period],['total','累计盈亏'],['weight','仓位']].map(
    ([k,t])=>tab('order',esc(t),k,k===s.order)).join('')}</div>`;
}
// 虚构员工的年龄和照片跟随工号。名册排序不影响工位、角色或交易数据。
const ages=[23,22,25,24,27,23,26,21,22,25,21,20];
function portrait(i,team) {
  const fresh=!!styleOf(modelFor(i,team));
  return `<span class="of-idphoto${fresh?' of-muse':''}" aria-hidden="true"
    style="background-position:${i%4*100/3}% ${Math.floor(i/4)*100/3}%"></span>`;
}
function directory(d,s){
  const list=s.order==='i' ? d.rows : sortRows(d.rows,s.order);
  const links=`<div class="of-shortcuts">${places.slice(12).map((p,j)=>visit(p,icon(['home','dot','book'][j])+p.name)).join('')}</div>`;
  const rows=list.map(r=>`<div class="of-roster">${star(r,s)}${visit(r,`${portrait(r.i,s.team)}
      <span class="of-identity"><span>${staffName(r)}</span>
        <small>${ages[r.i]} 岁 <span class="of-trait">${persona(r.id).trait}</span></small></span>
      <small class="of-checked">${s.seen.has(r.id)?icon('check'):'未巡'}</small>
      ${r.issue?badge('异常','of-attn'):s.order==='weight'?percent(r.weight,1):amt(s.order==='total'?r.total:r.day)}
      ${icon('right')}`,'of-employee')} </div>`).join('');
  return panel(`员工名册 ${badge(s.seen.size+' / '+d.rows.length+' 已巡')}`,
    orderOptions(d,s),links+`<div class="of-crew">${rows}</div>`,
    `<button data-act="reset">重置进度</button><button data-act="single">下一位</button><button data-act="tour">${icon('route')} ${s.seen.size===d.rows.length?'再巡一轮':'自动巡场'}</button>`,s);
}

function headquarters(d,s) {
  let body='';
  const bar=tabs('page',[['team','全员表现'],['common','共同持仓'],['tape','成交动态']],s.page);
  if (s.page==='common') {
    const {missing,stocks}=commonPositions(d);
    const shared=stocks.filter(x=>x.holders.length>1);
    if(missing.length)body+=`<div class="of-callout of-attn">未计入明细待核对的席位　${missing.map(esc).join('、')}</div>`;
    body+=title('多位员工共同持有',badge(shared.length+' 只'));
    body+=shared.map(x=>`<div class="of-stock"><div class="of-line">
      <strong>${esc(x.name)} <small>${esc(x.code)}</small></strong><b>${x.holders.length} 席</b></div>
      <div class="of-line"><span>合计市值 ${cash(x.value)}</span><small>占总权益 ${percent(ratio(x.value,d.equity))}</small></div>
      <div class="of-holders">${x.holders.map(r=>visit(r,staffName(r))).join('')}</div></div>`).join('') ||
      empty('已核实的持仓中暂无重叠');
  } else if(s.page==='tape') {
    body=title('最近成交',badge(d.fills.length+' 笔'))+
      (d.fills.map(f=>fillLine(d.byId.get(f.agent_id),f,true)).join('') || empty('暂无成交'));
  } else {
    const sorted=s.order==='i' ? d.rows : sortRows(d.rows,s.order);
    body=`<div class="of-facts">${stat('参赛总权益',cash(d.equity))}
      ${stat(esc(d.period),signed(d.pnl),'',tone(d.pnl))}
      ${stat('累计盈亏',signed(d.total),'',tone(d.total))}
      ${stat('总仓位',percent(ratio(d.invested,d.equity),1))}</div>`;
    body+=orderOptions(d,s)+`<div class="of-table of-sort-${s.order}" role="table" aria-label="参赛账户">
      <div class="of-tr" role="row"><span>员工</span><span>总权益</span><span>${esc(d.period)}</span>
      <span>累计盈亏</span><span>仓位</span><span>平仓胜率</span><span>状态</span></div>
      ${sorted.map(r=>visit(r,`<span>${staffName(r)}</span><span>${cash(r.ok?r.a.equity:null)}</span>
        <span>${amt(r.day)}</span><span>${amt(r.total)}</span><span>${percent(r.weight,1)}</span>
        <span>${percent(r.win,1)}</span><span>${status(r)}</span>`,'of-tr')).join('')}</div>`;
    body+=`<p class="of-note">点击员工前往工位。合计仅含参赛账户，平仓胜率按完整轮次扣费后计算。</p>`;
  }
  return panel('老板办公室',bar,body,
    `${link('#/weekly','周复盘')}<button data-act="sit">${icon('chair')} 落座</button><button data-act="tour">${icon('route')} 自动巡场</button>`,s);
}
function lab(d,s) {
  const g=d.greedy;
  let body=empty('实验账户尚未同步');
  if (g) {
    const p=g.position;
    body=`<div class="of-facts">${stat('独立权益',cash(g.equity))}${stat('累计盈亏',signed(g.pnl),'',tone(g.pnl))}
      ${stat('初始资金',cash(g.initial))}${stat('累计收益率',percent(ratio(g.pnl,g.initial)))}</div>
      <p class="of-note">独立模拟 · 不计入员工排名及合计</p>
      ${title('决策状态',badge(g.status))}<p>${esc(g.reason)}</p>`;
    if(p) {
      const source=d.rows.find(r=>r.name===p.agent);
      body+=title('持仓',source ? visit(source,'来自 '+esc(p.agent)+' '+icon('right')):esc(p.agent))+
        positionLine(null,p,d)+
        `<div class="of-facts">${stat('入场预估胜率',valid(p.rate_bp)?percent(p.rate_bp/10000):'—')}
          ${stat('入场市场温度',valid(p.temperature)?p.temperature+'%':'—')}</div>`;
    }
    body+=title('最近成交')+((g.fills||[]).slice(0,8).map(f=>fillLine(null,f)).join('')||empty('暂无成交'));
  }
  return panel('算法实验室 '+badge('贪心算法'),'',body,
    link('#/greedy','逐轮演化与收益')+'<button data-act="hq">回办公室</button>',s);
}
function weekly(d,s,main) {
  const reviews=d.rows.flatMap(r=>(r.a.reviews||[]).map(n=>({n,r})));
  const dates=[...new Set(reviews.map(x=>x.n.day))].sort().reverse();
  const day=dates.includes(s.reviewDay)?s.reviewDay:dates[0];
  const list=reviews.filter(x=>x.n.day===day).sort((a,b)=>b.n.day_pnl-a.n.day_pnl);
  const head=`<div class="of-switch">${dates.map(k=>tab('date',esc(k.slice(5)),esc(k),k===day)).join('')}</div>`;
  const body=list.length ? title(esc(day)+' 收盘笔记',badge(list.length+' 份'))+
    list.map(({r,n})=>note(r,n,`<div class="of-line">${staffName(r)} ${amt(n.day_pnl)} ${icon('right')}</div>`)).join('') :
    empty('暂无近期复盘笔记');
  return panel('交易会议室',main+head,body,link('#/weekly','周报、历史周与打印')+'<button data-act="hq">回办公室</button>',s);
}
const setting=(s,k,label,choices)=>title(label)+`<div class="of-switch" data-option="${k}">
  ${choices.map(([value,name])=>tab('set',name,value,s[k]===value)).join('')}</div>`;
const hosting=s=>setting(s,'host','会议托管',[['off','手动召集'],['on','交易日自动开会']]);
function schedule(s,kind,label){
  const hours=meetingHours[kind].slice().sort().map(v=>[v,v]);
  return setting(s,kind,label,hours);
}

function meetingRoom(d,s) {
  const main=tabs('page',[['','会议安排'],['minutes','会议纪要'],['week','周复盘']],s.page);
  if(s.page==='week')return weekly(d,s,main);
  const foot=link('#/weekly','查看周报')+'<button data-act="settings">场景设置</button>';
  if(s.page==='minutes'){
    const book=s.minutes,a=book?.[s.minuteTab];
    const toggle=book?.morning && book.review?'<div class="of-switch">'+
      tab('minute','早会','morning',s.minuteTab==='morning')+
      tab('minute','复盘会','review',s.minuteTab==='review')+'</div>':'';
    const body=!a?empty('本次进入公司后还没有完成会议。'):
      toggle+title(a.title,badge(a.date))+a.items.map(t=>{
        const visit=t.i!==12 && d.byId.has(t.id)?
          `<button data-who="${esc(t.id)}">去工位 ${icon('right')}</button>`:'';
        const status=t.presented===false?' '+badge('未发言 · 书面材料'):'';
        return `<div class="of-summary">${visit}<b>${esc(t.name)}</b>${status}<p>${esc(t.line)}</p></div>`;
      }).join('')+'<p class="of-note">早会和复盘会各保留最近一份。离开 3D 公司、刷新或跨日后清空。</p>';
    return panel('交易会议室',main,body,foot,s);
  }
  const reviewed=meetingDate(d),held=s.held?.day===d.today?s.held:{};
  const live=s.host==='on';
  const card=(kind,caption,description,ready=true)=>`<div class="of-slot">
    <strong>${esc(s[kind])}</strong>
    <span><b>${caption}</b>${held[kind]?badge('今日已开'):''}<small>${esc(description)}</small></span>
    <button data-meet="${kind}" ${s.flat||!ready?'disabled':''}>${icon('play')}立即开会</button></div>`;
  const body=title('会议日程',badge('北京时间'))+
    card('morning','交易早会','当前持仓与选股重点')+
    card('review','收盘复盘会',reviewed?reviewed+' · 盈亏与成交':'还没有收盘数据',!!reviewed)+
    hosting(s)+
    (s.flat?'<p class="of-note">请恢复 3D 场景后再开会。</p>':
      '<p class="of-note">'+(d.closed?'今天休市，可手动开会。':'')+
      (live?'请保持 3D 公司在前台。巡查和查看面板时会顺延，早会补开到 09:30 前，复盘补开到当天结束。':
        '开启后，3D 公司在前台时，每个交易日自动召集两次会议。会议只读看板快照。')+'</p>')+
    (live?schedule(s,'morning','早会时间')+schedule(s,'review','复盘时间'):'')+
    (s.reduced || s.motion==='instant'?'<p class="of-note">当前使用直接入座。关闭减少动效并将自动寻路设为「走过去」，即可看到集合和返回工位。</p>':'')+
    setting(s,'voice','汇报方式',[['off','只看字幕'],['local','字幕和本机语音']]);
  return panel('交易会议室',main,body,foot,s);
}

export function meetingHUD(m,s){
  const {agenda,index,phase,paused,count}=m;
  const talk=phase==='talk',leave=phase==='leave',item=agenda.items[index];
  const size=agenda.items.length;
  const status=leave?'返回工位':talk?(item.i===12?item.tag:(index+' / '+(size-2))):'入场';
  const speaker=item.i===12?12+Math.max(0,bosses.findIndex(([k])=>k===s.boss)):item.i;
  const view=(k,name)=>tab('view',name,k,m.view===k);
  const previous='<button data-act="earlier" aria-label="上一位" '+(!index?'disabled':'')+'>'+icon('left')+'</button>';
  const next='<button data-act="later" aria-label="'+(index===size-1?'散会':'下一位')+'">'+icon('right')+'</button>';
  const lines=talk?`${portrait(speaker,s.team)}<div class="of-say" aria-live="polite">
    <b>${esc(item.name)} <small>${esc(item.tag)}</small></b><p>${esc(item.line)}</p></div>
    <div class="of-step">${previous}${next}</div>`:
    `<div class="of-say"><b>${leave?'会议结束':'全员集合'}</b><p>${leave?'已回到工位':'已入座'}　${count} / ${size-1}</p></div>
    <button data-act="later">${leave?'直接返回':'直接入座'} ${icon('right')}</button>`;
  return `<div class="of-session-top of-glass">
    <div class="of-subject"><b>${esc(agenda.title)}</b><small>${esc(agenda.date)}</small></div>
    <div class="of-views">${view('auto','自动')}${view('wide','全景')}${talk?view('chair','老板席'):''}</div>
    <div class="of-meet-actions"><button data-act="hold">${paused?'继续':'暂停'}</button>
    <button data-act="dismiss">${talk?'散会':'退出'}</button></div></div>
    <div class="of-session-bottom of-glass"><div class="of-timeline">
    <span>${paused?'已暂停':status}</span><i><em style="width:${talk?(index+1)*100/size:count*100/(size-1)}%"></em></i></div>
    <div class="of-lines">${lines}</div></div>`;
}

function looks(d,s){
  const person=s.look===12?null:d?.rows[s.look];
  const name=person?esc(person.name)+' · '+ages[s.look]+' 岁':'老板 · 28 岁';
  const group=bosses.map(([key,label],i)=>tab('boss',
    portrait(12+i,'studio')+'<span>'+label+'</span>',key,s.boss===key && !person)).join('');
  const staff=(d?.rows||[]).slice(0,12).map(r=>tab('look',
    portrait(r.i,s.team)+'<span>'+esc(r.name)+'</span>',r.i,r.i===s.look)).join('');
  return panel('角色造型 '+badge(person?persona(person.id).trait:'老板'),'',
    title('老板造型',badge('选择后自动保存'))+'<div class="of-looks-grid">'+group+'</div>'+
    title('员工近景')+'<div class="of-looks-grid">'+staff+'</div>'+
    '<p class="of-note">拖动人物可转动视角，滚轮或双指可缩放。这里只看造型，不计入巡查。</p>',
    '<button data-act="settings">'+icon('left')+' 返回设置</button>'+
    '<span class="of-look-name">'+name+'</span><button data-act="front">'+icon('refresh')+' 正面</button>',s);
}
function options(s) {
  const selected=bosses.findIndex(([key])=>key===s.boss);
  const boss=selected<0?0:selected;
  return panel('场景设置','',
    (s.flat?'':'<button class="of-preview-open" data-act="looks" '+(s.pendingTeam?'disabled':'')+'>'+
      portrait(12+boss,'studio')+'<span>角色造型<small>老板 · '+bosses[boss][1]+'　查看全员近景</small></span>'+icon('right')+'</button>')+
    setting(s,'team','员工造型',[['studio','清甜与御姐'],['mixed','男女混合']])+
    `<p class="of-note" role="status">${s.pendingTeam?'正在切换造型…':s.team==='mixed'?'保留八位男员工和四位新造型女员工。':'十二位女员工，各有自己的发型和穿搭。'}</p>`+
    hosting(s)+title('开会时间','<button data-act="hall">会议安排 '+icon('right')+'</button>')+
    '<p class="of-note">'+s.morning+' 交易早会　'+s.review+' 收盘复盘会 · 北京时间。仅在 3D 公司前台自动召集。</p>'+
    setting(s,'light','窗外时间',[['auto','跟随北京时间'],['day','白天'],['night','夜景']])+
    setting(s,'quality','画面与功耗',[['low','节能'],['auto','均衡'],['high','高清']])+
    setting(s,'tags','工位铭牌',[['name','姓名'],['day','每日盈亏'],['off','隐藏']])+
    setting(s,'motion','自动寻路',[['walk','走过去'],['instant','直接到达']])+
    setting(s,'voice','走近工位时汇报',[['off','只看字幕'],['local','字幕和本机语音']])+
    `<p class="of-note">仅读取本机中文语音包。浏览器不支持时保留字幕。员工的神态跟随当日盈亏，休市看最近收盘。打开工位的成交页，可以逐笔回放买卖动作。</p>`+
    title('操作说明')+
    `<div class="of-guide">
      <p>点击地面走动，点击员工或铭牌前往工位。拖动场景转向，滚轮或双指缩放。</p>
      <p>${key('WASD')} 或方向键移动，${key('Shift')} 加速，${key('E')} 巡查。</p>
      <p>${key('H')} 回办公室　${key('M')} 全景　${key('V')} 切换人称</p>
      <p>${key('P')} 隐藏界面　${key('Esc')} 关闭面板或取消行走</p>
      <p>巡查进度保存在本浏览器，按北京时间每日重置。自动巡场会先看异常和已加星的员工，再按当日盈亏从低到高巡视，完成后回到办公室。</p>
    </div>`,
    `<button data-act="spawn">回大厅入口</button><button data-act="photo">${icon('cam')} 隐藏界面</button>`,s);
}
export function panelHTML(d,s) {
  if(s.panel==='settings') return options(s);
  if(s.panel==='looks') return looks(d,s);
  if(!d) return panel('等待连接','',empty('正在读取公司总览'),'<button data-act="retry">重新读取</button>',s);
  if(s.panel==='directory') return directory(d,s);
  if(s.focus===12) return headquarters(d,s);
  if(s.focus===13) return lab(d,s);
  if(s.focus===14) return meetingRoom(d,s);
  const r=d.rows[s.focus];
  if (!r) return directory(d,s);
  return worker(d,r,s);
}
export function hintHTML(s,near,label,employee) {
  if (s.seated) return `<div class="of-glass of-travel"><button data-act="stand">${icon('chair')} 起身</button><button data-act="hq">查看全员</button></div>`;
  if (s.goal) return `<div class="of-glass of-travel">${icon('go')} 前往${esc(label)}
    <button data-act="arrive">直接到达</button>${tool('close','stop','取消行走')}</div>`;
  if (near && employee) {
    if(s.brief?.id===employee.id) return `<button class="of-glass of-brief of-speaking" data-visit="${near.i}">
      <span>${icon('talk')} ${esc(label)} · ${s.brief.cue?'新成交 '+stamp(s.brief.cue.fill).slice(6):persona(employee.id).trait}
      <small>${key('E')} 巡查 ${icon('right')}</small></span>
      <strong>${esc(s.brief.line)}</strong></button>`;
    const hb=employee.latest, text=employee.issue || hb?.thought || hb?.detail || hb?.theme;
    if(text) return `<button class="of-glass of-brief" data-visit="${near.i}">
      <span>${key('E')} 巡查${esc(label)} ${icon('right')}
      <small>${employee.issue?'当前异常':'最近心跳 '+china(hb?.ts).slice(5,16)}</small></span>
      <strong>${esc(text)}</strong></button>`;
  }
  if (near) return `<button class="of-interact" data-visit="${near.i}">${key('E')} ${near.i<12?'巡查':'进入'}${esc(label)} ${icon('right')}</button>`;
  if(s.mode==='map'||s.flat) return '<div class="of-tips">选择工位或房间前往</div>';
  if(!s.started) return `<div class="of-tips"><span>${key('WASD')} 移动　·　</span>拖动转向　·　点击工位巡查</div>`;
  return '';
}
