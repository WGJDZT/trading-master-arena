/* 裁剪在每一位角色的关节空间完成。服装图集只存布料与领型，明暗随曲面和室内光线变化。 */
import {MAT} from './office-model.js';
import {loft,surface} from './office-surface.js';
import {skins,petite,skinUV} from './office-faces.js';
import {clamp} from './office-floor.js';

const cloth=MAT.fabric,metal=MAT.metal;
const steel='#b9c0ce',gold='#cba775',ink='#1a2230';
export const jackets=['#19213e','#e8dac4','#491526','#a3a9c3','#202440','#8d253e',
  '#23403a','#8fa89e','#874633','#40304d','#252b36','#817895','#241e33'];
const cuffs=['#1d2b47','#f3e7d4','#811b2c','#252539','#c2ccea','#ffddbe',
  '#183934','#3d6358','#693a2c','#d7bfdd','#157578','#3f384a','#f2f5fa'];
const pants=i=>[3,7,8,11].includes(i)?'#354256':i===6||i===10?'#5b5148':'#202737';
export const shoulder=i=>petite(i)?.179:i===6||i===12?.207:.194;
export const collar=i=>petite(i)?.507:i===6||i===12?.553:.538;
const centers=[160,476,789,1101,164,473,787,1102,163,472,788,1101,164];
const origins=[0,313,627,940];
// 从前领中心到肩颈连接处的五个取样点，沿真实领型裁切内圈。
const neckline=[
  [44,40,36,25,17],[38,24,17,12,8],[92,73,33,22,12],[16,15,14,10,6],
  [32,26,20,13,7],[24,23,20,14,7],[38,25,20,15,9],[37,25,19,14,7],
  [45,44,43,40,34],[35,24,18,13,7],[46,21,17,13,9],[28,27,25,20,14],
  [31,25,20,13,7]
];
const uv=(i,x,y)=>[(centers[i]+x)/1254,(origins[i>>2]+y)/1254];

function jacket(g,i) {
  const w=shoulder(i),slim=petite(i),r=slim?.047:.057;
  const waist=slim?.131:.153;
  // 颈部和衣领共用连续截面，领口与下颌用柔和阴影过渡。
  const cut=[
    [.622,r*.93,r*.96,.003,32,5,.96],[.621,r+.008,.071,.002,34,6,.95],[.615,r+.018,.079,.001,38,9,.96],
    [.602,.117,.096,0,62,25],[.585,w-.018,.108,0,93,41],
    [.566,w+.014,.118,.001,117,55],[.518,w+.036,.128,.003,124,70],
    [.472,w+.031,.139,.008,118,91],[.43,w+.022,.144,.009,111,111],
    [.392,w+.014,.145,.009,104,132],[.326,w-.003,.141,.007,98,166],
    [.258,waist+.011,.132,.004,94,194],[.191,waist,.125,.001,89,221],
    [.112,waist+.006,.127,.001,88,251],[.043,waist+.014,.132,0,92,281],
    [.005,waist+.018,.137,0,94,296],[-.017,waist+.017,.138,0,94,303],
    [-.022,waist+.013,.134,0,93,305],[-.024,.01,.01,0,12,307]
  ];
  // 颈部下缘藏在领口内，越靠近下颌，环境光越弱。
  const neck=[[.757,.88,.87,.48],[.696,.94,.95,.46],[.669,.92,.94,.515],
    [.647,.945,.96,.59],[.633,.98,1.01,.68],[.625,1.01,1.045,.76],[.605,1.04,1.05,.78],[.565,1.03,1.04,.61]];
  const skin=neck.map(([y,rx,rz,shade],j)=>Array.from({length:28},(_,k)=>{
    const a=k*Math.PI/14,x=Math.sin(a),z=Math.cos(a);
    const tendon=.092*Math.exp(-(((Math.abs(x)-(.38+(y-.62)*4))/.16)**2));
    const ao=shade*(1-.071*x*x-tendon-.09*Math.exp(-(((y-.654)/.017)**2))*Math.max(0,z));
    return [x*rx*r,y,z*rz*r+.005,...skinUV(i,x,j/(neck.length-1)),null,[ao*1.068,ao*.974,ao*.95]];
  }));
  surface(g,skin,skins[i],MAT.portrait);
  const rows=cut.map(([y,rx,rz,dz,sw,v,shade])=>Array.from({length:56},(_,j)=>{
    const a=j*Math.PI/28,x=Math.sin(a),z=Math.cos(a);
    const fold=Math.max(0,1-Math.abs(y-.4)*3.9);
    const pleat=Math.sin(23*x+19*y)*fold*x*x;
    const depth=rz*z+dz+(shade?0:.011*x*x*z)+Math.min(0,z)*.005*pleat;
    const rise=y>.618?0:Math.min(1,(.619-y)*55);
    const edge=Math.max(0,Math.min(1,(y-.38)*5.2));
    const arc=Math.abs(x)*4,lo=Math.min(3,Math.floor(arc)),line=neckline[i];
    const neck=(line[lo]+(arc-lo)*(line[lo+1]-line[lo])-4)*clamp(4*z,0,1);
    const front=v+rise*edge*(Math.abs(x)*(v<45?10:6)+4)+neck*Math.max(0,1-v/222)**1.55;
    const height=y+(.009-.000515*neck)*Math.max(0,1-v/104);
    // 另一组坐标取自袖山的素色面料，沿侧缝过渡，领带、别针和滚边只留在前襟。
    const [u2,v2]=uv(i,-128-8*x,107+v*.45);
    const blend=clamp((.49-z)*1.9,0,1);
    return [x*rx,height,depth,...uv(i,x*sw,front),null,[-u2,v2,blend]];
  }));
  surface(g,rows,jackets[i],MAT.print);
}

