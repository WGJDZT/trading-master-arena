/* 图集为原创虚构成年员工。参数依次是眼间中点、半瞳距、鼻底、唇线、颏底、
   发顶和两眼倾角校正。只在建模时使用，运行中不加载外部服务。 */
import {styles,styleOf,seatOf,tileOf} from './office-styles.js';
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
  '#e7bcad','#cda08b','#e3b6a5','#cd9d89','#d5a791','#d9ae99',...['#e1ad9d','#e6b194','#efbaaf','#efc4b3','#ecd1bc','#c98769',
    '#e8b7a5','#f4c6b7','#e0ae8c','#dcb7bd','#ce8766','#ebbdc9','#e0b1a0','#e0ac91','#dfbbaa','#c7886a']];
export const petite=i=>styleOf(i)?seatOf(i)<12:[1,5,7,9].includes(i);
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
    const radius=(f===1 && (lo[0]>=0 || hi[0]<-110));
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
  const open=Math.max(0,1-sq(x/(style?style.mouth*.953:27))),chin=clamp((y-m)/(b-m),0,1);
  const jaw=lower?-.007*open*(1-.74*chin)-.0047*chin*Math.exp(-sq(x/55)):0;
  const brow=.0046*bump((a-eye)/29,(y+24)/11);
  return [blink,jaw,smile,brow];
}

// 正面和后脑使用同一个截面，耳侧保持连续，避免转头时头皮从鬓角露出。
function depth(section,cos) {
  const [,,fore,back,,side]=section;
  return side+cos*(cos>0?fore-side:back+side);
}

// 颧弓到下颌使用角色自己的横截面，纵深独立用毫米标定。
// 同一圈前接面部、后接颅骨和下颌底，侧看时下巴向颈部倾斜。
function volume(style,high,n,m,b){
  const [temple,cheek,lower,angle,chinBase,tip]=style.profile;
  const scale=style.width/temple,crown=style.crown/scale;
  const adult=style.width>81 && !style.sweet;
  const jaw=adult?1.011:1;
  const brow=adult?1.03:1;
  const cap=style.cut==='crop'?3:0;
  const shape=[
    [-high-6,.13,-9,9.3,.13,-9.1],[-high*.978,crown*.29,30,51,29,-10],
    [-high*.915,crown*.493,57,77,48,-10],[-high*.817,crown*.691,79,97,67,-11],
    [-high*.695,crown*.835,94,113,81,-11],[-high*.587,crown*.946,102,125,95,-11],
    [-high*.45,crown,104+cap,129,102,-12],
    [-high*.32,(crown+temple)*.523,102,128,100,-12],
    [-high*.205,temple+8,98,125,temple+7,-12],
    [-14,temple+3,94,119,temple+2,-11],[0,temple,91,114,temple,-10],
    [23,cheek,93.7,105,cheek*.96,-5],[n,lower,95,77,lower*.92,8],
    [m,angle*jaw,94,42,angle*.91,23],[b-24,chinBase*jaw,91,-1,chinBase*.87,42],
    [b-9,tip*jaw,88,-39,tip*.82,64],[b-3,tip*(adult?.667:.592),84,-54,tip*.43,71],
    [b+1,.08,70.18,-70.03,.08,70.1]
  ];
  for(const row of shape){
    row[2]=row[2]*(row[2]>0?brow:1)/scale;
    row[3]/=scale;
    row[5]/=scale;
  }
  return shape;
}

