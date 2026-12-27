/* 同一副关节驱动员工与老板。每人一个网格，交易和汇报时只更新姿势及表情。 */
import {modelFor,styleOf} from './office-styles.js';
import {pose,JOINTS,rgb} from './office-model.js';
import {head,facialFeatures} from './office-faces.js';
import {wardrobe} from './office-wardrobe.js';
import {puppeteer,walkCycle} from './office-motion.js';

export {jackets} from './office-wardrobe.js';

function figure(engine,i) {
  const style=styleOf(i);
  const bones=new Float32Array(JOINTS*16),expression=new Float32Array(4);
  return engine.build(g=>{
    g.joint(1,b=>head(b,i));
    wardrobe(g,i);
  },{bones,expression,modelIndex:i,lining:style?rgb(style.jacket):null,pigment:style?rgb(style.hair):null,
    features:facialFeatures(i),sway:new Float32Array(2),shadow:false});
}

export function staff(engine,i,team='studio') {
  const group=figure(engine,modelFor(i,team));
  group.shown=false;
  return puppeteer(group,i);
}

export function chairman(engine,boss='ink') {
  const group=figure(engine,modelFor(12,'studio',boss));
  group.shown=false;
  const walk=walkCycle(group);
  const contact=engine.build(g=>g.shadow(0,.029,0,1.19,1.04,.51),{alpha:true,shadow:false});
  contact.shown=false;
  return function animate(player,t,cam,visible,preview=false) {
    walk(player,t,visible);
    group.featured=preview;
    contact.shown=visible && !preview && !player?.sitting;
    if(visible)contact.model=pose(player.x,0,player.z,player.angle);
  };
}
