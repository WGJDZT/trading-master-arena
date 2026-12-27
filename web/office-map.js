import {places,desks,clamp,distance} from './office-floor.js';
import {esc,signed,tone} from './office-data.js';
import {icon} from './office-ui.js';

const amber='#ffd28a';
// 会议室加深后仍使用原来的紧凑楼层图，房间内的脚印按纵深等比折算。
const mark=(p,w,h)=>{
  const z=p.x< -6.9 && p.z< -6.4?-6.4+(p.z+6.4)*6.7/11.8:p.z;
  return {x:(p.x+12.8)/25.6*w,y:(z+13.3)/24.9*h};
};
export function miniPick(x,y,w,h) {
  const onFloor={x:x/w*25.6-12.8,z:y/h*24.9-13.3};
  if(onFloor.z< -6.32) return onFloor.x < -6.9 ? 14 : onFloor.x >6.9 ? 13 : 12;
  const near=desks.map(p=>[p.i,distance(p,onFloor)]).sort((a,b)=>a[1]-b[1])[0];
  return near[1]<=2.28 ? near[0] : null;
}

export function mapPaint(canvas,s,d,full=false) {
  const w=canvas.width,h=canvas.height,c=canvas.getContext('2d');
  const pos=p=>mark(p,w,h);
  const box=(x,z,a,b,fill,stroke='',r=3)=>{
    const p={x:(x-a*.5+12.8)/25.6*w,y:(z-b*.5+13.3)/24.9*h};
    c.beginPath();
    if(c.roundRect)c.roundRect(p.x,p.y,a/25.6*w,b/24.9*h,r);
    else c.rect(p.x,p.y,a/25.6*w,b/24.9*h);
    c.fillStyle=fill;c.fill();
    if(stroke){c.strokeStyle=stroke;c.lineWidth=full?3:1.5;c.stroke();}
  };
  const txt=(x,z,t,color,size)=>{
    const p=pos({x,z});
    c.fillStyle=color;c.textAlign='center';c.textBaseline='middle';
    c.font=`600 ${size}px "Segoe UI","Microsoft YaHei",sans-serif`;c.fillText(t,p.x,p.y);
  };
  c.clearRect(0,0,w,h);
  box(0,-.86,25.1,24.38,'#203550','#65829c',9);
  box(0,2.42,3.67,17.41,'#30515c');
  for(const [i,x,width,text] of [[14,-9.53,5.5,'会议'],[12,0,13,'办公室'],[13,9.53,5.5,'实验']]){
    box(x,-9.82,width,5.89,'#344f6b',s.destination===i?amber:'#7694a9',5);
    if(!full)txt(x,i===14?-12.46:-9.86,text,i===12?amber:'#c8e1f3',21);
  }
  for(const p of desks) {
    const row=d?.rows[p.i], seen=s.seen.has(row?.id), dest=s.destination===p.i;
    const color=row?.issue?'#fc7b75':dest?amber:seen?'#61d8c3':'#a4bdcf';
    box(p.x,p.z,3.58,2.71,dest?'#765222':seen?'#1b5a59':'#334963',color,5);
    if (!full) txt(p.x,p.z,p.name,color,19);
    else {
      box(p.x,p.z+.47,2.88,.88,'#d5aea0');
      box(p.x,p.z+.28,1.86,.419,'#213344');
    }
  }
  const player=pos(s.person);
  if (s.steps.length) {
    c.beginPath();c.moveTo(player.x,player.y);
    for(const v of s.steps){const t=pos(v);c.lineTo(t.x,t.y);}
    c.setLineDash([6,5]);c.strokeStyle=amber;c.lineWidth=3;c.stroke();c.setLineDash([]);
  }
  c.save();
  c.translate(player.x,player.y);c.rotate(s.mode==='map'||full?Math.PI-s.person.angle:-s.yaw);
  c.beginPath();c.moveTo(0,-17);c.lineTo(12,12);c.lineTo(0,7);c.lineTo(-12,12);c.closePath();
  c.lineWidth=4;c.strokeStyle='#142235';c.stroke();c.fillStyle=amber;c.fill();
  c.restore();
}

