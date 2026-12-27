/* 图集为原创虚构成年员工。参数依次是眼间中点、半瞳距、鼻底、唇线、颏底、
   发顶和两眼倾角校正。只在建模时使用，运行中不加载外部服务。 */
import {styles,styleOf,seatOf} from './office-styles.js';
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
  [146.5,1246.5,40,1307,1334.5,1385,1089,-.6],
  ...styles.map(s=>s.points)
];
export const skins=['#d8ac98','#e2b7a7','#d8aa96','#cba18d','#daaa94','#dfb1a1','#dfb09a',
  '#e7bcad','#cda08b','#e3b6a5','#cd9d89','#d5a791','#d9ae99',...styles.map(()=>'#ecc4b9')];
export const petite=i=>!!styleOf(i)||[1,5,7,9].includes(i);
const hair=['#202742','#56343a','#681f34','#a8a2b8','#202139','#692239','#293a39',
  '#57363b','#8d4932','#2d2643','#202634','#675483','#181525',...styles.map(s=>s.hair)];
const sq=x=>x*x;
const bump=(x,y)=>Math.exp(-sq(x)-sq(y));
export function facialFeatures(i) {
  const [cx,cy,eye,,lip]=landmarks[i];
  return new Float32Array([cx,cy,eye,lip-cy]);
}

// 每个角色的半脸宽度依次取眼高、颧骨、鼻底、口角和颏部两处。末项控制鼻尖前伸。
// 颌角和颏部单独定形，避免只缩放下半张脸时在耳垂处留下缺口。
const contours=[
  [89,88,80,70,51,33,1.01], [86,85,78,67,48,29,.86],
  [90,89,82,72,53,34,1.04], [88,87,80,69,51,32,.96],
  [89,88,81,72,53,34,1],    [86,85,79,68,49,30,.91],
  [93,92,87,79,58,38,1.05], [87,87,81,71,51,31,.84],
  [90,89,83,73,54,35,1.02], [86,85,78,67,48,29,.92],
  [89,88,81,71,52,34,1],    [89,88,82,72,52,33,.96],
  [91,90,85,76,56,36,1.06],...styles.map(s=>s.profile)
];

// 分段三次 Hermite 插值。两侧斜率异号时压平切线，避免颧骨、下颌产生反向凸起。
// 下巴末端插值截面半径的平方，让曲线在最底部自然收圆。
function section(profile,y) {
  const last=profile.length-1;
  let j=1;
  while(j<last && y>profile[j][0])j++;
  const lo=profile[j-1],hi=profile[j],span=hi[0]-lo[0];
  const t=clamp((y-lo[0])/span,0,1),s=1-t;
  const a=profile[Math.max(0,j-2)],b=profile[Math.min(last,j+1)];
  const slope=(x,z)=>x*z<=0?0:2*x*z/(x+z);
  const result=[y];
  for(let f=1;f<lo.length;f++){
    const radius=f===1 && lo[0]>=0;
    const value=row=>radius?sq(row[f]):row[f];
    const x=value(lo),z=value(hi),d=(z-x)/span;
    const before=j===1?d:slope(d,(x-value(a))/(lo[0]-a[0]));
    const after=j===last?d:slope(d,(value(b)-z)/(b[0]-hi[0]));
    const v=x+(z-x)*t*t*(3-2*t)+span*s*t*(s*before-t*after);
    result.push(radius?Math.sqrt(Math.max(0,v)):v);
  }
  return result;
}

