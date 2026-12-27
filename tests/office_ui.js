// 运行 node tests/office_ui.js。全部使用合成快照，无需后台或第三方依赖。
'use strict';
const assert=require('node:assert/strict');
(async()=>{
  const {entry,places,desks,room,free,step,visible,distance,route,nearest,walls,planMeeting,alongTrack}=await import('../web/office-floor.js');
  const {advance,character,startPath,view,pick,arrive,ground,assemble,advanceMeeting}=await import('../web/office-play.js');
  const {miniPick}=await import('../web/office-map.js');
  const {snapshot,changes,patrolOrder,commonPositions,sortRows,china,cash,meetingDue}=await import('../web/office-data.js');
  const {meetingAgenda}=await import('../web/office-personality.js');
  const {panelHTML,totals,meetingHUD}=await import('../web/office-ui.js');
  assert.equal(desks.length,12);
  const points=[entry,...places.map(p=>p.goal)];
  for(const from of points) for(const to of points) {
    const path=route(from,to);
    assert.ok(path && path.length>0);
    let last=from;
    for(const p of path) {
      assert.ok(free(p) && visible(last,p));
      last=p;
    }
    assert.deepEqual(last,to);
  }
  assert.ok(!free(desks[0]));
  assert.equal(route(entry,desks[0]),null);
  assert.ok(!visible({x:4,z:-5},{x:4,z:-8}));
  assert.deepEqual(step({x:4,z:-5},0,-3),{x:4,z:-5});
  assert.ok(free(step(entry,123,84)));
  assert.ok(visible({x:0,z:walls.lobby+1},{x:0,z:walls.lobby-1}));
  const s={mode:'third',zoom:12.68,pitch:.47,yaw:0,person:character(),reduced:true};
  const cam=()=>view(s,1280,760,{width:0,height:0},.017);
  const front=cam();
  assert.ok(front.inFrame(0,0,0,1));
  assert.ok(!front.inFrame(0,2,40,1));
  assert.ok(!front.inFrame(46,1,4,2));
  const q=front.project(0,0,3.72);
  assert.ok(distance(ground(front,q.x,q.y),{x:0,z:3.72})<.001);
  for (const p of places) {
    assert.ok(startPath(s,p.goal,p.i));
    let reached;
    for(let k=0;k<256 && reached==null;k++) {
      reached=advance(s,.032,0,0);
      assert.ok(free(s.person));
    }
    assert.equal(reached,p.i);
    assert.equal(nearest(s.person).i,p.i);
    assert.ok(distance(s.person,p.goal)<.0001);
    assert.equal(miniPick(p.x+12.8,p.z+13.3,25.6,24.9),p.i);
    if (p.i<12) {
      s.focus=p.i;
      const close=view(s,1366,768,{width:480,height:630},.017);
      const head=close.project(p.x+.407*p.side,1.65,p.z-.846);
      assert.ok(head && head.x>0 && head.x<886);
      assert.ok(close.inFrame(p.x+.407*p.side,1.65,p.z-.846,.2));
      assert.equal(pick(close,head.x,head.y),p.i);
      s.focus=null;
    }
  }
  assert.equal(room(s.person),'交易会议室');
  assert.equal(room(places[12].goal),'老板办公室');
  assert.equal(room(places[13].goal),'算法实验室');
  assert.ok(startPath(s,entry,7));
  advance(s,.05,1,0);
  assert.equal(s.goal,null);
  assert.equal(s.destination,null);
  assert.equal(arrive(s),undefined);
  startPath(s,places[12].goal,12);
  assert.equal(arrive(s),12);
  s.mode='map';
  const overhead=cam();
  for (const p of places) {
    const q=overhead.project(p.x,.92,p.z);
    assert.equal(pick(overhead,q.x,q.y),p.i);
  }
  const {Mesh}=await import('../web/office-model.js');
  const mesh=new Mesh();
  mesh.at(1,.5,-8,.7,g=>{
    g.box(0,0,0,1,2,3,'#aaccee',.08);
    g.rod([1,2,3],[4,5,6],.2,'#ccddee',8);
    g.oval(0,0,0,1,.5,.8,'#efefef');
  });
  assert.ok(mesh.count>0 && mesh.coords.every(Number.isFinite));
  assert.ok(mesh.indices.length%3===0 && mesh.indices.every(i=>i>=0 && i<mesh.count));
  const now=Date.UTC(2024,0,8,3,0)/1000,day='2024-01-08',fri='2024-01-05';
  assert.equal(china(now),day+' 11:00:00');
  assert.equal(cash(123456),'1,234.56');
  const agents=['alpha','beta','gamma'].map((id,i)=>({
    id,name:'示例<'+id+'>',cash:4000,equity:5000+100*i,day_pnl:(i-1)*50,position_value:1000+100*i,
    positions:1,day_settled:fri,reviews:[{day:fri,day_pnl:(i-2)*10}],
    fill_seq:2,strategy_version:'sample',performance:{wins:0,trades:i}
  }));
  const profiles=Object.fromEntries(agents.map(a=>[a.id,{
    id:a.id,fill_seq:2,strategy_version:'sample',
    positions_detail:[{code:'EXAMPLE',name:'测试',value:a.position_value,qty:1}]
  }]));
  const o={now,system:{started:1,is_trading_day:true,initial_cents:5000},agents,profiles,
    greedy:{initial:900,equity:1100,pnl:200},fills:[]};
  const d=snapshot(o);
  assert.equal(d.pnl,0);
  assert.equal(d.equity,15300);
  assert.equal(d.total,300);
  assert.equal(d.invested,3300);
  assert.equal(d.rows[0].win,null);
  assert.equal(d.rows[1].win,0);
  assert.ok(totals(d).includes('153.00'));
  assert.equal(commonPositions(d).stocks[0].holders.length,3);
  assert.equal(commonPositions(d).stocks[0].value,3300);
  assert.equal(sortRows(d.rows)[0].id,'gamma');
  assert.equal(d.rows[0].id,'alpha');
  const marked=[...d.rows.slice(0,2),{...d.rows[2],issue:'示例'}];
  assert.deepEqual(patrolOrder(marked,new Set(),new Set(['beta'])).map(r=>r.id),['gamma','beta','alpha']);
  assert.deepEqual(patrolOrder(marked,new Set(['gamma']),new Set(['beta'])).map(r=>r.id),['beta','alpha']);
  const rest={...o,system:{...o.system,is_trading_day:false}};
  const closed=snapshot(rest);
  assert.equal(closed.period,'01-05 收盘');
  assert.equal(closed.pnl,-30);
  // 合成时钟验证日程边界、休市、旧快照和一日一次。手动复盘不得跨日补齐缺失项。
  const at=(h,m)=>Date.UTC(2024,0,8,h-8,m)/1000;
  const schedule={host:'on',morning:'09:10',review:'15:05'};
  const am=snapshot({...o,now:at(9,10)}),pm=snapshot({...o,now:at(15,5)});
  const held={day,morning:true};
  assert.equal(meetingDue(am,at(9,9),schedule),'');
  assert.equal(meetingDue(am,at(9,10),schedule),'morning');
  assert.equal(meetingDue(am,at(9,11),schedule,held),'');
  assert.equal(meetingDue(am,at(9,15),schedule,{...held,day:fri}),'morning');
  assert.equal(meetingDue(am,at(9,29),{...schedule,host:'off'}),'');
  assert.equal(meetingDue(am,at(9,30),schedule),'');
  assert.equal(meetingDue(closed,at(9,12),schedule),'');
  assert.equal(meetingDue(am,at(15,5),schedule),'');
  assert.equal(meetingDue(pm,at(15,4),schedule),'');
  assert.equal(meetingDue(pm,at(15,5),schedule,held),'review');
  assert.equal(meetingDue(pm,at(15,5)+86400,schedule),'');
  assert.equal(meetingDue(pm,at(15,5),schedule,{day,review:true}),'');
  const untouched=structuredClone(o);
  const morning=meetingAgenda(am,'morning'),review=meetingAgenda(closed,'review');
  assert.equal(morning.items.length,5);
  assert.match(morning.items[1].line,/最大持仓是测试/);
  assert.equal(review.day,fri);
  assert.equal(meetingAgenda(d,'review').day,fri);
  assert.match(review.items.at(-1).line,/合计亏损 0.30 元/);
  const uneven=structuredClone(rest);
  uneven.agents[0].reviews[0].day='2024-01-04';
  const partial=meetingAgenda(snapshot(uneven),'review');
  assert.equal(partial.items[1].value,undefined);
  assert.match(partial.items.at(-1).line,/暂不合计/);
  const final=structuredClone(o);
  final.now=at(15,7);
  final.agents[0].reviews.unshift({day,day_pnl:260,day_fills:4,day_closed:2,day_wins:1});
  const result=meetingAgenda(snapshot(final),'review');
  assert.equal(result.day,day);
  assert.match(result.items[1].line,/盈利 2.60 元。成交 4 笔。完整平仓 2 轮，盈利 1 轮/);
  assert.match(result.items[2].line,/盘后快照.*待核对/);
  assert.deepEqual(o,untouched);
  assert.equal(meetingAgenda(snapshot({...rest,agents:agents.map(a=>({...a,reviews:[]}))}),'review'),null);
  // 全员进出使用原路径，不能把计时属性写回共享寻路节点。
  const start=character(),saved=structuredClone(start);
  const plan=planMeeting(start);
  assert.equal(plan.tracks.length,13);
  assert.equal(new Set(plan.tracks.map(t=>t.seat)).size,13);
  assert.ok(plan.duration>0 && plan.duration<35);
  for(const from of [...points,{x:-7.52,z:-15}]){
    const test=planMeeting({...from,angle:0});
    for(const p of test.tracks){
      const before=alongTrack(p,0),after=alongTrack(p,test.duration);
      assert.ok(before.home && after.arrived);
      assert.ok(distance(before,p.origin)<.001 && distance(after,p.seat)<.001);
      assert.ok(distance(after,alongTrack(p,test.duration,true))<.001);
      for(let j=p.i===12?1:3;j<p.path.length-3;j++)assert.ok(visible(p.path[j-1],p.path[j]));
    }
  }
  for(let t=0;t<plan.duration;t+=.08){
    const track=plan.tracks.map(p=>alongTrack(p,t));
    track.forEach((p,j)=>{
      assert.ok(Number.isFinite(p.angle) && p.sitting>=0 && p.sitting<=1);
      for(let k=0;k<j;k++)assert.ok(distance(p,track[k])>.5);
    });
  }
  assert.deepEqual(start,saved);
  assert.ok(!('at' in places[14].goal));
  const session=assemble(planMeeting(start,3),morning);
  const speakers=new Set();
  for(let n=0;n<1800;n++){
    if(!advanceMeeting(session,.1))break;
    if(session.phase==='talk'){
      const i=morning.items[session.index].i;
      assert.ok(session.motion[i].featured && session.motion[i].arrived);
      speakers.add(i);
      assert.doesNotMatch(meetingHUD(session,{team:'studio',boss:'ink'}),/示例<alpha>/);
    }
  }
  assert.deepEqual([...speakers],[12,0,1,2]);
  assert.equal(session.phase,'leave');
  const instant=assemble(planMeeting(start,3),review,true);
  instant.paused=true;
  assert.ok(advanceMeeting(instant,200));
  assert.equal(instant.phase,'talk');
  assert.equal(instant.elapsed,0);
  assert.equal(instant.count,4);
  assert.deepEqual([...session.presented],[0,1,2,3,4]);
  const log={focus:14,panel:'room',page:'minutes',minutes:{morning,review},minuteTab:'morning'};
  const notes=panelHTML(am,log);
  assert.match(notes,/data-minute="review"/);
  assert.match(notes,/data-who="alpha"/);
  assert.doesNotMatch(notes,/<alpha>/);
  assert.match(panelHTML(am,{...log,minuteTab:'review'}),/合计亏损 0.30 元/);
  const split=structuredClone(rest);
  split.agents[0].day_settled='';
  assert.equal(snapshot(split).pnl,null);
  const next=structuredClone(o);
  next.agents[0].fill_seq=3;
  next.fills.push({id:3,agent_id:'alpha',day,ts:now-8,side:'买入'});
  const updated=snapshot(next);
  assert.equal(changes(d,updated).length,1);
  for (const before of [null,updated,{...d,today:fri},{...d,sys:{started:2}}]) {
    assert.equal(changes(before,updated).length,0);
  }
  assert.equal(changes(d,{...updated,closed:true}).length,0);
  assert.equal(changes(d,snapshot({...next,now:now+80})).length,0);
  assert.equal(updated.rows[0].holdings,null);
  assert.equal(commonPositions(updated).stocks[0].holders.length,2);
  assert.deepEqual(commonPositions(updated).missing,[agents[0].name]);
  const state={focus:0,panel:'worker',page:'hold',seen:new Set(),stars:new Set()};
  const html=panelHTML(updated,state);
  assert.ok(html.includes('持仓明细未核实') && !html.includes('当前空仓'));
  assert.ok(html.includes('示例&lt;alpha&gt;') && !html.includes('<alpha>'));
  const invalid=structuredClone(o);
  invalid.agents[0].cash=null;
  assert.equal(snapshot(invalid).equity,null);
  assert.equal(snapshot(invalid).pnl,null);
  const picks={...state,page:'picks',previous:true,detail:{candidates:{
    top:[{code:'DAY'}],market_top:[{code:'PUBLIC'}],previous:{day:fri,top:[{code:'PAST'}]}
  }}};
  const candidates=panelHTML(d,picks);
  assert.ok(candidates.includes('PAST') && !candidates.includes('PUBLIC') && !candidates.includes('DAY'));
  console.log('office_ui ok · floor routes, views, snapshots, selection, transactions, patrol and meetings');
})().catch(e=>{console.error(e);process.exitCode=1});
