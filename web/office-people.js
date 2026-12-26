/* 原创桌面公仔。头、躯干、上肢和步态按各自的局部关节变换。 */
import {pose,mul,MAT,JOINTS} from './office-model.js';
import {puppeteer} from './office-motion.js';

const metal=MAT.metal, cloth=MAT.fabric;
const noir='#18213a', white='#fff6e5', brass='#e9b461', black='#161f2f';
const skins=['#ffcb99','#f4b78d','#efae81','#ffcfaa','#d99b75','#fbcda7'];
const hair=['#342435','#62352d','#232236','#303753','#d28a4e','#542e2c',
  '#252338','#944039','#32334b','#512f43','#7e5040','#323749','#191e2f'];
export const jackets=['#e65042','#279875','#efa139','#7554bb','#318aad','#d75576',
  '#565abe','#2a9d93','#417ac2','#c7445b','#f3bb49','#4186a3','#1e3658'];

function glasses(g,rim) {
  for(const s of [-1,1]) {
    const x=s*.162,y=-.028,z=.386;
    const points=[];
    for (let i=0;i<14;i++) {
      const a=i/14*Math.PI*2;
      const dx=.122*Math.cos(a);
      points.push([x+dx,y+.105*Math.sin(a),z-s*dx*.34]);
    }
    points.forEach((p,i)=>g.rod(p,points[(i+1)%points.length],.012,rim,5,metal));
    g.rod([s*.283,y+.03,z-.039],[s*.427,.03,.036],.014,rim,6,metal);
  }
  g.rod([-.05,0,.403],[.05,0,.403],.011,rim,6,metal);
}
function haircut(g,i,h) {
  const long=[1,5,7,9].includes(i);
  if (long) {
    g.oval(0,-.065,-.19,.458,i===5?.47:.54,.315,h,14,9);
    for(const s of [-1,1]) g.oval(s*.365,-.13,-.026,.111,.32,.216,h,10,8);
  } else g.oval(0,.065,-.112,.433,.395,.349,h,16,10);
  g.oval(0,.244,-.032,.448,.256,.393,h,16,9);
  const lock=(x,y,z,rx,ry,rz,tilt,col=h)=>{
    g.at(x,y,z,0,b=>b.oval(0,0,0,rx,ry,rz,col),0,tilt);
  };
  if (i===1 || i===5) {
    g.oval(.09,.455,-.19,.224,.215,.225,h,14,9);
    g.cylinder(.07,.404,-.154,.177,.182,.052,jackets[i],16);
    lock(-.13,.249,.28,.283,.114,.124,.4);
    lock(.24,.209,.236,.203,.1,.14,-.77);
    g.at(-.322,.212,.3,.1,b=>b.box(0,0,0,.116,.043,.032,brass,.013),0,.55);
  } else if (i===7) {
    for(const s of [-1,1]) {
      g.oval(s*.368,.333,-.1,.15,.165,.164,h);
      g.oval(s*.357,.235,.203,.044,.049,.044,brass);
    }
    for(let j=-2;j<=2;j++) lock(j*.133,.26,.305-.021*j*j,.13,.12,.095,0);
  } else if (i===4 || i===8) {
    for(let j=-2;j<=2;j++) {
      lock(j*.15,.30-(j%2)*.056,.225-.038*j*j,.145,.156,.165,j*.32);
      lock(j*.129,.414,.015,.141,.119,.152,j*.16);
    }
  } else if (i===6) {
    g.oval(0,.35,0,.466,.233,.443,jackets[i],18,9);
    g.cylinder(0,.31,0,.46,.45,.094,'#3e4290',24);
    g.oval(0,.587,0,.086,.085,.085,white);
  } else if (i===10) {
    g.oval(0,.31,-.016,.457,.232,.44,'#f0a934',18,8);
    g.oval(0,.247,.354,.383,.043,.211,'#ffbe4e',18,7);
    g.box(0,.365,.414,.16,.104,.026,white,.012);
  } else if (i===9) {
    lock(.03,.29,.30,.377,.104,.091,-.04);
    for (const s of [-1,1]) lock(s*.376,.106,.151,.092,.266,.145,s*.13);
  } else {
    const s=i%2 ? -1:1;
    lock(-s*.071,.297,.256,.351,.159,.192,s*.34);
    lock(-s*.05,.43,.113,.311,.108,.212,s*.26);
    lock(s*.284,.231,.164,.185,.117,.177,-s*.84);
    if(i===12) lock(-.052,.392,.335,.253,.032,.064,.31,'#34364a');
  }
  if ([0,3,11].includes(i)) {
    const pad=i===11?'#2ce8dc':jackets[i];
    for(let j=-5;j<5;j++) {
      const hoop=t=>[.475*Math.sin(t*.31),.534*Math.cos(t*.31),-.013];
      g.rod(hoop(j),hoop(j+1),.041,black,6);
    }
    for(const s of [-1,1]) {
      g.oval(s*.441,.005,0,.092,.166,.153,black);
      g.oval(s*.496,.005,0,.067,.125,.124,pad,12,8,metal);
      g.oval(s*.55,.005,0,.023,.06,.058,black);
    }
  }
}