// 正面深度与侧面轮廓分开控制，半侧脸仍保留眉弓、鼻翼和下唇的弧度。
function relief(x,y,eye,n,m,b,projection) {
  const a=Math.abs(x);
  const bridge=(.0052*bump(x/16,(y-5)/26)+.014*bump(x/12,(y-n+23)/24)
    +.0108*bump(x/12,(y-n+10)/10))*projection;
  return bridge+.0046*bump((a-eye)/27,(y+21)/13)-.0073*bump((a-eye)/23,y/16)
    +.0042*bump((a-eye)/15,y/9)+.0062*bump((a-49)/28,(y-28)/25)
    +.0068*bump((a-14)/9,(y-n+6)/7)-.0027*bump(x/18,(y-n-2)/5)
    +.0028*bump(x/25,(y-n-8)/7)+.0049*bump(x/21,(y-m+5)/5.5)
    +.0051*bump(x/20,(y-m-5.8)/5.3)-.0023*bump(x/24,(y-m-16)/6)
    +.0037*bump(x/26,(y-b+16)/12);
}

function expression(i,x,y,eye,m,b,lower) {
  const a=Math.abs(x), lid=Math.exp(-(((a-eye)/18)**4));
  const blink=(clamp(y,-10,10)-3.2*lid)*.000904*lid*Math.exp(-((y/15.5)**6));
  // 原本就在微笑的角色需要更小的口角位移。
  const style=styleOf(i),lift=style?.sweet ? .0036 : i===7?.0041:petite(i)?.0045:.0051;
  const smile=lift*bump((a-29)/17,(y-m)/21)+.0024*bump((a-49)/22,(y-34)/23)
    -(i===7||style?.sweet ? .0013*bump(a/18,(y-m)/17):0);
  const open=Math.max(0,1-sq(x/27)),chin=clamp((y-m)/(b-m),0,1);
  const jaw=lower?-.007*open*(1-.74*chin)-.0047*chin*Math.exp(-sq(x/55)):0;
  const brow=.0046*bump((a-eye)/29,(y+24)/11);
  return [blink,jaw,smile,brow];
}

// 正面和后脑使用同一个截面，耳侧保持连续，避免转头时头皮从鬓角露出。
function depth(section,cos) {
  const [,,fore,back,,side]=section;
  return side+cos*(cos>0?fore-side:back+side);
}

// 鬓角、额头和发顶共用同一垂直尺度，避免高马尾把面部拉长。
function crownScale(i,high){
  return styleOf(i)?Math.min(1,160/high):1;
}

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
      const end=(styleOf(i)?89:petite(i)?83:69)*Math.pow(arc,.69)-5+2*Math.cos(q*3.6+i);
      const y=mix(-high-5,end,t);
      const shape=section(sections,y),w=shape[1];
      const x=Math.sin(a),z=Math.cos(a);
      const r=1.019+.008*Math.sin(17*a+t*9+i);
      const v=clamp(14+(y+high)*.32+4*Math.sin(a*4+t*6),13,53);
      const u=Math.min(shape[4]*.85,v+10)*Math.sin(a+.19*Math.sin(t*4.7+i));
      const px=x*shape[4],side=clamp(arc*(styleOf(i)?1.72:2.9),0,1);
      const projection=[-(cx+px)/1086,(cy+Math.max(y,-high+7)+slope*px/eye)/1448,side];
      row.push([x*w*k*r,-y*k*(y<0?crownScale(i,high):1)+.0012*(1-t),depth(shape,z)*k*r,
        (cx+u)/1086,(top+v)/1448,null,projection]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.portrait,false);
}

