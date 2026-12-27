/* 肩、肘、手腕使用两段逆运动学。表情是眼睑、下颌、嘴角和眉部四组局部权重。 */
import {desks,clamp,distance,mix} from './office-floor.js';
import {JOINTS,pose,mul} from './office-model.js';
import {persona} from './office-personality.js';
import {shoulder,collar} from './office-wardrobe.js';

const sin=Math.sin,cos=Math.cos;
const ease=t=>{const v=clamp(t,0,1);return v*v*(3-2*v);};
const upper=.344,fore=.313,thigh=.475,shin=.475;

function rig(group,i) {
  const part=Array.from({length:JOINTS},(_,j)=>group.bones.subarray(j*16,(j+1)*16));
  const m=new Float32Array(16);
  const model=group.modelIndex??i;
  const width=shoulder(model),height=collar(model);
  const child=(to,root,x,y,z,yaw,pitch,roll)=>{
    pose(x,y,z,yaw,pitch,roll,m);
    mul(root,m,part[to]);
  };
  function sleeve(slot,x,y,z,dx,dy,dz) {
    child(slot,part[0],x,y,z,Math.atan2(dx,dz),Math.atan2(Math.hypot(dx,dz),dy),0);
  }
  // 手肘朝下、向外收。手够不到时截到最大臂展，前臂长度保持不变。
  function arm(j,side,target,walking=false) {
    const x=width*side,y=height,z=.006;
    const vx=target[0]-x,vy=target[1]-y,vz=target[2]-z;
    const length=Math.max(.001,Math.hypot(vx,vy,vz));
    const ux=vx/length,uy=vy/length,uz=vz/length;
    const reach=clamp(length,upper-fore+.001,upper+fore-.0002);
    const out=side*(walking?.17:.37),back=walking?-1.3:-.42;
    const pole=out*ux-uy+back*uz;
    const px=out-pole*ux,py=-1-pole*uy,pz=back-pole*uz;
    const along=(reach*reach+upper*upper-fore*fore)/(2*reach);
    const drop=Math.sqrt(Math.max(0,upper*upper-along*along))/Math.max(.001,Math.hypot(px,py,pz));
    const a=x+ux*along+px*drop,b=y+uy*along+py*drop,c=z+uz*along+pz*drop;
    const hx=x+ux*reach,hy=y+uy*reach,hz=z+uz*reach;
    sleeve(9+j,x,y,z,a-x,b-y,c-z);
    sleeve(11+j,a,b,c,hx-a,hy-b,hz-c);
    const raised=ease((1.53-target[3])*.96);
    const twist=walking?-1.18:.17+raised*(1.44+target[6]*.77+.304*ease((target[5]-.5)*2));
    child(13+j,part[0],hx,hy,hz,-side*twist,target[3],side*target[4]);
    for(let h=0;h<2;h++){
      const slot=15+2*h+j,curl=target[5+h];
      child(slot,part[13+j],0,.087,0,0,1.39*curl,0);
      child(slot+4,part[slot],0,.044,0,0,1.81*curl,0);
    }
    const grip=target[6];
    child(23+j,part[13+j],-side*.031,.035,.01,side*(.14+.215*grip),.33+.40*grip,side*(.47-.88*grip));
  }
  function leg(j,side,base,yaw,pitch,knee,foot) {
    child(2+j,base,side*.098,0,0,yaw,pitch,0);
    child(4+j,part[2+j],0,-thigh,0,0,knee-pitch,0);
    child(6+j,part[4+j],0,-shin,0,0,foot-knee,0);
  }
  return {part,arm,leg,child,height};
}