function face(g,i) {
  const skin=skins[i%skins.length], h=hair[i];
  g.oval(0,0,0,.416,.385,.374,skin,22,15);
  for (const s of [-1,1]) {
    g.oval(s*.412,-.058,-.007,.066,.101,.073,skin,10,8);
    g.oval(s*.427,-.06,.035,.035,.057,.04,'#e79276',8,6);
    if (i===12) {
      g.oval(s*.159,-.032,.344,.039,.062,.023,'#241f2a',10,8);
      g.oval(s*.159-.008,-.011,.366,.012,.015,.006,white,7,5,MAT.lamp);
      g.at(s*.154,.083,.339,s*.28,b=>b.oval(0,0,0,.069,.017,.016,h,10,6),0,s*.21);
    }
    g.at(s*.242,-.111,.29,s*.6,b=>b.oval(0,0,0,.064,.022,.008,'#eb907a',10,5));
  }
  g.oval(0,-.089,.361,.033,.025,.018,'#ee9e77',10,7);
  if (i===12) for(const s of [-1,1]) g.rod([0,-.17,.34],[s*.059,-.149,.339],.009,'#703b36',6,0,.006);
  haircut(g,i,h);
  if ([2,4,9,11,12].includes(i)) glasses(g,i===12||i===9?brass:black);
  if (i===8) {
    for (const s of [-1,1]) g.oval(s*.376,-.134,.1,.025,.044,.018,brass);
  }
}
function torso(g,i,seated) {
  const coat=jackets[i],boss=!seated;
  const suit=boss || i===2 || i===5;
  const skin=skins[i%skins.length];
  g.box(0,.245,0,.584,.583,.39,coat,.141,cloth);
  g.cylinder(0,.54,0,.119,.104,.156,skin);
  if (suit) {
    g.box(0,.308,.191,.185,.383,.025,white,.012);
    for (const s of [-1,1]) {
      g.at(s*.135,.362,.194,0,b=>b.box(0,0,0,.079,.355,.036,boss?'#324c73':coat,.012),0,-s*.42);
      g.at(s*.071,.493,.187,0,b=>b.box(0,0,0,.11,.104,.046,white,.018),0,-s*.59);
    }
    g.box(0,.283,.216,.067,.24,.029,boss?'#eb973b':'#3e4762',.012);
    g.box(0,.437,.218,.084,.068,.032,boss?'#ffb64f':'#252f43',.014);
    g.box(.198,.329,.205,.077,.027,.023,white,.008);
    if (boss) {
      g.box(0,.032,0,.551,.067,.37,black,.028,metal);
      g.box(0,.041,.195,.116,.067,.027,brass,.01,metal);
      for(let j=0;j<3;j++) g.box((j-1)*.046,.353+j*.017,-.196,.027,.067+j*.034,.013,brass,.005,metal);
    }
  } else {
    g.cylinder(0,.515,0,.18,.14,.062,i%2?white:coat,16);
    for(const s of [-1,1]) g.rod([s*.154,.481,.132],[0,.225,.215],.012,'#324159',5);
    g.box(0,.172,.217,.126,.142,.021,white,.009);
    g.box(0,.187,.233,.078,.047,.012,coat);
  }
}
function seated(g,i) {
  torso(g,i,true);
  for (const s of [-1,1]) {
    g.box(s*.158,-.076,.178,.234,.216,.596,noir,.082);
    g.box(s*.158,-.283,.408,.194,.452,.202,noir,.068);
    g.box(s*.158,-.568,.486,.207,.14,.346,white,.055);
  }
}
// 一名员工共用一份静态网格和一次绘制。每帧只更新关节矩阵。
function figure(g,i) {
  g.joint(0,b=>seated(b,i));
  g.joint(1,b=>face(b,i));
  g.joint(8,b=>{
    b.oval(0,0,0,.061,.054,.012,'#53222d',12,8);
    b.oval(0,-.027,.01,.038,.019,.004,'#f1807a',10,6);
  });
  // 亏损时滑落的小汗珠，隐藏时在头部内部。
  g.joint(21,b=>{
    b.oval(0,-.017,0,.039,.044,.028,'#62cdec',9,6,MAT.lamp);
    b.cylinder(0,.018,0,.038,.004,.076,'#62cdec',10,MAT.lamp);
    b.oval(-.012,-.012,.025,.009,.015,.005,white,7,5,MAT.lamp);
  });
  for(let j=0;j<2;j++) {
    const s=j*2-1, skin=skins[i%skins.length];
    g.joint(2+j,b=>{
      b.oval(0,0,0,.04,.064,.023,'#211c2c',10,8);
      b.oval(-.009,.022,.022,.013,.015,.006,white,7,5,MAT.lamp);
    });
    g.joint(4+j,b=>b.oval(0,0,0,.071,.016,.016,hair[i],10,6));
    g.joint(6+j,b=>b.rod([0,0,0],[s*.067,0,0],.012,'#6b3031',7,0,.008));
    g.joint(9+j,b=>{
      b.cylinder(0,.18,0,.112,.099,.36,jackets[i],10,cloth);
      b.oval(0,0,0,.114,.116,.114,jackets[i],10,7);
      b.oval(0,.36,0,.101,.104,.101,jackets[i],10,7);
    });
    g.joint(11+j,b=>{
      b.cylinder(0,.158,0,.101,.075,.315,jackets[i],10,cloth);
      b.cylinder(0,.316,0,.077,.076,.046,white,10);
      if(i===0 || i===7) {
        b.cylinder(0,.302,0,.082,.082,.052,black,12);
        b.cylinder(0,.325,0,.085,.085,.018,brass,12,metal);
      }
    });
    g.joint(13+j,b=>{
      b.oval(0,.022,0,.088,.094,.074,skin,12,8);
      b.oval(-s*.065,.005,.032,.045,.058,.039,skin,9,6);
    });
    g.joint(15+j,b=>b.oval(0,.041,0,.033,.069,.033,skin,9,7));
    g.joint(17+j,b=>{
      for(let n=-2;n<2;n++) {
        const line=a=>[a*.027,.016-.009*a*a,0];
        b.rod(line(n),line(n+1),.011,'#261e29',6);
      }
    });
    g.joint(19+j,b=>{
      for(let n=0;n<4;n++)b.at(0,0,0,0,v=>{
        v.cylinder(0,.048,0,.037,.002,.097,'#ffd060',6,MAT.lamp);
      },0,n*Math.PI/2);
      b.oval(0,0,.026,.032,.032,.015,white,8,6,MAT.lamp);
    });
  }
}

