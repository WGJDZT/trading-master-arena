/* 本地公仔动画。只读当前员工的情绪、说话时间和短暂的成交动作。 */
import {desks,clamp,distance,mix} from './office-floor.js';
import {JOINTS,pose,mul} from './office-model.js';
import {persona} from './office-personality.js';

const sin=Math.sin,cos=Math.cos;
const ease=(t)=>{const v=clamp(t,0,1);return v*v*(3-2*v);};

// 两段等长手臂由肩膀和手腕定位。肘部向外下方弯曲，手腕不会拉长袖子。
function sleeve(out,root,m,x,y,z,dx,dy,dz) {
  const pitch=Math.atan2(Math.hypot(dx,dz),dy);
  pose(x,y,z,Math.atan2(dx,dz),pitch,0,m);
  mul(root,m,out);
}
function arm(parts,j,side,target,m) {
  const x=.266*side,y=.394,z=.02;
  const vx=target[0]-x,vy=target[1]-y,vz=target[2]-z;
  const length=Math.max(.001,Math.hypot(vx,vy,vz));
  const ux=vx/length,uy=vy/length,uz=vz/length;
  const reach=Math.min(.718,length);
  const pole=side*.67*ux-uy-.15*uz;
  const px=side*.67-pole*ux,py=-1-pole*uy,pz=-.15-pole*uz;
  const drop=Math.sqrt(.36**2-(reach/2)**2)/Math.max(.001,Math.hypot(px,py,pz));
  const a=x+ux*reach/2+px*drop,b=y+uy*reach/2+py*drop,c=z+uz*reach/2+pz*drop;
  const hx=x+ux*reach,hy=y+uy*reach,hz=z+uz*reach;
  sleeve(parts[9+j],parts[0],m,x,y,z,a-x,b-y,c-z);
  sleeve(parts[11+j],parts[0],m,a,b,c,hx-a,hy-b,hz-c);
  pose(hx,hy,hz,-side*.15,target[3],side*target[4],m);
  mul(parts[0],m,parts[13+j]);
  pose(-side*.035,.062,.004,0,1.94*(1-target[5]),0,m);
  mul(parts[13+j],m,parts[15+j]);
}

// 横向距离、高度、前伸、手腕俯仰、摆动、食指伸展。各策略有自己的惯用动作。
function signature(name,t) {
  const w=sin(t*7.6),bob=cos(t*5.5);
  switch(name) {
    case 'watch':return [.12,.541+.03*bob,.493,1.2,1.19,0];
    case 'chin':return [.154,.567,.357,.45,.62,.6];
    case 'pump':return [.59+.03*w,.787+.114*bob,.308,.2,.32,0];
    case 'beat':return [.386,.564+.112*w,.46,.9+.33*bob,.55,.6];
    case 'glasses':return [.374,.796,.388,.06,.21,1];
    case 'one':return [.495,.737+.026*bob,.39,.04,.07,1];
    case 'calm':return [.308,.491+.04*bob,.484,1.44,.05,.18];
    case 'count':return [.411,.609,.449,.31,.29*w,1];
    case 'launch':return [.395,.561+.064*w,.68,.94,-.17,1];
    case 'temple':return [.462,.803,.245,.09,.48,1];
    case 'salute':return [.434,1.084,.302,.15,1.22,.94];
    case 'headset':return [.578,.877,.113,.1,.4,.5];
    default:return [.6,.788,.282,.2,.56*w,.38];
  }
}

function hands(role,act,clock,main) {
  const t=act.age*role.tempo;
  const punch=Math.pow(Math.max(0,sin(8.4*t)),2);
  const {energy,signature:name}=role;
  const brisk=sin(t*7.7),beat=sin(t*5.3),habit=signature(name,clock);
  if (act.kind==='buy') {
    // 先抬腕，再落到键盘上。另一手保留各自的习惯。
    if (!main) {
      if(name==='beat' || name==='headset')return [.19,.39-.049*brisk,.618,1.56,.21,.58];
      return [.214,.339+energy*.19*(1-punch),.611-.108*(1-punch),1.39,.12,.38];
    }
    if(t<.88) return habit;
    const strike=ease((t-.88)*2.7);
    const target=[.27+.072*punch,.331+energy*.107*(1-punch),.636-.07*(1-punch),1.45,.21,.74];
    return target.map((v,i)=>mix(habit[i],v,strike));
  }
  if (act.kind==='sell') {
    const sweep=ease((sin(t*5.6-1.27)+1)*.5);
    if (!main)return [.208,.36+.092*(1-sweep),.582,1.21,.18,0];
    const flick=[.18+.44*sweep,.45+.169*energy*sweep,.53-.19*sweep,.9,.73-sweep,.98];
    return flick.map((v,i)=>mix(v,habit[i],ease((act.age-.8)*1.93)));
  }
  if(act.kind==='win') {
    if (main && ['one','salute','headset','glasses','watch'].includes(name))return habit;
    if (name==='calm' || name==='chin' || name==='count')return [.16+.062*beat,.557,.436,.4,.59+.26*beat,.03];
    if (!main && energy<.8) return [.292,.53+.08*beat,.475,1.1,.16,.13];
    if (!main && name==='beat')return habit;
    return [.578,.643+energy*(.248+.179*brisk),.276,.125,.21+.31*sin(t*6.4),0];
  }
  if(main && ['glasses','headset','chin','temple'].includes(name))return habit;
  if(main) return energy>.82 ? [.425,.921+.025*beat,.423,.37,.96,0] :
    [.173,.552,.409,.61,.83,.13];
  return [.235,.333,.568,1.33,.27,0];
}

