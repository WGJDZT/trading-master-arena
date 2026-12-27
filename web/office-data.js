/* 只读快照的显示口径。金额为分，股价为厘，涨跌幅为基点。 */
const digits = new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2,minimumFractionDigits:2});
export const valid = Number.isFinite;
export const esc = s=>String(s??'').replace(/[<>&"']/g,k=>({
  '<':'&lt;', '>':'&gt;', '&':'&amp;', '"':'&quot;', "'":'&#39;'
})[k]);
export const cash = x=>valid(x) ? digits.format(x/100) : '—';
export const signed = x=>(x>0?'+':'')+cash(x);
export const price = x=>valid(x)?(x/1000).toFixed(3):'—';
export const tone = x=>x>0?'up':x<0?'down':'flat';
export const percent = (x,dp=2)=>valid(x)?(x*100).toFixed(dp)+'%':'—';
export const ratio = (part,total)=>valid(part) && total>0 ? part/total : null;
export const tint = x=>x>0?'#ff8787':x<0?'#50e4b1':'#dceafb';
export const china = ts=>valid(ts) && ts>0 ?
  new Date((ts+28800)*1000).toISOString().replace('T',' ').slice(0,19) : '';
export const minute = m=>valid(m)?String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0'):'—';
export const accent = s=>/^#[\da-fA-F]{6}$/.test(s)?s:'#5cd7ef';
export const sum = nums=>nums.length && nums.every(valid) ? nums.reduce((a,b)=>a+b,0) : null;

export function snapshot(o) {
  const sys=o.system, closed=sys.is_trading_day===false;
  const today=china(o.now).slice(0,10);
  const days=new Set(o.agents.map(a=>a.day_settled));
  const sameDay=days.size===1 ? o.agents[0]?.day_settled : '';
  const period=closed ? sameDay ? sameDay.slice(5)+' 收盘' : '最近收盘' : '当日盈亏';
  const rows=o.agents.map((a,i)=>{
    const p=o.profiles?.[a.id];
    const profile=p && p.id===a.id && p.fill_seq===a.fill_seq && p.strategy_version===a.strategy_version ? p : null;
    const latest=profile?.recent_heartbeat?.[0] || a.heartbeat?.[0];
    const note=a.reviews?.find(n=>n.day===a.day_settled);
    const issue=a.error || profile?.error || profile?.incidents?.current?.[0]?.message ||
      (profile?.incidents?.current?.length ? '有待核查的运行异常' : '');
    const ok=valid(a.equity) && a.equity>0 && valid(a.cash) && valid(a.position_value);
    const day=closed ? note?.day_pnl : a.day_pnl;
    const pos=profile?.positions_detail;
    const holdings=ok && Array.isArray(pos) && pos.length===a.positions ? pos : null;
    const total=ok && valid(sys.initial_cents) ? a.equity-sys.initial_cents : null;
    const lastFill=o.fills?.find(f=>f.agent_id===a.id && f.id===a.fill_seq);
    return {a,i,profile,latest,issue,ok,holdings,note,total,lastFill,asOf:closed?note?.day:today,
      name:a.name, id:a.id, color:accent(a.color), day:ok && valid(day)?day:null,
      weight:ok?ratio(a.position_value,a.equity):null,
      win:ratio(a.performance?.wins,a.performance?.trades),
      label:closed && note ? note.day.slice(5)+' 收盘' : period};
  });
  const pnl=closed && !sameDay ? null : sum(rows.map(r=>r.day));
  const equity=sum(rows.map(r=>r.ok?r.a.equity:null));
  const total=sum(rows.map(r=>r.total));
  const invested=sum(rows.map(r=>r.ok?r.a.position_value:null));
  const issues=[...Object.values(sys.runtime?.issues || {})];
  return {o,rows,sys,period,closed,today,pnl,total,equity,invested,issues,
    label:closed && sameDay ? sameDay : today,greedy:o.greedy,market:o.market||{},
    byId:new Map(rows.map(r=>[r.id,r])),fills:o.fills||[]};
}

export function sortRows(rows,key='day') {
  return [...rows].sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity) || a.i-b.i);
}

// 同一标的只在一个账户内计一次，不把独立实验账户加进分母。
export function commonPositions(data) {
  const symbols=new Map(), missing=[];
  for (const row of data.rows) {
    if (!row.holdings || !row.holdings.every(p=>p.code && valid(p.value))) {
      missing.push(row.name);continue;
    }
    for (const p of row.holdings) {
      let item=symbols.get(p.code);
      if (!item) {
        item={code:p.code,name:p.name,value:0,holders:[]};
        symbols.set(p.code,item);
      }
      if (!item.holders.includes(row)) item.holders.push(row);
      item.value+=p.value;
    }
  }
  const stocks=[...symbols.values()].sort((a,b)=>b.holders.length-a.holders.length || b.value-a.value);
  return {missing,stocks};
}

export function patrolOrder(rows,seen,stars) {
  const queue=rows.filter(r=>!seen.has(r.id));
  return queue.sort((a,b)=>Number(!!b.issue)-Number(!!a.issue) ||
    Number(stars.has(b.id))-Number(stars.has(a.id)) ||
    (a.day??Infinity)-(b.day??Infinity) || a.i-b.i);
}

// 仅在同一服务的流水序号前进时提示新成交。初始化、周末浏览和重连不补播旧消息。
export function changes(before,after) {
  if (!before || after.closed || before.sys.started!==after.sys.started || before.today!==after.today) return [];
  return after.fills.filter(f=>{
    const prior=before.byId.get(f.agent_id), current=after.byId.get(f.agent_id);
    return prior && current && f.day===after.today && valid(prior.a.fill_seq) &&
      f.id>prior.a.fill_seq && f.id<=current.a.fill_seq && after.o.now-f.ts>=0 && after.o.now-f.ts<=60;
  });
}

// 日程以服务端的中国交易日和时钟为准。早会只在开盘前补开，盘后只补当天的会。
// 记录仅含日期和会议类型，交易快照、发言和金额均不写入浏览器存储。
export const meetingHours={
  morning:['09:10','09:00','09:20'],review:['15:05','15:15','15:30']
};
export function meetingDue(data,at,settings,held){
  if(settings.host!=='on' || data?.sys.is_trading_day!==true || !data.rows.length)return '';
  const stamp=china(at);
  if(!stamp || stamp.slice(0,10)!==data.today)return '';
  const time=stamp.slice(11,16),day=held?.day===data.today?held:{};
  if(!day.morning && time>=settings.morning && time<'09:30')return 'morning';
  // 不把下午三点前的累计值当作收盘快照。
  if(!day.review && time>=settings.review && china(data.o.now).slice(11,16)>='15:00')return 'review';
  return '';
}

// 休市或盘中手动复盘时选择最近有收盘笔记的一天，缺卷的账户不向前借用另一日的结果。
export function meetingDate(data) {
  if(data.sys.is_trading_day===true && china(data.o.now).slice(11,16)>='15:00')return data.today;
  let last='';
  for(const r of data.rows)for(const n of r.a.reviews||[]){
    if(/^\d{4}-\d\d-\d\d$/.test(n.day) && n.day<data.today && n.day>last)last=n.day;
  }
  return last;
}