function sleeves(g,i,sections,side) {
  // 袖山到袖口沿上臂和前臂各自的纵轴裁剪，保留原衣料的织纹。
  const rows=sections.map(([y,rx,rz,v])=>Array.from({length:16},(_,j)=>{
    const a=j*Math.PI/8,x=Math.sin(a),z=Math.cos(a);
    const width=v<105?130:134;
    return [rx*x,y,rz*z,...uv(i,side*(width+8*x),106+(v-56)*.76)];
  }));
  surface(g,rows,'#ffffff',MAT.print);
}

function legs(g,i,j) {
  const color=pants(i),shoe=[3,7,8,10,11].includes(i)?'#d2cbba':'#362c2c';
  g.joint(2+j,b=>loft(b,[[.079,.023,.022],[.04,.089,.101],[0,.105,.112],
    [-.095,.108,.11],[-.297,.092,.093],[-.431,.078,.085],[-.488,.078,.079],
    [-.527,.054,.046],[-.534,.005,.005]],color,14));
  g.joint(4+j,b=>loft(b,[[.043,.036,.031],[0,.077,.077],[-.057,.078,.079],
    [-.158,.078,.079,-.009],[-.324,.062,.064,-.007],[-.41,.063,.066],
    [-.424,.073,.073],[-.439,.065,.069],[-.459,.071,.071],[-.467,.01,.01]],color,14));
  g.joint(6+j,b=>{
    loft(b,[[.079,.018,.017],[.056,.062,.063],[.019,.067,.087,.01],
      [-.02,.071,.141,.062],[-.037,.075,.165,.082],[-.065,.076,.166,.082]],
      shoe,16,MAT.solid);
    loft(b,[[-.061,.077,.167,.082],[-.078,.078,.167,.082],[-.085,.065,.158,.079],
      [-.086,.005,.006,.079]],ink,16,MAT.solid);
    for(let n=0;n<3;n++)b.rod([-.031,.024-.012*n,.067+.018*n],[.031,.024-.012*n,.067+.018*n],.003,ink,6);
  });
}

// 沿各截面包裹肤纹，顶点明暗只在建立模型时计算。
function skin(g,i,sections,n,dir=0) {
  const narrow=petite(i)?.91:1;
  const rings=sections.map(([y,rx,rz,dz=0,dx=0,shade=1],row)=>Array.from({length:n},(_,j)=>{
    const a=Math.PI*(j*2/n-.5),s=Math.sin(a),c=Math.cos(a);
    let x=dx+rx*s,z=dz+rz*c,h=y;
    let ao=shade*(.97-.127*s*s-.096*Math.max(0,c));
    if(dir) {
      const spread=Math.min(1,Math.max(0,y/.080)),back=Math.max(0,-c);
      const line=Math.cos(x/(.017+.004*spread)*2*Math.PI);
      const knuckle=spread**4;
      // 四个掌指关节的高低和手背伸肌腱，指间有轻微的凹陷。
      z+=back*spread*(.0012*line-.002+.0014*knuckle*line);
      h-=knuckle*(.0018*line+.004*s*s+.003*dir*s);
      ao-=back*spread*(.047+.086*knuckle)*line+.075*knuckle*s*s;
    }
    const t=row/(sections.length-1);
    const uv=skinUV(i,s,t);
    return [x*narrow,h,z*narrow,...uv,null,[ao*1.031,ao*1.017,ao*.993]];
  }));
  surface(g,rings,skins[i],MAT.portrait);
}

