/* 图集为原创虚构成年员工。参数依次是眼间中点、半瞳距、鼻底、唇线、颏底、
   发顶和两眼倾角校正。只在建模时使用，运行中不加载外部服务。 */
import {MAT} from './office-model.js';
import {surface,loft} from './office-surface.js';
import {clamp,mix} from './office-floor.js';

const landmarks=[
  [137,173,37,228,261,316,4,-1],
  [409.5,174.5,37.5,230,262,312,10,-0.5],
  [678.5,169.5,38.5,224,258,313,5,-0.6],
  [952,160.5,39,217,250,309,6,-1.8],
  [138.5,523.5,37.5,582,614,668,369,-0.5],
  [409.5,536,37.5,593,624,675,365,-0.5],
  [681,528,38,581,616,675,368,-0.5],
  [955,532,37,585,617,668,373,-0.4],
  [139,889,37,945,978,1038,732,-0.5],
  [409,898.5,39,953,987,1036,728,-0.5],
  [681,896.5,37.5,951,984,1037,726,0],
  [957,893,38,948,981,1033,729,0],
  [141,1261,38,1317,1349,1409,1089,-0.5]
];
export const skins=['#d8ac98','#e2b7a7','#d8aa96','#cba18d','#daaa94','#dfb1a1','#dfb09a',
  '#e7bcad','#cda08b','#e3b6a5','#cd9d89','#d5a791','#d9ae99'];
