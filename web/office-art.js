/* 原创低多边形场景，静态家具按可遮挡区域合并网格。 */
import {MAT,pose} from './office-model.js';
import {walls,desks,clamp,mix,distance,hall,seats,seating} from './office-floor.js';
import {screens,makeScreens} from './office-displays.js';
import {modelFor} from './office-styles.js';
import {staff,chairman,jackets} from './office-people.js';

const M=MAT.metal,L=MAT.lamp,W=MAT.wood,F=MAT.fabric;
const dark='#202e43', edge='#35465a', light='#fff0d1', bronze='#bc8947',
  brass='#d4a257', wood='#a26340', walnut='#55352d', cream='#e8dcc6', leather='#a15437',
  black='#151e2e', jade='#1d786d', mint='#8af4e4', warm='#ffcd7b';
const both=[-1,1], half=Math.PI/2;
function rand(seed) {
  return ()=>{seed=seed*16807%2147483647;return seed/2147483647;};
}
function plant(g,x,y,z,h,pot=cream,small=false){
  const r=h*.144, bottom=h*.26;
  g.cylinder(x,y+bottom*.5,z,r*.77,r,bottom,pot,small?8:12);
  g.cylinder(x,y+bottom-.02*h,z,r*.98,r*.98,.045*h,'#492d24',10);
  g.cylinder(x,y+bottom-.025*h,z,r*1.03,r*1.02,.032*h,brass,12,M);
  if(!small) g.cylinder(x,y+.03,z,.8*r,.81*r,.06,brass,12,M);
  const greens=['#157865','#2e995b','#62aa5c','#176755','#4f944d'];
  for(let j=0;j<(small?6:12);j++) {
    const a=j*2.397;
    const reach=(j%4)*.062+.057;
    const rise=.38+.19*Math.cos(j*1.69);
    g.at(x,y+bottom,z,a,b=>{
      if(!small)b.rod([0,0,0],[0,h*rise*.62,h*reach*.74],h*.009,greens[j%5],5);
      b.at(0,h*rise*.81,h*reach,0,c=>c.oval(0,0,0,.076*h,h*.224,.033*h,greens[j%5],7,4),.34+.23*(j%4));
    });
  }
}

function chair(g,x,z,color=dark,executive=false) {
  g.at(x,0,z,Math.PI,b=>{
    b.cylinder(0,.322,0,.067,.057,.415,edge,10,M);
    for(let j=0;j<5;j++){
      const a=j*1.25664;
      b.at(0,0,0,a,c=>{
        c.rod([0,.156,0],[0,.11,.389],.042,executive?brass:edge,6,M);
        c.oval(0,.075,.395,.056,.065,.072,black,7,5);
      });
    }
    b.box(0,.504,0,.684,.147,.632,color,.066,F);
    b.box(0,.904,.243,.597,.784,.134,color,.062,F);
    if(executive)b.box(0,1.357,.263,.548,.31,.146,color,.071,F);
    b.box(0,.914,.32,.065,.587,.037,executive?brass:edge);
    for(const s of both){
      b.box(s*.346,.624,.027,.059,.26,.059,black);
      b.box(s*.346,.761,.019,.087,.063,.38,color,.026);
    }
  });
}
function mug(g,x,y,z,color) {
  g.cylinder(x,y+.115,z,.093,.106,.227,color,12);
  g.cylinder(x,y+.229,z,.089,.089,.008,'#59382a');
  g.rod([x+.1,y+.183,z],[x+.165,y+.162,z],.023,color,6);
  g.rod([x+.165,y+.163,z],[x+.16,y+.081,z],.024,color,6);
  g.rod([x+.16,y+.081,z],[x+.09,y+.063,z],.024,color,6);
}
function terminal(g,x,y,z,w,texture,angle=0) {
  const h=w*.56;
  g.at(x,y,z,angle,b=>{
    b.box(0,.024,0,w*.4,.048,.25,edge,.021,M);
    b.box(0,.215,0,.107,.414,.074,edge,.027,M);
    b.at(0,.24+h/2,0,0,p=>{
      p.box(0,0,0,w+.074,h+.081,.088,black,.03);
      p.sign(0,.003,.047,w,h,texture);
      p.box(0,-h*.5-.017,.048,.069,.009,.006,mint,0,L);
    },-.05);
    b.at(0,.24+h/2,-.07,Math.PI,p=>p.sign(0,0,0,w,h,texture),.05);
  });
}
function keyboard(g,x,y,z,side=1) {
  g.box(x,y+.022,z,.717,.042,.231,'#172430',.018);
  for (let r=0;r<4;r++) {
    for (let j=0;j<9;j++) g.box(x-.302+j*.075,y+.052,z-.075+r*.049,.063,.021,.037,
      j===8 && r===2 ? '#a6ebe5' : '#67788a');
  }
  g.oval(x+.499*side,y+.038,z,.064,.037,.098,edge,8,6);
}
function files(g,x,y,z,variant) {
  for(let i=0;i<3;i++) {
    g.at(x,y+.035+.073*i,z,i*.07,b=>{
      b.box(0,0,0,.37,.07,.515,[variant,cream,edge][i]);
      b.box(0,0,.26,.307,.04,.008,light);
      b.box(0,.037,.04,.185,.006,.085,light);
    });
  }
}

