/* 曲面顶点按从上到下、从正面向右排列，闭合处共享切线与法线。 */
import {MAT,rgb,cross,unit} from './office-model.js';

export function surface(g,rows,color,mat,closed=true) {
  const h=rows.length,w=rows[0].length,base=g.count,tone=rgb(color);
  const count=closed?w:w-1;
  if(g.part) (g.rings??=[]).push({base,first:g.indices.length,h,w,count});
  for(let y=0;y<h;y++){
    const row=rows[y],up=rows[Math.max(0,y-1)],down=rows[Math.min(h-1,y+1)];
    for(let x=0;x<w;x++){
      const p=row[x],a=up[x],b=down[x];
      const l=row[x?x-1:closed?w-1:0],r=row[x+1<w?x+1:closed?0:x];
      const dx=b[0]-a[0],dy=b[1]-a[1],dz=b[2]-a[2];
      const ux=r[0]-l[0],uy=r[1]-l[1],uz=r[2]-l[2];
      const nx=dy*uz-dz*uy,ny=dz*ux-dx*uz,nz=dx*uy-dy*ux;
      const len=Math.hypot(nx,ny,nz)||1;
      if(p[5]){
        const k=g.count*4;
        for(let j=0;j<4;j++)g.flex[k+j]=p[5][j];
      }
      g.vertex(p[0],p[1],p[2],nx/len,ny/len,nz/len,p[6]||tone,p[3]??x/w,p[4]??y/(h-1),mat);
    }
    if(y===0)continue;
    const k=base+(y-1)*w;
    for(let x=0;x<count;x++) {
      const a=k+x,b=k+(x+1)%w;
      g.rect(a,a+w,b+w,b);
    }
  }
}

// 远景只改变三角形的连接，保留首末行、接缝和同一批关节顶点。
// 不需要第二次上传人物模型，远近切换时也不用重新生成几何。
export function distantIndices(g) {
  if(!g.rings)return [];
  const coarse=[];
  let cursor=0;
  for(const {base,first,h,w,count,reverse} of g.rings){
    while(cursor<first)coarse.push(g.indices[cursor++]);
    // 远处的高密度头模保留鼻尖中线和嘴唇接缝，按更大的步长连接。
    const joint=(g.coords[base*12+11]>>4)-1;
    const small=joint>=13 && w<15;
    const head=joint===1,face=head && w>=64;
    const dx=face?8:w>=36?4:w>=15 || small || head && w>=7?3:2;
    const dy=face?4:head && h>10 || w>=18 && h>18?3:h>8 || small || reverse?2:1;
    for(let y=0;y<h-1;y+=dy){
      const row=base+y*w,next=base+Math.min(y+dy,h-1)*w;
      for(let x=0;x<count;x+=dx){
        const right=Math.min(x+dx,count)%w;
        if(reverse)coarse.push(row+x,row+right,next+right,next+right,next+x,row+x);
        else coarse.push(row+x,next+x,next+right,next+right,row+right,row+x);
      }
    }
    cursor=first+(h-1)*count*6;
  }
  while(cursor<g.indices.length)coarse.push(g.indices[cursor++]);
  return coarse;
}

// 每一截为 [高度、左右半宽、前后半深、前移、侧移]，支持收腰和前后弯曲。
export function loft(g,sections,color,n=14,mat=MAT.fabric) {
  const rings=sections.map(([y,rx,rz,dz=0,dx=0])=>Array.from({length:n},(_,i)=>{
    const a=2*Math.PI*i/n;
    return [dx+rx*Math.sin(a),y,dz+rz*Math.cos(a)];
  }));
  surface(g,rings,color,mat);
}

// 发束中心线是三次贝塞尔曲线，沿切线旋转椭圆截面，逐渐收尖。
// 输入为角色头部的局部毫米坐标。带负号的纵向纹理坐标标记会随转头摆动的长发。
export function lock(g,paint,points,width,thickness,normal,swing=0) {
  const [a,b,c,d]=points;
  const rows=[],long=width>21||swing>.4;
  const steps=long?10:8;
  for(let j=0;j<=steps;j++) {
    const t=j/steps,v=1-t;
    const p=[],axis=[];
    for(let k=0;k<3;k++) {
      p[k]=v*v*v*a[k]+3*v*t*(v*b[k]+t*c[k])+t*t*t*d[k];
      axis[k]=v*v*(b[k]-a[k])+2*t*v*(c[k]-b[k])+t*t*(d[k]-c[k]);
    }
    const tangent=unit(axis);
    const across=unit(cross(normal,tangent)),out=cross(tangent,across);
    const radius=(.37+.98*Math.sin(Math.PI*Math.pow(t,.74)))*Math.pow(v,.71)+.004;
    const row=[];
    for(let q=0;q<8;q++){
      const u=q*Math.PI/4,side=Math.sin(u),crest=Math.cos(u);
      const x=width*side*radius,z=thickness*crest*radius;
      const at=k=>(p[k]+x*across[k]+z*out[k])*.001;
      const light=.79+.16*Math.sin(t*3.1)+.116*crest-.08*side*side;
      row.push([at(0),at(1),at(2),side*.5+.5,swing?-t*swing:t,null,
        paint(side,t,light)]);
    }
    rows.push(row);
  }
  surface(g,rows,'#ffffff',MAT.hair);
}
