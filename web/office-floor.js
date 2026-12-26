/* 场景平面与通行区域共用米制坐标。+X 向右，+Y 向上，入口在 +Z。 */
export const clamp = (x,a,b) => Math.max(a,Math.min(b,x));
export const distance = (a,b) => Math.hypot(a.x-b.x,a.z-b.z);
export const mix = (a,b,k) => a+(b-a)*k;
export const shortAngle = a => Math.atan2(Math.sin(a),Math.cos(a));
export const entry = {x:0,z:9.2};
export const walls = {x:12.6, near:11.3, far:-13.1, lobby:-6.4, side:6.9, door:1.72};
export const desks = Array.from({length:12},(_,i)=>{
  const x = [-8.6,-4.15,4.15,8.6][i%4], z = 5.1-4.32*Math.floor(i/4);
  const side=x>0?-1:1;
  return {i,x,z,side,goal:{x:x+.18*side,z:z+1.53},name:String(i+1).padStart(2,'0')};
});
export const places = [
  ...desks,
  {i:12, x:0,z:-10,goal:{x:0,z:-8.51},name:'老板办公室'},
  {i:13, x:9.58,z:-9.85,goal:{x:9.58,z:-8.05},name:'贪心算法'},
  {i:14, x:-9.6,z:-10,goal:{x:-9.6,z:-8.52},name:'周复盘室'}
];
export function room(p) {
  return p.z>walls.lobby ? '交易大厅' : Math.abs(p.x)<walls.side ? '老板办公室'
    : p.x>0 ? '算法实验室' : '周复盘室';
}

// 包含座椅、盆栽、茶几的实际占地。墙体两侧均可通行，中间留出玻璃门。
const obstacles = [
  ...desks.map(d=>[d.x,d.z-.47,3.27,2.37]),
  [0,-10.24,4.9,2.25], [0,-12.73,9.9,.65],
  [5.97,-10.71,1.28,3.5],[-5.91,-10.4,1.34,3.95],[-4.2,-10.42,1.15,2.4],
  [9.58,-10.24,3.45,2.84],[-9.67,-11.8,4.74,2.33],[-9.63,-9.78,2.62,1.07],
  [0,10.97,6,.6],[-9.37,10.35,4.82,1.23],[9.37,10.35,4.82,1.23],
  ...[-1,1].flatMap(k=>[
    [k*walls.side,-9.75,.18,6.7],
    [k*(walls.side+walls.door)/2,walls.lobby,walls.side-walls.door,.25],
    [k*11.8,7.74,1.08,1.1],[k*11.83,-5.66,1.02,1.08],
    [k*6.14,-7.14,.83,.84],[k*2.54,-5.67,.81,.81],
    [k*11.99,.4,.77,5.7],[k*4.78,10.43,1.14,1.15],
  ])
];
const R = .34;
export const bounds = {left:-walls.x+R,right:walls.x-R,near:walls.near-R,far:walls.far+R};
const solids = obstacles.map(([x,z,w,h])=>[x-w/2-R,z-h/2-R,x+w/2+R,z+h/2+R]);
export function free(p) {
  return p.x>=bounds.left && p.x<=bounds.right && p.z>=bounds.far && p.z<=bounds.near &&
    !solids.some(([l,t,r,b])=>p.x>l && p.x<r && p.z>t && p.z<b);
}

// 线段与扩大的矩形做相交测试。即使帧间隔过长也不能穿过薄隔断。
export function visible(a,b) {
  const dx=b.x-a.x, dz=b.z-a.z;
  for (let i=0;i<solids.length;i++) {
    const s=solids[i];
    if ((a.x<=s[0] && b.x<=s[0]) || (a.x>=s[2] && b.x>=s[2]) ||
        (a.z<=s[1] && b.z<=s[1]) || (a.z>=s[3] && b.z>=s[3])) continue;
    const x1=dx ? (s[0]-a.x)/dx : -Infinity, x2=dx ? (s[2]-a.x)/dx : Infinity;
    const z1=dz ? (s[1]-a.z)/dz : -Infinity, z2=dz ? (s[3]-a.z)/dz : Infinity;
    if (Math.max(Math.min(x1,x2),Math.min(z1,z2),0) < Math.min(Math.max(x1,x2),Math.max(z1,z2),1)) return false;
  }
  return true;
}

export function step(pos,dx,dz) {
  const x=clamp(pos.x+dx,bounds.left,bounds.right), z=clamp(pos.z+dz,bounds.far,bounds.near);
  if (visible(pos,{x,z})) return {x,z};
  const next={x:pos.x,z:pos.z};
  if (visible(pos,{x,z:pos.z})) next.x=x;
  if (visible(next,{x:next.x,z})) next.z=z;
  return next;
}

function buildGraph() {
  const nodes=[];
  for (const [l,t,r,b] of solids) for (const x of [l-.035,r+.035]) for (const z of [t-.035,b+.035]) {
    const p={x,z};
    if (free(p)) nodes.push(p);
  }
  const edges=nodes.map(()=>[]);
  for (let i=0;i<nodes.length;i++) for (let j=0;j<i;j++) {
    if (!visible(nodes[i],nodes[j])) continue;
    const d=distance(nodes[i],nodes[j]);
    edges[i].push([j,d]);
    edges[j].push([i,d]);
  }
  return {nodes,edges};
}

let graph;
export function route(from,to) {
  if (!free(from) || !free(to)) return null;
  if (visible(from,to)) return [to];
  const {nodes,edges}=graph ||= buildGraph();
  const n=nodes.length, done=new Uint8Array(n), prior=new Int32Array(n).fill(-1);
  const cost=nodes.map(p=>visible(from,p) ? distance(from,p) : Infinity);
  const guess=nodes.map(p=>distance(p,to));
  // 可见顶点图上的 A*。固定结构仅建一次，移动过程中不再寻路。
  for (;;) {
    let i=-1, best=Infinity;
    for (let j=0;j<n;j++) if (!done[j] && cost[j]+guess[j]<best) {
      best=cost[j]+guess[j];i=j;
    }
    if (i<0) return null;
    if (visible(nodes[i],to)) {
      const steps=[to];
      for (;i>=0;i=prior[i]) steps.push(nodes[i]);
      return steps.reverse();
    }
    done[i]=1;
    for (const [j,d] of edges[i]) if (!done[j] && cost[i]+d<cost[j]) {
      prior[j]=i;cost[j]=cost[i]+d;
    }
  }
}

export function nearest(pos) {
  let hit, dist=Infinity;
  for (const p of places) {
    const d=distance(pos,p.goal);
    if (d<dist && d<(p.i<12?1.93:2.08) && visible(pos,p.goal)) {hit=p;dist=d;}
  }
  return hit;
}
