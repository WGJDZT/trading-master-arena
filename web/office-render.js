import {ID, unit, sunMatrix, Mesh, JOINTS} from './office-model.js';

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
uniform mat4 camera, model, lightMatrix;
uniform mat4 joints[${JOINTS}];
out vec3 rgb, world, n, sunCoord;
out vec2 uv;
flat out int mat;
void main(){
  int code=int(type+.5);
  mat4 transform=model;
  if(code>=16) transform=joints[(code>>4)-1];
  vec4 p=transform*vec4(pos,1.);
  world=p.xyz; n=mat3(transform)*normal; uv=tex;
  sunCoord=(lightMatrix*vec4(p.xyz+n*.013,1.)).xyz*.5+.5;
  rgb=paint; mat=code&15;
  gl_Position=camera*p;
}`;
const pixel = `#version 300 es
precision highp float;
precision highp sampler2DShadow;
in vec3 rgb, world, n, sunCoord;
in vec2 uv;
flat in int mat;
uniform vec3 eye, sun;
uniform float night;
uniform sampler2D screen;
uniform sampler2DShadow shadows;
uniform float texel;
out vec4 pixel;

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
  const depth=program(gl,depthVertex,depthPixel,'model lightMatrix');
  const lit=program(gl,vertex,pixel,'model camera eye night sun lightMatrix screen shadows texel joints');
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
    buffer(gl.ELEMENT_ARRAY_BUFFER,new Uint32Array(g.indices));
    const group={vao,count:g.indices.length,model:ID,shown:true,shadow:true,...options};
    groups.push(group);
    gl.bindVertexArray(null);
    return group;
  }

  function draw(g,program) {
    gl.bindVertexArray(g.vao);
    if(g.bones)gl.uniformMatrix4fv(program.joints,false,g.bones);
    gl.uniformMatrix4fv(program.model,false,g.model);
    gl.drawElements(gl.TRIANGLES,g.count,gl.UNSIGNED_INT,0);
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
  function paint(cam,night,cheap) {
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.useProgram(lit.id);
    gl.uniformMatrix4fv(lit.camera,false,cam.vp);
    gl.uniformMatrix4fv(lit.lightMatrix,false,matrix);
    gl.uniform3fv(lit.eye,cam.eye);
    gl.uniform3fv(lit.sun,sun);
    gl.uniform1f(lit.night,night);
    gl.uniform1i(lit.screen,0);
    gl.uniform1i(lit.shadows,1);
    gl.uniform1f(lit.texel,depthReady && !cheap ? 1/size : 0);
    for (const g of groups) if (g.shown && !g.alpha) draw(g,lit);
    gl.depthMask(false);
    horizon(cam,night);
    gl.useProgram(lit.id);
    gl.enable(gl.BLEND);
    gl.disable(gl.CULL_FACE);
    for (const g of groups) if (g.shown && g.alpha) draw(g,lit);
    gl.depthMask(true);
    gl.enable(gl.CULL_FACE);
    gl.disable(gl.BLEND);
    gl.bindVertexArray(null);
  }
  function dispose(){
    for (const g of groups) gl.deleteVertexArray(g.vao);
    for (const b of buffers) gl.deleteBuffer(b);
    for (const p of [sky,depth,lit]) gl.deleteProgram(p.id);
    gl.deleteFramebuffer(frame);
    gl.deleteTexture(map);gl.deleteTexture(atlas);
    groups.length=0;buffers.length=0;
  }
  return {build,upload,bake,paint,dispose};
}
