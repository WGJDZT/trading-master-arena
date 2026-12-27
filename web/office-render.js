import {ID, unit, sunMatrix, Mesh, JOINTS} from './office-model.js';
import {distantIndices} from './office-surface.js';

const skyVertex = `#version 300 es
out vec2 grid;
void main(){
  grid = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2)*2.-1.;
  gl_Position = vec4(grid,1.,1.);
}`;
const skyPixel = `#version 300 es
precision highp float;
in vec2 grid;
uniform vec3 right, up, back;
uniform vec4 lens;
uniform float night;
out vec4 pixel;
void main(){
  vec2 xy=(grid-lens.zw)*lens.xy;
  vec3 d=normalize(right*xy.x+up*xy.y-back);
  float alt=smoothstep(-.15,.65,d.y);
  vec3 sky=mix(mix(vec3(1.,.901,.737),vec3(.38,.71,.94),alt),
    mix(vec3(.345,.287,.46), vec3(.038,.075,.2),alt),night);
  float glow=max(0.,dot(d,normalize(vec3(-.85,.28,-.44))));
  sky+=mix(vec3(1.,.8,.47),vec3(.52,.68,1.),night)*
    (.32*pow(glow,12.)+.3*pow(glow,165.)+.72*smoothstep(.9984,.9987,glow));
  pixel=vec4(sky,1.);
}`;
// 工位特写只给后排虚焦。前景人物、桌面和屏幕仍按原分辨率绘制。
const lensPixel = `#version 300 es
precision highp float;
in vec2 grid;
uniform sampler2D background;
uniform vec2 radius;
uniform float amount;
out vec4 pixel;
void main(){
  vec2 uv=grid*.5+.5;
  vec2 a=radius*1.385,b=radius*3.231,c=radius*5.136;
  vec3 color=texture(background,uv).rgb*.2;
  color+=.29*(texture(background,uv+a).rgb+texture(background,uv-a).rgb);
  color+=.096*(texture(background,uv+b).rgb+texture(background,uv-b).rgb);
  color+=.014*(texture(background,uv+c).rgb+texture(background,uv-c).rgb);
  vec3 haze=vec3(.13,.18,.24);
  float l=dot(color,vec3(.2126,.7152,.0722));
  color=mix(color,mix(vec3(l),color,.77)*.72+haze*.24,amount);
  pixel=vec4(color,1.);
}`;
const depthVertex = `#version 300 es
layout(location=0) in vec3 pos;
uniform mat4 lightMatrix, model;
void main(){gl_Position=lightMatrix*model*vec4(pos,1.);}
`;
const depthPixel = `#version 300 es
precision mediump float;
void main(){}
`;
const vertex = `#version 300 es
layout(location=0) in vec3 pos;
layout(location=1) in vec3 normal;
layout(location=2) in vec3 paint;
layout(location=3) in vec2 tex;
layout(location=4) in float type;
layout(location=5) in vec4 flex;
uniform vec4 expression;
uniform vec2 sway;
uniform vec4 appearance;
uniform mat4 camera, model, lightMatrix;
uniform mat4 joints[${JOINTS}];
out vec3 rgb, world, n, sunCoord;
out vec2 uv;
flat out int mat;
// 将手腕截面从手掌的纵轴平滑转向前臂，避免弯腕时有两层皮肤互相穿插。
vec3 bend(vec3 v,vec3 axis){
  float slope=dot(v.xz,axis.xz);
  return v.y*axis+vec3(v.x,-slope,v.z)-vec3(axis.x,0.,axis.z)*(slope/max(.02,1.+axis.y));
}
void main(){
  int code=int(type+.5);
  mat4 transform=model;
  vec3 point=pos;
  vec3 dir=normal;
  if(code>=16){
    int joint=(code>>4)-1;
    transform=joints[joint];
    point.y+=dot(flex,expression);
    if(joint==1)point.z+=flex.y*expression.y*.32;
    if((code&15)==15 && tex.y<0.){
      // 发根跟随头部转动，垂发到肩处逐渐跟随躯干，避免转身时发尾穿过衣领。
      if(appearance.w>1. && point.y<-.071){
        mat3 back=transpose(mat3(transform))*mat3(joints[0]);
        float rest=.87*smoothstep(.071,.208,-point.y);
        point=mix(point,back*point,rest);
        dir=mix(dir,back*dir,rest);
      }
      point.xz+=sway*tex.y*tex.y;
    }
    if((joint==13 || joint==14) && point.y<.034){
      vec3 fore=transpose(mat3(transform))*joints[joint-2][1].xyz;
      vec3 axis=normalize(mix(fore,vec3(0.,1.,0.),smoothstep(-.034,.034,point.y)));
      point=bend(point,axis);
      dir=bend(dir,axis);
    }
  }
  vec4 p=transform*vec4(point,1.);
  world=p.xyz; n=mat3(transform)*dir; uv=tex;
  sunCoord=(lightMatrix*vec4(p.xyz+n*.013,1.)).xyz*.5+.5;
  rgb=paint; mat=code&15;
  // 关节网格的印刷材质取自服装图集，普通实色用于皮肤。
  if(code>=16 && mat==12)mat=17;
  if(code>=16 && mat==0 && paint.r>.59)mat=16;
  if(code>=16 && mat==0 && paint.r<0.)mat=18;
  if(mat==14 && paint.g<0.)mat=19;
  if(mat==15 && tex.x>18.){mat=20;uv.x-=20.;}
  gl_Position=camera*p;
}`;
const pixel = `#version 300 es
precision highp float;
precision highp sampler2DShadow;
in vec3 rgb, world, n, sunCoord;
in vec2 uv;
flat in int mat;
uniform vec3 eye, sun, lining;
uniform vec4 features, appearance;
uniform vec4 expression;
uniform float night;
uniform sampler2D screen, portrait, outfits;
uniform sampler2DShadow shadows;
uniform float texel;
out vec4 pixel;

// 两套图集各自使用归一化坐标，人物和衣物共用同一组采样设置。
vec3 sampleCast(sampler2D sheet,vec2 p){
  return texture(sheet,p).rgb;
}
float rand(vec2 p){
  vec3 a=fract(p.xyx*vec3(.1031,.1030,.0973));
  a+=dot(a,a.yzx+33.33);
  return fract((a.x+a.y)*a.z);
}
float shade(){
  if(texel==0. || any(greaterThan(abs(sunCoord-.5),vec3(.495)))) return 1.;
  vec3 t=sunCoord-vec3(0.,0.,.00043);
  vec3 u=vec3(texel*.73,0.,0.);
  return .25*(texture(shadows,t+u+u.yxz)+texture(shadows,t-u-u.yxz)+
    texture(shadows,t-u+u.yxz)+texture(shadows,t+u-u.yxz));
}
float seam(vec2 p){
  vec2 d=abs(fract(p+.5)-.5)/max(vec2(.0001),fwidth(p));
  return 1.-min(1.,min(d.x,d.y));
}
void main(){
  vec3 normal=normalize(n);
  vec3 delta=eye-world;
  float dist=length(delta);
  vec3 view=delta/dist;
  // 面部图集本身带有柔光。在鼻梁、耳侧和下颌保留室内明暗，夜间有屏幕补光。
  if(mat>=14){
    vec3 key=normalize(vec3(-.46,.64,.6));
    float diff=dot(key,normal);
    float wrap=clamp(.57+.43*diff,0.,1.);
    float edge=pow(1.-clamp(dot(view,normal),0.,1.),3.);
    vec3 tint=mix(vec3(1.,.987,.97),vec3(.84,.895,1.),night);
    vec3 color;
    float rimWeight=mat==16?.013:mat==15 || mat==20?.21:.124;
    if(mat==18){
      // 上齿只在笑或说话时从上唇后面露出，避免开口后出现整片黑色。
      float side=clamp(1.-1.3*uv.x*uv.x,0.,1.);
      float teeth=smoothstep(.0,.14,uv.y)*(1.-smoothstep(.21,.43,uv.y))*side*smoothstep(.16,.76,expression.y);
      color=mix(vec3(.22,.059,.083),vec3(.52,.17,.2),side*smoothstep(.56,1.,uv.y));
      pixel=vec4(mix(color,vec3(.81,.715,.68),teeth)*tint,1.);
      return;
    }else if(mat==17){
      vec3 fabric=sampleCast(outfits,uv).rgb;
      if(rgb.r<0.){
        vec3 back=sampleCast(outfits,vec2(-rgb.r,rgb.g)).rgb*.966;
        if(appearance.w>1.)back=mix(back,lining*.78,.82);
        fabric=mix(fabric,back,rgb.b);
      }
      color=fabric*(.665+.424*wrap);
      if(appearance.w>1.){
        float silk=max(dot(normal,normalize(view+key)),0.);
        float gold=smoothstep(.12,.36,fabric.r-fabric.b)*smoothstep(.34,.66,fabric.g);
        color+=fabric*(.069*pow(silk,17.)+.031*edge)+vec3(.195,.159,.087)*gold*pow(silk,39.);
      }
    }else if(mat==16){
      float facing=clamp(dot(view,normal),0.,1.);
      float mask=.42+.48*wrap+.14*facing;
      color=rgb*mask+vec3(.033,.013,.005)*(1.-wrap);
      color+=.029*pow(max(dot(normal,normalize(view+key)),0.),15.);
    }else if(mat==19){
      // 面部和颏下的颜色分别采样，背面只取本人的肤纹。保留细微的颊色和眼部高光。
      vec2 size=vec2(1086.,1448.);
      vec2 p=uv*size-features.xy;
      vec2 cheek=(features.xy+vec2(42.+p.x*.08,33.+clamp(p.y*.12,0.,15.)))/size;
      float rear=clamp(-1.-rgb.g,0.,1.);
      vec3 base=mix(sampleCast(portrait,uv).rgb,sampleCast(portrait,cheek).rgb,rear);
      vec2 lid=vec2(p.x-sign(p.x)*features.z,p.y);
      // 眼睑合拢时睫毛也顺着上眼皮下移，减少角膜亮斑和细线闪烁。
      if(expression.x>.52 && rgb.b>.48){
        float x=lid.x*.056;
        float line=(lid.y+3.8+2.7*x*x)/max(1.8,7.-5.4*x*x);
        float lash=(1.-smoothstep(.62,1.,abs(x)))*exp(-line*line);
        base=mix(base,vec3(.19,.093,.102),lash*smoothstep(.52,.99,expression.x));
      }
      vec2 glint=lid-vec2(-3.1,-2.85)+view.xy*.78;
      float gleam=exp(-dot(glint,glint)*.68)*smoothstep(.42,1.,rgb.b)*(1.-expression.x);
      float gloss=max(0.,dot(normal,normalize(key+view)));
      float face=smoothstep(-35.,-12.,p.y)*(1.-rear);
      vec2 cheekbone=(vec2(abs(p.x),p.y)-vec2(49.,31.))/vec2(21.,19.);
      float blush=exp(-dot(cheekbone,cheekbone))*face;
      color=base*rgb.r*(.694+.405*wrap);
      color+=vec3(.029,.003,.006)*blush;
      // 下眼缘与颊骨的柔光只落在朝向观察者的部分，合眼时一并收起。
      vec2 lowerLid=(lid-vec2(0.,4.7))/vec2(10.,1.16);
      float moist=exp(-dot(lowerLid,lowerLid))*smoothstep(.61,.88,rgb.b);
      color+=vec3(.037,.043,.048)*moist*(1.-expression.x);
      vec2 lowerLip=vec2(p.x/13.,(p.y-features.w-5.3)/1.74);
      float dew=exp(-dot(lowerLip,lowerLip))*smoothstep(.78,.99,rgb.b);
      color+=(.032+.086*dew)*pow(gloss,23.)*(1.-rear)+vec3(.31,.34,.37)*gleam;
      color+=vec3(.022,.003,.002)*face*(1.-wrap);
    }else if(mat==14){
      vec3 photo=sampleCast(portrait,uv).rgb;
      // 发际线缝合处同时采样鬓角和后脑，侧视时不露出直边。
      color=rgb.r<0. ? mix(sampleCast(portrait,vec2(-rgb.r,rgb.g)).rgb,photo*.78,rgb.b) : photo*rgb;
      color*=.699+.389*wrap;
      color+=.032*pow(max(0.,dot(normal,normalize(key+view))),18.);
    }else{
      // 发丝的光带随弯曲的发束转向。每根细丝通过纹理坐标着色，不额外提交几何。
      float along=abs(uv.y);
      float strand=uv.x*12.+.63*sin(along*7.+uv.x*3.);
      float detail=(.5+.5*cos(strand*6.283))*(1.-smoothstep(.15,.53,fwidth(strand)));
      float band=normal.y+.18*normal.z-.22*normal.x-.086*sin(uv.x*5.+along*3.);
      float sheen=exp(-29.*(band-.58)*(band-.58))+.34*exp(-94.*(band+.24)*(band+.24));
      vec3 fiber;
      float root=0.;
      if(mat==20){
        // 发根从前额延续到发际线，细丝按后脑曲率转向。
        float t=sqrt(along/.46);
        float run=uv.x*33.+.8*sin(18.*uv.x+.5*t);
        float ribbon=sin(run*.74)*.056+.058*sin(run*1.51)+.04*sin(run*.317);
        ribbon+=.062*cos(3.17*run+1.4*cos(t*8.))*(1.-smoothstep(.12,1.,fwidth(run)));
        float glow=exp(-34.*(t-.323)*(t-.323));
        vec3 base=appearance.rgb*(1.+ribbon-.18*t)+vec3(.115,.107,.126)*glow;
        if(appearance.w>1.){
          // 柔光沿发束方向分段起伏，缩远后逐渐滤除细丝。
          float shine=t+.037*sin(uv.x*4.)+.022*sin(run*.4);
          float fine=1.-smoothstep(.28,1.9,fwidth(run));
          float streak=exp(-86.*(shine-.48)*(shine-.48))+.5*exp(-132.*(shine-.86)*(shine-.86));
          base+=vec3(.085,.081,.109)*streak*(.68+.32*sin(run*.7));
          base+=vec3(.04,.036,.046)*fine*sin(run*2.35+3.*shine);
          base*=.946+.108*clamp(dot(normal,view),0.,1.);
        }
        root=smoothstep(.0,1.,rgb.b);
        fiber=mix(base,sampleCast(portrait,vec2(-rgb.r,rgb.g)).rgb*.953,root);
        rimWeight=mix(rimWeight,.124,root);
      }else fiber=rgb.r<0.?sampleCast(portrait,vec2(-rgb.r,rgb.g)).rgb*rgb.b:rgb;
      color=fiber*mix(.65+.42*wrap+detail*.065,.694+.405*wrap,root);
      color+=vec3(.81,.85,1.)*(.007+.115*sheen)*(.69+.31*detail)*wrap*(1.-root);
    }
    vec3 rim=mix(vec3(.65,.73,1.),vec3(1.,.814,.59),smoothstep(-.7,.74,normal.x));
    color+=rim*edge*rimWeight*(.64+.36*normal.y);
    pixel=vec4(color*tint,1.);
    return;
  }
  if(mat==6 || mat==13){
    vec2 q=uv*2.-1.;
    float f=clamp(1.-dot(q,q),0.,1.);
    pixel=mat==6 ? vec4(.016,.023,.052,rgb.r*f*f) : vec4(rgb,f*f*.39);
    return;
  }
  if(mat==7){
    float f=1.-abs(dot(view,normal));
    float band=abs(fract((world.y+(world.x+world.z)*.61)*.32)-.5);
    pixel=vec4(rgb*mix(1.,.65,night),.075+.23*f*f+.05*step(.39,band));
    return;
  }
  if(mat==8){
    vec2 cells=vec2(uv.x,uv.y);
    float room=rand(floor(cells)+rgb.xy*27.);
    vec2 p=fract(cells);
    vec2 aa=clamp(fwidth(cells),vec2(.005),vec2(.35));
    vec2 mask=smoothstep(vec2(.04,.11),vec2(.04,.11)+aa,p)*
      (1.-smoothstep(vec2(.88,.77)-aa,vec2(.88,.77),p));
    float pane=mask.x*mask.y;
    vec3 lit=rgb*(.77+.21*normal.x+.05*normal.z);
    vec3 day=lit+vec3(.082,.138,.17)*pane*(.5+room);
    vec3 dark=lit*vec3(.19,.23,.35)+pane*
      (room>.76 ? vec3(1.,.72,.39)*.67 : vec3(.22,.48,.91)*room*.34);
    vec3 haze=mix(vec3(.89,.923,.951),vec3(.23,.22,.42),night);
    float air=clamp(.095+dist*.0065-world.y*.006,.1,.94);
    pixel=vec4(mix(mix(day,dark,night),haze,air),1.);
    return;
  }
  vec3 base=rgb;
  if(mat==2 || mat==12) base=texture(screen,uv/2048.).rgb;
  if(mat==1 || mat==2){
    pixel=vec4(base*mix(.96,1.08,night)+.019,1.);
    return;
  }
  vec2 p=world.xz;
  if(mat==3 || mat==9){
    vec2 cell=p*mix(1.32,.85,step(8.,float(mat)));
    float pat=rand(floor(cell));
    float grain=rand(floor(p*320.));
    float edge=seam(cell);
    base*=1.+.053*(pat-.5)-.095*edge+.048*(grain-.5);
  }
  if(mat==4){
    vec2 wood=abs(normal.y)>.5 ? p.xy : vec2(world.y,world.x+world.z);
    vec2 plank=vec2(wood.x*.28+floor(wood.y*3.1)*.37,wood.y*3.1);
    float grain=sin(wood.y*206.+1.4*sin(wood.x*2.1))+sin(wood.y*83.+sin(wood.x*2.7));
    base*=.98+.023*grain+.085*(rand(floor(plank))-.5)-.143*seam(plank);
  }
  if(mat==10) base+=.022*(rand(floor((world.xy+world.z*.45)*163.))-.5);
  float diff=max(dot(normal,sun),0.);
  float shadow=world.y< -1. ? 1. : (diff>0. ? shade() : 0.);
  float sky=.5+.5*normal.y;
  vec3 hemi=mix(vec3(.61,.557,.56),vec3(.84,.907,1.01),sky);
  vec3 sunlight=vec3(1.,.842,.593)*diff*(.08+.52*shadow);
  float band=clamp((abs(world.x)-2.5)*.13+.49,0.,1.);
  vec3 day=hemi+sunlight*(.74+.26*band);
  vec3 evening=mix(vec3(.38,.35,.47),vec3(.68,.75,.97),sky);
  float spot=1.-.04*length(vec2(p.x,p.y+2.));
  evening+=vec3(.34,.265,.137)*spot*(.32+.68*sky);
  evening+=vec3(.74,.47,.26)*diff*.43*shadow;
  vec3 color=base*mix(day,evening,night);
  float ao=mix(.70,1.,smoothstep(.0,.62,world.y));
  if(world.y<.08 && normal.y>.9) ao=1.;
  color*=ao;
  float fresnel=pow(max(0.,1.-dot(view,normal)),3.);
  float spec=pow(max(dot(normal,normalize(sun+view)),0.),mat==5?42.:22.);
  color+=vec3(1.,.94,.79)*spec*shadow*(mat==5?.59:.068);
  color+=vec3(.22,.33,.44)*fresnel*(mat==5?.45:.16);
  if(mat==5) color+=mix(vec3(.1,.17,.28),vec3(.85,.69,.36),.5+.5*normal.y)*.105;
  float air=smoothstep(8.,46.,dist)*.26;
  color=mix(color,mix(vec3(.84,.878,.94),vec3(.18,.20,.38),night),air);
  pixel=vec4(color,1.);
}`;
function program(gl,vs,fs,names) {
  const p=gl.createProgram();
  for (const [type,src] of [[gl.VERTEX_SHADER,vs],[gl.FRAGMENT_SHADER,fs]]) {
    const s=gl.createShader(type);
    gl.shaderSource(s,src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s));
    gl.attachShader(p,s);
    gl.deleteShader(s);
  }
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p,gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(p));
  const result={id:p};
  for (const name of names.split(' ')) result[name]=gl.getUniformLocation(p,name);
  return result;
}