function workstation(g,d) {
  const color=jackets[d.i],k=d.side;
  g.at(d.x,0,d.z,0,b=>{
    for (const s of both){
      b.box(s*1.427,.414,-.03,.135,.762,1.078,dark,.05,M);
      b.box(s*1.427,.062,0,.255,.102,1.22,edge,.04,M);
      b.box(s*1.427,.3,.513,.058,.377,.012,brass);
    }
    b.box(0,.598,.353,2.77,.397,.143,edge,.039);
    b.box(-.963*k,.392,-.029,.57,.674,.834,'#354c66',.05);
    for(let j=0;j<3;j++){
      b.box(-.963*k,.204+j*.197,.395,.513,.172,.037,'#435770',.013);
      b.box(-.963*k,.222+j*.197,.42,.18,.031,.019,brass,0,M);
    }
    b.box(0,.794,0,3.29,.146,1.283,'#ae6841',.062,W);
    b.box(0,.865,0,3.25,.036,1.247,'#dfaa71',.017,W);
    b.box(0,.75,.636,3.07,.024,.008,brass,0,M);
    b.box(.26*k,.888,-.264,1.369,.008,.529,'#304452');
    // 屏幕对着员工，主管一侧另有一面同步小屏。
    terminal(b,-.66*k,.885,.238,1.239,screens.desk(d.i),-.188*k);
    keyboard(b,.324*k,.889,-.307,k);
    b.box(.811*k,.627,.61,.881,.244,.065,dark,.026);
    b.box(.493*k,.635,.649,.098,.117,.016,color);
    for(let j=0;j<3;j++) b.box((.714+j*.155)*k,.629,.648,.124,.043,.019,'#8ba3af');
    chair(b,.407*k,-.89,'#293f57');
    mug(b,1.045*k,.886,-.141,d.i%3===1?light:color);
    if (d.i%3===1) {
      files(b,1.338*k,.887,.19,color);
      plant(b,-1.397*k,.886,-.092,.71,cream,true);
    } else {
      plant(b,1.368*k,.886,.249,.678,d.i%2 ? jade:cream,true);
      if (d.i%2) files(b,-1.355*k,.89,-.276,color);
      else {
        b.cylinder(-1.399*k,1.015,-.289,.089,.093,.262,edge,10,M);
        for(let j=0;j<4;j++) b.rod([-1.39*k,.95,-.294],[(-1.46+j*.043)*k,1.311+.075*(j%2),-.274],.013,
          [warm,light,color,mint][j],6);
      }
    }
    b.box(1.23*k,.937,-.454,.475,.092,.28,color,.034);
    b.box(1.23*k,.983,-.454,.315,.008,.108,light);
  });
}
function city(g) {
  const next=rand(1294);
  const tints=['#6797bc','#7faec3','#7d94b5','#7490ae','#7489a2','#87a4c3'];
  for (let side=0;side<4;side++) g.at(0,0,0,side*half,b=>{
    for(let row=0;row<3;row++) {
      for(let j=0;j<11;j++) {
        const z=-22-17*row-next()*8,x=(j-5)*10.6+next()*4;
        const h=-6+row*5+next()*(13+row*6)+(next()>.83?6:0);
        const w=5+next()*5,d=6+next()*4;
        const col=tints[Math.floor(next()*tints.length)];
        b.at(x,0,z,0,c=>{
          const floors=Math.ceil((h+32)/1.37);
          for (let k=0;k<4;k++) c.at(0,0,0,k*half,p=>{
            const width=k%2 ? d:w;
            p.face(0,(h-32)/2,k%2?w/2:d/2,width,h+32,col,MAT.tower,[0,0,Math.round(width/.87),floors]);
          });
          c.box(0,h,0,w+.14,.31,d+.14,'#97b0c2');
          c.box(.32,h+.68,.07,w*.61,1.13,d*.59,col);
          if (next()>.73) {
            c.box(.4,h+2.63,.4,.105,4.24,.105,'#9caab9');
            c.box(.4,h+4.79,.4,.163,.24,.163,'#fe7769',0,L);
          }
        });
      }
    }
  });
  g.box(0,-27,0,169,1,169,'#90a3b8');
  // 在全景中能看到办公室所在的楼体、下方的裙楼和街道。
  for (let k=0;k<4;k++) g.at(0,0,-.9,k*half,b=>{
    const x=k%2 ? 12.12:12.49, z=k%2 ? 12.49:12.12;
    b.face(0,-13.44,z,x*2,26,'#6184a1',MAT.tower,[0,0,22,16]);
    for(let j=-1;j<=1;j++)b.box(j*x,-13.44,z,.23,26.03,.31,'#455e77');
    for(const y of [-2.11,-8.74,-18.44])b.box(0,y,z,x*2,.34,.47,'#415a73');
    b.box(0,-25.41,z+1.07,x*2+4.21,2.23,2.19,'#697f94');
    b.plane(0,-26.46,16.44,35.27,3.73,'#677d93');
    for(let j=-7;j<=7;j++)b.plane(j*1.94,-26.414,16.44,1.06,.083,'#dcebf1');
  });
}
function floor(g) {
  meetingFloor(g);
  g.box(0,-.349,-.9,25.49,.681,24.66,dark,.249);
  g.box(0,-.055,-.9,25.22,.11,24.4,'#aaa49b',0,MAT.floor);
  g.plane(0,.005,2.45,4.16,17.66,'#ab7454',W);
  g.plane(0,.008,2.45,3.287,17.66,'#235465',MAT.rug);
  for(const s of both) {
    g.plane(s*1.519,.011,2.45,.033,17.66,brass,M);
    g.plane(s*1.571,.011,2.45,.009,17.66,brass,M);
    g.plane(s*6.647,.004,1.023,9.1,14.782,'#657a88',MAT.rug);
    for(const d of [5.1,.78,-3.54]){
      g.plane(s*6.64,.007,d-.373,8.522,2.962,'#52697d',MAT.rug);
      g.plane(s*2.322,.009,d-.352,.028,2.964,brass);
    }
  }
  for(const z of [-5.9,-1.89,2.44,6.76]) {
    for(const s of both){
      g.plane(s*1.39,.014,z,.223,.039,brass);
      g.plane(s*1.19,.014,z,.079,.039,brass);
    }
  }
  g.at(0,.015,1.48,0,b=>b.sign(0,0,0,2.43,1.4,screens.mark,false),-half);
  g.plane(0,.014,-9.75,13.76,6.68,'#a87853',W);
  g.plane(0,.02,-9.82,8.04,5.72,'#254854',MAT.rug);
  for(const s of both){
    g.plane(s*3.85,.022,-9.82,.041,5.43,brass);
    g.plane(0,.022,-9.82+s*2.695,7.73,.042,brass);
    if(s>0)g.plane(9.72,.009,-9.75,5.62,6.68,'#39586e',MAT.rug);
  }
  g.plane(9.54,.014,-9.82,4.9,4.448,'#203b55',MAT.rug);
}

