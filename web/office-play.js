import {alongTrack,clamp,distance,entry,free,hall,mix,places,route,shortAngle,step,walls} from './office-floor.js';
import {camera} from './office-model.js';

export function character() {
  return {x:entry.x,z:entry.z,angle:Math.PI,moving:0,stride:0};
}
export function startPath(s,to,seat=null) {
  const path=route(s.person,to);
  if (!path) return false;
  s.steps=path;s.goal=to;s.destination=seat;
  return true;
}
export function cancelPath(s) {
  s.steps=[];s.goal=null;s.destination=null;
}
export function arrive(s) {
  if (!s.goal) return;
  const destination=s.destination;
  Object.assign(s.person,s.goal);
  if (destination!=null) s.person.angle=Math.PI;
  cancelPath(s);
  return destination;
}

// 方向输入与自动寻路共用一个角色，手动接管时清掉整段旧路径和目标工位。
export function advance(s,dt,dx,dz,fast=false) {
  const p=s.person, x=p.x, z=p.z;
  let arrival, heading, walked=0;
  if (dx || dz) {
    cancelPath(s);
    const yaw=s.mode==='map'||s.flat ? 0 : s.yaw, cos=Math.cos(yaw),sin=Math.sin(yaw);
    const v=dt*(fast?7.9:4.8)/Math.max(1,Math.hypot(dx,dz));
    const xMove=(dx*cos+dz*sin)*v, zMove=(dz*cos-dx*sin)*v;
    Object.assign(p,step(p,xMove,zMove));
    heading=Math.atan2(xMove,zMove);
    walked=Math.hypot(p.x-x,p.z-z);
    s.started=true;
  } else if(s.goal) {
    let budget=dt*6.95;
    while(budget>0 && s.steps.length) {
      const b=s.steps[0], d=distance(p,b);
      if (d>.0001) heading=Math.atan2(b.x-p.x,b.z-p.z);
      if (d<=budget) {
        p.x=b.x;p.z=b.z;budget-=d;walked+=d;s.steps.shift();
      } else {
        p.x=mix(p.x,b.x,budget/d);p.z=mix(p.z,b.z,budget/d);walked+=budget;budget=0;
      }
    }
    if (!s.steps.length) arrival=arrive(s);
    if (s.mode==='first' && heading!=null && arrival==null) {
      s.yaw+=shortAngle(heading-Math.PI-s.yaw)*(1-Math.exp(-10*dt));
    }
  }
  if (heading!=null && arrival==null) p.angle+=shortAngle(heading-p.angle)*(1-Math.exp(-15*dt));
  p.stride+=walked*2.82;
  p.moving=mix(p.moving,walked>0?1:0,1-Math.exp(-16*dt));
  return arrival;
}

// 时间轴只随可见的游戏帧推进。暂停、切到后台和关闭场景均不改变实际巡查状态。
export function assemble(plan,agenda,instant=false) {
  return {plan,agenda,instant,index:0,elapsed:0,clock:0,paused:false,view:'auto',
    phase:instant?'talk':'enter',motion:[],presented:new Set(),count:0,framing:'',remaining:0};
}

export function durationOf(item){
  return Math.min(16,Math.max(6.2,item.line.length*.201+1.25));
}

export function advanceMeeting(meeting,dt,reading=false){
  const m=meeting,{plan,agenda}=m;
  if(!m.paused){m.clock+=dt;m.elapsed+=dt;}
  if(m.phase==='enter' && m.elapsed>=plan.duration){
    m.phase='talk';m.elapsed=0;
  }
  if(m.phase==='talk'){
    const length=durationOf(agenda.items[m.index]);
    if(m.elapsed>=length && (!reading || m.elapsed>=length+14) && !m.paused){
      if(m.index+1<agenda.items.length)m.index++;
      else m.phase='leave';
      m.elapsed=0;
    }
  }
  if(m.phase==='leave' && (m.instant || m.elapsed>=plan.duration))return false;
  const speech=m.phase==='talk',leave=m.phase==='leave';
  const at=speech?plan.duration:leave?plan.duration-m.elapsed:m.elapsed;
  const item=agenda.items[m.index];
  if(speech)m.presented.add(m.index);
  const target=plan.tracks[item.i].seat;
  m.remaining=speech?Math.max(0,durationOf(item)-m.elapsed):plan.duration-m.elapsed;
  m.count=0;
  for(const p of plan.tracks){
    if(!p)continue;
    const pose=alongTrack(p,at,leave),active=speech && p.i===item.i;
    if(leave?pose.home:pose.arrived)m.count++;
    const toward=Math.atan2(target.x-pose.x,target.z-pose.z);
    const look=!speech?0:active?p.seat.side*.151:clamp(shortAngle(toward-pose.angle),-.98,.98);
    // 发言切换时听众依次转头。暂停或减少动效时不再积累旋转。
    const prior=m.motion[p.i]?.look;
    const blend=m.reduced || prior==null || active?1:m.paused?0:1-Math.exp(-dt*(5+p.i%4));
    pose.look=prior==null?look:prior+(look-prior)*blend;
    pose.clock=m.clock;pose.talk=active?m.elapsed:-1;
    pose.remaining=m.remaining;
    pose.mood=active?Math.sign(item.value||0):0;
    pose.reduced=m.reduced;
    pose.featured=active && m.view==='auto';
    m.motion[p.i]=pose;
  }
  return true;
}

