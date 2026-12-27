import {esc,china,snapshot,changes,patrolOrder,meetingHours,meetingDue} from './office-data.js';
import {shell,panelHTML,totals,flash,hintHTML,icon,meetingHUD} from './office-ui.js';
import {places,nearest,room,clamp,distance,shortAngle,planMeeting} from './office-floor.js';
import {character,advance,arrive,cancelPath,startPath,view,pick,ground,assemble,advanceMeeting} from './office-play.js';
import {pins,mapPaint,miniPick} from './office-map.js';
import {renderer} from './office-render.js';
import {scene} from './office-art.js';
import {updateActors,tradeCue,meetingAgenda} from './office-personality.js';
import {conversation} from './office-speech.js';

import {bosses} from './office-styles.js';

const front=()=>({yaw:0,pitch:.047,zoom:1});
const allowed={
  host:['off','on'],...meetingHours,
  light:['auto','day','night'], quality:['auto','high','low'], tags:['name','day','off'], motion:['walk','instant'],
  voice:['off','local'],team:['studio','mixed'],boss:bosses.map(([key])=>key)
};
const readPref=key=>{try{return JSON.parse(localStorage.getItem('office.'+key));}catch{return null;}};
function savePref(key,value) {
  try {localStorage.setItem('office.'+key,JSON.stringify(value));} catch { /* 禁用存储仍可巡查 */ }
}
function initialState() {
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const s={person:character(),look:12,preview:front(),panel:'',focus:null,page:'',detail:null,error:false,seen:new Set(),wide:false,
    mode:'third',zoom:12.68,pitch:.47,yaw:0,t:0,order:'day',keys:new Set(),hiddenDesks:new Set(),reduced,
    stick:{x:0,y:0},started:false,previous:false,photo:false,flat:false,dragging:false,work:false,
    stars:new Set(),deals:new Map(),actors:new Map(),staff:[],auto:null,seated:false};
  s.held=readPref('held');
  const stars=readPref('stars');
  if(Array.isArray(stars))s.stars=new Set(stars);
  for(const [key,items] of Object.entries(allowed)) {
    const saved=readPref(key);
    s[key]=items.includes(saved)?saved:key==='motion'&&reduced?'instant':items[0];
  }
  cancelPath(s);
  return s;
}

