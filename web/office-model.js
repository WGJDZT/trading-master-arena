/* 本地生成网格。模型坐标、摄像机与拾取都使用同一个右手坐标系。 */
export const ID = new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]);
export const unit = v => {
  const d = Math.hypot(...v) || 1;
  return [v[0]/d,v[1]/d,v[2]/d];
};
export const cross = (a,b) => [
  a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]
];
export const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
export function mul(a,b,c=new Float32Array(16)) {
  for (let i=0;i<16;i+=4) for (let j=0;j<4;j++) {
    c[i+j]=a[j]*b[i]+a[j+4]*b[i+1]+a[j+8]*b[i+2]+a[j+12]*b[i+3];
  }
  return c;
}
export function pose(x=0,y=0,z=0,yaw=0,pitch=0,roll=0,m=new Float32Array(16)) {
  const a=Math.cos(yaw), b=Math.sin(yaw), c=Math.cos(pitch), d=Math.sin(pitch);
  const e=Math.cos(roll), f=Math.sin(roll);
  m[0]=a*e+b*d*f;m[1]=c*f;m[2]=a*d*f-b*e;m[3]=0;
  m[4]=b*d*e-a*f;m[5]=c*e;m[6]=a*d*e+b*f;m[7]=0;
  m[8]=b*c;m[9]=-d;m[10]=a*c;m[11]=0;
  m[12]=x;m[13]=y;m[14]=z;m[15]=1;
  return m;
}

function view(eye,side,up,back) {
  return new Float32Array([side[0],up[0],back[0],0,side[1],up[1],back[1],0,
    side[2],up[2],back[2],0,-dot(side,eye),-dot(up,eye),-dot(back,eye),1]);
}
export function sunMatrix(light) {
  const right=unit(cross([0,1,0],light)), up=unit(cross(light,right));
  const box=new Float32Array([1/20,0,0,0, 0,1/20,0,0, 0,0,-1/34,0, 0,0,0,1]);
  return mul(box,view([0,0,0],right,up,light));
}
export function camera(x,y,z,yaw,pitch,length,fov,width,height,shift=0,lift=0) {
  const sin=Math.sin(yaw), cos=Math.cos(yaw), c=Math.cos(pitch), s=Math.sin(pitch);
  const side=[cos,0,-sin], back=[sin*c,s,cos*c], up=cross(back,side);
  const eye=[x+length*back[0],y+length*back[1],z+length*back[2]];
  const near=.075, far=184, aspect=width/height, scale=1/Math.tan(fov/2);
  const projection=new Float32Array([
    scale/aspect,0,0,0, 0,scale,0,0, -shift,-lift,-(far+near)/(far-near),-1,
    0,0,-2*far*near/(far-near),0
  ]);
  const vp=mul(projection,view(eye,side,up,back));
  function project(x,y,z) {
    const w=x*vp[3]+y*vp[7]+z*vp[11]+vp[15];
    if (w<=near) return null;
    return {x:width*(1+(x*vp[0]+y*vp[4]+z*vp[8]+vp[12])/w)*.5,
      y:height*(1-(x*vp[1]+y*vp[5]+z*vp[9]+vp[13])/w)*.5, w};
  }
  function ray(px,py) {
    const u=((2*px/width-1)-shift)*aspect/scale, v=((1-2*py/height)-lift)/scale;
    return side.map((a,i)=>a*u+up[i]*v-back[i]);
  }
  function plane(px,py,h=0) {
    const dir=ray(px,py), d=(h-eye[1])/dir[1];
    return d>0 && d<100 ? {x:eye[0]+dir[0]*d,z:eye[2]+dir[2]*d} : null;
  }
  // 对整个工位做保守的视锥裁剪。侧栏打开时，投影中心不在画面中心。
  const sx=scale/aspect,rx=Math.hypot(sx,1-shift),lx=Math.hypot(sx,1+shift);
  const ty=Math.hypot(scale,1-lift),by=Math.hypot(scale,1+lift);
  function inFrame(x,y,z,radius) {
    const a=x-eye[0], b=y-eye[1], c=z-eye[2];
    const depth=-(a*back[0]+b*back[1]+c*back[2]);
    if (depth+radius<near || depth-radius>far) return false;
    const u=(a*side[0]+b*side[1]+c*side[2])*sx+shift*depth;
    const v=(a*up[0]+b*up[1]+c*up[2])*scale+lift*depth;
    return u<=depth+radius*rx && -u<=depth+radius*lx && v<=depth+radius*ty && -v<=depth+radius*by;
  }
  return {vp,eye,side,up,back,scale,shift,lift,project,ray,plane,inFrame};
}