function railing(g,x,z,w,a,back=false) {
  g.at(x,0,z,a,b=>{
    const n=back?10:9;
    for (let k=0;k<=n;k++) {
      const u=w*(k/n-.5),big=k%3===0;
      b.box(u,2.59,0,big?.16:.091,5.18,big?.22:.124,dark,0,M);
      if(big)b.box(u,2.57,.121,.035,4.88,.025,brass,0,M);
    }
    b.box(0,4.988,0,w,.343,.32,edge);
    b.box(0,4.849,.17,w,.044,.051,warm,0,L);
    b.box(0,3.977,0,w,.066,.1,edge);
    b.box(0,1.113,0,w,.086,.143,dark,0,M);
    b.box(0,.235,0,w,.47,.39,cream);
    b.box(0,.484,0,w,.076,.456,wood,0,W);
    b.box(0,.094,.195,w,.172,.042,edge);
    b.box(0,.213,.195,w,.023,.042,warm,0,L);
  });
}

function couch(b,x,z,yaw,color) {
  b.at(x,0,z,yaw,g=>{
    g.box(0,.29,0,3.406,.466,1.114,color,.136,F);
    g.box(0,.76,-.418,3.393,.793,.35,color,.141,F);
    for(const s of both) {
      g.box(s*1.596,.565,.03,.3,.803,1.153,color,.124,F);
      g.box(s*.718,.547,.112,1.416,.229,.928,color,.099);
      g.at(s*.733,.94,-.172,0,j=>j.box(0,0,0,1.437,.664,.328,color,.125,F),-.21);
      g.at(s*1.172,.906,.08,-s*.09,j=>j.box(0,0,0,.51,.53,.209,s>0?cream:jade,.102,F),-.26,-s*.26);
      for(const t of both) g.cylinder(s*1.392,.102,t*.448,.055,.061,.165,brass,8,M);
    }
  });
}
function table(g,x,z,w,d,top=wood) {
  g.box(x,.507,z,w,.116,d,top,.054,W);
  for(const a of both) for(const k of both) g.box(x+a*w*.412,.236,z+d*k*.377,.073,.47,.073,brass,0,M);
}
function library(g,x,z,yaw,width) {
  const next=rand(3887);
  g.at(x,0,z,yaw,b=>{
    b.box(0,1.679,-.21,width,3.358,.124,walnut);
    for (const s of both)b.box(s*(width*.5-.041),1.684,0,.091,3.327,.566,wood,0,W);
    for(let l=0;l<6;l++){
      const y=.169+l*.62;
      b.box(0,y,0,width,.073,.556,wood);
      b.box(0,y-.041,.256,width-.155,.025,.02,warm,0,L);
      if (l===5)continue;
      for(let j=0;j<width*4.3;j++) {
        const a=-width*.5+.181+j*.201;
        if(l===2 && a>-.45 && a<.45) continue;
        const tall=.257+next()*.256;
        const color=[dark,brass,cream,leather,jade,'#627494'][Math.floor(next()*6)];
        b.box(a,y+.038+tall*.5,.055,.181,tall,.338,color);
        b.box(a,y+.13,.226,.163,.019,.015,'#cca162');
      }
      if(l===2) plant(b,0,y+.04,.068,.59,cream,true);
    }
  });
}
function wallScreen(b,x,y,z,w,rect,material=edge) {
  const h=w*rect[3]/rect[2];
  b.box(x,y,z,w+.206,h+.209,.133,material,.064,M);
  b.box(x,y,z+.067,w+.114,h+.112,.045,black,.021);
  b.sign(x,y,z+.094,w,h,rect);
}