export function pins(layer) {
  const buttons=places.map(p=>{
    const b=document.createElement('button');
    b.type='button';b.className='of-pin';b.dataset.visit=p.i;b.hidden=true;
    layer.append(b);
    return {b,key:'',left:-1,top:-1};
  });
  function paint(s,data,cam,w,h,flat) {
    const map=s.mode==='map'||s.flat;
    const occupied=[];
    const show=!s.photo && !s.seated && s.focus==null && !s.panel && (map||s.tags!=='off');
    const list=[];
    for (const p of places) {
      const pin=buttons[p.i], b=pin.b;
      const r=p.i<12 ? data?.rows[p.i] : null;
      const dest=s.destination===p.i;
      if (!show || (!map && !dest && (p.i>=12 || s.hiddenDesks.has(p.i))) || (p.i<12 && !r)){
        if (!b.hidden) b.hidden=true;
        continue;
      }
      let q;
      if (s.flat) {
        const v=mark(p,flat.width,flat.height);
        q={x:v.x+flat.left,y:v.y+flat.top,w:1};
      } else {
        const seat=p.i<12;
        q=cam.project(p.x+(seat&&!map?.407*p.side:0),map?(seat?1.912:2.36):seat?1.952:2.456,p.z+(seat?-.82:0));
      }
      if (!q || q.x<10 || q.x>w-10 || q.y<54 || q.y>h-65 || (!map && q.w>21)) {
        if (!b.hidden) b.hidden=true;
        continue;
      }
      list.push({q,p,pin,r,dest});
    }
    list.sort((a,b)=>Number(b.dest)-Number(a.dest) || a.q.w-b.q.w);
    const compact=w<710 || (map && (w<985 || h<670));
    for (const {q,p,pin,r,dest} of list) {
      const b=pin.b,mini=compact&&map,far=!map&&q.w>15;
      const onlyNumber=mini && r && (w<720 || h<520);
      const deal=s.deals.get(r?.id);
      const amount=r && (map||s.tags==='day'||deal) && (!far||deal) && !mini && w>=650;
      const seen=s.seen.has(r?.id);
      const wide=onlyNumber?40:mini?82:far?90:r?123:119;
      const high=amount?54:33;
      // 全景下相邻的铭牌向外让位，特别是桌面缩放或小型横屏。
      const other=map && r && Math.abs(p.x)>7 && list.find(v=>v.p.i===p.i+p.side);
      const gap=onlyNumber?43:mini?92:126;
      const offset=other ? Math.sign(p.x)*Math.max(0,gap-Math.abs(q.x-other.q.x)) : 0;
      const x=Math.round(clamp(q.x+offset,wide/2,w-wide/2)),y=Math.round(q.y);
      const collision=!map && !dest && (y-high<74 || occupied.some(v=>
        Math.abs(x-v.x)<(v.w+wide)/2 && y>v.y-v.h-3 && y-high<v.y+3));
      if(collision){if(!b.hidden)b.hidden=true;continue;}
      occupied.push({x,y,w:wide,h:high});
      const label=r?.name || p.name;
      const star=s.stars.has(r?.id);
      const short=!r && mini && (w<520 || h<520);
      const k=[label,short,deal,r?.issue,seen,star,dest,far,mini,onlyNumber,!!amount,r?.color,r?.day,r?.label,map].join('|');
      if (k!==pin.key) {
        pin.key=k;
        const check=!onlyNumber ? star ? '<em>★</em>' : seen ? icon('check') : '' : '';
        const number=r && !far && (!mini || onlyNumber) ? `<i>${p.name}</i>`:'';
        const text=short ? ['办公室','实验室','会议室'][p.i-12] : label;
        b.innerHTML=`<span>${number}${onlyNumber?'':esc(text)}${check}</span>`+
          (amount ? deal ? `<b class="${deal==='买入'?'up':'down'}">刚刚${esc(deal)}</b>` :
            `<b class="${tone(r.day)}">${signed(r.day)}</b>` : '');
        b.className='of-pin'+(dest||deal?' dest':'')+(r?.issue?' warn':'')+(far||mini?' mini':'')+(!r?' special':'');
        b.style.setProperty('--pin',r?.color||amber);
        b.setAttribute('aria-label','前往'+label);
        b.title=label+(r?' · '+r.label+' '+signed(r.day):'');
      }
      if (pin.left!==x || pin.top!==y || pin.map!==map) {
        b.style.transform=`translate3d(${x}px,${y}px,0) translate(-50%,${map?'-50%':'-100%'})`;
        pin.left=x;pin.top=y;pin.map=map;
      }
      if (b.hidden)b.hidden=false;
    }
  }
  return paint;
}