export const MAT = {solid:0, lamp:1, sign:2, rug:3, wood:4, metal:5, shade:6, glass:7,
  tower:8, floor:9, fabric:10, road:11, print:12, halo:13, portrait:14, hair:15};
export const JOINTS=25;
const palette=new Map();
export function rgb(s) {
  if (palette.has(s)) return palette.get(s);
  const c=typeof s==='number' ? s : parseInt(s.slice(1),16);
  const v=[(c>>16&255)/255,(c>>8&255)/255,(c&255)/255];
  palette.set(s,v);
  return v;
}
const faces=[[2,0,1,1],[2,0,1,-1],[0,1,2,1],[0,1,2,-1],[1,2,0,1],[1,2,0,-1]];
const tau=2*Math.PI;

export class Mesh {
  constructor() {
    this.coords=[];
    this.indices=[];
    this.transform=ID;
    this.part=0;
  }
  get count(){return this.coords.length/12;}
  vertex(x,y,z,nx,ny,nz,color,u,v,material) {
    const m=this.transform;
    this.coords.push(m[0]*x+m[4]*y+m[8]*z+m[12], m[1]*x+m[5]*y+m[9]*z+m[13], m[2]*x+m[6]*y+m[10]*z+m[14],
      m[0]*nx+m[4]*ny+m[8]*nz, m[1]*nx+m[5]*ny+m[9]*nz, m[2]*nx+m[6]*ny+m[10]*nz,
      color[0],color[1],color[2],u,v,material+this.part);
  }
  // 材质低四位保持不变，人物关节号写到同一顶点属性的高位。
  joint(i,draw) {
    const prev=this.part;
    this.part=(i+1)*16;
    draw(this);
    this.part=prev;
  }
  local(matrix, draw) {
    const old=this.transform;
    this.transform=mul(old,matrix);
    draw(this);
    this.transform=old;
  }
  at(x,y,z,yaw,draw,pitch=0,roll=0) {
    this.local(pose(x,y,z,yaw,pitch,roll),draw);
  }
  rect(a,b,c,d) {
    this.indices.push(a,b,c,c,d,a);
  }
  box(x,y,z,w,h,d,color,radius=0,material=0) {
    const center=[x,y,z], ext=[w*.5,h*.5,d*.5], c=rgb(color);
    const r=Math.max(0,Math.min(radius,.98*Math.min(...ext))), m=r ? 4 : 2;
    const a=[0,0,0], normal=[0,0,0];
    for (const [i,j,k,sign] of faces) {
      const base=this.count;
      for (let v=0;v<m;v++) for (let u=0;u<m;u++) {
        a[i]=sign*ext[i];normal[i]=sign;
        a[j]=sign*(u===0 ? -ext[j] : u===m-1 ? ext[j] : u===1 ? -ext[j]+r : ext[j]-r);
        a[k]=v===0 ? -ext[k] : v===m-1 ? ext[k] : v===1 ? -ext[k]+r : ext[k]-r;
        normal[j]=r && (u===0 || u===3) ? (u===0 ? -sign : sign) : 0;
        normal[k]=r && (v===0 || v===3) ? (v===0 ? -1 : 1) : 0;
        const len=1/Math.sqrt(1+normal[j]**2+normal[k]**2);
        for (let t=0;t<3;t++) a[t]-=normal[t]*r*(1-len);
        this.vertex(a[0]+center[0],a[1]+center[1],a[2]+center[2],
          normal[0]*len,normal[1]*len,normal[2]*len,c,a[j],a[k],material);
        if (u && v) {
          const p=base+v*m+u;
          this.rect(p-m-1,p-m,p,p-1);
        }
      }
    }
  }
  oval(x,y,z,rx,ry,rz,color,m=12,n=8,mat=0) {
    const base=this.count,c=rgb(color);
    // 人物上的耳饰和指甲也复用远景索引。这里的纬线从下往上，绕序与放样曲面相反。
    if(this.part)(this.rings??=[]).push({base,first:this.indices.length,h:n+1,w:m,count:m,reverse:true});
    for (let j=0;j<=n;j++) {
      const lat=(j/n-.5)*Math.PI, s=Math.sin(lat), r=Math.cos(lat);
      for (let i=0;i<m;i++) {
        const lon=i*tau/m, a=r*Math.sin(lon),b=r*Math.cos(lon);
        const l=1/Math.hypot(a/rx,s/ry,b/rz);
        this.vertex(x+a*rx,y+s*ry,z+b*rz,a*l/rx,s*l/ry,b*l/rz,c,i/m,j/n,mat);
        if (j) {
          const p=base+j*m+i, q=i===m-1 ? p-m+1 : p+1;
          this.rect(p-m,q-m,q,p);
        }
      }
    }
  }
  cylinder(x,y,z,rb,rt,h,color,m=12,mat=0) {
    const c=rgb(color),base=this.count, incline=(rb-rt)/h, len=1/Math.hypot(1,incline);
    for (let i=0;i<m;i++) {
      const angle=i*tau/m, a=Math.sin(angle),b=Math.cos(angle);
      const bottom=y-h*.5,top=y+h*.5;
      this.vertex(x+rb*a,bottom,z+rb*b,a*len,incline*len,b*len,c,i/m,0,mat);
      this.vertex(x+rt*a,top,z+rt*b,a*len,incline*len,b*len,c,i/m,1,mat);
      this.vertex(x+rb*a,bottom,z+rb*b,0,-1,0,c,a,b,mat);
      this.vertex(x+rt*a,top,z+rt*b,0,1,0,c,a,b,mat);
      const l=base+4*i,r=base+4*((i+1)%m);
      this.rect(l,r,r+1,l+1);
      if (i && i<m-1) this.indices.push(base+2,r+2,l+2,base+3,l+3,r+3);
    }
  }
  rod(a,b,r,color,m=8,mat=0,r2=r) {
    const d=b.map((v,i)=>v-a[i]), l=Math.hypot(...d);
    if (l<.0001) return;
    const v=unit(d), w=unit(cross(Math.abs(v[1])>.97 ? [1,0,0] : [0,1,0],v)),u=cross(v,w);
    const center=a.map((c,i)=>c+d[i]*.5);
    this.local(new Float32Array([...u,0,...v,0,...w,0,...center,1]), g=>g.cylinder(0,0,0,r,r2,l,color,m,mat));
  }
  // 正面朝局部 +Z，UV 以屏幕图集的左上角为原点。
  face(x,y,z,w,h,color,mat=0,uv=[0,0,1,1]) {
    const b=this.count,c=rgb(color);
    for (const [i,j] of [[0,1],[1,1],[1,0],[0,0]]) {
      this.vertex(x+(i-.5)*w,y+(.5-j)*h,z,0,0,1,c,uv[0]+uv[2]*i,uv[1]+uv[3]*j,mat);
    }
    this.rect(b,b+1,b+2,b+3);
  }
  sign(x,y,z,w,h,rect,lit=true) {
    const [u,v,sw,sh]=rect;
    this.face(x,y,z,w,h,'#ffffff',lit ? MAT.sign : MAT.print,[u+1,v+1,sw-2,sh-2]);
  }
  plane(x,y,z,w,h,color,mat=0,uv) {
    this.at(x,y,z,0,g=>g.face(0,0,0,w,h,color,mat,uv),-Math.PI/2);
  }
  shadow(x,y,z,w,h,strength=.48) {
    const b=this.count, c=[strength,0,0];
    for (const [i,j] of [[0,1],[1,1],[1,0],[0,0]]) {
      this.vertex(x+(i-.5)*w,y,z+(j-.5)*h,0,1,0,c,i,j,MAT.shade);
    }
    this.rect(b,b+1,b+2,b+3);
  }
}