// 镜头切换时直接切到桌边，避免从列席者的头部穿过。
function conferenceView(s,w,h){
  const m=s.meeting,ratio=w/h,speech=m.phase==='talk';
  const time=m.phase==='leave'?m.plan.duration-m.elapsed:m.elapsed;
  const speaker=m.agenda.items[m.index].i;
  const shot=speech && m.view==='auto'?'speaker'+speaker:
    m.view==='chair' && speech?'chair':m.view==='auto' && !speech && time<m.plan.duration*.42?'walking':'wide';
  if(shot!==m.framing){s.currentCam=null;m.framing=shot;}
  const lift=clamp(.114+(600-h)*.00026,.086,.215);
  if(shot==='walking'){
    return {x:-3.99,y:1.24,z:-3.27,yaw:-2.235,pitch:.448,length:9.31,
      fov:clamp(.914/Math.sqrt(ratio),.86,1.34),shift:0,lift:.086};
  }
  if(shot==='chair'){
    return {x:hall.x,y:1.51,z:hall.head-.14,yaw:Math.PI,pitch:.116,
      length:.02,fov:clamp(1.46/Math.sqrt(ratio),1.34,1.855),shift:0,lift};
  }
  if(shot==='wide'){
    const fov=clamp(1.033/Math.sqrt(ratio),.917,1.384);
    return {x:hall.x,y:1.129,z:hall.z-.339,yaw:0,pitch:.352,
      length:Math.max(9.13,3.59+2.063/(ratio*Math.tan(fov/2))),fov,shift:0,lift:ratio>1?.042:lift};
  }
  const p=m.motion[speaker];
  return {x:p.x-.052*Math.sign(p.x-hall.x),y:speaker===12?1.406:1.331,z:p.z+.02,
    yaw:p.angle+.254*Math.sign(p.x-hall.x),pitch:.069,length:speaker===12?1.658:1.467,
    fov:clamp(.605/Math.sqrt(ratio),.61,.904),shift:0,lift};
}

function frame(s,w,h,panel) {
  if(s.meeting)return conferenceView(s,w,h);
  const {person:p,mode,focus}=s;
  const small=w<760, ratio=w/h;
  if(s.panel==='looks'){
    const d=places[s.look],boss=s.look===12;
    const side=panel.width<w*.81;
    const shift=side?-Math.min(.59,(panel.width+16)/w):0;
    const lift=side?-.035:clamp((panel.height-64)/h,0,.57);
    const usable=side?h-95:h-panel.height-70;
    const need=Math.max(1,.72*h/(side?w-panel.width:w),.777*h/Math.max(.21*h,usable));
    const {yaw,pitch,zoom}=s.preview;
    return {x:boss?0:d.x+.407*d.side,y:(boss?1.768:1.384)-.21*Math.max(0,zoom-1),
      z:boss?7.04:d.z-.81,yaw:(boss?0:.185*d.side)+yaw,pitch,
      length:1.054*need*zoom,fov:.647,shift,lift};
  }
  if (focus!=null) {
    const d=places[focus], side=panel.width<w*.81;
    const shift=side ? -Math.min(.58,panel.width/w) : 0;
    const lift=side ? -.056 : small ? Math.min(.56,panel.height/h-.1) : 0;
    const seat=d.i<12;
    const width=side?w-panel.width:w, height=side?h:Math.max(h*.28,h-panel.height);
    const need=seat?Math.max(1,.91*h/width,.89*h/height):Math.max(1,8*h/width/6.8,4.7*h/height/6.8);
    if (seat && s.deskWide) {
      const zoom=Math.max(1,3.68*h/width/3.15,2.12*h/height/3.15);
      return {x:d.x-.05*d.side,y:1.214,z:d.z-.31,yaw:.312*d.side,
        pitch:.212,length:3.86*zoom,fov:.812,shift,lift};
    }
    if (seat) return {x:d.x+.375*d.side,y:1.302,z:d.z-.738,yaw:.184*d.side,
      pitch:.119,length:1.52*need,fov:.696,shift,lift};
    if (d.i===14) return {x:hall.x,y:1.339,z:hall.z-.07,yaw:.012,pitch:.278,
      length:6.53*need,fov:.918,shift,lift};
    if (d.i===12) return {x:0,y:2.246,z:-10.95,yaw:0,pitch:.103,length:7.23*need,fov:.951,shift,lift};
    return {x:d.x,y:1.893,z:d.z-.686,yaw:d.i===13?-.106:.076,pitch:.142,
      length:5.78*need,fov:.899,shift,lift};
  }
  if (mode==='map') {
    return {x:0,y:.1,z:-2.39,yaw:0,pitch:1.157,length:Math.max(39.7,39.1/ratio),fov:.88,shift:0,lift:-.026};
  }
  if (mode==='first') {
    if (s.seated) return {x:0,y:1.947,z:-11.46,yaw:s.yaw-.104-clamp(1.18-ratio,0,.88)*.425,
      pitch:s.pitch,length:.01,fov:clamp(1.216/ratio,1.216,1.602),shift:0,lift:0};
    return {x:p.x,y:1.733+p.moving*Math.sin(p.stride*2)*.025,z:p.z,yaw:s.yaw,
      pitch:s.pitch,length:.036,fov:clamp(1.04/Math.min(1,ratio),1.04,1.38),shift:0,lift:0};
  }
  // 停在桌前时从肩侧看员工。保持行走朝向不变，拖动或缩放立即把镜头还给用户。
  if(s.listening && s.nearDesk!=null) {
    if(s.orbit)return s.orbit;
    const d=places[s.nearDesk],x=d.x+.407*d.side,z=d.z-.846;
    const dx=p.x-x,dz=p.z-z;
    const yaw=clamp(Math.atan2(dx,dz)+.64*d.side,-1.29,1.29);
    return {x:x+dx*.27,y:1.21,z:z+dz*.27,yaw,pitch:.32,
      length:Math.max(5.32,Math.hypot(dx,dz)*1.68),fov:clamp(.85/Math.sqrt(ratio),.85,1.32),shift:0,lift:.045};
  }
  const len=s.zoom;
  const ahead=len*.246;
  return {x:p.x-ahead*Math.sin(s.yaw),y:1.13,z:p.z-ahead*Math.cos(s.yaw),yaw:s.yaw,
    pitch:s.pitch,length:len,fov:clamp(.946/Math.min(1,ratio),.946,1.28),shift:0,lift:-.095};
}

