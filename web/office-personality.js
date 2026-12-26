/* 表演参数只影响公仔与台词。交易引擎不读取这些数据。 */
import {cash,china,percent,price,valid} from './office-data.js';

const role=(trait,signature,tempo,energy,hello,buy,sell,win,loss)=>
  ({trait,signature,tempo,energy,hello,buy,sell,win,loss});
const cast={
  tail:role('守时派','watch',.95,.71,'老板，尾盘那几分钟我盯得最紧。','看准时间，买到了。','卖出记好时间。','时间踩准了！','这笔的时机得再看看。'),
  low:role('耐心派','chin',.78,.63,'老板，我慢慢找低位的支撑。','等到这一笔了。','这笔卖完，我再看一眼。','耐心有回报。','这次支撑没替我赚到钱。'),
  dragon:role('热血派','pump',1.25,1.15,'老板，我盯的是强势龙头！','拿下这一笔！','出手，卖了！','漂亮，赚到了！','唉，这回没打好。'),
  trend:role('节奏派','beat',1.08,.87,'老板，我把底仓和做 T 分开看。','买单跟上节奏了。','卖单成交，接着看价差。','这一下节奏对了！','这笔节奏得再找找。'),
  qmulti:role('分析派','glasses',.86,.61,'老板，我把几项因子放在一起比。','买入已记，留好评分。','卖出已记，核对结果。','扣费后是正数。','负数，我会复查评分。'),
  qpair:role('决断派','one',1.12,1.01,'老板，我一次只盯一只。','目标选定，买到了！','卖单已成。','这一击拿分了！','这次选错了，认账。'),
  qvol:role('沉稳派','calm',.72,.53,'老板，我更在意持仓的波动。','买到了，稳住。','卖出成交，记好费用。','小步向前。','这次回撤我记下了。'),
  qseason:role('计划派','count',.9,.75,'老板，我按日历找交易窗口。','买入，记下日期。','卖出，日期记好了。','这页记上一笔盈利。','这一页要留个标记。'),
  break:role('行动派','launch',1.3,1.08,'老板，放量突破是我的强项！','买到了，盯住量能！','卖出，这笔记下了！','好，冲出利润了！','这笔没跑赢，回头看量。'),
  reverse:role('逆向派','temple',.94,.93,'老板，我专看急跌后的转机。','买到了，再看承接。','卖出，回头复盘。','这一笔赢了！','这次没等到好结果。'),
  gap:role('抢先派','salute',1.18,.96,'老板，开盘前我就盯着竞价。','买到了，盯紧开盘价。','卖出成交！','这笔抢得好！','这笔得再对对开盘价。'),
  hft:role('快手派','headset',1.42,.81,'老板，我做 ETF，赚的是来回的价差。','买单成交！','卖单成交！','扣完费用还有赚。','这笔价差没赚到。')
};
const fallback=role('专注派','wave',1,.75,'老板，我来汇报。','买入成交。','卖出成交。','这笔盈利。','这笔亏损。');
export const persona=id=>Object.hasOwn(cast,id)?cast[id]:fallback;

