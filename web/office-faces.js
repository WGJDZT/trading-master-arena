/* 图集为原创虚构成年员工。参数依次是眼间中点、半瞳距、鼻底、唇线、颏底、
   发顶和两眼倾角校正。只在建模时使用，运行中不加载外部服务。 */
import {MAT} from './office-model.js';
import {surface,lock} from './office-surface.js';
import {clamp,mix} from './office-floor.js';

const landmarks=[
  [142,172,39.5,228,254.5,302.5,2,-.7],
  [416.5,178,37.5,230.5,256,300,18,-.7],
  [684.7,168,39,225,252,301,2,-.7],
  [958.2,169.8,39.5,226,252.5,300.3,3,-.7],
  [146,521,40,581,607.5,658,365,-.7],
  [416.8,539.5,38.5,594,619,663.5,377,-.7],
  [682.7,511.5,40.8,567,598.3,656.5,365,-.5],
  [959,532,38,587,610,660,373,-.5],
  [143,890,38,946,973.5,1024,726,-.7],
  [417.3,894.2,38,948,975,1020,727,-.7],
  [689,890.4,39,946,975,1026.5,726,-.9],
  [962,891,39,946,974,1023,728,-1],
  [146.5,1246.5,40,1307,1334.5,1385,1089,-.6]
];
export const skins=['#d8ac98','#e2b7a7','#d8aa96','#cba18d','#daaa94','#dfb1a1','#dfb09a',
  '#e7bcad','#cda08b','#e3b6a5','#cd9d89','#d5a791','#d9ae99'];
export const petite=i=>[1,5,7,9].includes(i);
const hair=['#202742','#56343a','#681f34','#a8a2b8','#202139','#692239','#293a39',
  '#57363b','#8d4932','#2d2643','#202634','#675483','#181525'];
const sq=x=>x*x;
const bump=(x,y)=>Math.exp(-sq(x)-sq(y));
const tone=(v)=>[v,v,v];

// 纵切面中前颅、枕骨和下巴的深度分开定义。眼高为局部原点，鼻尖朝向 +Z。
// 鼻梁、眼窝、颧骨和口轮匝肌按每人自己的五官位置起伏。
function relief(x,y,eye,nose,lip,s) {
  const a=Math.abs(x);
  return .007*bump((a-eye)/24,(y+22)/11)-.008*bump((a-eye)/21,y/12)
    +.004*bump((a-eye)/12,y/7)+.008*bump((a-46)/24,(y-30)/23)
    +.012*bump(x/12,(y-27)/32)+.015*s*bump(x/13,(y-nose+10)/13)
    +.008*bump((a-15)/9,(y-nose+6)/8)-.002*bump(x/20,(y-nose-3)/5)
    +.005*bump(x/24,(y-lip+5)/6)+.006*bump(x/20,(y-lip-6)/5)
    -.003*bump(x/25,(y-lip-16)/6)+.005*bump(x/22,(y-lip-34)/12);
}

function expression(x,y,eye,lip,lower) {
  const a=Math.abs(x), lid=Math.exp(-(((a-eye)/17)**4));
  const blink=(clamp(y,-9,9)-2.4*lid)*.000905*lid*Math.exp(-((y/13)**4));
  const smile=(.0077*bump((a-28)/14,(y-lip)/20)+.002*bump((a-48)/18,(y-32)/21));
  const open=Math.max(0,1-sq(x/28)),chin=clamp((y-lip)/23,0,1);
  const jaw=lower?-.008*open*(1-.52*chin)-.0052*chin*Math.exp(-sq(x/47))*(1-open):0;
  const brow=.005*bump((a-eye)/29,(y+24)/10);
  return [blink,jaw,smile,brow];
}