export function view(s,w,h,panel,dt) {
  const wanted=frame(s,w,h,panel);
  const target=s.currentCam ||= {...wanted};
  let changing=false;
  for(const k in wanted){
    const a=target[k], diff=k==='yaw' ? shortAngle(wanted[k]-a) : wanted[k]-a;
    if (Math.abs(diff)>.00045 && !s.reduced) {
      const speed=s.mode==='first' || s.dragging ? 29 : s.listening?6.4:9;
      target[k]+=diff*(1-Math.exp(-dt*speed));
      changing=true;
    } else target[k]=wanted[k];
  }
  const {x,y,z,yaw,pitch,length,fov,shift,lift}=target;
  const cam=camera(x,y,z,yaw,pitch,length,fov,w,h,shift,lift);
  s.subject={x,z};s.changing=changing;
  return cam;
}

function hit(origin,dir,box) {
  let near=0,far=Infinity;
  for(let i=0;i<3;i++){
    if (Math.abs(dir[i])<.00001) {
      if(origin[i]<box[i] || origin[i]>box[i+3]) return Infinity;
    } else {
      const a=(box[i]-origin[i])/dir[i],b=(box[i+3]-origin[i])/dir[i];
      near=Math.max(near,Math.min(a,b));
      far=Math.min(far,Math.max(a,b));
    }
  }
  return near<far ? near : Infinity;
}

// 真实射线拾取，取离镜头最近的桌面、员工或门牌，不能透过近处工位点到远处。
export function pick(cam,x,y,hidden) {
  const dir=cam.ray(x,y);
  let index=null, first=Infinity;
  const test=(i,box)=>{
    const d=hit(cam.eye,dir,box);
    if (d<first) {index=i;first=d;}
  };
  for (const p of places) {
    if (p.i<12) {
      if(hidden?.has(p.i)) continue;
      test(p.i,[p.x-1.68,0,p.z-1.38,p.x+1.68,1.04,p.z+.72]);
      const monitor=p.x-.66*p.side,head=p.x+.407*p.side;
      test(p.i,[monitor-.71,.87,p.z-.02,monitor+.71,1.9,p.z+.52]);
      test(p.i,[head-.425,.88,p.z-1.22,head+.425,1.75,p.z-.34]);
    } else if (p.i===12) {
      test(12,[-2.42,0,-10.81,2.42,1.07,-9.22]);
      test(12,[-1.45,1.08,-10.14,-.09,2.012,-9.71]);
      test(12,[-4.9,0,-12.97,4.9,5.25,-12.19]);
      test(12,[-1.97,3.47,walls.lobby-.25,1.97,4.31,walls.lobby+.25]);
    } else if(p.i===14) {
      test(14,[hall.x-1.85,0,-16.98,hall.x+1.85,1.96,-8.95]);
      test(14,[hall.x-2.78,0,hall.far,hall.x+2.78,4.79,-17.41]);
    } else test(p.i,[p.x-2.49,0,-12.95,p.x+2.49,4.32,-9.13]);
  }
  return index;
}

export function ground(cam,x,y) {
  const p=cam.plane(x,y);
  return p && free(p)?p:null;
}