function skull(g,i) {
  const [cx,cy,eye,ny,my,chin,top,slope]=landmarks[i];
  const n=ny-cy,m=my-cy,b=chin-cy,high=cy-top;
  const [temple,cheek,lower,angle,chinBase,tip,projection]=contours[i];
  const k=(petite(i)?.000933:.000946)*(39/eye)**.46;
  const style=styleOf(i),topScale=crownScale(i,high);
  const crown=style?.crown??[119,104,113,116,110,103,106,115,117,115,118,119,111][i];
  // 依次是眼高以下距离、半宽、前深、后深、正面安全取样半径、最大宽度处的前后位置。
  const sections=[
    [-high-6,1,-8,10,1,-9],[-high+3,41,46,65,27,-10],[-high+14,65,66,87,42,-11],
    [-high+27,crown*.738,92,112,64,-11],[-high+46,crown*.89,106,126,77,-10],
    [-88,crown*.972,114,132,94,-9],[-68,crown,113,135,99,-11],
    [-48,(crown+100)/2,108,134,96,-13],[-28,temple+6,103,129,92,-13],
    [-16,temple+2,100,125,89,-12],[0,temple,97,121,85,-10],
    [23,cheek,97,115,77,-5],[n,lower,99,91,lower*.838,1],
    [m,angle,100,54,angle*.827,11],[b-24,chinBase,97,3,chinBase*.788,32],
    [b-9,tip,94,-41,tip*.76,59],[b-3,tip*.58,89,-58,tip*.43,70],
    [b+1,.06,75.56,-75.44,.06,75.5]
  ];
  if(style){
    // 以发高为参照圆顺头顶和前额之间的轮廓，侧面保留颅顶弧度。
    sections.splice(1,4,[-high+3,crown*.346,34,53,27,-10],
      [-high+14,crown*.545,55,77,42,-11],[-high+27,crown*.69,75,98,64,-11],
      [-high+46,crown*.836,96,116,77,-10],[-high*.626,crown*.94,108,126,89,-9]);
  }
  const samples=sections.map(a=>a[0]);
  samples.push(-high+8,-high+21,-77,-57,-37,-22,-10,-7,-4,4,7,10,15,31,38,n-13,n-9,n-6,
    n-3,n+3,n+7,m-9,m-6,m-3,m+3,m+6,m+10,m+16,b-18,b-13,b-6,b-1);
  const rows=Array.from(new Set(samples)).sort((a,b)=>a-b);
  const seam=rows.indexOf(m);
  rows.splice(seam,0,m);
  const face=[],mouth=[[],[]],angles=[];
  // 五官正面需要更密的采样。后脑、鬓角都用更少的截面，远景仍然对准鼻梁中心。
  for(let j=-24;j<=24;j++){
    const t=j/24;
    angles.push(Math.PI*.5*t*(.848+.152*t*t));
  }
  for(let j=1;j<16;j++)angles.push(Math.PI*(.5+j/16));
  for(let row=0;row<rows.length;row++) {
    const y=rows[row],shape=section(sections,y),w=shape[1],width=shape[4];
    const line=[],bottom=row>seam;
    const chinFade=clamp((b+1-y)/10,0,1);
    for(const angle of angles){
      const sin=Math.sin(angle),cos=Math.cos(angle),r=Math.abs(sin);
      // 中央五官保持原始比例，只在颊侧逐渐收拢纹理。最外侧的导数仍为正。
      const extent=1.023*w;
      const px=y< -16?sin*width:sin*extent*(1-clamp(1-width/extent,0,.247)*r**3);
      const a=Math.abs(px),side=1-Math.abs(cos),under=clamp((y-42)/100,0,1);
      // 嘴角天生上扬时，唇缝也沿着微笑曲线分开。
      const arc=style ? .35-style.smile*sq(Math.min(1,a/30)) : i===7?1.6-4.6*sq(Math.min(1,a/28)):i===8?-.95:0;
      const v=y+(cos>0?arc*bump(a/46,(y-m)/13):0);
      const contour=cos>0?.026*sq(sin)*cos*(1-.9*under)*clamp((y+high-12)/51,0,1):0;
      const ridge=cos>0?relief(px,y,eye,n,m,b,projection)*Math.min(1,cos*3):0;
      const z=depth(shape,cos)*k+(contour+ridge)*chinFade;
      const soft=style?style.smile*.00037:i===7?.00123:0;
      const relax=cos>0?soft*bump((a-28)/17,(y-m)/20):0;
      const h=-v*k*(v<0?topScale:style?.sweet ? .962 : 1)-relax,x=sin*w*k;
      const underChin=1-chinFade;
      const behind=Math.max(underChin*underChin,clamp(-cos*2.4,0,1)*clamp((y+8)/20,0,1));
      // 在耳前回绕到本人的颊侧肤纹，不把原画的鬓发和背景带到下颌。
      const edge=clamp((y-9)/21,0,1);
      const outer=Math.max(0,a-45);
      const faceU=px-Math.sign(px)*edge*(outer-14*Math.tanh(outer/14));
      const u=cx+faceU;
      const tv=cy+clamp(v,-high+6,b-3)+slope*px/eye-.21*r**5*Math.max(0,y-43);
      const tint=1-.127*side-.133*under*side-.115*behind;
      const f=cos>0?expression(i,px,y,eye,m,b,bottom):[0,0,0,0];
      if(y>m){
        // 下颌围绕耳下转动。下巴底面和正面一起运动，避免低头说话时被拉成尖角。
        const hinge=clamp((z+.004)/.090,0,1);
        const tip=clamp((y-m)/(b-m),0,1);
        f[1]=mix(f[1],-.0057*hinge,tip*tip);
      }
      if(y===m && cos>0 && a<31) {
        mouth[bottom?1:0].push([x,h,z+.00006,px/28,bottom?1:0,f,[-1,0,0]]);
      }
      // 背面取样权重独立于正面坐标，低角度观察不会跨过唇线。
      line.push([x,h,z,u/1086,tv/1448,f,[tint,-1-behind,cos]]);
    }
    face.push(line);
  }
  surface(g,face.slice(0,seam+1),'#ffffff',MAT.portrait);
  surface(g,face.slice(seam+1),'#ffffff',MAT.portrait);
  surface(g,mouth,'#572328',MAT.solid,false);
  if(i===7 || (style && style.cut!=='tail'))bobCut(g,i,sections,k,high);
  else scalp(g,i,sections,k,high);
}