export function staff(engine,i) {
  const bones=new Float32Array(JOINTS*16);
  const group=engine.build(g=>figure(g,i),{bones,shadow:false});
  return puppeteer(group,i);
}

export function chairman(engine) {
  const group=draw=>engine.build(draw,{shadow:false});
  const body=group(g=>torso(g,12,false));
  const head=group(g=>face(g,12));
  const legs=[], arms=[];
  for (const s of [-1,1]) {
    legs.push(group(g=>{
      g.box(0,-.166,0,.245,.43,.254,'#22314c',.081,cloth);
      g.box(0,-.5,0,.213,.349,.231,'#1d2c45',.057,cloth);
      g.box(0,-.696,.057,.249,.147,.383,'#352830',.065,metal);
      g.box(0,-.751,.051,.251,.055,.394,'#181521',.025);
    }));
    arms.push(group(g=>{
      g.rod([0,0,0],[s*.043,-.272,-.013],.112,jackets[12],12,cloth,.104);
      g.oval(s*.043,-.272,-.013,.103,.099,.1,jackets[12]);
      g.rod([s*.043,-.269,-.009],[s*.041,-.48,.07],.104,jackets[12],12,cloth,.083);
      g.cylinder(s*.041,-.493,.07,.082,.084,.046,white,12);
      g.oval(s*.043,-.564,.092,.082,.108,.083,skins[0]);
      if(s<0) g.cylinder(s*.041,-.513,.07,.089,.089,.043,brass,14,metal);
    }));
  }
  const contact=engine.build(g=>g.shadow(0,.045,0,1.53,1.18,.56),{alpha:true,shadow:false});
  const badge=group(g=>{
    for (const s of [-1,1]) {
      g.at(s*.072,0,0,0,b=>b.box(0,0,0,.218,.073,.086,'#ffd070',.021,MAT.lamp),0,s*.5);
    }
  });
  return function animate(player,t,cam,visible) {
    const {x,z,angle,stride,moving}=player;
    const walk=Math.sin(stride)*moving;
    const rise=Math.abs(Math.sin(stride))*.048*moving+.006*Math.sin(t*2.35);
    const root=pose(x,.81+rise,z,angle);
    body.model=mul(root,pose(0,0,0,walk*.079,0,.034*walk));
    head.model=mul(root,pose(0,.946,.023,.026*Math.sin(t*1.65),.02+.035*moving,.025*walk));
    for(let j=0;j<2;j++){
      const s=j*2-1;
      arms[j].model=mul(root,pose(.329*s,.418,.002,0,-s*walk*.476-.125,s*.063));
      legs[j].model=mul(root,pose(.144*s,0,0,0,s*walk*.54,0));
      legs[j].shown=arms[j].shown=visible;
    }
    contact.model=pose(x,0,z,angle);
    badge.model=pose(x,2.53+.043*Math.sin(t*2.73),z,Math.atan2(cam.eye[0]-x,cam.eye[2]-z));
    contact.shown=body.shown=head.shown=badge.shown=visible;
  };
}