// 鼻根到鼻小柱按连续中线雕出，鼻翼、鼻下沟、眼窝、上眼睑和颏唇沟独立落点。
function sculpt(style,x,y,eye,n,m,b) {
  const a=Math.abs(x),t=style.nose/20,bridge=style.profile[6],soft=style.sweet;
  const ridge=(6.7*bump(x/15,(y-4)/24)+12.4*bump(x/(11*t),(y-.54*n)/(.34*n))
      +14.9*bump(x/(11*t),(y-n+11)/10.8)+4.1*bump(x/(6*t),(y-n+4)/5.5))*bridge;
  const wing=6.25*bump((a-13.6*t)/(7.3*t),(y-n+6)/7.2)
    -1.9*bump((a-9*t)/3.8,(y-n+2.6)/2.3)-1.55*bump(x/15,(y-n-2)/4.1);
  const socket=(soft?4.2:5.2)*bump((a-eye+3)/27,(y+21)/12)-7.64*bump((a-eye)/26,(y+1)/14.9);
  const lid=5.84*bump((a-eye)/15.7,(y+.6)/10.1)+.93*bump((a-eye)/18,(y-9)/3.65);
  const cheek=(soft?6.68:5.18)*bump((a-eye-9)/26,(y-27)/23);
  const lip=style.mouth/28,u=x/lip;
  const cupid=2.71*bump((a-4.5)/3.5,(y-m+9)/6.7);
  const muzzle=2.5*bump(u/29,(y-m)/22)+4.63*bump(u/20,(y-m+4)/4.95)
    +4.49*bump(u/19,(y-m-5.1)/5.1)-1.5*bump(u/21,(y-m)/1.85);
  const chin=-2.23*bump(u/20,(y-m-16)/5.6)+5.2*bump(x/24,(y-b+16)/11);
  return (ridge+wing+socket+lid+cheek+cupid+muzzle+chin)*.001;
}