export const petite=i=>[1,5,7,9].includes(i);
const hair=['#161519','#161419','#1c1919','#15151a','#19171a','#19171b','#191719',
  '#281d19','#181616','#291f20','#271f1e','#151518','#1b191b'];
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
  const smile=(.009*bump((a-28)/14,(y-lip)/20)+.002*bump((a-48)/18,(y-32)/21));
  const open=Math.max(0,1-sq(x/30)),chin=clamp((y-lip)/23,0,1);
  const jaw=lower?-.0108*open*(1-.52*chin)-.0052*chin*Math.exp(-sq(x/47))*(1-open):0;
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
      const y=mix(-high+4,end,t);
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
  const narrow=petite(i),jaw=narrow?.91:i===6?1.06:1;
  const k=(narrow?.000898:.000932)*(38/eye)**.44;
  const crown=[102,104,111,111,108,96,105,110,103,104,109,101,108][i];
  // y / 半宽 / 正面深度 / 后侧深度 / 正面贴图取样宽度。
  const sections=[
    [-high+4,3,-8,12,2],[-high+9,32,34,56,21],[-high+19,55,64,84,40],
    [-high+35,78,89,109,61],[-high+54,crown*.89,103,125,78],
    [-88,crown*.98,110,132,89],[-68,crown,111,135,96],
    [-48,(crown+96)/2,108,134,94],[-28,96,104,129,92],[-16,92,101,125,89],
    [0,89,99,121,86],[21,87,99,115,84],[41,84,100,101,81],
    [n,81*jaw,101,87,78*jaw],[m-12,77*jaw,103,70,74*jaw],
    [m,74*jaw,103,55,70*jaw],[m+14,70*jaw,100,35,66*jaw],
    [b-24,61*jaw,100,5,59*jaw],[b-14,49*jaw,98,-30,46*jaw],
    [b-6,35*jaw,93,-47,32*jaw],[b-2,22*jaw,88,-58,20*jaw],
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
      const px=sin*width;
      const side=1-Math.abs(cos),under=clamp((y-42)/100,0,1);
      const z=(front-back)*.5+cos*(front+back)*.5;
      const x=sin*w*k;
      // 面部比标准椭球更平，腮部以后自然收向耳侧。
      const contour=cos>0 && y>-high+12?.014*sq(sin)*cos*(1-under*.67):0;
      const ridge=cos>0?relief(px,y,eye,n,m,narrow?.85:1)*Math.min(1,cos*3):0;
      const depth=z*k+contour+ridge;
      const h=-y*k;
      const rear=cos<-.02 && y>30;
      const u=rear?cx+px*.46:cx+px,v=rear?chin+9+.08*px:cy+clamp(y,-high+7,b-3)+slope*px/eye;
      const tint=1-.085*side-.25*under*side;
      const f=cos>0?expression(px,y,eye,m,bottom):[0,0,0,0];
      // 唇线分成上下两圈，开口时两圈间的暗面随下颌运动。
      if(y===m && Math.abs(px)<34) {
        if(mouth.length<(bottom?2:1))mouth.push([]);
        mouth[mouth.length-1].push([x,h+(bottom?-.00004:.00004),depth+.00012,0,bottom?1:0,f]);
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

// 颈部从衣领上方取色，沿领口和下巴之间过渡接触阴影。
export function neck(g,i,uv) {
  const r=petite(i)?.052:.062;
  const profile=[[.757,.9,3,.82],[.698,.97,5,.8],[.664,1,6,.86],[.638,1.03,7,.94],
    [.62,1.063,8,1],[.608,1.083,10,1.01],[.574,1.25,14,.94]];
  surface(g,profile.map(([y,rx,v,t])=>Array.from({length:24},(_,j)=>{
    const a=j*Math.PI/12,c=Math.cos(a),s=Math.sin(a);
    const edge=1-.18*s*s;
    return [s*r*rx,y,c*r*rx+.007,...uv(i,s*24,v),null,tone(t*edge)];
  })),skins[i],MAT.print);
}

function ear(g,i,s) {
  const [cx,cy]=landmarks[i];
  const rows=[];
  for(let h=0;h<=10;h++) {
    const row=[],q=h/10,y=-.002-.052*q,r=.003+.009*Math.sin(Math.PI*q)**.54;
    const x=s*(.079+(1-q)*.005);
    for(let j=0;j<12;j++){
      const a=j*Math.PI/6,c=Math.cos(a),v=Math.sin(a);
      const u=cx+s*(94-4*q)+v*5;
      row.push([x+v*r,y,.002+c*r*.83,u/1086,(cy+9+q*40)/1448,null,[1,.99,.98]]);
    }
    rows.push(row);
  }
  surface(g,rows,skins[i],MAT.portrait);
  if(petite(i))g.oval(s*.081,-.052,.01,.0036,.0036,.0035,i===5?'#e4b475':'#f5eade',8,6,MAT.metal);
}

function grooming(g,i) {
  const col=hair[i];
  for(const s of [-1,1])ear(g,i,s);
  if(i===1 || i===9){
    const sign=i===1?1:-1;
    g.oval(0,-.028,-.107,.06,.052,.056,col,20,12,MAT.hair);
    g.oval(.008*sign,-.026,-.118,.061,.046,.035,col,20,12,MAT.hair);
    g.cylinder(0,.003,-.106,.034,.036,.013,'#433438',16);
  }
  if(i===5){
    g.oval(0,.089,-.081,.052,.061,.055,col,20,12,MAT.hair);
    g.cylinder(0,.084,-.119,.039,.043,.016,'#4c3831',14);
    loft(g,[[.105,.011,.014,-.112],[.084,.037,.041,-.127],[.058,.04,.043,-.146],
      [-.028,.044,.041,-.155],[-.128,.046,.031,-.159,.016],[-.228,.035,.027,-.165,.032],
      [-.296,.012,.018,-.186,.044],[-.315,.002,.003,-.192,.053]],col,18,MAT.hair);
  }
  if(i===7) {
    const profile=[[.112,.077,.083,.06],[.08,.098,.112,.25],[.028,.108,.127,.4],[-.05,.116,.131,.45],
      [-.10,.11,.122,.49],[-.121,.098,.105,.55],[-.129,.085,.088,.46],[-.084,.082,.084,.29]];
    const bob=profile.map(([y,w,l,extra],k)=>Array.from({length:35},(_,j)=>{
      const a=Math.PI/2-extra+(Math.PI+extra*2)*j/34;
      const wave=Math.sin(a*33+k*.43);
      return [(w+wave*.0028)*Math.sin(a),y+.0031*wave,l*Math.cos(a)-.016,j/34,k/7];
    }));
    surface(g,bob,col,MAT.hair,false);
    surface(g,bob.map(r=>r.slice().reverse()),'#191315',MAT.hair,false);
    for(const s of [-1,1])g.at(s*.087,-.033,-.021,0,b=>{
      b.oval(0,0,0,.022,.094,.064,col,16,12,MAT.hair);
    },-.086,s*.13);
  }
}

function optical(g,i){
  const frame=i===4?'#222530':'#865e38',r=i===4?.00178:.00125;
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
  const band='#222933',pad='#161d29';
  for(const s of [-1,1]) {
    const at=a=>[s*.108*Math.cos(a),.159*Math.sin(a)-.006,-.011];
    for(let j=0;j<12;j++)g.rod(at(j*Math.PI/24),at((j+1)*Math.PI/24),.0085,band,8);
    g.oval(s*.1,-.024,-.002,.022,.054,.045,pad,14,10);
    g.oval(s*.114,-.022,0,.014,.045,.039,band,14,10,MAT.metal);
    g.oval(s*.127,-.02,0,.0028,.024,.023,'#527994',12,8,MAT.metal);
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