export function renderer(canvas,quality) {
  const gl=canvas.getContext('webgl2',{alpha:false,antialias:false,depth:true,
    stencil:false,preserveDrawingBuffer:false,powerPreference:'low-power'});
  if (!gl) throw Error('当前环境未提供 WebGL 2');
  const sky=program(gl,skyVertex,skyPixel,'right up back lens night');
  const lens=program(gl,skyVertex,lensPixel,'background radius amount');
  const depth=program(gl,depthVertex,depthPixel,'model lightMatrix');
  const lit=program(gl,vertex,pixel,'model camera eye night sun lightMatrix screen shadows texel joints portrait outfits expression sway features appearance lining');
  const sun=unit([-.84,1.02,-.54]), matrix=sunMatrix(sun);
  const groups=[], buffers=[];
  const size=quality==='low'?1024:2048;
  const map=gl.createTexture(), frame=gl.createFramebuffer(), atlas=gl.createTexture();
  gl.activeTexture(gl.TEXTURE1);
  gl.bindTexture(gl.TEXTURE_2D,map);
  gl.texStorage2D(gl.TEXTURE_2D,1,gl.DEPTH_COMPONENT24,size,size);
  const parameter=(k,v)=>gl.texParameteri(gl.TEXTURE_2D,k,v);
  function edges(){
    parameter(gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
    parameter(gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
    parameter(gl.TEXTURE_MAG_FILTER,gl.LINEAR);
  }
  edges();
  parameter(gl.TEXTURE_MIN_FILTER,gl.LINEAR);
  parameter(gl.TEXTURE_COMPARE_MODE,gl.COMPARE_REF_TO_TEXTURE);
  parameter(gl.TEXTURE_COMPARE_FUNC,gl.LEQUAL);
  gl.bindFramebuffer(gl.FRAMEBUFFER,frame);
  gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.TEXTURE_2D,map,0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  const depthReady=gl.checkFramebufferStatus(gl.FRAMEBUFFER)===gl.FRAMEBUFFER_COMPLETE;
  gl.bindFramebuffer(gl.FRAMEBUFFER,null);
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D,atlas);
  edges();
  gl.texStorage2D(gl.TEXTURE_2D,12,gl.RGBA8,2048,2048);
  parameter(gl.TEXTURE_MIN_FILTER,gl.LINEAR_MIPMAP_LINEAR);
  // 纹理单元 4、5 给背景虚化使用，造型切换只切采样器，不重传图集。
  const units=[2,3,6,7],cast=units.map(()=>gl.createTexture());
  let currentUnit=0;
  cast.forEach((texture,i)=>{
    gl.activeTexture(gl.TEXTURE0+units[i]);
    gl.bindTexture(gl.TEXTURE_2D,texture);
    edges();
    parameter(gl.TEXTURE_MIN_FILTER,gl.LINEAR_MIPMAP_LINEAR);
    gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,1,1,0,gl.RGBA,gl.UNSIGNED_BYTE,new Uint8Array([211,158,132,255]));
  });
  gl.activeTexture(gl.TEXTURE0);
  function uploadCast(sheets) {
    const limit=Math.min(quality==='low'?1536:quality==='high'?3072:2304,gl.getParameter(gl.MAX_TEXTURE_SIZE));
    sheets.forEach((img,i)=>{
      if(img.height>limit){
        const small=document.createElement('canvas');
        small.width=Math.round(img.width*limit/img.height);small.height=limit;
        const ctx=small.getContext('2d');
        ctx.imageSmoothingQuality='high';
        ctx.drawImage(img,0,0,small.width,small.height);
        img=small;
      }
      gl.activeTexture(gl.TEXTURE0+units[i]);
      gl.bindTexture(gl.TEXTURE_2D,cast[i]);
      gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,img);
      gl.generateMipmap(gl.TEXTURE_2D);
    });
    gl.activeTexture(gl.TEXTURE0);
  }
  gl.enable(gl.CULL_FACE);
  gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);

  function build(draw,options={}) {
    const g=new Mesh();
    draw(g);
    if (!g.count) return;
    const vao=gl.createVertexArray();
    gl.bindVertexArray(vao);
    function buffer(target,data) {
      const b=gl.createBuffer();
      gl.bindBuffer(target,b);gl.bufferData(target,data,gl.STATIC_DRAW);
      buffers.push(b);
    }
    buffer(gl.ARRAY_BUFFER,new Float32Array(g.coords));
    [3,3,3,2,1].forEach((count,i)=>{
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i,count,gl.FLOAT,false,48,[0,12,24,36,44][i]);
    });
    if (g.flex) {
      const weights=new Float32Array(g.count*4);
      weights.set(g.flex);
      buffer(gl.ARRAY_BUFFER,weights);
      gl.enableVertexAttribArray(5);
      gl.vertexAttribPointer(5,4,gl.FLOAT,false,16,0);
    }
    const far=distantIndices(g),count=g.indices.length;
    const small=g.count<65535;
    const indices=small?new Uint16Array(count+far.length):new Uint32Array(count+far.length);
    indices.set(g.indices);
    indices.set(far,count);
    buffer(gl.ELEMENT_ARRAY_BUFFER,indices);
    const group={vao,count,far:far.length,offset:count*indices.BYTES_PER_ELEMENT,
      type:small?gl.UNSIGNED_SHORT:gl.UNSIGNED_INT,model:ID,shown:true,shadow:true,...options};
    groups.push(group);
    gl.bindVertexArray(null);
    return group;
  }

  function draw(g,program,cam) {
    gl.bindVertexArray(g.vao);
    let far=false;
    if(g.bones) {
      gl.uniformMatrix4fv(program.joints,false,g.bones);
      gl.uniform4fv(program.expression,g.expression);
      gl.uniform2fv(program.sway,g.sway);
      gl.uniform4fv(program.features,g.features);
      const unit=g.pigment?6:2;
      if(currentUnit!==unit){
        gl.uniform1i(program.portrait,unit);
        gl.uniform1i(program.outfits,unit+1);
        currentUnit=unit;
      }
      if(g.pigment){
        gl.uniform4f(program.appearance,...g.pigment,2);
        gl.uniform3fv(program.lining,g.lining);
      }
      else gl.uniform4f(program.appearance,.221,.157,.176,1);
      const m=g.bones,e=cam.eye;
      // 聚焦人物始终保留近景精度，背景虚化和跨过多排工位的人物共用远景索引。
      far=g.far && !g.featured && (cam.close>0 ||
        (e[0]-m[12])**2+(e[1]-m[13])**2+(e[2]-m[14])**2>25);
    }
    gl.uniformMatrix4fv(program.model,false,g.model);
    gl.drawElements(gl.TRIANGLES,far?g.far:g.count,g.type,far?g.offset:0);
  }
  function upload(surface,regions) {
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D,atlas);
    // 单个工位变动时仅更新相关屏幕。大批变动合并上传，避免过多的小块复制。
    if (!regions || regions.length>7) {
      gl.texSubImage2D(gl.TEXTURE_2D,0,0,0,gl.RGBA,gl.UNSIGNED_BYTE,surface);
    } else {
      for (const [x,y,w,h] of regions) {
        gl.pixelStorei(gl.UNPACK_SKIP_PIXELS,x);
        gl.pixelStorei(gl.UNPACK_SKIP_ROWS,y);
        gl.texSubImage2D(gl.TEXTURE_2D,0,x,y,w,h,gl.RGBA,gl.UNSIGNED_BYTE,surface);
      }
      gl.pixelStorei(gl.UNPACK_SKIP_PIXELS,0);
      gl.pixelStorei(gl.UNPACK_SKIP_ROWS,0);
    }
    gl.generateMipmap(gl.TEXTURE_2D);
  }
  // 固定光源与静态家具只烘焙一次；人物另用随脚步移动的接触阴影。
  function bake() {
    if (!depthReady) return;
    gl.bindFramebuffer(gl.FRAMEBUFFER,frame);
    gl.viewport(0,0,size,size);
    gl.enable(gl.DEPTH_TEST);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.useProgram(depth.id);
    gl.uniformMatrix4fv(depth.lightMatrix,false,matrix);
    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1.35,2.1);
    for (const g of groups) if (g.shadow && !g.alpha) draw(g,depth);
    gl.disable(gl.POLYGON_OFFSET_FILL);
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    gl.bindVertexArray(null);
  }
  // 天空只填充还没有写入深度的像素，避免整屏重复着色。
  function horizon(cam,night) {
    gl.depthFunc(gl.LEQUAL);
    gl.useProgram(sky.id);
    gl.uniform3fv(sky.right,cam.side);
    gl.uniform3fv(sky.up,cam.up);
    gl.uniform3fv(sky.back,cam.back);
    gl.uniform4f(sky.lens,canvas.width/canvas.height/cam.scale,1/cam.scale,cam.shift,cam.lift);
    gl.uniform1f(sky.night,night);
    gl.drawArrays(gl.TRIANGLES,0,3);

    gl.depthFunc(gl.LESS);
  }
  let backdrop=null;
  const clearDepth=new Float32Array([1]);
  function focusBuffer() {
    // 虚焦背景的采样间距保持在一个像素左右，避免特写提高分辨率后出现条纹。
    const h=Math.max(2,Math.min(296,Math.ceil(canvas.height*.33)));
    const w=Math.max(2,Math.round(h*canvas.width/canvas.height));
    if(!backdrop)backdrop={
      fb:gl.createFramebuffer(),depth:gl.createRenderbuffer(),color:gl.createTexture(),
      horizontal:gl.createFramebuffer(),filtered:gl.createTexture()
    };
    const b=backdrop;
    gl.bindFramebuffer(gl.FRAMEBUFFER,b.fb);
    if(w!==b.w || h!==b.h){
      b.w=w;b.h=h;
      function attach(fb,texture,slot) {
        gl.bindFramebuffer(gl.FRAMEBUFFER,fb);
        gl.activeTexture(slot);
        gl.bindTexture(gl.TEXTURE_2D,texture);
        edges();
        parameter(gl.TEXTURE_MIN_FILTER,gl.LINEAR);
        gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA8,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);
        gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,texture,0);
      }
      attach(b.horizontal,b.filtered,gl.TEXTURE5);
      const first=gl.checkFramebufferStatus(gl.FRAMEBUFFER)===gl.FRAMEBUFFER_COMPLETE;
      attach(b.fb,b.color,gl.TEXTURE4);
      gl.bindRenderbuffer(gl.RENDERBUFFER,b.depth);
      gl.renderbufferStorage(gl.RENDERBUFFER,gl.DEPTH_COMPONENT16,w,h);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.RENDERBUFFER,b.depth);
      b.ready=first && gl.checkFramebufferStatus(gl.FRAMEBUFFER)===gl.FRAMEBUFFER_COMPLETE;
      gl.activeTexture(gl.TEXTURE0);
    }
    if(!b.ready){gl.bindFramebuffer(gl.FRAMEBUFFER,null);return false;}
    gl.viewport(0,0,w,h);
    gl.clearBufferfv(gl.DEPTH,0,clearDepth);
    return true;
  }
  function paint(cam,night,cheap) {
    // 在首次进入大厅时分配一次，靠近工位时复用，尺寸改变后才重建。
    if(!backdrop && !cam.close){
      if(focusBuffer()){
        // 与首次绘制大厅一起预热镜头着色器，避免第一次抵达工位才编译。
        gl.bindFramebuffer(gl.FRAMEBUFFER,backdrop.horizontal);
        gl.viewport(0,0,1,1);
        gl.useProgram(lens.id);
        gl.uniform1i(lens.background,4);
        gl.drawArrays(gl.TRIANGLES,0,3);
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    }
    const close=cam.close>0 && focusBuffer();
    if(!close) {
      gl.viewport(0,0,canvas.width,canvas.height);
      gl.clear(gl.DEPTH_BUFFER_BIT);
    }
    gl.enable(gl.DEPTH_TEST);
    gl.useProgram(lit.id);
    gl.uniformMatrix4fv(lit.camera,false,cam.vp);
    gl.uniformMatrix4fv(lit.lightMatrix,false,matrix);
    gl.uniform3fv(lit.eye,cam.eye);
    gl.uniform3fv(lit.sun,sun);
    gl.uniform1f(lit.night,night);
    gl.uniform1i(lit.screen,0);
    gl.uniform1i(lit.shadows,1);
    currentUnit=0;
    gl.uniform1f(lit.texel,depthReady && !cheap ? 1/size : 0);
    for (const g of groups) if (g.shown && !g.alpha && !(close && g.featured)) draw(g,lit,cam);
    gl.depthMask(false);
    horizon(cam,night);
    gl.useProgram(lit.id);
    gl.enable(gl.BLEND);
    gl.disable(gl.CULL_FACE);
    for (const g of groups) if (g.shown && g.alpha) draw(g,lit,cam);
    gl.depthMask(true);
    gl.enable(gl.CULL_FACE);
    gl.disable(gl.BLEND);
    if(close){
      const spread=cam.close*.00338;
      gl.disable(gl.DEPTH_TEST);
      gl.bindFramebuffer(gl.FRAMEBUFFER,backdrop.horizontal);
      gl.useProgram(lens.id);
      gl.uniform1i(lens.background,4);
      gl.uniform2f(lens.radius,spread*canvas.height/canvas.width,0);
      gl.uniform1f(lens.amount,0);
      gl.drawArrays(gl.TRIANGLES,0,3);
      gl.bindFramebuffer(gl.FRAMEBUFFER,null);
      gl.viewport(0,0,canvas.width,canvas.height);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      gl.uniform1i(lens.background,5);
      gl.uniform2f(lens.radius,0,spread);
      gl.uniform1f(lens.amount,cam.close);
      gl.drawArrays(gl.TRIANGLES,0,3);
      gl.enable(gl.DEPTH_TEST);
      gl.useProgram(lit.id);
      for(const g of groups)if(g.shown && g.featured)draw(g,lit,cam);
    }
    gl.bindVertexArray(null);
  }
  function dispose(){
    for (const g of groups) gl.deleteVertexArray(g.vao);
    for (const b of buffers) gl.deleteBuffer(b);
    for (const p of [sky,depth,lit,lens]) gl.deleteProgram(p.id);
    if(backdrop){
      gl.deleteRenderbuffer(backdrop.depth);
      gl.deleteFramebuffer(backdrop.fb);
      gl.deleteTexture(backdrop.color);
      gl.deleteFramebuffer(backdrop.horizontal);
      gl.deleteTexture(backdrop.filtered);
    }
    gl.deleteFramebuffer(frame);
    gl.deleteTexture(map);gl.deleteTexture(atlas);
    cast.forEach(texture=>gl.deleteTexture(texture));
    groups.length=0;buffers.length=0;
  }
  return {build,upload,uploadCast,bake,paint,dispose};
}