// 手腕的外移、高度、前伸、俯仰、侧倾、食指和其余三指弯曲量。
function signature(name,t) {
  const w=sin(t*5.7),beat=cos(t*4.5);
  switch(name) {
    case 'watch':return [.071,.422+.011*beat,.304,1.38,1.07,.52,.57];
    case 'chin':return [.088,.518,.174,.06,-.22,.48,.78];
    case 'pump':return [.235,.519+.055*beat,.218,.263,.16,.97,.975];
    case 'beat':return [.183,.444+.033*w,.372,.99+.22*beat,.18,.06,.59];
    case 'glasses':return [.136,.615,.161,.30,-.01,.07,.81];
    case 'one':return [.194,.525+.012*beat,.273,.113,.085,.028,.92];
    case 'calm':return [.144,.4+.016*beat,.346,1.32,.09,.19,.21];
    case 'count':return [.174,.51,.328,.31,.17*w,.08,.74];
    case 'launch':return [.163,.412+.021*w,.478,1.21,-.18,.04,.72];
    case 'temple':return [.169,.617,.132,.36,.08,.13,.45];
    case 'salute':return [.203,.621,.227,.13,.42,.26,.29];
    case 'headset':return [.183,.586,.114,.29,.14,.24,.46];
    default:return [.24,.57,.248,.23,.24*w,.17,.19];
  }
}

function hands(role,act,clock,main,rest) {
  const t=act.age*role.tempo;
  const press=Math.max(0,sin(8.4*t))**2;
  const {energy,signature:name}=role;
  const brisk=sin(t*7.3),beat=sin(t*5.3),habit=signature(name,clock);
  if (act.kind==='buy') {
    // 先做惯用手势，再确认下单。
    const key=[.152,.338+.026*(1-press),.422,1.6,.01,.18,.12];
    if (!main)return name==='beat'||name==='headset'?key:rest;
    const strike=ease((t-.51)*2.9);
    return key.map((v,j)=>mix(habit[j],v,strike));
  }
  if (act.kind==='sell') {
    if (!main)return rest;
    const swipe=ease((sin(t*4.9-1.27)+1)*.5);
    const mark=[.111+.18*swipe,.391+.075*energy*swipe,.372-.097*swipe,1.16,.3-swipe*.55,.12,.46];
    return mark.map((v,j)=>mix(v,habit[j],ease((act.age-.82)*1.93)));
  }
  if(act.kind==='win') {
    if (main && ['one','salute','headset','glasses','watch'].includes(name))return habit;
    if (!main && (energy<.89||name==='beat'))return rest;
    if (name==='calm'||name==='chin'||name==='count')return [.153,.474,.271,.31,.43+.21*beat,.32,.77];
    return [.239,.477+energy*(.056+.062*brisk),.201,.29,.13+.091*sin(t*6.4),.97,.98];
  }
  if(!main)return rest;
  if(['glasses','headset','chin','temple'].includes(name))return habit;
  return energy>.82?[.163,.618+.013*beat,.157,.31,.07,.18,.32]:[.106,.523,.18,.03,-.12,.69,.78];
}

// 走到会议室、落座和听讲都用原来的人物关节。转头看当前发言者，手势沿用各自的习惯。
function atTable(group,kit,p,i,role){
  const {part,arm,leg,child,height}=kit;
  const {x,z,angle,sitting,moving,stride,clock,talk,look,reduced}=p;
  const seated=sitting,step=sin(stride)*moving,breath=reduced?0:sin(clock*1.72+i);
  const speaking=talk>=0 && !reduced;
  const rhythm=role.tempo,beat=speaking?sin(talk*4.7*rhythm):0;
  const hip=1.018-.338*seated-.066*step*step;
  const turn=seated*look;
  const incline=.026*moving+.037*seated+(speaking?beat*.022:0);
  pose(x,hip,z,angle-.076*step,0,0,part[8]);
  pose(x,hip+.003*breath,z,angle+.109*step+.241*turn,incline,.016*step,part[0]);
  child(1,part[0],0,height+(i===12?.244:.233),.032,
    .759*turn-.093*step+.02*breath,beat*.045+.015*breath-incline*.69,.008*step+.016*breath);
  const exp=group.expression;
  exp[0]=reduced?0:ease(1-Math.abs((clock+i*.644)%(3.17+i*.057)-.135)/.115);
  exp[1]=speaking?.092+.69*Math.abs(sin(talk*11.76*rhythm)*cos(talk*4.03)):0;
  exp[2]=p.mood*.26+(speaking?.09:0);
  exp[3]=speaking?.17*beat:.034*breath;
  if(group.sway){
    group.sway[0]=-.018*step+.006*beat;
    group.sway[1]=.009*moving*cos(stride*2);
  }
  const gesture=speaking?ease(talk*2)*ease((p.remaining-.1)*1.7)*(.6+.39*cos(talk*2.4)):0;
  for(let j=0;j<2;j++){
    // 起坐时根据髋部高度、脚踝落点反解膝盖，避免中途脚底穿过地面。
    const s=j*2-1,lift=Math.max(0,s*cos(stride))*moving;
    const h=hip-.09-.13*lift;
    const fwd=.343*step*s+.391*seated,base=Math.atan2(-fwd,h);
    const bend=Math.acos(clamp(Math.hypot(h,fwd)/(thigh+shin),0,1));
    leg(j,s,part[8],s*(.064+.02*seated),base-bend,base+bend,.216*lift);
    const walking=[i===12?.283:.261,-.079+.043*step*step,.039-.211*step*s,3.06+.21*step,.035,.18,.24];
    const writing=[.159,.285+.008*breath,.468,1.612,.09,.116,.21];
    if(gesture && (j===i%2 || role.signature==='calm')){
      const hand=signature(role.signature,talk+j*.5);
      for(let k=0;k<7;k++)writing[k]=mix(writing[k],hand[k],gesture);
    }
    const pose=walking.map((v,k)=>mix(v,writing[k],seated));
    pose[0]*=s;
    arm(j,s,pose,seated<.48);
  }
}

