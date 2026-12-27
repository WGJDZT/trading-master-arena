// node tests/staff_ui.js。模拟快照与关节验证，无浏览器依赖。
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
(async()=>{
  for(const [name,w,h] of [['cast',1086,1448],['outfits',1254,1254],
    ['muse',2304,3072],['fashion',1254,1254]]){
    const data=fs.readFileSync(path.join(__dirname,'../web/office-'+name+'.webp'));
    assert.equal(data.toString('ascii',8,16),'WEBPVP8 ');
    assert.equal(data.readUInt32LE(16)+20,data.length);
    assert.equal(data.readUInt16LE(26),w);
    assert.equal(data.readUInt16LE(28),h);
  }
  const {Mesh,JOINTS,MAT}=await import('../web/office-model.js');
  const {distantIndices}=await import('../web/office-surface.js');
  const {desks,entry,planMeeting,alongTrack}=await import('../web/office-floor.js');
  const {staff,chairman}=await import('../web/office-people.js');
  const {bosses,modelFor,styleOf,seatOf,tileOf}=await import('../web/office-styles.js');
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
  assert.match(html,/data-act="framing"/);
  assert.doesNotMatch(panelHTML(b,{...s,flat:true}),/data-act="framing"/);
  const roster=panelHTML(b,{...s,panel:'directory',focus:null,order:'total'});
  assert.equal((roster.match(/of-idphoto/g)||[]).length,12);
  const ages=Array.from(roster.matchAll(/(\d+) 岁/g),m=>Number(m[1]));
  assert.equal(ages.length,12);
  assert.ok(ages.every(n=>n>=20 && n<=27));
  assert.equal((roster.match(/of-muse/g)||[]).length,12);
  const mixed=panelHTML(b,{...s,panel:'directory',focus:null,order:'total',team:'mixed'});
  assert.equal((mixed.match(/of-idphoto/g)||[]).length,12);
  assert.equal((mixed.match(/of-muse/g)||[]).length,4);
  assert.equal(modelFor(12,'mixed'),25);
  assert.equal(modelFor(12),25);
  assert.equal(modelFor(12,'studio','other'),25);
  assert.deepEqual(bosses.map(([key])=>modelFor(12,'studio',key)),[25,26,27,28]);
  assert.ok(bosses.every(([key])=>seatOf(modelFor(12,'studio',key))===12));
  const wardrobe=panelHTML(b,{...s,look:12,boss:'ink',focus:null,panel:'looks'});
  assert.equal((wardrobe.match(/data-boss=/g)||[]).length,4);
  assert.equal((wardrobe.match(/data-look=/g)||[]).length,12);
  assert.match(html,/data-replay="3"/);assert.match(html,/data-point="TEST0"/);
  assert.doesNotMatch(html,/<i>0/);
  const h=hintHTML({brief:{id:row.id,line:'<script>示例'}},desks[0],row.name,row);
  assert.match(h,/&lt;script&gt;/);
  assert.doesNotMatch(h,/<script>/);

  const portraits=new Set();
  // 以眼平面为基准按实际高度量取半脸，避免依赖固定的网格密度。
  function checkFace(mesh,features,tile,style) {
    assert.ok(features.length===4 && features.every(Number.isFinite));
    const [cx,cy,eye,lip]=features;
    assert.equal(Math.floor(cy*4/1448)*4+Math.floor(cx*4/1086),tile);
    assert.ok(eye>32 && eye<45 && lip>70 && lip<95);
    const [upper,lower,mouth]=mesh.rings,outline=[];
    const v=mesh.coords;
    for(const {base,h,w} of [upper,lower]){
      for(let y=0;y<h;y++){
        let edge=12*(base+y*w);
        for(let col=1;col<w;col++){
          const n=12*(base+y*w+col);
          if(v[n]>v[edge])edge=n;
          assert.ok(v[n+7]<=-1,'颏下取样标记不能丢失');
        }
        outline.push([-v[edge+1]*1000,v[edge]*1000]);
      }
    }
    function width(y){
      const k=outline.findIndex(([h])=>h>=y);
      const [a,x]=outline[k-1],[b,z]=outline[k];
      return x+(y-a)*(z-x)/(b-a);
    }
    const spans=[21,40,57,72,85,99].map(width);
    assert.ok(spans.every((x,j)=>j===0||x<=spans[j-1]+.2),'颊侧应连续收窄');
    // 不同眼颏距离须在下半脸的相同相对高度测量。
    const jaw=style?width(style.height*.56):spans[3];
    assert.ok(spans[1]-spans[2]<8 && jaw>60,'耳垂以下不应突然凹陷');
    if(style){
      assert.ok(Math.abs(width(0)-style.width)<.05);
      assert.ok(Math.abs(outline.at(-1)[0]-style.height)<1.2);
      assert.ok(width(style.height*.6)>style.width*.75);
    }
    // 闭口时两侧唇线重合。开口时口腔边界跟随同一组下颌、嘴角权重。
    const first=upper.base+upper.w*(upper.h-1);
    assert.equal(upper.w,lower.w);
    assert.equal(mouth.h,2);
    let gap=0;
    for(let j=0;j<upper.w;j++){
      const a=first+j,b=lower.base+j;
      for(let k=0;k<3;k++)assert.equal(v[12*a+k],v[12*b+k]);
      const open=mesh.flex[4*a+1]-mesh.flex[4*b+1];
      assert.ok(open>=0 && open<.009);
      gap=Math.max(gap,open);
      if(open<=0)continue;
      for(const [vertex,row] of [[a,0],[b,1]]){
        const start=mouth.base+row*mouth.w;
        let n=start;
        while(n<start+mouth.w && v[12*n]!==v[12*vertex])n++;
        assert.ok(n<start+mouth.w);
        assert.equal(v[12*n+1],v[12*vertex+1]);
        assert.ok(Math.abs(v[12*n+2]-v[12*vertex+2])<.0002);
        for(let k=0;k<4;k++)assert.equal(mesh.flex[4*n+k],mesh.flex[4*vertex+k]);
      }
    }
    assert.ok(gap>.004);
  }
  function checkModel(mesh,options) {
    const used=new Set(),coarse=distantIndices(mesh);
    const wrists=[[Infinity,-Infinity],[Infinity,-Infinity]];
    let tile,shirt=false,hair=false,loose=false;
    const atlas=(u,v)=>{
      assert.ok(u>=0 && u<1 && v>=0 && v<1);
      if(options.pigment)assert.equal(v>=.75,seatOf(options.modelIndex)===12,'仅老板使用第四行');
      const cell=Math.floor(v*4)*4+Math.floor(u*4);
      tile??=cell;
      assert.equal(cell,tile,'所有材质均属于当前角色');
    };
    for(let i=11;i<mesh.coords.length;i+=12) {
      const code=mesh.coords[i],material=code&15;
      const joint=(code>>4)-1;
      used.add(joint);
      if((joint===13 || joint===14) && material===MAT.portrait){
        const span=wrists[joint-13],y=mesh.coords[i-10];
        span[0]=Math.min(span[0],y);
        span[1]=Math.max(span[1],y);
      }
      if(material===MAT.print || material===MAT.portrait) {
        atlas(mesh.coords[i-2],mesh.coords[i-1]);
        if(material===MAT.print)shirt=true;
      }
      // 头皮、发束和衣服后片使用了第二组取样坐标。
      if([MAT.portrait,MAT.hair,MAT.print].includes(material) && mesh.coords[i-5]<0){
        atlas(-mesh.coords[i-5],mesh.coords[i-4]);
      }
      if(material===MAT.hair && mesh.coords[i-5]<0){
        assert.equal(joint,1);
        hair=true;
        if(mesh.coords[i-1]<0)loose=true;
      }
    }
    assert.ok(shirt && hair && tile!=null);
    assert.equal(tile,tileOf(options.modelIndex));
    assert.equal(loose,!!options.pigment && styleOf(options.modelIndex).cut!=='crop');
    if(options.pigment){
      // 颈肩和衣领接缝必须共用空间位置，两套纹理可分别采样。
      const shirt=mesh.rings.find(r=>(mesh.coords[r.base*12+11]&15)===MAT.print);
      const neck=mesh.rings.find(r=>(mesh.coords[r.base*12+11]&15)===MAT.portrait && r.w===shirt.w);
      assert.equal(neck.w,shirt.w);
      for(let j=0;j<neck.w;j++){
        for(let k=0;k<3;k++)assert.equal(mesh.coords[(neck.base+(neck.h-1)*neck.w+j)*12+k],
          mesh.coords[(shirt.base+j)*12+k]);
      }
    }
    for(const [min,max] of wrists)assert.ok(min<-.037 && max>.087,'掌面延伸到袖口内');
    checkFace(mesh,options.features,tile,styleOf(options.modelIndex));
    portraits.add(options.modelIndex);
    assert.equal(used.size,JOINTS);
    assert.ok(mesh.coords.every(Number.isFinite));
    assert.ok(mesh.flex.length<=4*mesh.count && Array.from(mesh.flex).every(Number.isFinite));
    for(const idx of [mesh.indices,coarse]){
      assert.equal(idx.length%3,0);
      assert.ok(idx.every(k=>Number.isInteger(k)&&k>=0&&k<mesh.count));
    }
    assert.ok(coarse.length>0 && coarse.length<mesh.indices.length*.35);
    for(const {base,w,h,reverse} of mesh.rings){
      if(!reverse)continue;
      // 椭球的第一条纬线在下方。粗模也应当朝外，且不能翻转上下两个极点。
      const start=coarse.indexOf(base);
      assert.ok(start>=0 && coarse[start+1]>base && coarse[start+1]<base+w);
      assert.ok(coarse[start+2]>=base+2*w && coarse[start+2]<base+h*w);
    }
  }
  function checkWrists(m) {
    for(const joint of [13,14]){
      // 手掌和前臂的纵轴不能正好相反，否则腕部插值的中点会退化。
      const j=joint*16+4;
      const dot=m[j]*m[j-32]+m[j+1]*m[j-31]+m[j+2]*m[j-30];
      assert.ok(dot>-.98 && dot<=1.00001);
    }
  }
  const plan=planMeeting({...entry,angle:Math.PI});
  function checkConference(i,group,pose){
    const track=plan.tracks[i];
    for(let k=0;k<90;k++){
      const clock=track.end-1.3+k/30;
      const motion=alongTrack(track,clock);
      const speak=motion.arrived && k>=48;
      Object.assign(motion,{clock,talk:speak?(k-48)/30:-1,remaining:2,mood:1,look:.14,featured:speak});
      pose(motion);
      const m=group.bones;
      assert.ok(m.every(Number.isFinite) && group.expression.every(Number.isFinite));
      assert.equal(group.featured,speak);
      assert.ok(Math.abs(Math.min(m[6*16+13],m[7*16+13])-.09)<.006);
      checkWrists(m);
    }
  }
  for(const team of ['studio','mixed'])for(const d of desks){
    const who=actor.get(ids[d.i]);
    const scene={person:{...d.goal},mode:'third',nearDesk:d.i,listening:true};
    for(const [w,h] of [[390,844],[1440,900],[1280,720]]) {
      const cam=view(scene,w,h,{},.016);
      scene.currentCam=null;
      const face=cam.project(d.x+.407*d.side,1.46,d.z-.846),boss=cam.project(d.goal.x,1.79,d.goal.z);
      assert.ok(face.y>70 && face.y<h*.7 && face.x>0 && face.x<w);
      assert.ok(Math.abs(face.x-boss.x)>w*.11);
      const panel=w<700?{width:w,height:h*.55}:{width:518,height:h*.8};
      for(const deskWide of [true,false]){
        const camera=view({...scene,focus:d.i,deskWide},w,h,panel,.016);
        const eyes=camera.project(d.x+.407*d.side,1.46,d.z-.789);
        assert.ok(eyes.x>0 && eyes.x<(w<700?w:w-panel.width));
        assert.ok(eyes.y>70 && eyes.y<(w<700?h-panel.height:h*.72));
      }
    }
    let group;
    const engine={build(draw,options){
      assert.equal(group,undefined);
      const mesh=new Mesh();draw(mesh);
      checkModel(mesh,options);
      return group=options;
    }};
    const animate=staff(engine,d.i,team);
    const fresh=team==='studio'||[1,5,7,9].includes(d.i);
    assert.equal(group.modelIndex,fresh?13+d.i:d.i);
    assert.equal(!!styleOf(group.modelIndex),fresh);
    assert.equal(!!group.pigment,fresh);
    assert.equal(group.shown,false);
    const poses=new Set();
    for(const kind of ['buy','sell','win','loss',null]) {
      who.talk=.64;who.action=kind?{kind,mix:1,age:.65}:null;
      animate(1,.016,d.goal,true,true,false,who,false);
      assert.ok(group.shown && group.bones.every(Number.isFinite));
      checkWrists(group.bones);
      assert.ok(group.expression.every(Number.isFinite));
      if(kind==='win')assert.ok(group.expression[2]>.5);
      if(kind==='loss')assert.ok(group.expression[2]<-.5);
      if(!kind)assert.ok(group.expression[1]>0);
      assert.equal(group.bones.length,JOINTS*16);
      poses.add(group.bones.join());
    }
    assert.equal(poses.size,5);
    // 检查成交确认时的食指、其他手指和掌心。允许按键下沉几毫米。
    const m=group.bones;
    for(let n=0;n<130;n++){
      const age=n/60;
      who.action={kind:'buy',age,mix:Math.min(1,age*3,(2.3-age)*3)};
      animate(age,1/60,d.goal,true,true,false,who,false);
      checkWrists(m);
      for(const j of [0,1]){
        for(const [joint,x,y,z] of [[19+j,(j?1:-1)*-.031,.043,.012],[21+j,0,.045,.013],[13+j,0,.07,.021]]){
          const index=joint*16;
          const at=k=>m[index+k]*x+m[index+4+k]*y+m[index+8+k]*z+m[index+12+k];
          if(Math.abs(at(2)-d.z)<.63)assert.ok(at(1)>.884);
          if(Math.abs(at(0)-d.x-.324*d.side)<.358 && Math.abs(at(2)-d.z+.307)<.116)assert.ok(at(1)>.946);
        }
      }
    }
    // 快速转头时末梢滞后，离开镜头及减少动效时不能保留上一次摆幅。
    animate(1,.016,{x:0,z:99},false,true,false,who,false);
    assert.ok(Math.abs(group.sway[0])>0 && Math.abs(group.sway[0])<=.043001);
    assert.ok(Math.abs(group.sway[1])<=.030001);
    animate(1,.016,d.goal,true,true,true,who,false);
    assert.deepEqual([...group.sway],[0,0]);
    assert.equal(group.shown,false);
    animate(1,.016,d.goal,true,false,false,who,true);
    const still=group.bones.slice();
    animate(12,.016,d.goal,true,false,false,who,true);
    assert.deepEqual(group.bones,still);
    assert.equal(group.expression[1],0);
    assert.deepEqual([...group.sway],[0,0]);
    checkConference(d.i,group,p=>animate(p.clock,.033,d.goal,false,true,false,who,false,p));
  }
  for(const [key] of bosses){
    let chief;
    const walk=chairman({build(draw,options){
      if(options.bones){
        const mesh=new Mesh();draw(mesh);checkModel(mesh,options);
        chief=options;
      }
      return options;
    }},key);
    checkConference(12,chief,p=>walk(p,p.clock,{},true,p.featured));
    for(let a=0;a<6.29;a+=.1){
      walk({x:0,z:0,angle:0,stride:a,moving:1},a,{},true);
      assert.ok(chief.bones.every(Number.isFinite));
      checkWrists(chief.bones);
      const feet=[6,7].map(j=>chief.bones[16*j+13]);
      assert.ok(Math.abs(Math.min(...feet)-.09)<.005);
    }
  }
  assert.equal(portraits.size,24);
  console.log('staff_ui ok · 24 distinct adult models across two teams, pose, expressions, cameras, steps and trade reports');
})().catch(e=>{console.error(e);process.exitCode=1});
