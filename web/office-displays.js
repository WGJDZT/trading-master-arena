/* 一个本地图集驱动物理屏幕与门牌。不生成示例价格、交易或行情。 */
import {cash,signed,tint,valid,percent,sortRows} from './office-data.js';
export const screens={
  board:[0,0,1280,576], brand:[1280,0,768,288], door:[1280,288,768,160],
  lab:[1280,448,384,128],week:[1664,448,384,128],
  desk:i=>[(i%4)*512,576+Math.floor(i/4)*288,512,288],
  tape:[0,1440,1536,312],robot:[1536,1440,512,312],
  mark:[0,1752,512,296],market:[512,1752,1024,296],
  plaque:[1536,1752,512,148], wall:[1536,1900,512,148]
};
export const gold='#ffdb90';
export function makeScreens() {
  const surface=document.createElement('canvas');
  surface.width=surface.height=2048;
  const c=surface.getContext('2d',{alpha:false});
  const ink='#f1f7ff', dim='#94b0c8', pale='#9bebed';
  function block(rect,draw,bg='#0d1d32'){
    const [x,y,w,h]=rect;
    c.save(); c.translate(x,y);c.beginPath();c.rect(0,0,w,h);c.clip();
    fill(0,0,w,h,bg);
    draw(w,h);
    c.restore();
  }
  function fill(x,y,w,h,color){
    c.fillStyle=color;c.fillRect(x,y,w,h);
  }
  function text(str,x,y,size,color=ink,align='left',max) {
    c.font=`600 ${size}px "Segoe UI","Microsoft YaHei",sans-serif`;
    c.textBaseline='middle';c.textAlign=align;c.fillStyle=color;
    if (max) c.fillText(str,x,y,max); else c.fillText(str,x,y);
  }
  function emblem(x,y,s,col) {
    c.save();c.translate(x,y);c.scale(s/100,s/100);
    c.fillStyle=col;
    for(let i=0;i<3;i++){
      c.beginPath();c.moveTo(i*29,51-i*19);c.lineTo(i*29+22,36-i*19);
      c.lineTo(i*29+22,86);c.lineTo(i*29,86);c.fill();
    }
    c.restore();
  }
  function sign(rect,label,small) {
    block(rect,(w,h)=>{
      text(label,w/2,h*.39,h*.435,gold,'center',w*.89);
      text(small,w/2,h*.8,h*.168,'#cfb589','center',w*.82);
    },'#202936');
  }
  function fixed(){
    sign(screens.door,'老板办公室','E X E C U T I V E   O F F I C E');
    sign(screens.lab,'算法实验室','A L G O   L A B');
    sign(screens.week,'交易会议室','T R A D I N G   D E S K');
    sign(screens.plaque,'董事长','C H A I R M A N');
    sign(screens.wall,'交易大厅','T R A D I N G   F L O O R');
    block(screens.brand,()=>{
      emblem(64,68,163,gold);
      text('股市基咪斗',478,117,89,ink,'center');
      text('T R A D I N G    A R E N A',475,207,26,gold,'center');
    },'#11263b');
    block(screens.mark,()=>{
      emblem(193,29,150,gold);
      text('股市基咪斗',256,216,56,gold,'center');
    },'#163d4e');
  }
  function board(data) {
    block(screens.board,()=>{
      emblem(36,26,60,gold);
      text('全员业绩',115,54,44);
      text(data?.label || '等待日结',375,57,27,dim);
      text('总权益',835,56,28,dim);
      text(data?cash(data.equity):'—',1240,54,45,gold,'right',292);
      fill(36,100,1208,2,'#51607b');
      for (const x of [38,662]) {
        text('策略',x+58,142,25,dim);
        text('账户权益',x+373,142,25,dim,'right');
        text(data?.period||'盈亏',x+567,142,25,dim,'right');
      }
      if (!data) return;
      const order=sortRows(data.rows,'day');
      order.slice(0,12).forEach((r,i)=>{
        const x=i<6?38:662,y=205+(i%6)*62;
        if (i%2===0) fill(x-4,y-27,583,55,'#182e44');
        text(String(i+1).padStart(2,'0'),x,y,26,i<3?gold:dim);
        text(r.name,x+58,y,31,ink,'left',146);
        text(cash(r.ok?r.a.equity:null),x+373,y,29,ink,'right',164);
        text(signed(r.day),x+567,y,29,tint(r.day),'right',176);
      });
    });
  }
  function terminal(row,i) {
    block(screens.desk(i),()=>{
      fill(0,0,512,66,'#192c44');
      text(String(i+1).padStart(2,'0'),21,33,30,gold);
      text(row?.name||'同步中',96,33,32,ink,'left',196);
      text(row?.a.status||'',485,35,23,pale,'right',174);
      if (!row) return;
      text(row.label,24,107,25,dim);
      text(signed(row.day),482,107,42,tint(row.day),'right',245);
      const history=[...(row.a.reviews||[])].reverse().filter(n=>valid(n.day_pnl));
      fill(23,149,465,2,'#314660');
      text('持仓',25,186,23,dim);
      text(row.holdings?row.a.positions+' 只':'—',155,186,23);
      text('仓位',287,186,23,dim);
      text(percent(row.weight,1),482,186,23,ink,'right');
      fill(24,223,460,12,'#354b62');
      if (valid(row.weight)) fill(24,223,460*Math.min(1,row.weight),12,pale);
      text(history.length ? '最近日结' : '等待日结',24,261,18,dim);
      history.slice(-3).forEach((n,j)=>text(signed(n.day_pnl),227+j*126,261,19,tint(n.day_pnl),'right',116));
    });
  }
  function lab(data){
    const g=data?.greedy;
    block(screens.robot,()=>{
      text('贪心算法',26,49,43,pale);
      text('独立模拟',482,49,26,gold,'right');
      fill(26,94,455,2,'#39596f');
      text('权益',26,143,29,dim);text(cash(g?.equity),482,143,40,ink,'right');
      text('累计',26,213,29,dim);text(signed(g?.pnl),482,213,40,tint(g?.pnl),'right');
      text(g?.position?.name || (g?'空仓':'等待连接'),28,274,26);
      text(g?.status || '',482,274,22,dim,'right',240);
    });
  }
  function market(data) {
    const m=data?.market||{};
    block(screens.market,()=>{
      text('市场宽度',34,56,41,ink);
      text(valid(m.breadth)?m.breadth+'%':'—',978,56,44,gold,'right');
      const hist=m.histogram||[];
      const max=Math.max(1,...hist);
      const w=953/hist.length;
      hist.forEach((v,i)=>{
        const h=v/max*149;
        fill(37+w*i,254-h,w-10,h,tint(i-Math.floor(hist.length/2)));
      });
      fill(36,255,953,2,dim);
    });
  }
  function tape(data){
    const m=data?.market||{};
    block(screens.tape,()=>{
      text('全市场',42,53,39,gold);
      text(data?.o.phase || '',246,53,32,dim,'left',250);
      const stats=[['上涨',m.advance,tint(1)],['下跌',m.decline,tint(-1)],['平盘',m.flat,ink]];
      stats.forEach(([key,count,color],i)=>{
        text(key,650+i*293,53,30,dim);
        text(count??'—',859+i*293,53,44,color,'right');
      });
      fill(40,108,1456,2,'#39546c');
      text('参赛权益',41,166,33,dim);
      text(data?cash(data.equity):'—',41,242,62);
      text(data?.period||'当日盈亏',620,166,33,dim);
      text(signed(data?.pnl),620,242,62,tint(data?.pnl));
      text('持仓占比',1217,166,33,dim);
      text(data?.equity>0 && valid(data.invested)?percent(data.invested/data.equity,1):'—',1217,242,62,pale);
    });
  }
  let prior=[];
  function update(data,upload){
    const rows=data?.rows||[],g=data?.greedy,m=data?.market||{};
    const signatures=[],regions=[];
    function changed(values) {
      const key=JSON.stringify(values);
      const i=signatures.length;
      signatures.push(key);
      return i>=prior.length || key!==prior[i];
    }
    if(!prior.length) fixed();
    if(changed([data?.label,data?.period,data?.equity,rows.map(r=>[r.name,r.day,r.ok,r.a.equity])])) {
      board(data);regions.push(screens.board);
    }
    if(changed([g?.equity,g?.pnl,g?.position?.name,g?.status])) {
      lab(data);regions.push(screens.robot);
    }
    if(changed([m.histogram,m.breadth])) {
      market(data);regions.push(screens.market);
    }
    if(changed([m.advance,m.decline,m.flat,data?.o.phase,data?.period,
        data?.equity,data?.pnl,data?.invested])) {
      tape(data);regions.push(screens.tape);
    }
    for (let i=0;i<12;i++) {
      const r=rows[i];
      if (!changed(r && [r.id,r.name,r.label,r.day,r.weight,r.holdings?.length,r.a.status,
          r.a.reviews?.map(n=>n.day_pnl)])) continue;
      terminal(r,i);regions.push(screens.desk(i));
    }
    if (regions.length) upload(surface,prior.length?regions:null);
    prior=signatures;
  }
  function meeting(info,upload){
    if(!info)sign(screens.week,'交易会议室','T R A D I N G   D E S K');
    else block(screens.week,()=>{
      const {agenda,index,phase}=info,item=agenda.items[index];
      text(agenda.title,192,37,35,gold,'center');
      const speaker=item.i===12?'老板 · '+item.tag:item.name+' 汇报';
      text(phase==='enter'?'请各位入座':phase==='leave'?'会议结束':speaker,192,88,26,pale,'center',360);
      fill(0,121,384*(index+1)/agenda.items.length,6,gold);
    },'#122c3a');
    upload(surface,[screens.week]);
  }
  return {update,meeting,dispose(){surface.width=surface.height=1;}};
}