function backWall(g) {
  g.box(0,2.568,-12.75,10.31,5.1,.416,'#1b3044');
  for (const k of both) {
    for(let j=0;j<7;j++){
      g.box(k*(3.952+j*.173),2.568,-12.48,.11,5.1,.15,wood,0,W);
    }
    g.box(k*3.806,2.56,-12.415,.039,4.803,.069,warm,0,L);
  }
  wallScreen(g,0,3.123,-12.383,7.168,screens.board,bronze);
  g.box(0,.675,-12.385,7.686,1.346,.227,walnut);
  for (let j=-8;j<=8;j++)g.box(.425*j,.683,-12.266,.019,1.36,.05,wood);
  g.box(0,1.351,-12.23,7.716,.052,.248,brass,0,M);

}
function office(g) {
  g.box(0,.449,-10,4.386,.832,1.325,walnut,.134,W);
  g.box(0,.484,-9.318,4.105,.69,.07,dark,.032);
  for (const s of both) g.box(1.93*s,.473,-9.267,.048,.692,.03,brass,0,M);
  g.box(0,.902,-10,4.725,.182,1.509,wood,.088,W);
  g.box(0,.829,-10,4.595,.028,1.534,brass,0,M);
  g.box(0,1,-10.057,2.472,.029,1.076,dark,.014);
  chair(g,0,-11.054,'#744130',true);
  terminal(g,-.77,1.019,-9.927,1.263,screens.board,-.25);
  keyboard(g,-.267,1.018,-10.351);
  mug(g,1.081,1.016,-10.374,light);
  files(g,1.894,.997,-10.28,jade);
  g.box(.426,1.163,-9.438,1.079,.318,.097,brass,.031,M);
  g.sign(.426,1.163,-9.381,1.014,.287,screens.plaque);

  g.cylinder(1.668,1.03,-9.739,.281,.262,.057,black,16);
  g.cylinder(1.668,1.333,-9.739,.038,.031,.564,brass,12,M);
  g.cylinder(1.668,1.683,-9.739,.331,.19,.323,'#ffe19d',16,L);
  g.cylinder(1.668,1.524,-9.739,.333,.333,.023,brass,16,M);
  g.oval(1.668,1.869,-9.739,.049,.082,.049,brass);
  couch(g,-5.962,-10.383,half,'#985039');
  table(g,-4.23,-10.463,1.014,2.17,walnut);
  plant(g,-4.23,.576,-11.04,.577,cream,true);
  files(g,-4.23,.569,-9.992,dark);
  library(g,6.27,-10.64,-half,3.38);
  for (const k of both) plant(g,k*6.126,.028,-7.14,1.97,black);
}

function entryFrame(g){
  for(const s of both) {
    const x=s*4.309;
    g.box(x,.362,walls.lobby,5.188,.714,.233,dark);
    g.box(x,.716,walls.lobby,5.197,.094,.29,brass,0,M);
    g.box(x,3.958,walls.lobby,5.185,.436,.247,dark);
    g.box(x,3.794,walls.lobby+.135,5.184,.037,.021,warm,0,L);
    for(let j=0;j<=3;j++) g.box(s*(walls.door+1.72*j),2.03,walls.lobby,
      j===0?.185:.103,4.13,.201,dark,0,M);
    for(let i=0;i<=5;i++) {
      g.box(s*(walls.door+.22*i+.095),2.516,walls.lobby+.102,.107,3.321,.102,wood,0,W);
    }
    g.box(s*(walls.door-.069),1.72,walls.lobby+.144,.039,3.39,.133,brass,0,M);
    plant(g,2.54*s,0,-5.669,1.61,cream);
  }
  g.box(0,3.874,-6.4,3.739,.716,.406,dark,.055);
  g.box(0,3.53,-6.4,3.736,.053,.424,warm,0,L);
  g.sign(0,3.888,-6.185,3.357,.632,screens.door);
}