export function puppeteer(group,i) {
  const d=desks[i],k=d.side,x=d.x+.407*k,z=d.z-.846;
  const part=Array.from({length:JOINTS},(_,j)=>group.bones.subarray(j*16,(j+1)*16));
  const m=new Float32Array(16);
  let turn=0,hidden=true;
  function feature(slot,dx,dy,dz,yaw,pitch,roll,sx=1,sy=1) {
    pose(dx,dy,dz,yaw,pitch,roll,m);
    for(let j=0;j<3;j++) {m[j]*=sx;m[4+j]*=sy;}
    mul(part[1],m,part[slot]);
  }
  return function animate(t,dt,player,active,working,cut,actor,reduced) {
    group.shown=!cut;
    if (cut) {hidden=true;return;}
    const role=actor?.role||persona('');
    const mood=actor?.mood||0,act=actor?.action;
    const near=distance(player,d.goal)<1.94;
    const talk=actor?.talk??-1, speaking=talk>=0 && !reduced;
    const welcome=active || near || speaking;
    const a=active?.283*k:near?clamp(Math.atan2(player.x-x,player.z-z),-.87,.87):-.384*k;
    turn=hidden || reduced?a:mix(turn,a,1-Math.exp(-8*dt));hidden=false;
    const clock=(reduced?0:t)*role.tempo+3.91*i;
    const breath=reduced?0:sin(clock*2.08);
    const energy=role.energy;
    const habit=(clock+1.44)%(8.37+i*.16);
    const greet=speaking?ease(talk*3.8)*ease((2.57/role.tempo-talk)*2.6):0;
    const rest=reduced || welcome?0:ease(habit*2.3)*ease((1.88-habit)*2.3);
    const amount=act&&!reduced?act.mix:0;
    const gesture=Math.max(greet,rest)*(1-amount);
    const win=act?.kind==='win'?amount:0, loss=act?.kind==='loss'?amount:0;
    const buy=act?.kind==='buy'?amount:0,sell=act?.kind==='sell'?amount:0;
    const pulse=sin((act?.age||0)*7.7*role.tempo);
    const joy=win*energy,down=loss*energy;
    const moodNow=mood*(1-amount)+win-loss;
    const glance=gesture*(role.signature==='watch'?.25:role.signature==='calm'?.17:.01);
    const incline=down*.132+.13*buy-.06*joy;
    const rise=joy*(.049+.05*pulse)-down*.049+.008*breath;
    const sway=sin(clock*4.9)*(.044*sell+.016*greet);
    const torsoYaw=.42*turn-.03*k;
    pose(x,.648+rise,z,torsoYaw,incline,sway,part[0]);
    const tilt=welcome?-.048:working?.168:.087;
    const nod=speaking?.054*sin(talk*6.25*role.tempo)+.022*sin(11*talk):.025*breath;
    const pitch=tilt+nod+glance+down*.255-joy*.15+buy*.115*(1+pulse)-moodNow*.041;
    const yaw=turn+.034*breath+.16*sell*pulse+.117*loss*sin(clock*5);
    const roll=.022*breath+(.073*greet-.123*down+.113*joy*pulse)*k;
    pose(x-sway*.71,1.598+rise+breath*.007,z+.81*incline,yaw,pitch,roll,part[1]);

    const tick=clock%(3.23+i*.086);
    const blink=reduced?0:ease(1-Math.abs(tick-.13)/.112);
    const aperture=(1-.88*blink)*(1+.14*buy-.27*loss-.42*win+.077*moodNow);
    const gaze=(welcome?0:-.011*k)+.006*breath;
    const mouth=speaking?.35+.58*Math.abs(sin(talk*11.6*role.tempo)*cos(talk*4.3)):0;
    const open=Math.max(mouth,win*(.75+.19*pulse),sell*.43,buy*.22);
    const smile=.09+.29*moodNow+.13*greet+.21*win-.2*loss;
    const laugh=ease(win*2-.7),sparkle=win*(1+.19*pulse);
    feature(8,0,-.164,.346,0,.44,0,.28+.86*open,.096+.904*open);
    if(loss>.03)feature(21,-k*.369,.099-.19*(act.age%1.16),.272,-k*.312,0,-k*.14,loss,loss);
    else part[21].set(part[1]);
    for(let j=0;j<2;j++) {
      const s=j*2-1;
      feature(2+j,.158*s+gaze,-.031+.007*moodNow,.347-s*gaze*.35-.082*laugh,s*.286,0,
        s*.14*win,1+.19*blink,aperture);
      if (laugh>.05)feature(17+j,.159*s,-.031,.355,s*.398,0,.05*s,laugh,laugh);
      else part[17+j].set(part[1]);
      if(sparkle>.04)feature(19+j,s*(.606+.042*pulse),.246+.13*s*k+.042*pulse,.232,0,0,.31*pulse,sparkle,sparkle);
      else part[19+j].set(part[1]);
      const arch=-.045+.135*moodNow+.3*(buy+sell)-.36*loss;
      feature(4+j,.157*s,.084+.026*win+.012*sell-.025*buy,.344,s*.31,0,s*arch);
      feature(6+j,0,-.166,.345,0,.436,s*smile,(1+.2*win)*(1-.49*open),1);
      const main=s===k,beat=sin(clock*15.2+j*2.85);
      const target=[.22,.339+(working && !welcome?.026*beat:0),.598,.5*Math.PI,.12,.16];
      const reach=(to,blend)=>{
        for(let h=0;h<6;h++)target[h]=mix(target[h],to[h],blend);
      };
      if(gesture && (main || role.signature==='beat' || role.signature==='calm')) {
        reach(signature(role.signature,clock+j*.41),gesture);
      }
      if(amount)reach(hands(role,act,clock,main),amount);
      target[0]*=s;
      arm(part,j,s,target,m);
    }
  };
}