// 复用本人颊侧的一小块干净肤纹，手部不需要额外的贴图。
export function skinUV(i,x,y) {
  const [cx,cy]=landmarks[i];
  return [(cx+41+10*x)/1086,(cy+23+29*y)/1448];
}

function ear(g,i,s) {
  const rows=[];
  const base=petite(i)?.080:i===6?.086:.083;
  for(let h=0;h<=14;h++) {
    const row=[],q=h/14,y=.004-.059*q;
    const r=.001+.0115*Math.sin(Math.PI*q)**.49*(1.07-.23*q);
    const x=base-.006*q,z=-.008+.014*q;
    for(let j=0;j<16;j++){
      const a=s*j*Math.PI/8,c=Math.cos(a),v=Math.sin(a);
      // 耳轮、对耳轮与耳甲腔分层，耳垂向内收进颌线。
      const outer=Math.max(0,v);
      const rim=bump((Math.hypot(c*.96,(q-.42)*2.06)-.78)/.195,0)*outer;
      const bowl=bump((c-.11)/.38,(q-.51)/.19)*outer;
      const ridge=bump((c+.22-.17*Math.cos(q*7))/.25,(q-.44)/.27)*outer;
      const shade=.874+.144*rim+.145*ridge-.295*bowl-.115*bump((c+.32)/.56,(q-.28)/.175);
      const fold=.002*rim-.0052*bowl+.0024*ridge;
      row.push([s*(x+r*(v-.32*c)+fold),y,z+r*(1.41*c-.28*v),
        ...skinUV(i,v,q),null,[shade*1.032,shade*.93,shade*.904]]);
    }
    rows.push(row);
  }
  surface(g,rows,skins[i],MAT.portrait);
  if(petite(i))g.oval(s*.081,-.052,.006,.0036,.0036,.0035,i===5?'#e4b475':'#f5eade',8,6,MAT.metal);
}