function trophy(g,x,y,z) {
  g.box(x,y+.155,z,.724,.309,.588,black,.04);
  g.box(x,y+.169,z+.297,.341,.135,.017,brass,0,M);
  g.cylinder(x,y+.443,z,.281,.096,.294,brass,12,M);
  g.cylinder(x,y+.86,z,.128,.411,.58,'#efb749',16,M);
  g.cylinder(x,y+1.164,z,.438,.448,.068,brass,20,M);
  for(const s of both) {
    const a=[x+.323*s,y+1.051,z],b=[x+.575*s,y+1.051,z],c=[x+.509*s,y+.821,z];
    g.rod(a,b,.041,brass,7,M);g.rod(b,c,.042,brass,7,M);
    g.rod(c,[x+.198*s,y+.689,z],.043,brass,7,M);
  }
}
// 会议室与大厅连通。桌边每台平板显示对应工位的屏幕，主位面对入口。
function boardroom(g){
  const {x,z}=hall;
  const length=7.12;
  g.box(x,.1,-17.85,5.64,.18,.64,walnut,.044,W);
  g.box(x,2.432,-17.954,5.673,4.86,.42,'#182e3c');
  for(const s of both){
    for(let j=0;j<4;j++){
      g.box(x+s*(2.02+.21*j),2.411,-17.706,.142,4.82,.173,walnut,.011,W);
    }
    g.box(x+s*1.873,2.44,-17.69,.033,4.55,.069,warm,0,L);
    const pos=x+s*2.32;
    g.box(pos,.563,-17.491,.848,.967,.377,walnut,.038,W);
    g.box(pos,1.055,-17.489,.884,.041,.399,brass,.013,M);
    if(s>0)plant(g,pos,1.08,-17.49,.93,cream,true);
    else{
      const m=pose(pos,1.08,-17.476);
      m[0]=m[5]=m[10]=.608;
      g.local(m,b=>trophy(b,0,0,0));
    }
  }
  wallScreen(g,x,3.43,-17.635,3.42,screens.week,brass);
  g.box(x,1.276,-17.692,3.601,1.177,.102,'#193246',.04);
  for(let j=-8;j<=8;j++)g.box(x+j*.201,1.326,-17.622,.021,1.077,.032,bronze,0,M);
  g.box(x,1.918,-17.615,3.66,.039,.092,warm,0,L);
  // 双层包边的长桌，内侧双支座给腿部留出活动空间。
  for(const s of both){
    g.box(x,.417,z+2.415*s,.63,.792,.472,walnut,.061,W);
    g.box(x,.116,z+2.415*s,1.124,.116,.778,brass,.045,M);
  }
  g.box(x,.824,z,1.993,.118,length,walnut,.055,W);
  g.box(x,.859,z,2.01,.026,length+.01,brass,.012,M);
  g.box(x,.891,z,2.024,.055,length+.03,'#9e5d3c',.027,W);
  g.box(x,.922,z,.55,.019,length-.33,'#153d44',.009,F);
  for(const k of both) {
    g.box(x+k*.273,.933,z,.01,.006,length-.35,brass,0,M);
    g.box(x,.933,z+3.379*k,.548,.006,.013,brass,0,M);
  }
  for(const [id,seat] of seats.entries()){
    const chief=id===12;
    g.at(seat.x,0,seat.z,seat.angle,b=>{
      chair(b,0,-.04,chief?leather:'#224758',chief);
      b.box(0,.924,.681,.764,.014,.491,chief?'#512627':'#182c40',.007,F);
      b.box(-.17,.934,.64,.314,.012,.24,'#ded2b9',.006);
      b.rod([-.054,.945,.53],[-.077,.945,.724],.007,brass,6,M);
      b.cylinder(.264,.937,.555,.068,.068,.022,black,12);
      b.rod([.264,.944,.555],[.24,1.076,.488],.007,edge,6,M);
      b.oval(.235,1.082,.481,.016,.018,.021,black,7,5);
      b.at(.039,1.025,.843,Math.PI,c=>{
        c.box(0,0,0,.342,.201,.021,black,.009,M);
        c.sign(0,0,.0115,.309,.174,chief?screens.board:screens.desk(seating[id]));
      },-.352);
    });
  }
}