export function mount(root,{target,memory,readJson,refresh}) {
  root.innerHTML=shell();
  const $=selector=>root.querySelector(selector);
  const canvas=$('#ofCanvas'), panel=$('#ofPanel'), mini=$('#ofMini'), pad=$('#ofPad');
  const flat=$('#ofFlat'), flatCanvas=document.createElement('canvas');
  flatCanvas.width=940;flatCanvas.height=840;flat.append(flatCanvas);
  const paintPins=pins($('#ofPins'));
  const life=new AbortController();
  const on=(el,type,handler,opts={})=>el.addEventListener(type,handler,{...opts,signal:life.signal});
  const s=initialState();
  const pointers=new Map();
  let d,connection,engine,art,cam,ready=false,dead=false,layout=true,paused=false;
  let generation=0,frameJob=0,delayJob=0,lastFrame=0,lastActivity=performance.now();
  let width=0,height=0,rect={},panelRect={},flatRect={},miniAt=0,night=0,perf=1;
  let sessionPerf=1,sampleMs=0,samples=0,stable=0,moving=false,lastMap='';
  let navTarget=target,seenDay='',hintKey='',toastTimer,feedTimer,focusedTrade;
  let controller,detailTag='',detailAt=0,detailKey='',lastPanel='',lastStats='',lastFeed='',first=true;
  let rafResize, delayedRead;
  const now=()=>connection?.clock ?
    connection.clock.now+Math.floor((Date.now()-connection.clock.at)/1000) : d?.o.now;
  const activeDialog=()=>document.querySelector('dialog[open]');
  const toast=(message)=>{
    const el=$('#ofToast');
    if (!el) return;
    clearTimeout(toastTimer);
    el.textContent=message;el.hidden=false;
    toastTimer=setTimeout(()=>el.hidden=true,3200);
  };
  const label=p=>p ? (p.i<12?d?.rows[p.i]?.name || p.name:p.name) : '';
  const speech=conversation(s,root,toast);
  function saveProgress(){
    savePref('visits',{day:seenDay,ids:[...s.seen]});
  }
  function progress(){
    const n=d?.rows.length||0;
    $('#ofCount').textContent=s.seen.size+'/'+(n||'—');
    const label=$('#ofTour span');
    label.textContent=s.auto?'停止巡场':n && s.seen.size===n?'再巡一轮':'自动巡场';
    label.dataset.short=s.auto?'停止':'巡查';
  }
  function visitProgress(){
    const r=s.focus!=null && d?.rows[s.focus];
    if (!r || !r.ok || connection?.offline || connection?.syncing || !ready || s.seen.has(r.id))return;
    s.seen.add(r.id);saveProgress();progress();
    if (s.seen.size===d.rows.length) toast('已巡查全部员工，可回办公室查看汇总');
  }

  function renderPanel(reset=false) {
    panel.hidden=!s.panel;
    root.classList.toggle('of-inspect',!!s.panel);
    root.classList.toggle('of-looks',s.panel==='looks');
    root.classList.toggle('of-wide',s.wide);
    panel.classList.toggle('of-team',s.focus===12 && s.page==='team');
    if (!s.panel) {panel.innerHTML='';lastPanel='';layout=true;return;}
    const html=panelHTML(d,s);
    if (html===lastPanel) return;
    const scroll=reset ? 0 : panel.querySelector('.of-scroll')?.scrollTop||0;
    const active=document.activeElement;
    const buttons='button, a, [tabindex]';
    const index=panel.contains(active) ? [...panel.querySelectorAll(buttons)].indexOf(active) : -1;
    panel.innerHTML=html;
    lastPanel=html;
    const list=panel.querySelector('.of-scroll');
    if (list) list.scrollTop=scroll;
    if(index>=0 && !reset) panel.querySelectorAll(buttons)[index]?.focus({preventScroll:true});
    counter();layout=true;
  }
  function cancelDetail() {
    clearTimeout(delayedRead);
    controller?.abort();controller=null;
    detailAt=0;detailTag=detailKey='';s.detail=null;s.error=false;
  }
  async function readDetail(force=false) {
    const r=s.focus!=null && d?.rows[s.focus];
    if (!r || !['summary','fills','picks'].includes(s.page) || !s.panel || document.hidden || connection?.offline) return;
    const tab=s.page==='picks'?'selection':'records';
    const key=[d.sys.started,r.id,r.a.strategy_version,tab,d.today].join('/');
    if (key!==detailKey) {cancelDetail();detailKey=key;}
    if (controller) return;
    const age=Date.now()-detailAt;
    if (!force && s.detail && s.detail.fill_seq===r.a.fill_seq &&
        (tab!=='selection' || d.closed || age<8500)) return;
    const job=controller=new AbortController();
    let retry=false;
    try {
      const res=await readJson('/api/agent/'+encodeURIComponent(r.id)+'?tab='+tab,detailTag,job);
      if (dead || controller!==job) return;
      const current=d.rows[s.focus], data=res.data||s.detail;
      if (res.warming || (res.sync && !data)) {retry=true;return;}
      if (!current || current.id!==r.id || data?.id!==r.id || data.tab!==tab ||
          data.strategy_version!==current.a.strategy_version || !Number.isFinite(data.fill_seq)) throw Error('detail');
      // 总览和工位档案是独立快照。任一边先到都等另一边追平，避免同屏出现两套仓位。
      if (data.fill_seq!==current.a.fill_seq) {
        retry=true;s.detail=null;detailTag='';return;
      }
      if (tab==='selection' && !s.detail && !data.candidates?.top?.length && data.candidates?.previous?.day &&
        (d.closed||!data.candidates?.day)) s.previous=true;
      s.detail=data;detailAt=Date.now();detailTag=res.etag||detailTag;
      if(tab==='records' && data.fills?.[0]?.id===current.a.fill_seq) current.lastFill=data.fills[0];
      s.error=false;
      retry=res.sync;
    } catch {
      if (dead || controller!==job) return;
      s.detail=null;s.error=true;detailTag='';
    } finally {
      if (controller===job) {
        controller=null;
        renderPanel();
        if (retry && !document.hidden) {
          clearTimeout(delayedRead);
          delayedRead=setTimeout(()=>readDetail(true),1800);
        }
      }
    }
  }
  function stopInput(){
    s.keys.clear();s.stick={x:0,y:0};pointers.clear();s.dragging=false;
    pad.hidden=true;canvas.style.cursor='';
  }
  function closePanel() {
    if(s.panel==='looks'){s.currentCam=null;stopInput();}
    speech.stop();
    cancelDetail();
    s.wide=false;s.focus=null;s.panel='';s.page='';s.reviewDay='';s.previous=false;
    renderPanel();layout=true;hintKey='';wake();
  }
  function panelAt(type,i=null) {
    stopInput();cancelPath(s);cancelDetail();
    if(type==='settings')speech.available();
    if(type==='looks' || s.panel==='looks'){s.currentCam=null;speech.stop();}
    s.focus=i;s.panel=type;s.previous=false;s.wide=false;
    if(i===14)$('#ofToast').hidden=true;
    s.page=i===12?'team':i!=null && i<12 ? 'summary':'';
    s.order=type==='directory'?'i':'day';
    if (i!=null && i!==14) {
      s.mode=s.mode==='map'?'third':s.mode;s.person.angle=Math.PI;
      s.started=true;
      if(s.auto)s.auto.left=8;
    }
    visitProgress();renderPanel(true);
    readDetail();
    wake();
  }
  function inspect(i) {
    if (i!=null) panelAt(i<12?'worker':'room',i);
  }
  function resetCamera() {
    s.mode='third';s.zoom=12.68;s.pitch=.47;s.yaw=0;s.seated=false;
  }
  function spawn() {
    stopInput();cancelPath(s);closePanel();
    s.person=character();resetCamera();s.started=false;s.currentCam=null;wake();
  }
  function travel(p,i=null,instant=false) {
    if (!p) return;
    if(s.panel)closePanel();
    stopInput();s.started=true;s.photo=false;
    if (s.mode==='map'||s.seated) resetCamera();
    if (!startPath(s,p,i)) {toast('这里有家具，请选择过道');return;}
    if (instant || s.flat || s.motion==='instant' || distance(s.person,p)<.24) {
      inspect(arrive(s));
    } else if (s.mode==='third' && i!=null) {
      s.yaw=0;s.pitch=.523;s.zoom=9.25;
    }
    hintKey='';wake();
  }
  function visit(i,instant=false) {
    const p=places[i];
    if (!p) return;
    if (p.i<12 && !d?.rows[p.i]) {toast('等待该工位的快照');return;}
    travel(p.goal,i,instant);
  }
  function endTour(){
    if(!s.auto)return;
    s.auto=null;
    progress();
    if (s.goal)cancelPath(s);
    if (s.panel)renderPanel();
  }
  function counter(){
    const el=$('#ofCounter');
    if (el && s.auto)el.textContent=s.auto.paused?'已暂停':connection?.offline?'等待连接':
      s.auto.left===1 && speech.reading()?'汇报中':s.auto.left+' 秒';
  }
  function nextStop(){
    if(!s.auto)return;
    const next=d.byId.get(s.auto.queue.shift());
    if (!next) {
      endTour();visit(12);
    } else {
      s.auto.paused=false;
      visit(next.i);
    }
  }
  function tour(single=false) {
    if (!d?.rows.length) {toast('正在等待员工名册');return;}
    if (connection?.offline) {toast('请等待数据恢复后再巡查');return;}
    if(s.seen.size>=d.rows.length) {s.seen.clear();saveProgress();}
    const order=patrolOrder(d.rows,s.seen,s.stars);
    if(single) visit(order[0].i);
    else {
      s.auto={queue:order.map(r=>r.id),paused:false,left:8};
      nextStop();
    }
    progress();
  }
  function area() {
    rect=root.getBoundingClientRect();
    width=Math.max(1,Math.round(rect.width));height=Math.max(1,Math.round(rect.height));
    panelRect=panel.getBoundingClientRect();
    speech.layout(width,height,panelRect);
    if (s.flat) flatRect=flatCanvas.getBoundingClientRect();
    // 特写只有近处的人物和桌面需要高清细节。走动、全景及节能模式使用原来的像素预算。
    const close=!s.flat && (s.panel==='looks' || s.meeting?.phase==='talk' && s.meeting.view==='auto' || !s.deskWide && !s.wide && s.focus!=null && s.focus<12);
    const pixels=s.quality==='high'?4100000:s.quality==='low'?850000:close?3150000:2073600;
    const dpr=(window.devicePixelRatio||1)*(s.quality==='high'?(close?1.65:1.25):close && s.quality==='auto'?1.42:1);
    const scale=Math.min(dpr,Math.sqrt(pixels/(width*height)))*(s.meeting?sessionPerf:perf);
    const w=Math.max(2,Math.round(width*scale)),h=Math.max(2,Math.round(height*scale));
    if (canvas.width!==w || canvas.height!==h) {canvas.width=w;canvas.height=h;}
    layout=false;
  }
  function labels(ts=performance.now()) {
    const map=s.mode==='map' && s.focus!==14;
    // 经过其他工位时保留同一个到达按钮，避免按下到松开之间按钮被替换。
    const near=s.panel||map||s.flat||s.goal ? null : nearest(s.person);
    const name=label(s.goal?places[s.destination]:near);
    const employee=!s.goal && near?.i<12 && d?.rows[near.i];
    const row=s.focus!=null?d?.rows[s.focus]:employee;
    const speaking=speech.step(s.photo||s.seated?null:row,ts,!d || connection?.offline || connection?.syncing);
    const seat=employee && !s.photo && !s.seated ? near.i:null;
    if(s.nearDesk!==seat)s.orbit=null;
    s.nearDesk=seat;
    s.listening=seat!=null && s.mode==='third' && !s.reduced &&
      !s.keys.size && s.person.moving<.18 && s.brief?.id===employee.id;
    if(!s.listening)s.orbit=null;
    const key=[name,!!s.goal,s.panel,near?.i,s.mode,s.started,s.photo,s.flat,s.seated,
      employee?.latest?.ts,employee?.issue,s.brief?.line].join('|');
    if(key===hintKey) return speaking;
    hintKey=key;
    root.classList.toggle('of-photo',s.photo);
    root.classList.toggle('of-overhead',map||s.flat);
    $('#ofUnhide').hidden=!s.photo;
    $('#ofCamText').textContent=s.mode==='third'?'第一人称':'跟随视角';
    $('#ofMapBtn span').textContent=map?'返回':'全景';
    shortcuts();
    $('#ofHint').innerHTML=s.panel?'':hintHTML(s,near,name||'目标位置',employee);
    return speaking;
  }
  function banner() {
    const alert=$('#ofStatus');
    const txt=[];
    if (connection?.offline) txt.push(d?'连接中断 · 上次快照 '+china(d.o.now).slice(5):'未连接到本机后台');
    else if (!d || connection?.syncing && (!connection.at || Date.now()-connection.at>15000)) txt.push('正在同步交易快照');
    if(s.flat)txt.push('平面巡查 · 3D 显示暂不可用');
    if (d?.issues.length) txt.push(String(d.issues[0]));
    const message=txt.join('　');
    alert.hidden=!txt.length;
    const html=esc(message)+(connection?.offline||s.flat?' <button data-act="retry">重试</button>':'');
    if(alert.innerHTML!==html) alert.innerHTML=html;
    $('#ofDot').className=connection?.offline?'warn':connection?.syncing||!d?'sync':'';
  }
  function shortcuts(){
    const active=s.mode==='map'||s.flat, button=$('#ofMapBtn');
    button.classList.toggle('active',active);
    $('#ofCamText').parentNode.disabled=s.flat;
    button.disabled=s.flat;
  }
  function feed(){
    const f=focusedTrade || d?.fills[0], node=$('#ofFeed');
    node.hidden=!f;
    const txt=f?flash(f,!!focusedTrade):'';
    if(lastFeed!==txt) {node.innerHTML=lastFeed=txt;}
    node.classList.toggle('fresh',!!focusedTrade);
  }
  // 只采集连续移动或转镜头时的帧间隔，静止、切后台和首次建场不参与降档。
  function sample(elapsed,active) {
    if(s.quality==='auto' && !s.flat && active && moving && elapsed>0 && elapsed<150) {
      sampleMs+=elapsed;samples++;
      if (sampleMs>=950) {
        const mean=sampleMs/samples;
        // 会场主动限至约 30 帧，不让 33 毫秒的正常帧间隔反过来压低人物清晰度。
        const meeting=!!s.meeting,previous=meeting?sessionPerf:perf;
        stable=mean<(meeting?36:18.5) ? stable+1 : 0;
        const next=mean>(meeting?45:26)?Math.max(.64,previous-.12):
          stable>=6?Math.min(1,previous+.06):previous;
        if(next!==previous){
          if(meeting)sessionPerf=next;else perf=next;
          layout=true;stable=0;
        }
        sampleMs=samples=0;
      }
    }
    moving=active;
  }
  function draw(ts) {
    frameJob=0;
    if(dead || paused || document.hidden || !ready) return;
    if(activeDialog()) {speech.stop();stopInput();lastFrame=0;return;}
    const elapsed=lastFrame?ts-lastFrame:16;
    if(lastFrame && elapsed<(s.quality==='low'||s.meeting?30:12)) {schedule(0);return;}
    const dt=clamp(elapsed/1000,.001,.073);
    lastFrame=ts;
    if(layout) area();
    const has=k=>Number(s.keys.has(k));
    const dx=has('d')+has('arrowright')-has('a')-has('arrowleft')+s.stick.x;
    const dz=has('s')+has('arrowdown')-has('w')-has('arrowup')+s.stick.y;
    if(s.meeting)directMeeting(Math.min(elapsed/1000,.14));
    const reached=s.meeting?null:advance(s,dt,dx,dz,has('shift'));
    if(reached!=null) {inspect(reached);area();}
    const person=s.person;
    const roomName=s.meeting || s.focus===14?'交易会议室':s.mode==='map'?'楼层全景':room(person);
    if ($('#ofRoom').textContent!==roomName) $('#ofRoom').textContent=roomName;
    const active=s.meeting?!s.meeting.paused:dx || dz || s.goal || s.dragging || person.moving>.03;
    if(active)lastActivity=ts;
    const idle=ts-lastActivity;
    if (!s.reduced || active) s.t+=Math.min(elapsed/1000,.15);
    const h=Number(china(now()).slice(11,13));
    const dark=s.light==='night'||(s.light==='auto' && (h<7||h>=18));
    const to=dark?1:0;
    night=s.reduced||!cam ? to : night+(to-night)*(1-Math.exp(-dt*4));
    const acting=s.meeting?false:labels(ts);
    if(s.listening) {
      const a=places[s.nearDesk];
      const face=Math.atan2(a.x+.407*a.side-person.x,a.z-.846-person.z);
      person.angle+=shortAngle(face-person.angle)*(1-Math.exp(-10*dt));
    }
    if(!s.flat && art) {
      cam=view(s,width,height,panelRect,dt);
      art.update(cam,s,dt);
      engine.paint(cam,night,s.quality==='low');
    }
    if (!s.meeting && (s.flat || !s.panel && !s.photo && s.mode!=='map') && ts-miniAt>=60) {
      const k=[s.flat,person.x,person.z,s.flat?person.angle:s.yaw,s.destination,s.seen.size,s.goal?.x,s.goal?.z].join('|');
      if (k!==lastMap) {mapPaint(s.flat?flatCanvas:mini,s,d,s.flat);lastMap=k;}
      miniAt=ts;
    }
    if(!s.meeting)paintPins(s,d,cam,width,height,flatRect);
    sample(elapsed,!!active || s.changing);
    if(s.meeting && !s.changing && s.meeting.paused)return;
    if (!active && !acting && !s.changing && Math.abs(to-night)<.012 && (s.reduced||s.flat||s.wide||idle>60000))return;
    // 移动时直接跟随屏幕刷新。只有静止时才让定时器接管，避免两套时钟交替抢帧。
    const busy=active||s.changing||Math.abs(to-night)>.02||idle<1250||acting&&!s.reduced&&!s.flat&&!s.wide;
    schedule(busy?0:idle<12000?34:idle<35000?78:185);
  }
  function schedule(delay) {
    if (frameJob || delayJob || paused || dead || document.hidden || !ready)return;
    const queue=()=>{delayJob=0;frameJob=requestAnimationFrame(draw);};
    if(delay>6) delayJob=setTimeout(queue,delay);
    else queue();
  }
  function wake(user=true) {
    if (user) {
      lastActivity=performance.now();
      if (lastActivity-lastFrame>70 && !moving) lastFrame=0;
    }
    if (delayJob){clearTimeout(delayJob);delayJob=0;}
    schedule(0);
  }
  function halt(){
    cancelAnimationFrame(frameJob);clearTimeout(delayJob);frameJob=delayJob=lastFrame=0;
    moving=false;stopInput();
  }
  function release(){
    art?.dispose();engine?.dispose();art=engine=null;
  }
  function flatMode(error) {
    generation++;halt();release();s.flat=ready=true;
    if(s.meeting)finishMeeting(false);
    if(s.panel==='looks')closePanel();
    canvas.hidden=true;flat.hidden=false;$('#ofLoader').hidden=true;
    root.classList.add('of-plan-mode');
    s.changing=false;labels();shortcuts();banner();visitProgress();layout=true;wake();
    if (error) console.warn('3D 场景使用平面巡查',error.message);
  }
  async function start() {
    const current=++generation;
    ready=false;halt();release();
    try {
      const pause=async()=>{
        await new Promise(requestAnimationFrame);
        if(dead || current!==generation) throw Error('cancelled');
      };
      await pause();
      engine=renderer(canvas,s.quality);
      const created=await scene(engine,pause,s.team,s.boss);
      if(dead || current!==generation) {created.dispose();return;}
      art=created;art.feed(d);
      s.flat=false;flat.hidden=true;canvas.hidden=false;
      root.classList.remove('of-plan-mode');
      $('#ofLoader').hidden=true;
      ready=layout=true;
      shortcuts();banner();visitProgress();wake();
    } catch(err) {
      if(!dead && current===generation)flatMode(err);
    }
  }
  let teamChange=0;
  async function changeTeam(value) {
    if(!ready || (s.pendingTeam||s.team)===value)return;
    const current=art,request=++teamChange;
    s.pendingTeam=value;renderPanel();
    try {
      if(current && !await current.changeTeam(value))return;
      if(dead || current!==art || request!==teamChange)return;
      s.team=value;savePref('team',value);
    } catch {
      if(!dead && current===art && request===teamChange)toast('造型加载失败，已保留原阵容');
    } finally {
      if(request===teamChange){
        s.pendingTeam=null;
        if(!dead){renderPanel();wake();}
      }
    }
  }
  function cameraMode(map=false) {
    if (s.flat)return;
    if (s.seated)resetCamera();
    if (s.panel)closePanel();
    if (map) {
      if (s.mode==='map')resetCamera();
      else s.mode='map';
    } else if (s.mode==='third') {
      s.mode='first';s.pitch=.06;
    } else {
      s.mode='third';s.pitch=.47;
    }
    s.started=true;shortcuts();wake();
  }
  const conference=$('#ofConference');
  const hostButton=$('.of-dock [data-act="hall"]');
  function showHost(){
    hostButton.setAttribute('aria-pressed',String(s.host==='on'));
    hostButton.title=s.host==='on'?'已托管 · '+s.morning+' 早会 / '+s.review+' 复盘':'会议安排与托管';
  }
  showHost();
  function finishMeeting(complete=false){
    if(!s.meeting)return;
    const {agenda}=s.meeting;
    if(complete){
      // 两类会议各保留最近一份，发言和金额只放在当前页面内存中。
      const items=agenda.items.map((item,index)=>({...item,presented:s.meeting.presented.has(index)}));
      (s.minutes??={})[agenda.kind]={...agenda,items};
      s.minuteTab=agenda.kind;
    }
    s.meeting=null;stable=sampleMs=samples=0;
    s.currentCam=null;
    speech.stop(true);
    art?.meeting(null);
    stopInput();
    conference.hidden=true;
    conference.innerHTML='';
    root.classList.remove('of-meeting');
    layout=true;hintKey='';lastMap='';shortcuts();
    if(complete)toast('已散会，纪要已放入会议室');
    wake();
  }

  function directMeeting(dt){
    const m=s.meeting;
    if(!m)return;
    if(!advanceMeeting(m,dt,speech.speaking())){
      finishMeeting(true);return;
    }
    const close=m.phase==='talk' && m.view==='auto';
    if(m.close!==close){m.close=close;layout=true;stable=sampleMs=samples=0;}
    const key=m.phase+'-'+m.index;
    if(m.slide!==key){
      m.slide=key;
      art.meeting(m);
      speech.stop(true);
      if(m.phase==='talk' && !m.paused)speech.meeting(m.agenda.items[m.index]);
    }
    // 整段发言只更新一次字幕和室内大屏。其余各帧只动骨架。
    const ui=[key,m.paused,m.view,m.count].join('|');
    if(m.ui!==ui){
      m.ui=ui;
      const old=conference.contains(document.activeElement)?document.activeElement.dataset:null;
      conference.innerHTML=meetingHUD(m,s);
      if(old){
        const match=[...conference.querySelectorAll('button')].find(b=>
          old.act?b.dataset.act===old.act:b.dataset.view===old.view);
        match?.focus({preventScroll:true});
      }
    }
  }

  function convene(kind){
    if(!d || !art || s.meeting || !ready || s.flat || connection?.offline || connection?.syncing){
      toast('等待 3D 公司和交易快照就绪');return;
    }
    const agenda=meetingAgenda(d,kind);
    if(!agenda){toast('暂无可核对的会议数据');return;}
    const plan=planMeeting(s.person,agenda.items.length-2);
    if(!plan){toast('请先回到大厅入口再开会');return;}
    const held=readPref('held')||s.held;
    if(meetingDue(d,now(),{...s,host:'on'},null)===kind){
      s.held={day:d.today,morning:kind==='morning'||held?.day===d.today&&!!held.morning,
        review:kind==='review'||held?.day===d.today&&!!held.review};
      savePref('held',s.held);
    }
    endTour();stopInput();cancelPath(s);closePanel();speech.stop(true);
    sessionPerf=1;
    s.meeting=assemble(plan,agenda,s.reduced || s.motion==='instant');
    s.meeting.reduced=s.reduced;
    root.classList.add('of-meeting');
    conference.hidden=false;
    s.currentCam=null;s.nearDesk=null;s.listening=false;
    directMeeting(0);wake();
  }

  function meetingAction(name,view){
    const m=s.meeting;
    if(!m)return;
    if(view && ['auto','wide','chair'].includes(view))m.view=view;
    else if(name==='hold'){
      m.paused=!m.paused;
      if(m.paused)speech.stop();
      else if(m.phase==='talk' && s.voice==='local' && speech.available(m.agenda.items[m.index].id)){
        m.elapsed=0;
        speech.meeting(m.agenda.items[m.index]);
      }
    }else if(name==='dismiss' || name==='later' || name==='earlier'){
      if(m.phase==='leave' || m.phase==='enter' && name==='dismiss'){
        finishMeeting(m.phase==='leave');return;
      }
      if(m.phase==='enter')m.phase='talk';
      else if(name==='dismiss' || name==='later' && m.index===m.agenda.items.length-1){
        m.phase='leave';m.view='auto';m.paused=false;
      }else m.index=clamp(m.index+(name==='earlier'?-1:1),0,m.agenda.items.length-1);
      m.elapsed=0;
    }
    directMeeting(0);wake();
  }

  // 多窗口在同一时刻只由一个可见页面发起。开会不抢占键盘操作、巡场或正在阅读的面板。
  function due(){
    if(dead || paused || !ready || s.host!=='on' || s.flat || !art || !d || s.meeting ||
       s.auto || s.photo || s.panel || s.goal || s.pendingTeam || s.keys.size || pointers.size ||
       connection?.offline || connection?.syncing || document.hidden || activeDialog() ||
       performance.now()-lastActivity<2500)return '';
    return meetingDue(d,now(),s,s.held);
  }
  let acquiring=false;
  function autoMeet(){
    if(acquiring || !due())return;
    const run=()=>{
      s.held=readPref('held')||s.held;
      const kind=due();
      if(kind)convene(kind);
    };
    if(!navigator.locks?.request){run();return;}
    acquiring=true;
    navigator.locks.request('office.meet',{ifAvailable:true},lock=>{if(lock)run();})
      .catch(()=>{if(!dead)run();}).finally(()=>{acquiring=false;});
  }
  on(window,'storage',e=>{
    if(e.key==='office.held')s.held=readPref('held');
    for(const k of ['host','morning','review']){
      if(e.key!=='office.'+k)continue;
      const value=readPref(k);
      if(allowed[k].includes(value))s[k]=value;
    }
    if(['office.held','office.host','office.morning','office.review'].includes(e.key)){
      showHost();renderPanel();
    }
  });

  function cancel() {
    endTour();
    if (s.photo) {s.photo=false;wake();return;}
    if (s.panel) {closePanel();return;}
    if(s.seated){resetCamera();wake();return;}
    if (s.goal)cancelPath(s);
    else if(s.mode==='map')cameraMode(true);
    else resetCamera();
    shortcuts();wake();
  }
  function act(name) {
    const f=s.focus, count=d?.rows.length||0;
    if(s.auto && !['skip','pause','end','wide','framing','retry','full','arrive'].includes(name)){
      endTour();
      if(name==='tour')return;
    }
    switch(name) {
      case 'full':
        (document.fullscreenElement?document.exitFullscreen?.():document.documentElement.requestFullscreen?.())
          ?.catch(()=>toast('当前窗口不支持全屏'));
        break;
      case 'directory':panelAt('directory');break;
      case 'hall':panelAt('room',14);break;
      case 'settings':panelAt('settings');break;
      case 'looks':
        if(art && !s.flat && !s.pendingTeam){
          s.look=12;s.preview=front();panelAt('looks');
        }else toast('正在准备角色');
        break;
      case 'front':s.preview=front();s.currentCam=null;break;
      case 'wide':s.wide=!s.wide;renderPanel();break;
      case 'framing':s.deskWide=!s.deskWide;renderPanel();break;
      case 'close':case 'stop':cancel();break;
      case 'cam':cameraMode();break;
      case 'map':cameraMode(true);break;
      case 'prev':case 'next':
        if (count)visit((f+(name==='prev'?-1:1)+count)%count);
        break;
      case 'hq':visit(12);break;
      case 'arrive':inspect(arrive(s));break;
      case 'tour':tour();break;
      case 'single':tour(true);break;
      case 'pause':
        if(s.auto){s.auto.paused=!s.auto.paused;renderPanel();}
        break;
      case 'skip':nextStop();break;
      case 'end':endTour();break;
      case 'sit':
        if(s.flat){toast('落座视角需要 3D 模式');break;}
        closePanel();s.seated=true;s.mode='first';s.yaw=Math.PI;s.pitch=.064;s.currentCam=null;
        break;
      case 'stand':resetCamera();break;
      case 'spawn':spawn();break;
      case 'reset':
        s.seen.clear();saveProgress();progress();renderPanel();break;
      case 'photo':
        if(s.panel)closePanel();
        s.photo=!s.photo;break;
      case 'retry':
        if (s.flat)start();
        refresh();readDetail(true);break;
    }
    wake();
  }

  on(root,'click',ev=>{
    const b=ev.target.closest('button');
    if (!b || !root.contains(b)) return;
    const t=b.dataset;
    if(s.meeting){meetingAction(t.act,t.view);return;}
    if(t.meet){convene(t.meet);return;}
    if (s.auto && !t.act) {
      if (t.visit!=null || t.who) endTour();
      else {s.auto.paused=true;counter();queueMicrotask(()=>{if(!dead && s.panel)renderPanel();});}
    }
    if (t.act) act(t.act);
    else if (s.panel==='looks' && (t.boss || t.look!=null)) {
      if(t.boss && bosses.some(([key])=>key===t.boss)){
        if(t.boss!==s.boss){
          art.changeBoss(t.boss);
          s.boss=t.boss;savePref('boss',t.boss);
        }
        s.look=12;
      }else if(t.look!=null && d?.rows[+t.look] && +t.look<12)s.look=+t.look;
      s.currentCam=null;renderPanel();wake();
    }
    else if ('dismiss' in t) speech.dismiss();
    else if ('voice' in t || 'report' in t || 'replay' in t) {
      const row=d?.rows[s.focus],actor=s.actors.get(row?.id);
      if(!actor || !row)return;
      if('voice' in t) {
        s.voice=s.voice==='local'?'off':'local';
        savePref('voice',s.voice);
        if(s.voice==='off'){speech.stop();wake();return;}
      }
      if (connection?.offline || connection?.syncing) {toast('等待交易快照同步');return;}
      const ts=performance.now();
      let cue=null;
      if ('replay' in t) {
        const id=Number(t.replay);
        const f=s.detail?.fills?.find(f=>f.id===id) || d.fills.find(f=>f.agent_id===row.id && f.id===id);
        cue=tradeCue(row,f,ts,true);
        if(!cue){toast('这笔成交暂时无法核对');return;}
        actor.cue=cue;
      } else if ('voice' in t && s.brief?.id===row.id && s.brief.cue)cue=s.brief.cue;
      else if (actor.cue?.replay)actor.cue=null;
      if(s.wide){s.wide=false;renderPanel();}
      speech.begin(row,ts,cue);wake();
    }
    else if (t.star!=null) {
      const id=d?.rows[+t.star]?.id;
      if (!id) return;
      if (s.stars.has(id)) s.stars.delete(id); else s.stars.add(id);
      savePref('stars',[...s.stars]);renderPanel();wake();
    }
    else if(t.minute && s.minutes?.[t.minute]){
      s.minuteTab=t.minute;renderPanel(true);wake();
    }
    else if (t.visit!=null)visit(+t.visit);
    else if (t.who && d?.byId.has(t.who))visit(d.byId.get(t.who).i);
    else if (t.set) {
      const k=b.parentNode.dataset.option;
      if (allowed[k]?.includes(t.set)) {
        if(k==='team'){changeTeam(t.set);return;}
        s[k]=t.set;
        if(k==='quality') {layout=true;perf=1;stable=sampleMs=samples=0;}
        if(k==='voice' && t.set==='local' && !speech.available())toast('未找到本机中文语音，将继续显示字幕');
        savePref(k,t.set);showHost();renderPanel();wake();
      }
    } else if(t.order) {s.order=t.order;renderPanel(true);}
    else if(t.date) {s.reviewDay=t.date;renderPanel(true);}
    else if(t.page!=null) {
      const reuse=['summary','fills'].includes(t.page)&&['summary','fills'].includes(s.page);
      if(!reuse)cancelDetail();
      s.page=t.page;s.previous=false;renderPanel(true);readDetail();
    } else if(t.cand){
      s.previous=t.cand==='previous';renderPanel(true);
    } else if(t.symbol!=null && s.detail){
      const c=s.detail.candidates,r=d?.rows[s.focus];
      const rows=(s.previous?c.previous:c)?.top||[];
      const code=rows[+t.symbol]?.code;
      if (r && s.detail.id===r.id && code) window.candidateChart?.open(r.id,r.name,rows,code);
    }
  });
  on(document,'fullscreenchange',()=>{
    const b=$('[data-act="full"]');
    b.innerHTML=icon(document.fullscreenElement?'shrink':'expand');
    b.title=document.fullscreenElement?'退出全屏':'全屏';
    b.setAttribute('aria-label',b.title);
  });
  on(mini,'click',event=>{
    endTour();
    const r=mini.getBoundingClientRect();
    const i=miniPick(event.clientX-r.left,event.clientY-r.top,r.width,r.height);
    if (i!=null)visit(i);
    else cameraMode(true);
  });
  on(flatCanvas,'click',event=>{
    endTour();
    const r=flatCanvas.getBoundingClientRect();
    const i=miniPick(event.clientX-r.left,event.clientY-r.top,r.width,r.height);
    if (i!=null)visit(i);
  });
  const movement=['w','a','s','d','arrowleft','arrowup','arrowright','arrowdown','shift'];
  on(window,'keydown',ev=>{
    if (activeDialog() || ev.defaultPrevented || ev.target.closest?.('dialog') ||
        ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing ||
        ev.target.matches?.('input,select,textarea,[contenteditable]')) return;
    const k=ev.key.toLowerCase();
    if(s.meeting){
      if(ev.repeat)return;
      if(k==='escape')finishMeeting(s.meeting.phase==='leave');
      else if(k==='arrowright')meetingAction('later');
      else if(k==='arrowleft' && s.meeting.phase==='talk')meetingAction('earlier');
      else if(k===' ' && !ev.target.closest?.('button'))meetingAction('hold');
      else return;
      ev.preventDefault();return;
    }
    if (movement.includes(k)) {
      if (s.panel && s.focus==null || k==='shift' && s.panel) return;
      endTour();
      if (s.seated)resetCamera();
      if (s.panel)closePanel();
      ev.preventDefault();s.keys.add(k);wake();return;
    }
    if (ev.repeat) return;
    if(['v','m','h'].includes(k))endTour();
    if(k==='escape')cancel();
    else if (k==='v')cameraMode();
    else if (k==='m')cameraMode(true);
    else if (k==='h')visit(12);
    else if (k==='p')act('photo');
    else if (k==='r'){refresh();readDetail(true);}
    else if (k==='e' && !s.panel) {
      const near=nearest(s.person);
      if(s.goal)inspect(arrive(s));else if (near)visit(near.i,true);else panelAt('directory');
    }
  });
  on(window,'keyup',ev=>s.keys.delete(ev.key.toLowerCase()));
  on(window,'blur',stopInput);
  const pauseReading=()=>{
    if (!s.auto || s.auto.paused || s.focus==null) return;
    s.auto.paused=true;
    const btn=panel.querySelector('[data-act="pause"]');
    if(btn)btn.textContent='继续';
    lastPanel='';counter();
  };
  on(panel,'wheel',pauseReading,{passive:true});
  on(panel,'touchmove',pauseReading,{passive:true});

  function orbit() {
    if (!s.listening || !s.currentCam) return null;
    return s.orbit ||= {...s.currentCam};
  }
  function zoom(factor) {
    if(s.panel==='looks'){
      s.preview.zoom=clamp(s.preview.zoom*factor,.57,s.look===12?3.55:1.61);
      wake();return;
    }
    if(s.mode!=='third')return;
    const shot=orbit();
    if(shot)shot.length=clamp(shot.length*factor,3.95,16.54);
    else s.zoom=clamp(s.zoom*factor,5.14,16.54);
    s.started=true;wake();
  }
  on(canvas,'wheel',ev=>{
    ev.preventDefault();
    if(s.meeting)return;
    if (!s.panel || s.panel==='looks')zoom(Math.exp(clamp(ev.deltaY*.001,-.27,.27)));
  },{passive:false});
  on(canvas,'contextmenu',ev=>ev.preventDefault());
  on(canvas,'pointerdown',ev=>{
    if(s.meeting)return;
    endTour();
    if(s.panel && s.panel!=='looks') {closePanel();return;}
    if (!ready) return;
    canvas.setPointerCapture(ev.pointerId);
    canvas.focus({preventScroll:true});
    const x=ev.clientX,y=ev.clientY;
    const stick=s.panel!=='looks' && ev.pointerType==='touch' && x<width*.38 && y>height*.51 && s.mode!=='map' && pointers.size===0;
    pointers.set(ev.pointerId,{x,y,ox:x,oy:y,stick,moved:false});
    if(stick) {
      pad.style.left=x+'px';pad.style.top=y+'px';pad.hidden=false;
      pad.firstElementChild.style.transform='';
    }
    wake();
  });
  on(canvas,'pointermove',ev=>{
    if(s.meeting)return;
    const p=pointers.get(ev.pointerId);
    if (!p) {
      if(ev.pointerType==='mouse' && !s.panel && cam) {
        const selected=pick(cam,ev.clientX,ev.clientY,s.hiddenDesks);
        const cursor=selected!=null?'pointer':'grab';
        if(canvas.style.cursor!==cursor)canvas.style.cursor=cursor;
      }
      return;
    }
    const x=ev.clientX,y=ev.clientY,dx=x-p.x,dy=y-p.y;
    if(Math.hypot(x-p.ox,y-p.oy)>5)p.moved=true;
    if (pointers.size===2) {
      const other=[...pointers.values()].find(a=>a!==p);
      other.moved=p.moved=true;
      const prev=Math.hypot(p.x-other.x,p.y-other.y);
      zoom(prev/Math.max(1,Math.hypot(x-other.x,y-other.y)));
      s.stick={x:0,y:0};pad.hidden=true;
    } else if(p.moved && p.stick) {
      const div=Math.max(46,Math.hypot(x-p.ox,y-p.oy));
      s.stick={x:(x-p.ox)/div,y:(y-p.oy)/div};
      pad.firstElementChild.style.transform=`translate(${s.stick.x*37}px,${s.stick.y*37}px)`;
    } else if(p.moved && (s.panel==='looks'||s.mode!=='map')) {
      s.dragging=true;s.started=true;
      const show=s.panel==='looks',shot=show?s.preview:orbit()||s;
      shot.yaw-=dx*.006;
      shot.pitch=clamp(shot.pitch+dy*.0048,show?-.35:s.mode==='first'?-.796:.11,show?.64:1.18);
      canvas.style.cursor='grabbing';
    }
    p.x=x;p.y=y;wake();
  });
  function pointerEnd(ev) {
    const pin=pointers.get(ev.pointerId);
    pointers.delete(ev.pointerId);
    if (!pin) return;
    if(pin.stick) {s.stick={x:0,y:0};pad.hidden=true;}
    s.dragging=false;canvas.style.cursor='';
    if(s.panel==='looks'||ev.type!=='pointerup'||pin.moved||ev.button!==0||!cam)return;
    const x=ev.clientX-rect.left,y=ev.clientY-rect.top;
    const i=pick(cam,x,y,s.hiddenDesks);
    if (i!=null)visit(i);
    else {
      const goal=ground(cam,x,y);
      if (goal)travel(goal);
      else toast('点击地面或选择一个工位');
    }
  }
  for (const type of ['pointerup','pointercancel','lostpointercapture']) on(canvas,type,pointerEnd);
  const onResize=()=>{
    cancelAnimationFrame(rafResize);
    rafResize=requestAnimationFrame(()=>{layout=true;wake();});
  };
  const observer=new ResizeObserver(onResize);
  observer.observe(root);observer.observe(panel);
  on(canvas,'webglcontextlost',ev=>{
    ev.preventDefault();
    flatMode();
  });
  on(canvas,'webglcontextrestored',()=>{if(s.flat)start();});
  on(document,'visibilitychange',()=>{
    paused=document.hidden;
    if (paused){
      if(s.meeting?.phase==='talk' && speech.speaking())s.meeting.resumeVoice=true;
      speech.stop();
      halt();
      clearTimeout(delayedRead);
      controller?.abort();controller=null;
    } else {
      const m=s.meeting;
      if(m?.resumeVoice && !m.paused && m.phase==='talk'){
        m.resumeVoice=false;
        m.elapsed=0;
        speech.meeting(m.agenda.items[m.index]);
      }
      layout=true;wake();readDetail();
    }
  });
  on(document,'close',()=>{layout=true;wake();},{capture:true});
  const time=setInterval(()=>{
    if (paused || document.hidden) return;
    $('#ofClock').textContent=china(now()).slice(11);
    autoMeet();
    if (s.auto && ready && !s.auto.paused && !s.goal && s.panel && !activeDialog() && !connection?.offline) {
      if ((s.auto.left>1 || !speech.reading()) && --s.auto.left<=0) nextStop();
      counter();
    }
  },1000);

  function update(o,meta) {
    const reconnect=connection?.offline;
    connection=meta;
    if (meta.offline && !reconnect) {
      speech.stop(true);
      for(const actor of s.staff)actor.cue=null;
      clearTimeout(delayedRead);controller?.abort();controller=null;
      clearTimeout(feedTimer);focusedTrade=null;s.deals.clear();feed();
    }
    if (o && o!==d?.o) {
      const previous=d;
      d=snapshot(o);lastMap='';
      const current=s.focus!=null && d.rows[s.focus];
      if(current && current.id===s.detail?.id && current.a.strategy_version===s.detail.strategy_version &&
        d.sys.started===previous?.sys.started && s.detail.fills?.[0]?.id===current.a.fill_seq) current.lastFill=s.detail.fills[0];
      if (previous && previous.sys.started!==d.sys.started) cancelDetail();
      if (seenDay!==d.today && d.today) {
        endTour();
        const saved=readPref('visits');
        s.seen=new Set(saved?.day===d.today && Array.isArray(saved.ids) ?
          saved.ids.filter(id=>d.byId.has(id)):[]);
        seenDay=d.today;
      }
      if (previous && (previous.today!==d.today || previous.sys.started!==d.sys.started)) {
        if(s.meeting)finishMeeting(false);
        s.minutes=null;
        speech.stop(true);
        focusedTrade=null;s.deals.clear();clearTimeout(feedTimer);
      }
      const stale=meta.offline || meta.syncing || reconnect || document.hidden;
      const fresh=stale ? [] : changes(previous,d);
      s.actors=updateActors(stale?null:previous,d,s.actors,fresh,performance.now());
      s.staff=d.rows.map(r=>s.actors.get(r.id));
      if(fresh.length) {
        focusedTrade=fresh[0];
        s.deals.clear();
        for (const f of fresh) if(!s.deals.has(f.agent_id))s.deals.set(f.agent_id,f.side);
        clearTimeout(feedTimer);
        feedTimer=setTimeout(()=>{focusedTrade=null;s.deals.clear();feed();wake(false);},7200);
      }
      const phase=o.phase||'等待行情';
      $('#ofPhase').textContent=phase;
      s.work=d.sys.is_trading_day===true && /交易|竞价|连续/.test(phase);
      const html=totals(d);
      if(html!==lastStats)$('#ofTotals').innerHTML=lastStats=html;
      feed();progress();
      if(art)art.feed(d);
      if (first) {
        first=false;
        const direct={boss:12,greedy:13,review:14};
        const n=d.byId.get(navTarget)?.i ?? (Object.hasOwn(direct,navTarget)?direct[navTarget]:null);
        if(n!=null) visit(n,true);
        else if(memory?.day===d.today) {
          if(memory.person)Object.assign(s.person,memory.person);
          if(memory.focus!=null)inspect(memory.focus);
        }
        navTarget=null;
      }
      if (s.focus!=null && s.focus<12 && previous?.rows[s.focus]?.id &&
          previous.rows[s.focus].id!==d.rows[s.focus]?.id)closePanel();
      if (s.detail && s.focus!=null && s.focus<12 &&
          (s.detail.fill_seq!==d.rows[s.focus].a.fill_seq || s.detail.strategy_version!==d.rows[s.focus].a.strategy_version))cancelDetail();
      visitProgress();renderPanel();readDetail();
    } else if (reconnect && !meta.offline) readDetail();
    $('#ofClock').textContent=china(now()).slice(11);
    visitProgress();counter();
    banner();wake(false);
  }

  start();
  return {update,dispose(){
    dead=true;generation++;
    clearInterval(time);clearTimeout(feedTimer);clearTimeout(toastTimer);cancelAnimationFrame(rafResize);
    speech.stop(true);cancelDetail();halt();life.abort();observer.disconnect();
    release();
    if (!s.flat) canvas.getContext('webgl2')?.getExtension('WEBGL_lose_context')?.loseContext();
    root.className='';
    return {day:d?.today,person:{x:s.person.x,z:s.person.z,angle:s.person.angle},focus:s.focus};
  }};
}