function crownScale(i,high){
  const style=styleOf(i);
  return style?style.skull*style.profile[0]/(high*style.width):1;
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
  const style=styleOf(i),topScale=crownScale(i,high);
  const k=style?.width ? .001*style.width/temple : (petite(i)?.000933:.000946)*(39/eye)**.46;
  const vertical=style?.height ? .001*style.height/b : k;
  const crown=style?.crown??[119,104,113,116,110,103,106,115,117,115,118,119,111][i];
  // 依次是眼高以下距离、半宽、前深、后深、正面安全取样半径、最大宽度处的前后位置。
  const sections=style?volume(style,high,n,m,b):[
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
  const samples=sections.map(a=>a[0]);
  samples.push(-high+8,-high+21,-77,-57,-37,-22,-10,-7,-4,4,7,10,15,31,38,n-13,n-9,n-6,
    n-3,n+3,n+7,m-9,m-6,m-3,m+3,m+6,m+10,m+16,b-18,b-13,b-6,b-1);
  if(style)samples.push(-19,-12,-5,-2,2,5,12,19,n-17,n-2,n+1,m-2,m+2,m+13,b-4);
  const rows=Array.from(new Set(samples)).sort((a,b)=>a-b);
  const seam=rows.indexOf(m);
  rows.splice(seam,0,m);
  const face=[],mouth=[[],[]],angles=[];
  // 五官正面需要更密的采样。后脑、鬓角都用更少的截面，远景仍然对准鼻梁中心。
  const across=style?32:24;
  for(let j=-across;j<=across;j++){
    const t=j/across;
    angles.push(Math.PI*.5*t*(.848+.152*t*t));
  }
  for(let j=1;j<16;j++)angles.push(Math.PI*(.5+j/16));
  for(let row=0;row<rows.length;row++) {
    const y=rows[row],shape=section(sections,y),w=shape[1],width=shape[4];
    const line=[],bottom=row>seam;
    const chinFade=clamp((b+1-y)/10,0,1);
    for(const angle of angles){
      const sin=Math.sin(angle),cos=Math.cos(angle),r=Math.abs(sin);
      // 眼鼻区域采用正投影。分别对准鼻中线和唇峰，嘴角按左右两条曲线开合。
      const extent=1.023*w;
      const px=style?sin*(y<0?width:w):y< -16?sin*width:sin*extent*(1-clamp(1-width/extent,0,.247)*r**3);
      const a=Math.abs(px),side=1-Math.abs(cos),under=clamp((y-42)/100,0,1);
      let arc=i===7?1.6-4.6*sq(Math.min(1,a/28)):i===8?-.95:0;
      if(style){
        const rim=px<0?style.left-slope*style.mouth/eye:style.right+slope*style.mouth/eye;
        arc=-rim*sq(Math.min(1,a/style.mouth))*Math.exp(-sq(Math.max(0,a-style.mouth)/14));
      }
      const v=y+(cos>0?arc*bump(style?0:a/46,(y-m)/13):0);
      const contour=cos>0?.026*sq(sin)*cos*(1-.9*under)*clamp((y+high-12)/51,0,1):0;
      const ridge=cos>0?(style?sculpt(style,px,y,eye,n,m,b):relief(px,y,eye,n,m,b,projection))*Math.min(1,cos*3):0;
      const z=depth(shape,cos)*k+(contour+ridge)*chinFade;
      const relax=cos>0 && i===7?.00123*bump((a-28)/17,(y-m)/20):0;
      const h=-v*(v<0?k*topScale:vertical)-relax,x=sin*w*k;
      const underChin=1-chinFade;
      const sideFade=style?clamp((.51-cos)*2.9,0,1)*clamp((y+(style.cut==='crop'?12:-6))/21,0,1):0;
      const behind=Math.max(.665*sideFade,underChin*underChin,clamp(-cos*2.4,0,1)*clamp((y+8)/20,0,1));
      // 外眼角保留原始位置，过了颧骨才将鬓角与下颌交界处的发丝收回。
      const edge=clamp((y-9)/21,0,1);
      const limit=style?Math.max(43,eye+9):45;
      const outer=Math.max(0,a-limit);
      const taper=style?17:14;
      const faceU=px-Math.sign(px)*edge*(outer-taper*Math.tanh(outer/taper));
      const offset=style?mix(style.dx*clamp(y/n,0,1),style.lipX,clamp((y-n)/(m-n),0,1)):0;
      const u=cx+faceU+offset*(1-r**4);
      const tv=cy+clamp(v,-high+6,b-3)+slope*px/eye-.21*r**5*Math.max(0,y-43);
      const tint=1-.127*side-.133*under*side-.115*behind;
      const f=cos>0?expression(i,px,y,eye,m,b,bottom):[0,0,0,0];
      if(y>m){
        // 下颌围绕耳下转动。下巴底面和正面一起运动，避免低头说话时被拉成尖角。
        const hinge=clamp((z+.004)/.090,0,1);
        const tip=clamp((y-m)/(b-m),0,1);
        f[1]=mix(f[1],-.0057*hinge,tip*tip);
      }
      if(y===m && cos>0 && a<(style?style.mouth+4:31)) {
        mouth[bottom?1:0].push([x,h,z+.00006,px/(style?.mouth||28),bottom?1:0,f,[-1,0,0]]);
      }
      // 背面取样权重独立于正面坐标，低角度观察不会跨过唇线。
      line.push([x,h,z,u/1086,tv/1448,f,[tint,-1-behind,cos]]);
    }
    face.push(line);
  }
  surface(g,face.slice(0,seam+1),'#ffffff',MAT.portrait);
  surface(g,face.slice(seam+1),'#ffffff',MAT.portrait);
  surface(g,mouth,'#572328',MAT.solid,false);
  if(i===7 || ['flow','bob'].includes(style?.cut))bobCut(g,i,sections,k,high);
  else scalp(g,i,sections,k,high);
}

// 复用本人颊侧的一小块干净肤纹，手部不需要额外的贴图。
export function skinUV(i,x,y) {
  const [cx,cy]=landmarks[i];
  return [(cx+41+10*x)/1086,(cy+23+29*y)/1448];
}

function ear(g,i,s) {
  const rows=[];
  const style=styleOf(i);
  const base=style ? style.width*.001-.001 : petite(i)?.080:i===6?.086:.083;
  if(style){
    // 从耳甲腔向耳轮逐圈放样，再绕回耳后。侧面可见弧形的对耳轮和前方的耳屏。
    const layers=[[.02,7,.64],[.18,7.4,.68],[.33,9.4,.81],[.46,11,.92],
      [.54,10.5,.9],[.66,8.5,.73],[.72,9,.77],[.8,12.5,.98],[.89,13.5,1],
      [.97,12,.94],[1,8,.83],[.91,3,.74],[.68,-3,.68],[.04,-8,.63]];
    for(const [r,depth,shade] of layers){
      const ring=[];
      for(let k=0;k<24;k++){
        const a=s*k*Math.PI/12,h=r*Math.cos(a),f=r*Math.sin(a);
        const lobe=clamp((-h-.24)*1.66,0,1);
        const canal=bump((f-.21)/.28,(h+.09)/.24);
        const tragus=bump((f-.46)/.22,(h+.14)/.27);
        const branch=bump((f+.1-.51*h)/.14,(h-.34)/.26);
        const fold=bump((f+.45-.34*h)/.13,(h-.14)/.43);
        const ridge=branch+fold+.73*tragus;
        const near=depth>5?1:0;
        const height=mix(depth+(ridge*2.7-canal*2.4)*near,8.7,lobe*lobe);
        const x=base+(height-5.1*f+2.7*h-2.6)*.001;
        const y=-.021+.029*h;
        const z=.0015+(.0165+.0028*h)*f-.0058*h+.003*lobe;
        const shade0=mix(shade+.1*ridge-.23*canal,.94,lobe)*(.97+.044*h);
        ring.push([s*x,y,z,...skinUV(i,f,.41-.39*h),null,[1.06*shade0,.96*shade0,.937*shade0]]);
      }
      rows.push(ring);
    }
    surface(g,rows,skins[i],MAT.portrait);
    return;
  }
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
      const fold=.0034*rim-.0063*bowl+.0033*ridge;
      row.push([s*(x+r*(v-.47*c)+fold),y,z+r*(1.53*c-.38*v),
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
      x=cx+10*bias-49*t+12*s;
      y=top+12+27*t+9*s;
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
  if(style)return;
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
  const side=1,l=style.length;
  coil(g,i,0,117,-98,49,43,49,2.7);
  g.cylinder(0,.131,-.107,.049,.041,.017,brass,24,MAT.metal);
  const x=117;
  cascade(g,i,[[-172,.35,23,.41,-139],[-164,31,23,29,-139],[-147,47,28,47,-141],
    [-121,56,43,54,-151],[-77,62,73,58,-173],[-16,63,x-14,57,-184],
    [40,58,x+2,48,-191],[l*.54,51,x+7,39,-183],[l*.78,37,x-3,24,-168],
    [l*.93,22,x+5,14,-157],[l,.5,x+23,.5,-155]],side,5.3);
  // 发绳附近的短碎发和一束沿外缘弯曲的挑染。
  for(const s of [-1,1]){
    const dye=s===1?()=>[.61,.07,.08]:strand(i,s);
    lock(g,dye,[[side*33,142,-133],[side*(x+85),134,-134+s*31],
      [side*(x+48),-l*.79,-198+s*49],[side*(x+20+s*7),-l+14,-147]],
      5,2.6,[side,0,s],.91);
  }
}

// 披发先沿耳后向下，再贴着肩部向前。最宽的截面在肩上，发尾逐渐收束。
function drape(g,i,style) {
  const id=seatOf(i);
  for(const s of [-1,1]) {
    if(id===12 || s!==(id===3||id===2?-1:1))continue;
    const l=style.length+11*s,w=style.wave;
    cascade(g,i,[[-73,5,68,9,-9],[-37,13,78,22,-2],[19,20,94,26,9],
      [74,23,101,30,14],[115,25,109,31,33],[150,25,116,26,67],
      [185,31,113,25,93],[l*.78,26,97,21,112],[l*.91,15,91+w,13,123],
      [l,.34,101+w,.4,126]],s,2.52);
  }
}

// 盘发按缠绕方向旋转横截面，发丝和高光沿着同一股头发走。
function coil(g,i,x,y,z,rx,ry,rz,twist) {
  const rows=[],[cx,,,,,,top]=landmarks[i];
  for(let j=0;j<=16;j++){
    const t=j/16,b=Math.PI*t,s=Math.sin(b),row=[];
    for(let q=0;q<=26;q++){
      const a=2*Math.PI*q/26,phase=a+twist*(t-.5);
      const r=s*(1+.042*Math.cos(7*phase)+.03*Math.cos(13*phase));
      const u=4*q/26+twist*t*.61+.091*Math.sin(a*2+3*t)+.041*Math.sin(6*phase);
      row.push([.001*(x+rx*r*Math.sin(a)),.001*(y+ry*Math.cos(b)+3*s*Math.sin(4*phase)),
        .001*(z+rz*r*Math.cos(a)),20+u,.12+.24*t,null,[-cx/1086,(top+20)/1448,0]]);
    }
    rows.push(row);
  }
  surface(g,rows,hair[i],MAT.hair,false);
}

// 三束发辫交替压在彼此的前后，由耳根经过肩峰向前垂下。
function plait(g,i,side) {
  const id=tileOf(i),thick=id===6;
  const [cx,,,,,,top]=landmarks[i];
  const contour=[[-41,7,68,7,-33],[16,14,76,13,-25],[73,17,88,14,-12],
    [128,16,101,12,35],[181,15,110,12,93],[224,14,116,11,134],
    [256,12,110,10,152],[283,8,101,7,162]];
  const size=thick?.95:.742;
  for(let l=0;l<3;l++){
    const rows=[];
    for(let j=0;j<=48;j++){
      const t=j/48,a=l*2*Math.PI/3+t*Math.PI*(thick?5.1:6.3);
      const [y,w,x,d,z]=section(contour,mix(-41,283,t));
      const row=[];
      for(let q=0;q<=9;q++){
        const f=q/9,r=f*Math.PI*2;
        const px=side*(x+w*size*1.01*Math.sin(a))+w*size*Math.sin(r);
        const pz=z+d*size*(.78*Math.sin(a*2)+1.17*Math.cos(r));
        row.push([px*.001,-y*.001,pz*.001,20+f*1.18+.2*Math.cos(a),-.6*t*t,
          null,[-cx/1086,(top+32)/1448,0]]);
      }
      rows.push(row);
    }
    surface(g,rows,hair[i],MAT.hair,false);
  }
  const x=side*.101;
  g.oval(x,-.278,.162,.018,.013,.014,thick?'#cca452':'#89b48c',14,8,MAT.metal);
  for(const s of [-1,1]){
    lock(g,strand(i,s),[[side*100,-279,162],[side*98+7*s,-292,168],
      [side*99+14*s,-316,172],[side*84+8*s,-336+s*7,167]],10,7,[0,0,1],.64);
  }
}

const brass='#e8bc74',pearl='#ffebd0',silver='#becce6';
function blossom(g,x,y,z,k,petal) {
  for(let j=0;j<5;j++){
    g.at(x,y,z,0,b=>b.oval(0,.008*k,0,.0059*k,.0089*k,.004*k,petal,8,5,MAT.metal),
      0,Math.PI*j*.4);
  }
  g.oval(x,y,z+.003*k,.005*k,.005*k,.004*k,brass,9,6,MAT.metal);
}

// 中心束环、簪子、钗翼。簪子穿入发髻，垂饰连接固定在外端。
function crown(g,i,y,z,royal) {
  const color=royal?brass:'#cab58f',gem=styleOf(i).gem;
  g.cylinder(0,y-.013,z,.046,.042,.016,royal?'#48362b':'#235458',22,MAT.metal);
  for(const k of [-1,1]){
    g.cylinder(0,y-.013+.009*k,z,.047,.047,.003,color,22,MAT.metal);
  }
  g.rod([-.085,y-.011,z],[.081,y+.02,z],.0026,color,8,MAT.metal);
  g.oval(.08,y+.02,z,.007,.007,.007,gem,9,6,MAT.metal);
  if(royal){
    for(let j=-3;j<=3;j++){
      const height=y+.044-.009*Math.abs(j);
      const base=[.009*j,y-.016,z+.049],tip=[j*.015,height,z+.043-.0015*j*j];
      g.rod(base,tip,.0026,color,6,MAT.metal);
      if(j)g.rod(tip,[.008*j,y+.011,z+.05],.00168,color,6,MAT.metal);
      g.oval(...tip,.0034,.005,.0034,pearl,6,5,MAT.metal);
    }
    g.oval(0,y+.012,z+.053,.009,.017,.006,brass,10,6,MAT.metal);
    g.oval(0,y+.012,z+.056,.0059,.011,.004,'#208883',9,6,MAT.metal);
  }else{
    for(let j=0;j<3;j++){
      const x=.059+.009*j,h=y+.016+.002*j,end=h-.039-.008*j;
      g.rod([x,h,z],[x,end,z],.00076,color,5,MAT.metal);
      g.oval(x,end,z,.003,.006,.003,gem,7,5,MAT.metal);
    }
  }
}

function phoenix(g) {
  g.at(.093,.066,.069,.45,b=>{
    for(let j=0;j<5;j++){
      const t=j/4;
      b.at(0,0,0,0,c=>{
        c.oval(0,.032,0,.0055,.031-.008*t,.003,brass,8,8,MAT.metal);
        c.rod([0,0,0],[0,.069-.012*t,0],.0017,pearl,6,MAT.metal);
        c.oval(0,.065-.012*t,0,.0027,.006,.0027,'#d2582d',7,6,MAT.metal);
      },-.27,-.33-t*1.15);
    }
    for(let j=0;j<3;j++){
      const x=.015+j*.014,y=.012+j*.005,h=.058+.023*j;
      b.rod([x,y,0],[x,-h,0],.00094,brass,6,MAT.metal);
      b.oval(x,-h,0,.0036,.008,.0036,'#cf3042',8,6,MAT.metal);
    }
    blossom(b,0,0,.008,1.12,'#ba293a');
  });
}

// 短发以鬓角、顶区分缝和枕骨为三组支点。刘海的方向与原来的分缝一致。
function cropped(g,i,style) {
  const id=tileOf(i),wild=id===10||id===15,suit=id===13;
  const h=style.skull,w=style.width,side=id===15?1:-1;
  const put=(j,p,r,d,n)=>lock(g,strand(i,j),p,r,d,n);
  // 后脑薄层的末端向颈后收，避免两侧的发束悬空。
  for(let j=0;j<15;j++){
    const u=(j-7)/7,a=1.53*u,c=Math.cos(a),s=Math.sin(a);
    const jitter=Math.sin(j*2.741+id*.73),turn=a+side*.26;
    const x=95+(wild?8:5)*jitter;
    const end=(suit?44:66)+jitter*8;
    put(j,[[29*Math.sin(turn),h-30,6-39*Math.cos(turn)],
      [Math.sin(turn)*113,h-4+10*jitter,-116*Math.cos(turn)-24],
      [x*s,43+jitter*20,-c*137-20],[s*(w-8+2*jitter),-end*(.31+.69*c),-68*c-18]],
      19+jitter*4,6.8,[s,.1,-c]);
  }
  for(const k of [-1,1]){
    const n=[k*.77,.17,.68];
    for(let j=0;j<5;j++){
      const wave=Math.sin(j*2.35+id*.6);
      const y=101-17*j+wave*4;
      const reach=wild?103-2*j:suit?83-j:96-2*j;
      put(j+k,[[k*34,y-14,55],[k*(w+3),y+6,53],[k*(w+(wild?23:18)),y-17,3],
        [k*(reach+wave*6),y-(wild?16:37)+9*wave,-36-7*j]],16-j,7,n);
    }
    put(k,[[k*52,91,37],[k*(w+17),58,26],[k*(w+5),10,13],
      [k*(w-7),-24,29]],7.6,3.9,n);
    if(!suit)for(let j=0;j<3;j++){
      put(k+j,[[k*46,92,60],[k*(w+13),57-j*9,51],[k*(w+9),4-j*7,33],
        [k*(w+1-j*4),-21-j*9,20+6*j]],5.9-j,2.2,n);
    }
  }
  const n=[0,.13,1];
  // 分缝处的弧线向同一侧梳开，鬓角短束向外翻。
  for(let j=0;j<8;j++){
    const u=j/7,k=side*(38+56*u),f=wild?8:4;
    const start=14+u*49,end=h-51+f*Math.sin(j*2.7)-u*35;
    put(j+11,[[-side*11,h-41,start],[side*(13+8*u),h+16-21*u,start+12],
      [side*(59+28*u),h-14-46*u,start+13],[k,end,21-25*u]],14,5.3,n);
  }
  if(wild || id===0){
    const streak=id===10?[.07,.4,.46]:id===0?[.23,.26,.47]:[.31,.16,.11];
    for(let j=0;j<2;j++){
      lock(g,()=>streak,[[2,98,76],[-38,88-j*8,116],[-92,45-j*7,85],
        [-98,53-j*8,29-j*5]],j?.89:1.81,1.07,n);
    }
  }
  if(id===0){
    g.at(.086,.057,.038,.83,b=>{
      for(const h of [0,.009]){
        b.rod([-.021,h+.005,0],[.021,h-.005,0],.00148,silver,6,MAT.metal);
      }
      for(let j=0;j<4;j++){
        b.at(.009,.004,.004,0,c=>c.oval(0,.006,0,.0026,.0066,.002,silver,7,5,MAT.metal),0,j*Math.PI*.5);
      }
    });
  }
}

function studioHair(g,i) {
  const style=styleOf(i),id=tileOf(i);
  const {cut,gem}=style,flow=cut==='flow';
  if(cut==='crop')cropped(g,i,style);
  if(cut==='tail')tail(g,i,style);
  if(flow)drape(g,i,style);
  if(id===12 || id===4){
    const y=id===4?131:150;
    coil(g,i,0,y,-58,51,id===4?52:48,53,1.95);
    crown(g,i,y*.001,-.058,id===12);
  }
  if(id===2){
    coil(g,i,32,94,-78,71,66,64,2.1);
    phoenix(g);
    for(let j=0;j<4;j++){
      const dye=j%2 ? [.51,.085,.092] : [.299,.049,.073];
      lock(g,()=>dye,[[14,110,69],[-71,106-j*3,108],
        [-99,4-j*5,74],[-117,3-j*10,20]],j+1,1.8,[-.45,.2,1]);
    }
  }
  if(id===6)coil(g,i,-24,24,-105,69,67,52,-2.8);
  if(id===3 || id===8 || id===9 || id===14){
    const s=id===9?-1:1;
    g.at(s*.101,.057,.063,s*.63,b=>{
      if(id===3 || id===14){
        for(let j=-2;j<=2;j++){
          b.at(0,0,0,0,c=>c.oval(0,.018,0,.0048,.019,.003,
            j%2?silver:gem,8,6,MAT.metal),-.52,-.67+j*.37);
        }
      }else if(id===9){
        blossom(b,.002,0,0,1.2,gem);
        for(let j=0;j<5;j++){
          const y=-.016-j*.017;
          b.rod([-.009,y+.017,0],[-.009,y,0],.0009,silver,5,MAT.metal);
          b.oval(-.009,y,0,.0026,.004,.0026,pearl,7,6,MAT.metal);
        }
      }else blossom(b,.002,0,0,1.17,brass);
    });
  }
  for(const s of [-1,1]){
    if(id===1 || (id===6 && s===-1))plait(g,i,s);
    if(id===7){
      coil(g,i,s*85,88,-48,54,51,56,s*2.73);
      g.at(s*.111,.069,-.002,s*.49,b=>{
        blossom(b,0,0,0,1.41,'#ffbdbf');
        blossom(b,s*.018,-.014,.005,.82,pearl);
        blossom(b,-s*.014,.017,.006,.69,'#ffdfd1');
        for(let j=0;j<2;j++){
          const x=j*s*.009,h=.063+.021*j;
          b.rod([x,0,0],[x,-h,0],.00107,brass,5,MAT.metal);
          b.oval(x,-h,0,.0036,.0053,.0036,pearl,8,6,MAT.metal);
        }
      });
      lock(g,()=>[.83,.268,.362],[[s*108,75,-30],[s*173,38,-61],
        [s*117,-36,-38],[s*134,-86,-71]],7,2,[s*.32,.1,1],.38);
    }
    if(id===11){
      coil(g,i,s*86,92,-58,46,55,49,s*1.8);
      cascade(g,i,[[-121,13,84,12,-63],[-98,41,105,42,-74],
        [-45,43,131,44,-95],[14,37,145,43,-103],[80,29,151,36,-93],
        [163,30,145,33,-91],[250,26,136,26,-99],[313,.4,153,.6,-114]],s,3.48);
    }
    if(cut==='crop')continue;
    const n=[s*.6,.04,.82];
    const loose=(j,knots,w,r)=>{
      const paint=id===8?((side,t,light)=>[.639*light,.307*light,.2*light]):strand(i,j);
      lock(g,paint,knots,w,r,n,.47);
    };
    const curl=style.wave,tip=cut==='bob'?style.length:96+16*s;
    if(!flow){
      loose(0,[[s*32,88,59],[s*83,112,51],[s*113,42,-7],[s*52,13,-102]],17,7);
      const w=style.width;
      if(id!==7)loose(1,[[s*57,64,40],[s*(w+8),44,36],[s*(w+4),12,32],[s*(w-5),-5,27]],6,2.7);
      loose(2,[[s*36,65,-61],[s*95,71,-96],[s*91,-12,-92],[s*36,-64,-54]],22,8);
    }
    if(flow || id===8){
      for(let j=0;j<5;j++){
        const wave=Math.sin(j*2.5+i);
        const x=style.crown+5+j*1.34+curl*.53;
        loose(j,[[s*42,105,47-j*13],[s*x,104+13*wave,86-j*17],
          [s*(x-5),-30+17*wave,69-j*29],[s*(x-17+wave*8),-tip+(id===8?23:0)-j*3,13-j*24]],10-j,5);
      }
    }
    if(id!==11){
      const lift=id===7?9:0;
      loose(1,[[s*42,85,65],[s*82,48,72],[s*(86+lift),-21,57],[s*(77+lift),-63+lift,40]],1.17,.92);
      loose(2,[[s*49,96,57],[s*81,38,72],[s*(88+curl),-54,58],[s*(70+curl),-tip+14,39]],flow?5.1:2.47,2.1);
    }
    if(id>=12)continue;
    const x=s*(style.width+1)*.001,y=-.045,z=.011;
    const drop=style.sweet?.011:id===2?.038:.031;
    const metal=style.sweet||id===4||id===9?silver:brass;
    g.rod([x,y,z],[x,y-drop,z+.002],.00118,metal,6,MAT.metal);
    g.oval(x,y-drop,z+.003,.0046,style.sweet?.0057:.008,.0037,gem,9,6,MAT.metal);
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
    const at=a=>[s*.108*Math.cos(a),.15*Math.sin(a)-.007,-.011];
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