function gallery(g){
  const x=-6.951;
  g.box(x,2.421,-15.62,.154,4.868,5.11,'#2b4151');
  g.at(x,0,-15.62,-half,b=>{
    for(let j=0;j<15;j++)b.box(-2.29+j*.32,2.42,.104,.091,4.84,.14,walnut,0,W);
    wallScreen(b,0,2.528,.223,3.936,screens.board,bronze);
    for(const s of both)b.box(0,2.528+s*1.065,.224,3.975,.035,.04,warm,0,L);
  });
}

function meetingFloor(g){
  const {x,z}=hall;
  g.box(x,-.349,-15.64,5.74,.681,5.107,dark,.17);
  g.box(x,-.055,-15.64,5.7,.11,5.1,walnut,0,W);
  g.plane(x,.017,-12.3,5.7,11.79,'#ae7956',W);
  g.plane(x,.019,z,4.858,9.573,'#173a44',MAT.rug);
  for(const s of both){
    g.plane(x+s*2.35,.021,z,.019,9.423,brass,M);
    g.plane(x,.021,z+s*4.7,4.706,.019,brass,M);
  }
}

function wings(g){
  g.box(9.683,2.218,-12.523,5.472,4.41,.556,dark);
  wallScreen(g,9.58,3.332,-12.145,3.548,screens.lab,edge);
  g.box(9.58,1.204,-12.091,4.92,2.38,.398,'#253d52');
  for(const s of both) for(let j=0;j<3;j++) {
    g.box(9.58+s*(2.053+.141*j),2.123,-11.847,.063,3.765,.055,j%2?edge:mint,0,j%2?M:L);
  }
  for(let k=0;k<3;k++)g.cylinder(9.58,.132+.094*k,-10.1,1.278-.096*k,1.276-.096*k,.119,k===1?mint:edge,32,k===1?L:M);
  g.cylinder(9.58,.404,-10.1,.962,.962,.06,'#296875',32);
  g.box(10.914,.598,-9.269,.102,1.18,.094,edge,0,M);
  g.at(10.914,1.54,-9.269,-.43,b=>wallScreen(b,0,0,0,1.211,screens.robot));
  for (const s of both) {
    plant(g,s*11.803,0,-5.658,2.319);
    plant(g,s*11.795,0,7.693,2.383,dark);
    plant(g,s*4.749,0,10.203,2.211);
    couch(g,s*9.37,10.293,Math.PI,s===1?leather:jade);
  }
}
function robot(g) {
  g.oval(0,.146,0,.476,.636,.396,'#c1dbec',18,10,M);
  g.cylinder(0,.368,0,.404,.536,.215,edge,16);
  g.box(0,.791,0,1.14,.827,.871,'#e8f2f9',.319,M);
  g.box(0,.775,.317,.968,.575,.392,'#0b2038',.19);
  for(const s of both){
    g.oval(s*.181,.792,.512,.061,.128,.027,mint,10,9,L);
    g.oval(s*.585,.778,0,.105,.231,.218,jade,12,9,M);
    g.oval(s*.656,.778,0,.044,.143,.113,mint,10,7,L);
    g.at(s*.522,.102,0,0,b=>b.oval(0,0,0,.126,.289,.175,'#e8f3fc',12,8,M),.28,s*.35);
  }
  g.box(0,.115,.392,.262,.096,.034,jade,.015);
  g.box(0,.115,.412,.163,.03,.023,mint,0,L);
  g.rod([0,1.027,0],[0,1.39,0],.023,dark);
  g.oval(0,1.39,0,.069,.069,.069,'#ffab55',10,6,L);
}
function marketWall(g,s) {
  g.at(s*12.1,0,.4,-s*half,b=>{
    b.box(0,2.24,0,5.674,4.45,.486,dark,.103);
    wallScreen(b,0,2.627,.263,5.203,screens.market,bronze);
    wallScreen(b,0,1.017,.263,5.203,screens.tape);
    b.box(0,4.04,.295,4.411,.046,.063,warm,0,L);
  });
}

function interrupts(cam,target,x,z,radius) {
  const vx=cam.eye[0]-target.x, vz=cam.eye[2]-target.z, len=vx*vx+vz*vz;
  if (len<.3) return false;
  const s=((x-target.x)*vx+(z-target.z)*vz)/len;
  if(s<.025 || s>1.14 || 1+(cam.eye[1]-1)*s>2.4) return false;
  return Math.hypot(x-target.x-s*vx,z-target.z-s*vz)<radius;
}

