// node tests/staff_ui.js。模拟快照与关节验证，无浏览器依赖。
'use strict';
const assert=require('node:assert/strict');
(async()=>{
  const {Mesh,JOINTS}=await import('../web/office-model.js');
  const {desks}=await import('../web/office-floor.js');
  const {staff}=await import('../web/office-people.js');
  const {view}=await import('../web/office-play.js');
  const {snapshot,changes}=await import('../web/office-data.js');
  const {persona,briefing,tradeCue,tradeLine,updateActors,performanceAt}=await import('../web/office-personality.js');
  const {encounter,localChinese,spokenText}=await import('../web/office-speech.js');
  const {panelHTML,hintHTML}=await import('../web/office-ui.js');
  const ids=['tail','low','dragon','trend','qmulti','qpair','qvol','qseason','break','reverse','gap','hft'];
  for(const key of ['trait','signature','hello','buy','sell','win','loss']) {
    assert.equal(new Set(ids.map(id=>persona(id)[key])).size,12,key);
  }
  assert.equal(persona('unknown'),persona('__proto__'));
  const time=Date.UTC(2024,0,9,2,23)/1000,day='2024-01-09',prior='2024-01-08';
  const agents=ids.map((id,i)=>({id,name:'员工'+i,positions:1,equity:50000,cash:20000,
    day_pnl:-240,position_value:30000,fill_seq:2,strategy_version:'example',
    day_settled:prior,reviews:[{day:prior,day_pnl:152,day_fills:1}]}));
  const raw={now:time,system:{is_trading_day:true,started:15},agents,fills:[]};
  const a=snapshot(raw);
  const seed=updateActors(null,a,new Map(),[],200);
  for (const person of seed.values())assert.equal(person.cue,null);
  const sample=structuredClone(raw);
  for(const [i,id] of ids.entries()){
    sample.agents[i].fill_seq++;
    sample.fills.push({id:3,agent_id:id,ts:time,day,side:i%3?'卖出':'买入',
      name:'样本<i>'+i,code:'TEST'+i,price:2500,qty:100,pnl:i%3===2?-900:600,pnl_raw:800});
  }
  const b=snapshot(sample),fresh=changes(a,b),actor=updateActors(a,b,seed,fresh,1000);
  assert.equal(fresh.length,12);
  for(const [i,id] of ids.entries()) {
    const item=actor.get(id),row=b.byId.get(id),cue=item.cue;
    assert.equal(cue.kind,i%3?'sell':'buy');
    assert.equal(cue.outcome,['','win','loss'][i%3]);
    assert.equal(cue.net,[null,600,-900][i%3]);
    assert.equal(performanceAt(cue,999),null);
    assert.equal(performanceAt(cue,1570).kind,cue.kind);
    assert.equal(performanceAt(cue,3500).kind,cue.outcome||'buy');
    assert.equal(performanceAt(cue,cue.until),null);
    assert.match(briefing(row),/今天 亏损 2.40 元。10:23/);
    assert.match(briefing(row),/仓位 60.0%/);
    assert.match(tradeLine(row,cue),/2.500 元/);
    if (!cue.outcome)assert.doesNotMatch(tradeLine(row,cue),/净盈利|净亏损/);
  }
  const row=b.rows[0],f=fresh[0];
  for (const invalid of [null,{...f,id:4},{...f,agent_id:'unknown'},{...f,price:0},{...f,qty:0},{...f,side:'未知'}]) {
    assert.equal(tradeCue(row,invalid,0),null);
  }
  const unverified=tradeCue(row,{...f,pnl:null,side:'卖出'},20,true);
  assert.equal(unverified.outcome,'');
  assert.equal(unverified.replay,true);
  assert.equal(tradeCue(row,{...f,pnl:0,side:'卖出'},20).outcome,'');
  const closed=snapshot({...sample,system:{...sample.system,is_trading_day:false}});
  assert.match(briefing(closed.rows[0]),/01-08 收盘 盈利 1.52 元。共成交 1 笔/);
  assert.doesNotMatch(briefing(closed.rows[0]),/10:23|样本/);
  assert.match(briefing({...row,issue:'示例'}),/运行异常/);
  assert.match(briefing({...row,ok:false}),/还没核对/);
  assert.doesNotMatch(briefing({...row,day:null}),/盈利|亏损/);
  assert.equal(updateActors(null,b,actor,[],1020).get(row.id).cue,null);
  assert.equal(updateActors(a,{...b,sys:{started:20}},actor,fresh,1020).get(row.id).cue,null);
  const other=structuredClone(sample);other.agents[0].day_pnl=780;
  const c=snapshot(other);
  const up=updateActors(b,c,actor,[],25000);
  assert.equal(up.get(row.id).cue.kind,'win');
  assert.equal(updateActors(c,b,up,[],29900).get(row.id).cue,null);
  assert.equal(updateActors(c,b,up,[],55000).get(row.id).cue.kind,'loss');
  assert.equal(updateActors(c,closed,up,[],55000).get(row.id).cue,null);

  const meet=encounter();
  assert.equal(meet('low',10,false,true),false);
  assert.equal(meet('low',200,false,false),false);
  assert.equal(meet('low',320,false,false),true);
  assert.equal(meet('low',410,true,false),false);
  meet('',450);assert.equal(meet('low',560,true),false);
  meet('',580);assert.equal(meet('low',1110,true),true);
  assert.equal(meet('tail',1130,true),true);
  const cloud={lang:'zh-CN',localService:false},en={lang:'en-US',localService:true};
  assert.equal(localChinese([cloud,en]),null);
  const zh={lang:'zh-CN',localService:true};
  assert.equal(localChinese([cloud,en,zh]),zh);
  assert.equal(spokenText('01-09 收盘 1,100.25 元，12.3%'),'01月09日收盘 1100.25 元，百分之12.3');
  const s={focus:0,panel:'worker',page:'fills',seen:new Set(),stars:new Set(),detail:{fills:[f]}};
  const html=panelHTML(b,s);
  assert.match(html,/data-replay="3"/);assert.match(html,/data-point="TEST0"/);
  assert.doesNotMatch(html,/<i>0/);
  const h=hintHTML({brief:{id:row.id,line:'<script>示例'}},desks[0],row.name,row);
  assert.match(h,/&lt;script&gt;/);
  assert.doesNotMatch(h,/<script>/);

  for(const d of desks){
    const who=actor.get(ids[d.i]);
    const scene={person:{...d.goal},mode:'third',nearDesk:d.i,listening:true};
    for(const [w,h] of [[390,844],[1440,900],[1280,720]]) {
      const cam=view(scene,w,h,{},.016);
      scene.currentCam=null;
      const face=cam.project(d.x+.407*d.side,1.6,d.z-.846),boss=cam.project(d.goal.x,1.7,d.goal.z);
      assert.ok(face.y>70 && face.y<h*.7 && face.x>0 && face.x<w);
      assert.ok(Math.abs(face.x-boss.x)>w*.11);
    }
    let group;
    const engine={build(draw,options){
      assert.equal(group,undefined);
      const mesh=new Mesh();draw(mesh);
      const used=new Set();
      for(let i=11;i<mesh.coords.length;i+=12)used.add((mesh.coords[i]>>4)-1);
      assert.equal(used.size,JOINTS);
      assert.ok(mesh.coords.every(Number.isFinite));
      return group=options;
    }};
    const animate=staff(engine,d.i);
    const poses=new Set();
    for(const kind of ['buy','sell','win','loss',null]) {
      who.talk=.64;who.action=kind?{kind,mix:1,age:.65}:null;
      animate(1,.016,d.goal,true,true,false,who,false);
      assert.ok(group.shown && group.bones.every(Number.isFinite));
      assert.equal(group.bones.length,JOINTS*16);
      poses.add(group.bones.join());
    }
    assert.equal(poses.size,5);
    animate(1,.016,d.goal,true,true,true,who,false);
    assert.equal(group.shown,false);
    animate(1,.016,d.goal,true,false,false,who,true);
    const still=group.bones.slice();
    animate(12,.016,d.goal,true,false,false,who,true);
    assert.deepEqual(group.bones,still);
  }
  console.log('staff_ui ok · 12 personalities, trade outcomes, arrival, speech, camera and joints');
})().catch(e=>{console.error(e);process.exitCode=1});