export function puppeteer(group,i) {
  const d=desks[i],k=d.side,x=d.x+.407*k,z=d.z-.846;
  const kit=rig(group,i),{part,arm,leg,child,height}=kit;
  const expression=group.expression;
  let turn=0,hidden=true,follow=0,tiltLag=0;
  return function animate(t,dt,player,active,working,cut,actor,reduced,conference) {
    group.featured=active;
    group.shown=!cut;
    if (cut) {if(!hidden)group.sway?.fill(0);hidden=true;return;}
    const role=actor?.role||persona('');
    if(conference && !conference.home){
      hidden=true;
      group.featured=conference.featured;
      atTable(group,kit,conference,i,role);
      return;
    }
    const mood=actor?.mood||0,act=actor?.action;
    const near=distance(player,d.goal)<1.94;
    const talk=actor?.talk??-1, speaking=talk>=0 && !reduced;
    const welcome=active || near || speaking;
    const a=active?.185*k:near?clamp(Math.atan2(player.x-x,player.z-z),-.87,.87):-.59*k;
    const reset=hidden||reduced;
    turn=reset?a:mix(turn,a,1-Math.exp(-8*dt));hidden=false;
    const clock=(reduced?0:t)*role.tempo+3.91*i;
    const breath=reduced?0:sin(clock*1.89);
    const energy=role.energy;
    const habit=(clock+1.44)%(8.37+i*.16);
    const greet=speaking?ease(talk*3.5)*ease((2.53/role.tempo-talk)*2.6):0;
    const rest=reduced || welcome?0:ease(habit*2.1)*ease((1.96-habit)*2.1);
    const amount=act&&!reduced?act.mix:0;
    const gesture=Math.max(greet,rest)*(1-amount);
    const win=act?.kind==='win'?amount:0, loss=act?.kind==='loss'?amount:0;
    const buy=act?.kind==='buy'?amount:0,sell=act?.kind==='sell'?amount:0;
    const pulse=sin((act?.age||0)*6*role.tempo);
    const joy=win*energy,down=loss*energy;
    const moodNow=mood*(1-amount)+win-loss;
    const glance=rest*(role.signature==='watch'?.22:role.signature==='calm'?.12:0);
    const incline=.025+.093*down+.073*buy-.069*joy;
    const rise=joy*(.012+.017*pulse)-down*.011+.004*breath;
    const sway=sin(clock*4.9)*(.026*sell+.012*greet);
    const torsoYaw=.39*turn-.026*k;
    pose(x,.68,z,-.134*k,0,0,part[8]);
    pose(x,.68+rise,z,torsoYaw,incline,sway,part[0]);
    const tilt=welcome?-.026:working?.079:.041;
    const nod=speaking?.048*sin(talk*5.63*role.tempo)+.015*sin(11*talk):.013*breath;
    const pitch=tilt+nod+glance+down*.145-joy*.102+buy*.081*(1+pulse)-moodNow*.018;
    const yaw=turn+.026*breath+.116*sell*pulse+.078*loss*sin(clock*4.3);
    const roll=.014*breath+(.048*greet-.082*down+.046*joy*pulse)*k;
    child(1,part[0],0,height+.233,.033,yaw-torsoYaw,pitch-incline,roll);
    // 长发末梢略晚于头部转向。离开视野后、开启减少动效时消除残余摆幅。
    if(group.sway){
      follow=reset?yaw:mix(follow,yaw,1-Math.exp(-5.6*dt));
      tiltLag=reset?pitch:mix(tiltLag,pitch,1-Math.exp(-5.2*dt));
      group.sway[0]=clamp((yaw-follow)*.164,-.043,.043);
      group.sway[1]=clamp((pitch-tiltLag)*.256,-.03,.03);
    }

    const tick=clock%(3.23+i*.086);
    const blink=reduced?0:ease(1-Math.abs(tick-.13)/.117);
    const mouth=speaking?.15+.8*Math.abs(sin(talk*12.2*role.tempo)*cos(talk*4.3)):0;
    expression[0]=Math.max(blink,.25*win+.14*loss);
    expression[1]=Math.max(mouth,win*(.31+.15*pulse),sell*.1);
    expression[2]=.27*moodNow+.18*greet*(1-amount)+.48*win-.35*loss;
    expression[3]=.51*buy+.26*sell+.32*greet*(1-amount)-.66*loss+.19*win;
    for(let j=0;j<2;j++) {
      const s=j*2-1,main=s===k,beat=sin(clock*14.7+j*2.85);
      leg(j,s,part[8],s*.087,-1.335,.118+.054*s,0);
      const tap=working && !welcome && !reduced?.008*beat:0;
      const target=[.137,.335+tap,.404,1.59,.006,.119,.18];
      const reach=(to,blend)=>{
        for(let h=0;h<7;h++)target[h]=mix(target[h],to[h],blend);
      };
      if(gesture && (main || role.signature==='beat' || role.signature==='calm')) {
        reach(signature(role.signature,clock+j*.41),gesture);
      }
      if(amount)reach(hands(role,act,clock,main,target),amount);
      // 前倾时保留键盘的世界高度，避免手指随躯干一起穿进桌面。
      target[1]+=(target[2]*incline-rise+.012*down)*ease((.465-target[1])/.098);
      target[0]*=s;
      arm(j,s,target);
    }
  };
}