function arms(g,i,j) {
  const dir=j*2-1,r=petite(i)?.054:.061;
  g.joint(9+j,b=>{
    sleeves(b,i,[[.387,.004,.004,202],[.379,.036,.038,193],[.351,r*.92,r*.95,182],
      [.313,r,r,168],[.289,r*.95,r,157],[.26,r*1.03,r*1.04,149],
      [.164,r*1.09,r*1.11,121],[.087,r*1.16,r*1.16,88],
      [.025,r*1.13,r*1.1,74],[0,r,r,69],[-.024,r*.79,r*.8,62],
      [-.036,r*.48,r*.51,59],[-.041,.004,.004,56]],dir);
  });
  g.joint(11+j,b=>{
    loft(b,[[.276,.036,.031],[.275,.049,.048],[.239,.052,.051]],cuffs[i],14);
    sleeves(b,i,[[.255,.039,.041,299],[.251,.053,.052,296],[.21,.052,.053,278],
      [.195,.055,.06,267],[.089,r,r,228],[.039,r*1.03,r*1.02,211],
      [.016,r*.96,r,200],[0,r,r,184],[-.032,r*.78,r*.74,173],[-.051,.005,.005,167]],dir);
    if((i===0 && dir===1)||(dir===-1 && i!==0 && i%3!==1)){
      b.cylinder(0,.291,0,.045,.043,.028,i===0?'#453025':ink,14);
      b.cylinder(0,.294,0,.046,.045,.003,steel,14,metal);
    }
  });
  g.joint(13+j,b=>{
    skin(b,i,[[.099,.037,.004],[.094,.042,.012],[.086,.044,.017],[.077,.044,.018],
      [.062,.043,.020],[.044,.041,.022],[.026,.035,.024],[.013,.032,.025],
      [.001,.031,.025],[-.012,.031,.026],[-.026,.032,.028,0,0,.94],
      [-.039,.034,.03,0,0,.79],[-.048,.037,.033,0,0,.73]],32,dir);
    skin(b,i,[[.074,.006,.006,.012,-dir*.022],[.054,.019,.016,.011,-dir*.021],
      [.035,.020,.015,.009,-dir*.019],[.014,.012,.011,.006,-dir*.015]],12);
    if(i===0 && dir===1){
      b.oval(0,-.022,-.043,.021,.017,.008,gold,12,8,metal);
      b.oval(0,-.022,-.049,.017,.014,.004,ink,12,8);
    }
  });
  g.joint(23+j,b=>{
    skin(b,i,[[.078,.003,.003,.018],[.074,.009,.009,.017],[.066,.011,.011,.014],
      [.048,.012,.012,.006],[.041,.014,.013,.003],[.016,.016,.014],
      [0,.017,.015],[-.011,.005,.005]],10);
    b.oval(0,.066,.003,.0075,.01,.002,'#e2ad9b',8,5);
  });
  // 手指分成两节。食指可独立伸出，余下三指一起蜷曲。
  for(let f=0;f<4;f++){
    const first=f===0,x=dir*(f-1.5)*.021,l=[.043,.046,.043,.035][f],r=.0101-.00043*f;
    g.joint((first?15:17)+j,b=>{
      skin(b,i,[[l+.006,r*.38,r*.43,.001,x],[l,r,r,.001,x,.86],
        [l*.7,.92*r,.94*r,.001,x],[l*.24,r,1.1*r,0,x],
        [0,r*1.04,r*1.14,0,x,.94],[-.01,r*.82,r*.88,0,x,.78]],9);
    });
    g.joint((first?19:21)+j,b=>{
      const y=l-.044;
      skin(b,i,[[y+l,r*.19,r*.19,.012,x],[y+l*.92,r*.68,r*.65,.011,x],
        [y+l*.75,r*.79,r*.83,.008,x],[y+l*.47,r*.85,r*.88,.004,x,.95],
        [y+.005,r*.85,r*.87,.001,x,.94],[y,r,r,.001,x,.86],[y-.008,r*.54,r*.47,0,x]],9);
      b.at(x*(petite(i)?.91:1),y+l*.743,.0007,0,c=>c.oval(0,0,0,r*.59,.008,.0019,'#deb4a8',8,5),.32);
    });
  }
}

export function wardrobe(g,i) {
  g.joint(0,b=>b.at(0,collar(i)-.538,0,0,c=>jacket(c,i)));
  g.joint(8,b=>b.oval(0,.005,0,petite(i)?.174:.199,.113,.137,pants(i),16,9,cloth));
  for(let j=0;j<2;j++) {
    legs(g,i,j);
    arms(g,i,j);
  }
}