export async function scene(engine,pause,team='studio',boss='ink') {
  const decoded=Promise.all(['cast','outfits','muse','fashion'].map(async name=>{
    const img=new Image();
    img.src=`/office-${name}.webp`;
    await img.decode();
    return img;
  })).catch(()=>null);
  const display=makeScreens();
  const staticPart={shadow:false}, clear={shadow:false,alpha:true};
  engine.build(office);
  const rear=engine.build(backWall);
  const annex=engine.build(wings);
  const chamber=engine.build(boardroom);
  const partition=engine.build(gallery);
  const bot=engine.build(robot,staticPart);
  const side=both.map(s=>{
    const windows=engine.build(b=>railing(b,walls.x*s,s<0?-3.45:-.9,s<0?29.5:24.4,-s*half));
    const tv=engine.build(g=>marketWall(g,s));
    const frame=engine.build(g=>{
      for(let j=0;j<5;j++)g.box(s*walls.side,2,-12.86+j*1.61,.15,4.01,.107,dark);
      g.box(s*walls.side,.36,-9.716,.175,.707,6.74,dark);
      g.box(s*walls.side,3.965,-9.716,.175,.341,6.74,dark);
    });
    const glass=engine.build(g=>g.at(s*walls.side,2.18,-9.72,half,b=>b.face(0,0,0,6.55,3.14,'#91d6f8',MAT.glass)),clear);
    const pane=engine.build(g=>g.face(s*4.307,2.241,-6.393,5.152,3.021,'#a1ddee',MAT.glass),clear);
    const door=engine.build(g=>{
      g.box(s*.826,1.752,0,.056,3.493,.057,brass,0,M);
      g.box(s*.642,1.29,.055,.031,.763,.041,brass,0,M);
      g.box(0,1.07,0,1.641,.06,.028,cream);
    },staticPart);
    const window=engine.build(g=>g.face(0,1.735,0,1.674,3.48,'#9de1f0',MAT.glass),clear);
    return {s,windows,tv,frame,glass,pane,door,window};
  });
  const entryWall=engine.build(g=>{
    railing(g,0,walls.near,25.2,Math.PI,true);
    g.at(0,0,10.899,Math.PI,b=>{
      b.box(0,2.328,0,6.184,4.58,.356,dark,.074);
      for(const s of both)for(let j=0;j<4;j++)b.box(s*(2.446+j*.165),2.35,.2,.101,4.53,.146,wood,0,W);
      wallScreen(b,0,2.874,.192,4.477,screens.brand,bronze);
      wallScreen(b,0,1.233,.196,3.314,screens.wall);
    });
  },staticPart);
  const glazing=engine.build(g=>railing(g,2.85,walls.far,19.5,0,true));
  const frame=engine.build(entryFrame);
  let player=chairman(engine,boss);
  const chiefs=new Map([[boss,player]]);
  function changeBoss(key) {
    if(!chiefs.has(key))chiefs.set(key,chairman(engine,key));
    player(null,0,null,false);
    player=chiefs.get(key);
  }
  const furniture=[];
  engine.build(g=>{
    for(const s of both){
      for (const [x,z] of [[11.8,7.74],[11.8,-5.67],[4.78,10.43],[2.54,-5.67],[6.14,-7.14]]) g.shadow(s*x,.035,z,2.28,2.27,.49);
      g.shadow(s*9.37,.031,10.2,6.38,2.68,.68);
      g.shadow(s*4.35,.029,-6.4,7.9,1.48,.45);
    }
    g.shadow(hall.x,.031,hall.z,4.281,9.16,.75);
    for(const seat of seats)g.shadow(seat.x,.033,seat.z,1.85,1.61,.64);
    g.shadow(0,.03,-10.26,8.61,3.87,.71);
    g.shadow(-5.88,.033,-10.36,3.091,5.1);
    g.shadow(9.58,.437,-10.1,1.74,1.74,.56);
  },clear);
  for(const d of desks) {
    const table=engine.build(g=>workstation(g,d));
    const contact=engine.build(g=>{
      g.shadow(d.x,.023,d.z,5.605,2.892,.67);
      g.shadow(d.x+.407*d.side,.027,d.z-.831,2.424,2.072,.519);
    },clear);
    const animate=staff(engine,d.i,team);
    furniture.push({d,table,contact,animate,models:new Map([[modelFor(d.i,team),animate]])});
    if (d.i%3===2) await pause();
  }
  const marker=engine.build(g=>{
    for(let k=0;k<16;k++)g.at(0,0,0,k*Math.PI/8,b=>b.box(0,0,.409,.101,.024,.035,warm,0,L));
  },staticPart);
  const trail=Array.from({length:14},()=>engine.build(g=>g.cylinder(0,0,0,.051,.051,.013,warm,8,L),staticPart));
  engine.build(floor,staticPart);
  engine.build(city,staticPart);
  const sheets=await decoded;
  if(!sheets) throw Error('角色材质加载失败，请重新进入 3D 公司');
  await pause();
  engine.uploadCast(sheets);
  engine.bake();
  // 只在首次换装时构建差异角色。准备期间继续显示当前阵容，最后一次性切换。
  let swap=0;
  async function changeTeam(team) {
    const request=++swap;
    for(const {d,models} of furniture) {
      const key=modelFor(d.i,team);
      if(models.has(key))continue;
      await pause();
      if(request!==swap)return false;
      models.set(key,staff(engine,d.i,team));
    }
    for(const item of furniture) {
      const next=item.models.get(modelFor(item.d.i,team));
      if(next===item.animate)continue;
      item.animate(0,0,null,false,false,true);
      item.animate=next;
    }
    return true;
  }
  let slide=0;
  function update(cam,state,dt) {
    const {person,subject,mode,t,work,goal,steps}=state;
    const preview=state.panel==='looks',meeting=state.meeting;
    const close=meeting?.phase==='talk' && meeting.view==='auto';
    chamber.featured=!!close;
    if(close)cam.close=.82;
    const focus=preview?state.look:state.focus;
    const map=mode==='map' && !preview && !meeting && focus!==14;
    entryWall.shown=cam.eye[2]<10.57 && !map;
    glazing.shown=cam.eye[2]>-12.91 && !map;
    rear.shown=cam.eye[2]>-12.1;
    chamber.shown=cam.inFrame(hall.x,1.8,hall.z,6.7);
    partition.shown=!map && cam.eye[0]< -walls.side;
    annex.shown=bot.shown=cam.eye[2]>-11.91 || map;
    const inside=!meeting && person.z<walls.lobby+.45 && Math.abs(person.x)<walls.side;
    frame.shown=!map && !inside && cam.eye[2]>walls.lobby;
    const walkingIn=(meeting && meeting.phase!=='talk') || Math.abs(person.x)<2.08 && Math.abs(person.z-walls.lobby)<2.9;
    slide=mix(slide,walkingIn?1:0,1-Math.exp(-10*dt));
    for(const a of side) {
      a.windows.shown=a.s*cam.eye[0]<12.01 && !map;
      a.tv.shown=a.s*cam.eye[0]<11.48;
      a.frame.shown=a.glass.shown=!map && (meeting?meeting.framing!=='walking':
        (cam.eye[0]*a.s-walls.side)*(person.x*a.s-walls.side)>=0);
      a.pane.shown=a.window.shown=a.door.shown=frame.shown;
      a.window.model=a.door.model=pose(a.s*(.852+slide*1.707),0,walls.lobby);
    }
    bot.model=pose(9.58,1.288+.078*Math.sin(2.1*t),-10.1,-.235+.168*Math.sin(t*1.24));
    const hidden=state.hiddenDesks;
    hidden?.clear();
    for(const {d,table,contact,animate} of furniture) {
      const cut=!map && d.i!==focus && d.i!==state.nearDesk && (!cam.inFrame(d.x,1.14,d.z-.32,3.25) ||
        interrupts(cam,subject,d.x,d.z-.32,1.98));
      if (cut) hidden?.add(d.i);
      table.featured=!preview && d.i===focus;
      if (table.featured) {
        const away=Math.hypot(cam.eye[0]-d.x,cam.eye[2]-d.z+.8);
        cam.close=clamp((3.73-away)*.8,0,1);
      }
      table.shown=contact.shown=!cut && !(preview && d.i===focus);
      const actor=state.staff?.[d.i];
      const point=meeting?.motion[d.i];
      const away=meeting?!point || !cam.inFrame(point.x,1,point.z,1.44):cut;
      const passive=preview && d.i===focus || meeting;
      animate(t,dt,person,d.i===focus,work,away,passive?{role:actor?.role}:actor,state.reduced,point);
    }
    marker.shown=!!goal;
    if (goal) marker.model=pose(goal.x,.07,goal.z,t*.7);
    let seg=0, a=person, offset=.3+(t*1.28)%.51;
    for(const bead of trail) {
      while(seg<steps.length && distance(a,steps[seg])<offset) {
        offset-=distance(a,steps[seg]);a=steps[seg++];
      }
      bead.shown=seg<steps.length;
      if(!bead.shown) continue;
      const b=steps[seg],k=offset/Math.max(.001,distance(a,b));
      bead.model=pose(mix(a.x,b.x,k),.059,mix(a.z,b.z,k));
      offset+=.51;
    }
    if(meeting){
      const chief=meeting.motion[12];
      player(chief,t,cam,!!chief && meeting.framing!=='chair',chief?.featured);
    }else if(preview){
      // 只在本帧使用展示位置，离开展示时恢复老板在办公室里的坐标和朝向。
      cam.close=1;
      player({x:0,z:7,angle:0,stride:0,moving:0},t,cam,focus===12,true);
    }else player(person,t,cam,mode!=='first' && focus==null);
  }
  return {update,changeTeam,changeBoss,meeting:m=>display.meeting(m,engine.upload),feed:data=>display.update(data,engine.upload),dispose(){swap++;display.dispose();}};
}