export function walkCycle(group) {
  const kit=rig(group,12),{part,arm,leg,child,height}=kit;
  return function animate(player,t,visible) {
    group.shown=visible;
    if(!visible)return;
    if(player.sitting!=null){
      atTable(group,kit,player,12,persona(''));
      return;
    }
    group.expression.fill(0);
    const {x,z,angle,stride,moving}=player;
    const walk=sin(stride)*moving,breath=sin(t*1.71);
    const hip=1.018-.081*walk*walk;
    pose(x,hip,z,angle-.089*walk,0,0,part[8]);
    pose(x,hip+.003*breath,z,angle+.107*walk,.039*moving,.018*walk,part[0]);
    child(1,part[0],0,height+.244,.031,.032*breath-.093*walk,.014,.01*walk);
    group.expression[0]=ease(1-Math.abs(t%4.05-.12)/.11);
    if(group.sway){
      group.sway[0]=-.014*walk;
      group.sway[1]=.008*moving*cos(stride*2);
    }
    for(let j=0;j<2;j++){
      const s=j*2-1,step=s*walk;
      // 摆动脚在前移中段离地，支撑脚贴地。髋、膝由脚跟落点反推。
      const lift=Math.max(0,s*cos(stride))*moving;
      const forward=.39*step;
      const h=hip-.09-.138*lift;
      const base=Math.atan2(-forward,h);
      const bend=Math.acos(clamp(Math.hypot(h,forward)/(thigh+shin),0,1));
      leg(j,s,part[8],s*.064,base-bend,base+bend,.26*lift);
      arm(j,s,[s*.286,-.085+.055*step*step,.038-.24*step,3.06+.218*step,.035,.18,.24],true);
    }
  };
}