// 从发冠向后梳理，用同一人物的发纹覆盖三维发束。每个点只在建模时计算一次。
function strand(i,variant) {
  const [cx,,,,,,top]=landmarks[i];
  const style=styleOf(i);
  const bias=Math.sin(variant*3.76+i);
  return (s,t,light)=>{
    let x=cx+10*bias-59*t+14*s,y=top+22+27*t+13*s;
    if(style){
      // 只从发冠内侧取纹理，发梢与衣领和背景隔开。
      x=cx+7*bias-54*t+10*s;
      y=top+22+39*t+10*s;
    }else if(i===9) {x=315+s*15+t*7+3*bias;y=836+192*t;}
    else if(i===7) {x=850-3*Math.sin(2.5*t)+s*8;y=541+78*t;light*=1.23;}
    else if(i===1) {x=373-42*t+6*s;y=64+75*t+12*s;}
    else if(i===5) {x=408-52*t+s*8;y=405+36*t+s*14;}
    else if(i===3||i===11){x=cx+13*bias-70*t+11*s;y=top+29+36*t+18*s;}
    return [-x/1086,y/1448,light];
  };
}

// 短发沿颞骨向下包到耳后，发尾向内扣。每行给出高度、横径、纵径、中心和开角。
function bobCut(g,i,profile,k,high) {
  const [cx,cy,eye,,,,,slope]=landmarks[i];
  const style=styleOf(i),flowing=style?.cut==='flow';
  const curl=style?.wave||0,length=style?.length||133;
  const topScale=crownScale(i,high);
  const guide=[
    [-156,16,29,-14,1.38],[-144,62,73,-14,1.26],[-124,90,110,-12,1.17],
    [-96,108,128,-11,1.08],[-65,115,134,-12,.96],[-38,115,134,-13,.822],
    [-10,113,132,-14,.751],[12,114,130,-16,.765],[36,117,129,-19,.796],
    [65,116,129,-24,.811],[88,111,126,-26,.783],[110,102,115,-25,.743],
    [126,89,103,-25,.738],[133,74,92,-24,.719]
  ];
  if(flowing)guide.splice(9,5,
    [88,116,133,-28,.834],[122,119,133,-35,.89],[156,120,117,-56,1.04],
    [184,124,95,-83,1.21],[225,132,76,-113,1.34],[260,123,60,-135,1.41],
    [length,98,39,-146,1.45]);
  else if(style && length>145)guide.splice(9,5,
    [88,113,128,-26,.765],[119,105,122,-27,.728],[144,98,116,-28,.71],
    [length-11,98+curl,108,-29,.845],[length,109+curl,93,-29,.978]);
  const rows=[],count=flowing?46:style?37:32;
  for(let j=0;j<=count;j++){
    const t=j/count,y=mix(-k*(high+6)*1000*topScale-.4,length,t*(.54+.46*t));
    const [,w,extent,shift,start]=section(guide,y);
    const fall=clamp((y+48)/(length+48),0,1);
    const level=clamp(y/(k*1000*topScale),-high-6,-8);
    const shape=section(profile,level);
    const row=[];
    const edges=style?56:68;
    for(let q=0;q<=edges;q++){
      const f=q/edges;
      const part=start*(1-.38*clamp((-y-22)/85,0,1))+.089*Math.exp(-sq((y+19)/35));
      const a=part+(Math.PI*2-2*part)*f;
      const back=Math.sin(f*Math.PI),s=Math.sin(a),c=Math.cos(a);
      const turn=f*2*Math.PI+Math.sin(.013*y+f)*.054;
      const ripple=Math.cos(18*turn)+.45*Math.sin(10*turn);
      const wave=1.28*ripple+1.8*Math.sin(5*turn+.6*fall)
        +curl*(.56*Math.sin(3.5*turn+y*.041)+.6*Math.sin(7*turn+y*.018))*fall;
      const fringe=Math.exp(-sq(back*7));
      // 发根贴合颅骨，再沿耳后逐渐蓬松。额前过渡处的坐标和发色与头皮连续。
      const radius=w+wave*clamp((y+150)/66,0,1);
      const tip=flowing?36:style?11:16;
      const tuck=(fringe*tip+(2.3+curl*.4)*ripple+(6+curl*.33)*Math.cos(turn*4))*fall**5;
      const at=clamp((-y-2)/94,0,1);
      const cap=at*at*(3-2*at);
      const depthAt=depth(shape,c)*k*1000+26*s*s*Math.max(0,c)*clamp((level+high-12)/51,0,1);
      const volume=(3.6+.51*wave+2.65*back-8*clamp((c-.35)/.42,0,1))
        *clamp(style?(y+152)/42:(y+157)/23,0,1);
      const x=s*mix(radius,shape[1]*k*1000+volume,cap);
      const z=mix(shift+c*(extent+wave)-fringe*(5+22*fall**2),depthAt+c*volume,cap);
      const px=s*shape[4];
      const u=cx+px;
      const v=cy+Math.max(level,-high+6)+slope*px/eye;
      const root=clamp((c+.21)/.76,0,1)*clamp(style?(-y+8)/75:(-y-12)/48,0,1);
      const flow=9*f+.016*wave+.21*Math.sin(turn*2+.01*y)+.119*s*cap;
      const swing=clamp((y+157)/290,0,1.46);
      row.push([x*.001,(tuck-y)*.001,z*.001,20+flow,-.46*swing**2,null,[-u/1086,v/1448,root]]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.hair,false);
  // 内侧只有耳后到发尾的一段可见。
  surface(g,rows.slice(14).map(row=>row.slice().reverse()),hair[i],MAT.hair,false);
  if(style){
    const id=seatOf(i);
    if(id===0 || id===7){
      // 造型夹锚在鬓发曲面上，换发长或发量时依然贴合。
      const right=id===7,col=right?1:rows[0].length-2;
      const [x,y,z]=rows.find(row=>row[col][1]<.045)[col];
      const side=right?1:-1;
      g.at(x+side*.002,y,z+.002,side*.88,b=>{
        if(right){
          for(let k=0;k<5;k++){
            b.at(0,0,0,0,c=>c.oval(0,.006,0,.0041,.0058,.0028,'#ffe4e4',8,6,MAT.metal),0,k*Math.PI*.4);
          }
          b.oval(0,0,.002,.0039,.0039,.0032,'#feb064',9,6,MAT.metal);
        }else{
          for(const h of [0,.007]){
            b.rod([-.014,h+.003,0],[.014,h-.003,0],.00135,h?'#b7caff':'#e4efff',7,MAT.metal);
          }
        }
      },-.17);
    }
    return;
  }
  // 贴近面颊的几绺细发收向颌角，长度错开，避免挡住眼睛。
  for(const s of [-1,1]){
    const n=[s*.62,.02,.8];
    const strandAt=(idx,points,w,h)=>lock(g,strand(i,idx),points,w,h,n,.48);
    strandAt(0,[[s*38,100,72],[s*77,31,92],[s*103,-29,68],[s*73,-94,48]],1.46,1.06);
    strandAt(1,[[s*46,107,60],[s*99,27,76],[s*108,-99,70],[s*57,-127,39]],3.2,2.4);
    strandAt(2,[[s*56,104,48],[s*118,-8,49],[s*116,-95,39],[s*73,-132,17]],3.1,2.3);
  }
}

// 后发与颞部是连续曲面，上方顺着颅骨收拢，下方垂至耳后、下颌或肩背。
function cape(g,i){
  const n=50,rows=[];
  const ends=[.67,-.295];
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
      const radius=.068+.041*lift+wave;
      const x=side*radius*(1-.08*root);
      const z=back*(.087+.05*lift+wave)-.008-.016*t;
      const drop=t*t*Math.max(0,1-2.5*root)*.072;
      const h=height+drop;
      const hairline=[314+15*Math.sin(a*4.8+t)+4*ridge,847+t*181];
      const light=1.03+.12*ridge-.09*root-.13*t;
      row.push([x,h,z,u*8,-t*.78,null,[-hairline[0]/1086,hairline[1]/1448,light]]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.hair,false);
  surface(g,rows.map(row=>row.slice().reverse()),hair[i],MAT.hair,false);
}

function layers(g,i) {
  const cropped=i===6,spiky=i===2||i===10,swept=i===0||i===4||i===12;
  const put=(id,...args)=>lock(g,strand(i,id),...args);
  if(i===9){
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
        put(s,[[s*51,87,32],[s*(r-14),42,25],[s*89,2,21],
          [s*77,i===12?-17:-32,37]],4,2.7,n);
        put(s*2,[[s*39,92,55],[s*86,49,44],[s*84,12,54],
          [s*(spiky?88:77),-10,43]],2.8,1.6,n);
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
  for(const s of [-1,1]){
    const n=[s*.65,.02,.84];
    if(i===9){
      for(let j=0;j<3;j++){
        const y=-282-21*j;
        const z=j<2?149:-36;
        put(j,[[s*69,89,18-j*8],[s*103,75,58-j*11],
          [s*105,-91,64-j*14],[s*107+j*3,y,z]],
          17-j,10,n,.88);
      }
    }
    if(i!==7) {
      const size=i===9?12:i===5?4:7;
      put(s,[[s*41,91,64],[s*87,50,80],[s*79,-14,67],[s*88,-94,62]],size*.71,2.2,n,.42);
      put(s*2,[[s*51,79,41],[s*99,-10,37],[s*106,-65,46],[s*80,-101,56]],1.85,1.2,n,.55);
    }
    const drop=i===9?.036:i===1?.021:.012;
    const color=i===9?'#b69be7':i===1?'#8ce2c7':i===5?'#ed6679':'#edda8c';
    g.rod([s*.082,-.049,.012],[s*.083,-.049-drop,.015],.00135,gold,6,MAT.metal);
    g.oval(s*.083,-.049-drop,.015,.0042,.007,.0042,color,8,6,MAT.metal);
  }
}

// 马尾沿着束发位置抬起，再顺肩后滑落。束口附近几乎不动，只有发梢跟随转头。
// 垂发按连续截面放样。宽度、左右位置、厚度和前后位置沿发束缓慢变化。
function cascade(g,i,profile,side,span) {
  const rows=[],wide=span>3,steps=wide?34:29,edges=wide?32:18;
  const [cx,,,,,,top]=landmarks[i];
  const phase=i+side;
  const start=profile[0][0],end=profile[profile.length-1][0];
  for(let j=0;j<=steps;j++){
    const t=(1-Math.cos(Math.PI*j/steps))*.5;
    const [y,w,x,d,z]=section(profile,mix(start,end,t)),row=[];
    const curl=styleOf(i).wave*Math.sin(t*10+phase)*t;
    for(let q=0;q<=edges;q++){
      const f=q/edges,a=2*Math.PI*f;
      const twist=a+.27*Math.sin(t*6+phase)+.25*t;
      const ripple=Math.sin(7*twist)+.42*Math.cos(4*twist+phase)+.22*Math.sin(12*twist);
      const scale=1+.064*ripple+.037*Math.sin(3*twist);
      const tip=wide?13:9;
      const px=side*(x+curl*(wide?1.72:1.06))+Math.sin(a)*w*scale;
      const pz=z+Math.cos(a)*d*scale+curl*.72;
      const line=span*f+.28*Math.sin(t*4+phase)+.024*ripple;
      const swing=clamp((y+145)/303,.01,1.53);
      row.push([px*.001,(tip*ripple*t**5-y)*.001,pz*.001,
        20+line,-.46*swing*swing,null,[-cx/1086,(top+32)/1448,0]]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.hair,false);
}

function tail(g,i,style) {
  const id=seatOf(i),side=id===5?1:-1,l=style.length;
  const band=id===1?'#c2e8b9':id===10?'#3ecfe1':'#ffca80';
  g.oval(0,.119,-.091,.046,.041,.045,band,16,9,MAT.metal);
  const x=id===10?130:id===1?105:117;
  cascade(g,i,[[-172,.35,23,.41,-139],[-164,31,23,29,-139],[-147,47,28,47,-141],
    [-121,56,43,54,-151],[-77,62,73,58,-173],[-16,63,x-14,57,-184],
    [40,58,x+2,48,-191],[l*.54,51,x+7,39,-183],[l*.78,37,x-3,24,-168],
    [l*.93,22,x+5,14,-157],[l,.5,x+23,.5,-155]],side,5.3);
  // 发绳附近的短碎发和一束沿外缘弯曲的挑染。
  for(const s of [-1,1]){
    const dye=id===10 && s===1?()=>[.13,.62,.68]:strand(i,s);
    lock(g,dye,[[side*33,142,-133],[side*(x+85),134,-134+s*31],
      [side*(x+48),-l*.79,-198+s*49],[side*(x+20+s*7),-l+14,-147]],
      id===10?6:4,2.6,[side,0,s],.91);
  }
}

// 披发先沿耳后向下，再贴着肩部向前。最宽的截面在肩上，发尾逐渐收束。
function drape(g,i,style) {
  const id=seatOf(i);
  for(const s of [-1,1]) {
    if(s!==(id===3||id===9?-1:1) && id!==4)continue;
    const l=style.length+11*s,w=style.wave;
    cascade(g,i,[[-73,5,68,9,-9],[-37,13,78,22,-2],[19,20,94,26,9],
      [74,23,101,30,14],[115,25,109,31,33],[150,25,116,26,67],
      [185,31,113,25,93],[l*.78,26,97,21,112],[l*.91,15,91+w,13,123],
      [l,.34,101+w,.4,126]],s,2.52);
  }
}

function studioHair(g,i) {
  const style=styleOf(i),id=seatOf(i);
  if(style.cut==='tail')tail(g,i,style);
  if(style.cut==='flow')drape(g,i,style);
  const short=style.cut==='bob';
  for(const s of [-1,1]){
    const n=[s*.6,.04,.82];
    const loose=(j,knots,w,r)=>lock(g,strand(i,j),knots,w,r,n,.47);
    const curl=style.wave,tip=short?style.length:96+16*s;
    loose(1,[[s*38,103,71],[s*81,38,89],[s*99,-21,77],[s*(76+3*s),-89,52]],1.55,1.14);
    loose(2,[[s*46,105,62],[s*91,43,79],[s*(99+curl),-69,70],[s*(72+curl),-tip+14,33]],3.35,2.1);
    if(short){
      loose(3,[[s*57,94,26],[s*115,39,49],[s*(121+curl),-tip*.78,18],
        [s*(88+curl),-tip+18,11]],1.37,.95);
    }
    const x=s*.081,y=-.052,z=.011;
    const drop=style.sweet?.006:id===2?.023:.031;
    const metal=style.sweet||id===4||id===9?'#e7e3ef':'#dca965';
    g.rod([x,y,z],[x,y-drop,z+.002],.00116,metal,6,MAT.metal);
    g.oval(x,y-drop,z+.003,.0043,style.sweet?.0044:.007,.0035,style.gem,9,6,MAT.metal);
  }
}

function grooming(g,i) {
  for(const s of [-1,1])ear(g,i,s);
  if(styleOf(i))studioHair(g,i);
  else {
    layers(g,i);
    if(petite(i))longHair(g,i);
  }
}

function optical(g,i){
  const slim=!!styleOf(i);
  const frame=slim?'#70627b':i===4?'#263048':'#ae8153',r=slim?.00096:i===4?.00148:.00114;
  g.rod([-.009,.003,.111],[.009,.003,.111],r,frame,7,MAT.metal);
  for(const s of [-1,1]){
    const point=a=>{
      const shape=t=>i===4||slim?Math.sign(t)*Math.abs(t)**(slim?.79:.71):t;
      const x=.037+.029*shape(Math.sin(a));
      return [s*x,(slim?.018:.022)*shape(Math.cos(a))-.002,(slim?.111:.114)-.18*x];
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
  if(seatOf(i)===4 || i===9)optical(g,i);
  if(seatOf(i)===11)headset(g);
}