export function moneyLine(n) {
  if (!valid(n)) return '盈亏待核对';
  return n===0?'盈亏持平':(n>0?'盈利 ':'亏损 ')+cash(Math.abs(n))+' 元';
}
export function briefing(row) {
  const {a,id,ok,day,label,weight,issue}=row;
  const greeting=persona(id).hello;
  if (issue) return '老板，我这里有运行异常，请看工位档案。';
  if (!ok) return '老板，账户数据还没核对好，稍等一下。';
  const result=(label==='当日盈亏'?'今天':label)+' '+moneyLine(day);
  const pos=!Number.isInteger(a.positions) ? '持仓待核对' : !a.positions ? '目前空仓' :
    '持仓 '+a.positions+' 只'+(valid(weight)?'，仓位 '+percent(weight,1):'');
  const f=row.lastFill;
  let detail='';
  if (canPerform(f) && f.id===a.fill_seq && (!f.agent_id || f.agent_id===id) &&
      f.day===row.asOf && china(f.ts).slice(0,10)===row.asOf && (f.name||f.code)) {
    detail=`${china(f.ts).slice(11,16)} ${f.side}${f.name||f.code}。`;
  } else if (row.note?.day===row.asOf && Number.isInteger(row.note?.day_fills)) {
    detail=row.note.day_fills ? `共成交 ${row.note.day_fills} 笔。` : '没有成交。';
  } else if (row.holdings?.length && row.holdings.every(p=>valid(p.value))) {
    const largest=row.holdings.reduce((a,b)=>b.value>a.value?b:a);
    if(largest.name) detail=`最大持仓是${largest.name}。`;
  }
  return `${greeting}${result}。${detail}${pos}。`;
}
export const canPerform=f=>!!f && Number.isInteger(f.id) && f.id>0 && valid(f.ts) && f.ts>0 &&
  !!(f.name||f.code) && ['买入','卖出'].includes(f.side) && valid(f.price) && f.price>0 && valid(f.qty) && f.qty>0;
export function tradeCue(row,fill,ts,replay=false) {
  if(!canPerform(fill) || !Number.isInteger(row?.a?.fill_seq) || fill.id>row.a.fill_seq ||
      fill.agent_id && fill.agent_id!==row.id) return null;
  const kind=fill.side==='买入'?'buy':'sell';
  // 卖出盈亏取报表分摊双边费用后的这笔净额，不用原始值、日盈亏或下一笔价格猜测。
  const net=kind==='sell' && valid(fill.pnl)?fill.pnl:null;
  const outcome=net>0?'win':net<0?'loss':'';
  return {kind,fill,net,outcome,replay,ts,until:ts+(outcome?5100:3200)};
}
export function tradeLine(row,cue) {
  const {fill:f,kind,outcome,net}=cue;
  const p=persona(row.id);
  const line=`${p[kind]}${f.name||f.code}，${price(f.price)} 元${f.side} ${f.qty} 股。`;
  return line+(outcome?p[outcome]:'')+(valid(net)?'本笔净'+moneyLine(net)+'。':'');
}
export const stamp=f=>china(f.ts).slice(5);
export function performanceAt(cue,ts) {
  if(!cue || ts<cue.ts || ts>=cue.until) return null;
  const second=cue.outcome && ts>=cue.ts+1850;
  const start=second?cue.ts+1850:cue.ts, end=!second && cue.outcome?cue.ts+1850:cue.until;
  const age=(ts-start)/1000;
  const scale=Math.max(0,Math.min(1,age/.29,(end-ts)/460));
  return {kind:second?cue.outcome:cue.kind,age,mix:scale*scale*(3-2*scale)};
}

// 以账号为键，不以工位号猜测策略。一批多笔保留每人最新一笔，完整流水仍可逐笔回放。
export function updateActors(previous,data,old,fresh,ts) {
  const actors=new Map();
  for (const row of data.rows) {
    const {id,day}=row, prior=previous?.byId.get(id);
    const continuous=prior && previous.today===data.today && previous.sys.started===data.sys.started &&
      prior.a.strategy_version===row.a.strategy_version && row.a.fill_seq>=prior.a.fill_seq;
    const last=continuous && old.get(id);
    let cue=last?.cue?.until>ts?last.cue:null;
    const f=continuous && fresh.find(x=>x.agent_id===id && canPerform(x));
    let lastMood=last?.lastMood??-Infinity;
    const mood=row.issue?0:Math.sign(day||0);
    if (f) {
      cue=tradeCue(row,f,ts);lastMood=ts;
    } else if(!cue && last && !data.closed && mood && valid(prior.day) &&
        mood!==Math.sign(prior.day) && ts-lastMood>=20000 && !prior.issue) {
      cue={kind:mood>0?'win':'loss',ts,until:ts+2500};
      lastMood=ts;
    }
    actors.set(id,{id,role:persona(id),mood,cue,lastMood});
  }
  return actors;
}