// 沿真实头围包覆后脑。鬓角在耳前收短，后侧沿发际线弯到颈后。
function scalp(g,i,sections,k,high) {
  const [cx,cy,eye,,,,top,slope]=landmarks[i];
  const rows=[];
  for(let j=0;j<=19;j++){
    const t=(j/19)**1.46;
    const row=[];
    for(let q=0;q<=32;q++){
      const across=q/32,arc=Math.sin(Math.PI*across);
      const fringe=1.525-.126*Math.sin(3.65*t)-.045*Math.sin(6*t+i);
      const a=fringe+across*(2*Math.PI-2*fringe);
      const end=(petite(i)?83:69)*Math.pow(arc,.69)-5+2*Math.cos(q*3.6+i);
      const y=mix(-high-5,end,t);
      let h=1;
      while(h<sections.length-1 && sections[h][0]<y)h++;
      const lo=sections[h-1],hi=sections[h],blend=(y-lo[0])/(hi[0]-lo[0]);
      const sample=f=>mix(lo[f],hi[f],blend);
      const w=sample(1),front=sample(2),back=sample(3);
      const x=Math.sin(a),z=Math.cos(a);
      const r=1.019+.008*Math.sin(17*a+t*9+i);
      const v=clamp(14+(y+high)*.32+4*Math.sin(a*4+t*6),13,53);
      const u=Math.min(sample(4)*.85,v+10)*Math.sin(a+.19*Math.sin(t*4.7+i));
      const px=x*sample(4),side=clamp(arc*2.9,0,1);
      const projection=[-(cx+px)/1086,(cy+Math.max(y,-high+7)+slope*px/eye)/1448,side];
      row.push([x*w*k*r,-y*k+.0012*(1-t),((front-back)+z*(front+back))*k*.5*r,
        (cx+u)/1086,(top+v)/1448,null,projection]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.portrait,false);
}

function skull(g,i) {
  const [cx,cy,eye,ny,my,chin,top,slope]=landmarks[i];
  const n=ny-cy,m=my-cy,b=chin-cy,high=cy-top;
  const narrow=petite(i),jaw=narrow?.89:i===6?1.06:i===12?1:.962;
  const k=(narrow?.000933:.000946)*(39/eye)**.46;
  const crown=[119,104,113,116,110,103,106,117,117,115,118,119,111][i];
  // y / 半宽 / 正面深度 / 后侧深度 / 正面贴图取样宽度。
  const sections=[
    [-high-6,1,-8,10,1],[-high+3,41,46,65,27],[-high+14,65,66,87,42],
    [-high+27,crown*.738,92,112,64],[-high+46,crown*.89,106,126,77],
    [-88,crown*.972,114,132,94],[-68,crown,113,135,99],
    [-48,(crown+102)/2,108,134,96],[-28,98,104,129,92],[-16,95,101,125,90],
    [0,91,99,121,87],[21,88,99,115,83],[41,84,100,101,79],
    [n,80*jaw,100,87,76*jaw],[m-12,73*jaw,101,70,70*jaw],
    [m,68*jaw,102,55,66*jaw],[m+10,61*jaw,99,30,59*jaw],
    [b-24,55*jaw,99,5,52*jaw],[b-14,42*jaw,99,-30,40*jaw],
    [b-6,29*jaw,95,-47,28*jaw],[b-2,17*jaw,89,-58,16*jaw],
    [b+2,3,77,-72,2]
  ];
  const rows=sections.map(a=>a[0]);
  rows.push(-37,-22,-10,-7,-4,4,7,10,15,31,n-9,n-4,n+5,m-7,m-3,m,m+3,m+8);
  rows.sort((a,b)=>a-b);
  let lower=false;
  const face=[],mouth=[],angles=[];
  for(let j=-21;j<=21;j++)angles.push(j*Math.PI/42);
  for(let j=1;j<18;j++)angles.push(Math.PI*(.5+j/18));
  for(const y of rows) {
    let a=1;
    while(a<sections.length-1 && sections[a][0]<y)a++;
    const lo=sections[a-1],hi=sections[a],t=(y-lo[0])/(hi[0]-lo[0]);
    const get=h=>mix(lo[h],hi[h],t);
    const w=get(1),front=get(2),back=get(3),width=get(4);
    const line=[];
    const bottom=y>m || lower;
    for(let j=0;j<angles.length;j++){
      const angle=angles[j],sin=Math.sin(angle),cos=Math.cos(angle);
      // 太阳穴和颌角向后时留在本人的肤色区域内。
      const taper=clamp((y-2)/37,0,1)*clamp((Math.abs(sin)-.69)/.29,0,1);
      const px=sin*width*(1-.13*taper);
      const side=1-Math.abs(cos),under=clamp((y-42)/100,0,1);
      const z=(front-back)*.5+cos*(front+back)*.5;
      const x=sin*w*k;
      // 面部比标准椭球更平，腮部以后自然收向耳侧。
      const contour=cos>0 && y>-high+12?.014*sq(sin)*cos*(1-under*.67):0;
      const ridge=cos>0?relief(px,y,eye,n,m,narrow?.85:1)*Math.min(1,cos*3):0;
      const depth=z*k+contour+ridge;
      const h=-y*k;
      const rear=cos<-.02 && y>0;
      const u=rear?cx+Math.sign(px)*Math.min(42,width*.82):cx+px;
      const v=cy+(rear?clamp(y,24,49):clamp(y,-high+6,b-3)+slope*px/eye);
      const tint=1-.08*side-.146*under*side-(rear?.084:0);
      const f=cos>0?expression(px,y,eye,m,bottom):[0,0,0,0];
      // 唇线分成上下两圈，开口时两圈间的暗面随下颌运动。
      if(y===m && cos>0 && Math.abs(px)<29) {
        if(mouth.length<(bottom?2:1))mouth.push([]);
        mouth[mouth.length-1].push([x,h+(bottom?-.00004:.00004),depth+.00012,px/29,bottom?1:0,f,[-1,0,0]]);
      }
      line.push([x,h,depth,u/1086,v/1448,f,tone(tint)]);
    }
    face.push(line);
    if(y===m)lower=true;
  }
  // 口内面覆盖原先闭合的二圈之间，不把下唇拉成长条。
  const seam=rows.indexOf(m);
  surface(g,face.slice(0,seam+1),'#ffffff',MAT.portrait);
  surface(g,face.slice(seam+1),'#ffffff',MAT.portrait);
  surface(g,mouth,'#572328',MAT.solid,false);
  scalp(g,i,sections,k,high);
}

// 复用本人颊侧的一小块干净肤纹，手部不需要额外的贴图。
export function skinUV(i,x,y) {
  const [cx,cy]=landmarks[i];
  return [(cx+41+10*x)/1086,(cy+23+29*y)/1448];
}

function ear(g,i,s) {
  const rows=[];
  for(let h=0;h<=10;h++) {
    const row=[],q=h/10,y=.002-.057*q,r=.002+.010*Math.sin(Math.PI*q)**.44;
    const x=.076+.006*(1-q),z=-.004+.009*q;
    for(let j=0;j<16;j++){
      const a=s*j*Math.PI/8,c=Math.cos(a),v=Math.sin(a);
      const bowl=bump((c-.09)/.54,(q-.46)/.30)*Math.max(0,v);
      const fold=bump((v-.4)/.44,(q-.4)/.26)*Math.max(0,c);
      const shadow=.92-.31*bowl-.33*fold-.14*bump((v+.3)/.25,(q-.4)/.42);
      row.push([s*(x+r*(v-.36*c)-.0042*bowl),y,z+r*(c*1.35-.29*v)-.003*fold,
        ...skinUV(i,v,q),null,[shadow,shadow*.95,shadow*.93]]);
    }
    rows.push(row);
  }
  surface(g,rows,skins[i],MAT.portrait);
  if(petite(i))g.oval(s*.081,-.052,.006,.0036,.0036,.0035,i===5?'#e4b475':'#f5eade',8,6,MAT.metal);
}

// 从发冠向后梳理，用同一人物的发纹覆盖三维发束。每个点只在建模时计算一次。
function strand(i,variant) {
  const [cx,,,,,,top]=landmarks[i];
  const bias=Math.sin(variant*3.76+i);
  return (s,t,light)=>{
    let x=cx+10*bias-59*t+14*s,y=top+22+27*t+13*s;
    if(i===9) {x=315+s*15+t*7+3*bias;y=836+192*t;}
    else if(i===7) {x=856-7*Math.sin(t*2.13)+s*13;y=536+88*t;}
    else if(i===1) {x=373-42*t+6*s;y=64+75*t+12*s;}
    else if(i===5) {x=408-52*t+s*8;y=405+36*t+s*14;}
    else if(i===3||i===11){x=cx+13*bias-70*t+11*s;y=top+29+36*t+18*s;}
    return [-x/1086,y/1448,light];
  };
}

// 后发与颞部是连续曲面，上方顺着颅骨收拢，下方垂至耳后、下颌或肩背。
function cape(g,i){
  const bob=i===7,loose=i===9;
  const n=50,rows=[];
  const ends=loose?[.67,-.295]:[.37,-.133];
  for(let j=0;j<=16;j++){
    const t=j/16,row=[];
    for(let q=0;q<=n;q++){
      const u=q/n;
      const a=Math.PI*.5-ends[0]+(Math.PI+2*ends[0])*u;
      const side=Math.sin(a),back=Math.cos(a),root=Math.sin(Math.PI*u);
      const sweep=4*u+1.2*t;
      const phase=u*16+sweep*.05;
      const ridge=Math.sin(phase*Math.PI*2);
      const wave=.0026*ridge+.002*Math.cos(9*a+t);
      const lift=Math.sin(Math.PI*Math.min(1,t/.67)*.62);
      const height=mix(.131,ends[1]+(.008*ridge+.014*Math.cos(5*a))*t*t,t);
      const radius=.068+.041*lift+wave-(bob?.016*t*t*t:0);
      const x=side*radius*(1-.08*root);
      const z=back*(.087+.05*lift+wave)-.008-.016*t;
      const drop=t*t*Math.max(0,1-2.5*root)*(loose?.072:.013);
      const h=height+drop;
      const hairline=loose?[314+15*Math.sin(a*4.8+t)+4*ridge,847+t*181]:
        [856-7*Math.sin(t*2.13)+11*Math.sin(4.4*a+.5*t)+5*ridge,536+88*t+5*Math.sin(5*a)];
      const light=(bob?1.19:1.03)+.12*ridge-.09*root-.13*t;
      row.push([x,h,z,u*8,-t*(loose?.78:.32),null,[-hairline[0]/1086,hairline[1]/1448,light]]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.hair,false);
  surface(g,rows.map(row=>row.slice().reverse()),hair[i],MAT.hair,false);
}

function layers(g,i) {
  const cropped=i===6,spiky=i===2||i===10,swept=i===0||i===4||i===12;
  const bob=i===7,free=i===9;
  const put=(id,...args)=>lock(g,strand(i,id),...args);
  if(bob||free){
    cape(g,i);
    // 披发从分缝沿着后脑垂下，叠住发冠和长发相接的位置。
    for(let j=0;j<12;j++){
      const a=(j/11-.5)*2.75,c=Math.cos(a),s=Math.sin(a);
      const wave=Math.cos(2.9*j);
      const fan=(t,r,y)=>[Math.sin(t)*r,y,-Math.cos(t)*(r*1.19+5)-10];
      put(j,[fan(a-.6,28,145),fan(a-.19,118+wave*8,119),
        fan(a+.13,121,48),fan(a+.02,96+wave*6,-87+22*wave)],
        23+wave*5,6.5,[s,0,-c],.16);
    }
  }
  if(!petite(i)){
    const [,cy,eye,,,,top]=landmarks[i];
    const high=(cy-top)*.946*(39/eye)**.46;
    for(let j=0;j<14;j++){
      const a=(j/13-.5)*2.92,c=Math.cos(a),s=Math.sin(a);
      const h=cropped?43:i===12?57:67;
      const stagger=Math.sin(j*3.64+i);
      const step=(swept?.25:.065)+stagger*.115;
      const fan=(t,r,y)=>[Math.sin(t)*r,y,-Math.cos(t)*(r*1.1+5)-11];
      const tip=fan(a+step,77+4*stagger,-h*(c*.8+.2)+Math.sin(i+j*7.42)*11);
      // 从发旋依次向下错开，避免整圈发根在同一高度冒出头皮。
      put(j,[fan(a-.8,21,high-3),fan(a-.4,131+stagger*13,high-20),
        fan(a,115+stagger*5,27+stagger*24),tip],20+stagger*5,7,[s,0,-c]);
    }
    for(const s of [-1,1]){
      const n=[s*.73,.05,.72];
      const r=cropped?91:i===12?97:106;
      const extent=(i===8||spiky)?1.17:i===6?.91:1;
      const tips=spiky?4:2;
      for(let j=0;j<tips;j++){
        const y=(cropped?97:120)-j*21+3*s*Math.sin(j+1);
        const high=spiky?3-j*3:-31;
        put(j+s,[[s*36,y-18,47],[s*80,y+5,55],[s*(r-2),y-48,27],
          [s*(r+5-j*2)*extent,y-36+high,7-13*j]],12-j,5,n);
      }
      if(!cropped){
        put(s,[[s*69,94,30],[s*(r+10),48,32],[s*89,-5,23],
          [s*79,i===12?-24:-38,33]],9,6,n);
        put(s*2,[[s*61,84,57],[s*93,72,68],[s*99,17,58],
          [s*(spiky?99:81),-12,43]],6,3,n);
      }
    }
    if(spiky||i===8)for(let j=0;j<7;j++){
      const u=(j-3)*.28,side=Math.sign(u);
      const wave=Math.sin(j*2.6+i),tip=high-35*u*u+7*wave;
      put(j,[[45*u,104,32],[66*u-18,134,54],[87*u-10,tip+3,25],
        [u*105+6*side+12,tip+10,-17+wave*21]],12,5,[0,.23,1]);
    }
  }
}

function longHair(g,i) {
  const col=hair[i],gold='#d4ac72';
  const put=(id,...args)=>lock(g,strand(i,id),...args);
  if(i===1||i===5){
    const high=i===5?139:136;
    g.oval(0,high*.001+.005,-.072,.056,.046,.056,col,18,14,MAT.hair);
    g.cylinder(0,(high-16)*.001,-.074,.055,.056,.008,gold,22,MAT.metal);
    for(let j=0;j<10;j++){
      const a=j*Math.PI/5,t=Math.sin(a),v=Math.cos(a);
      put(j,[[16*t,high-22,-69+14*v],[69*t,high-31,-69+64*v],
        [72*t,high+61,-69+70*v],[5*t,high+43,-69+5*v]],25,16,[t,0,v]);
    }
    if(i===1){
      // 马尾的内层保持连贯，外层发丝独立飘落。
      for(let j=0;j<12;j++){
        const a=j*Math.PI/6,x=Math.sin(a),z=Math.cos(a);
        put(j,[[x*15,high-6,-79],[x*54-96,166,-133+z*32],
          [x*39-88,-56,-114+43*z],[x*32-144,-228+37*x+20*z,-124+z*29]],
          28,23,[x,.21,z],.94);
      }
    }else{
      g.rod([-.075,.124,-.074],[.073,.149,-.066],.0023,gold,8,MAT.metal);
      g.oval(.073,.149,-.066,.007,.007,.007,'#d7ac61',9,7,MAT.metal);
    }
  }
  const bob=i===7,free=i===9;
  for(const s of [-1,1]){
    const n=[s*.65,.02,.84];
    if(bob||free){
      for(let j=0;j<3;j++){
        const y=bob?-107-8*j:-282-21*j;
        const z=free?(j<2?149:-36):43-j*12;
        put(j,[[s*69,89,18-j*8],[s*103,75,58-j*11],
          [s*(free?105:115),-91,64-j*14],[s*(free?107:71)+j*3,y,z]],
          17-j,10,n,free?.88:.49);
      }
    }
    if(!bob) {
      const size=free?12:i===5?4:7;
      put(s,[[s*48,103,61],[s*97,47,71],[s*68,-21,66],[s*88,-94,62]],size,3.5,n,.42);
      put(s*2,[[s*72,78,44],[s*86,-10,48],[s*110,-65,30],[s*89,-109,64]],2.8,1.7,n,.55);
    }
    const drop=i===9?.036:i===1?.021:.012;
    const color=i===9?'#b69be7':i===1?'#8ce2c7':i===5?'#ed6679':'#edda8c';
    g.rod([s*.082,-.049,.012],[s*.083,-.049-drop,.015],.00135,gold,6,MAT.metal);
    g.oval(s*.083,-.049-drop,.015,.0042,.007,.0042,color,8,6,MAT.metal);
  }
}

function grooming(g,i) {
  for(const s of [-1,1])ear(g,i,s);
  layers(g,i);
  if(petite(i))longHair(g,i);
}

function optical(g,i){
  const frame=i===4?'#263048':'#ae8153',r=i===4?.00148:.00114;
  g.rod([-.009,.003,.111],[.009,.003,.111],r,frame,7,MAT.metal);
  for(const s of [-1,1]){
    const point=a=>{
      const shape=t=>i===4?Math.sign(t)*Math.abs(t)**.71:t;
      const x=.037+.029*shape(Math.sin(a));
      return [s*x,.022*shape(Math.cos(a))-.002,.114-.18*x];
    };
    for(let j=0;j<22;j++)g.rod(point(j*Math.PI/11),point((j+1)*Math.PI/11),r,frame,6,MAT.metal);
    g.rod(point(Math.PI*.4),[s*.08,.007,.089],r,frame,6,MAT.metal);
    g.rod([s*.08,.007,.089],[s*.091,.001,-.013],.0022,frame,6,MAT.metal);
  }
}

function headset(g){
  const band='#35304a',pad='#19182c';
  for(const s of [-1,1]) {
    const at=a=>[s*.108*Math.cos(a),.166*Math.sin(a)-.007,-.011];
    for(let j=0;j<12;j++)g.rod(at(j*Math.PI/24),at((j+1)*Math.PI/24),.0085,band,8);
    g.oval(s*.1,-.024,-.002,.022,.054,.045,pad,14,10);
    g.oval(s*.114,-.022,0,.014,.045,.039,band,14,10,MAT.metal);
    g.oval(s*.127,-.02,0,.0028,.024,.023,'#67d6ee',12,8,MAT.metal);
    g.oval(s*.130,-.02,0,.0025,.017,.017,band,12,8,MAT.metal);
  }
  g.rod([.121,-.042,.018],[.101,-.073,.1],.0029,pad);
  g.rod([.101,-.073,.1],[.046,-.08,.132],.0029,pad);
  g.oval(.046,-.08,.132,.013,.006,.006,pad,10,6);
}

export function head(g,i) {
  g.flex=[];
  skull(g,i);
  grooming(g,i);
  if(i===4 || i===9)optical(g,i);
  if(i===11)headset(g);
}
