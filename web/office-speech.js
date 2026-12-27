/* 汇报只在本页生成。语音须主动打开，且只能选浏览器标明为本地的中文声库。 */
import {esc} from './office-data.js';
import {briefing,persona,tradeLine,stamp,performanceAt} from './office-personality.js';
import {icon} from './office-ui.js';

export function localChinese(voices,id) {
  const chinese=voices.filter(v=>v.localService===true && /^(zh|cmn)([-_]|$)/i.test(v.lang));
  const mandarin=chinese.filter(v=>/[-_](cn|hans)\b/i.test(v.lang));
  const list=mandarin.length?mandarin:chinese;
  const index=['low','qpair','qseason','reverse'].includes(id)?1:['dragon','gap','break','trend'].includes(id)?2:0;
  return list.length?list[index%list.length]:null;
}
export function spokenText(line) {
  return line.replace(/(\d\d)-(\d\d) 收盘/g,'$1月$2日收盘').replaceAll(',','')
    .replace(/(\d+(?:\.\d+)?)%/g,'百分之$1').replaceAll('ETF','E T F');
}

function narrator(toast) {
  let owned=null,retry;
  const stop=()=>{
    clearTimeout(retry);
    if (!owned) return;
    const {synth,utterance}=owned;
    owned=null;
    utterance.onstart=utterance.onend=utterance.onerror=null;
    synth.cancel();
  };
  function available(id) {
    return localChinese(window.speechSynthesis?.getVoices()||[],id);
  }
  function speak(report,role,attempt=0) {
    stop();
    const voice=available(report.id),synth=window.speechSynthesis;
    if (synth && !voice && attempt<4) {
      retry=setTimeout(()=>speak(report,role,attempt+1),200);return;
    }
    if(!voice || !window.SpeechSynthesisUtterance) {
      toast('未找到本机中文语音，已保留字幕');return;
    }
    if (synth.speaking || synth.pending || synth.paused) return;
    try {
      const utterance=new SpeechSynthesisUtterance(spokenText(report.line));
      utterance.voice=voice;
      utterance.lang=voice.lang;
      utterance.rate=.95+role.tempo*.16;
      utterance.pitch=.8+role.energy*.24;
      utterance.onstart=()=>{report.until=performance.now()+20000;};
      const finish=()=>{
        if(owned?.utterance!==utterance)return;
        owned=null;report.until=Math.min(report.until,performance.now()+200);
      };
      utterance.onend=finish;
      utterance.onerror=()=>{
        if(owned?.utterance!==utterance)return;
        owned=null;toast('本机朗读未启动，点击工位下方的“汇报”可重试');
      };
      owned={synth,utterance};
      synth.speak(utterance);
    } catch {owned=null;toast('本机朗读暂不可用，已保留字幕');}
  }
  return {available,speak,stop,busy:()=>!!owned};
}

function dialogHTML(row,report,voice) {
  const cue=report.cue;
  const who=`<b>${esc(row.name)}</b> <span>${persona(row.id).trait}</span>`;
  const title=cue ? (cue.replay?'历史回放':'新成交')+' · '+stamp(cue.fill) : '工位汇报';
  const voiceLabel=voice?'关闭本机语音':'开启本机语音';
  return `<div class="of-bubble-head${cue?' of-stamped':''}">
    <i class="of-bars" aria-hidden="true"><i></i><i></i><i></i><i></i></i>${who}
    <small>${esc(title)}</small>
    <button data-voice title="${voiceLabel}" aria-label="${voiceLabel}" aria-pressed="${voice}">${icon(voice?'voice':'silent')}</button>
    <button data-dismiss aria-label="收起汇报" title="收起汇报">${icon('close')}</button>
    </div><div class="of-line-text" role="status">${esc(report.line)}</div>`;
}

// 连续路过不发言。停住或直接巡查即触发，轻微调整视角、快照轮询不重复打招呼。
export function encounter() {
  let target='',started=0,met='',away=0;
  return (id,ts,focused,moving)=>{
    if(!id) {
      if(!away) away=ts;
      target='';
      if(ts-away>430) met='';
      return false;
    }
    if(away && ts-away>430) met='';
    away=0;
    if (id!==target || moving) {target=id;started=ts;}
    if (id===met || !focused && (moving || ts-started<230))return false;
    met=id;return true;
  };
}

export function conversation(s,root,toast) {
  const node=root.querySelector('#ofSpeech'),speaker=narrator(toast);
  let meet=encounter(),last='',hidden=false,wasActive=false,nearId='',arrival=0;
  function layout(width,height,panel) {
    const side=panel.width<width*.81;
    const inline=s.wide || !side && panel.top<278;
    const body=inline && s.panel==='worker' && root.querySelector('#ofPanel .of-scroll');
    if(body) {
      if(node.parentNode!==body)body.prepend(node);
    } else if(node.parentNode!==root) root.append(node);
    node.classList.toggle('of-inline',!!body);
    node.classList.toggle('of-small',!side || height<505);
    if(!body) {
      node.style.setProperty('--box-w',Math.round(side?panel.left:width)+'px');
      node.style.setProperty('--box-b',Math.round(side?0:height-panel.top)+'px');
    }
  }
  function begin(row,ts,cue=null) {
    if (!row) return;
    if(cue && !cue.replay)cue.announced=true;
    const line=cue?tradeLine(row,cue):briefing(row);
    const report={id:row.id,line,ts,cue,until:ts+Math.min(11000,Math.max(3200,line.length*146))};
    s.brief=report;hidden=false;last='';
    if (s.voice==='local')speaker.speak(report,persona(row.id));
    else speaker.stop();
  }
  function stop(reset=false) {
    speaker.stop();
    if(s.brief)s.brief.until=0;
    if(reset) {
      meet=encounter();nearId='';s.brief=null;
      node.hidden=true;last='';
    }
  }
  function dismiss() {hidden=true;stop();node.hidden=true;}
  function step(row,ts,blocked) {
    const id=row?.id, focused=s.panel==='worker';
    // 离开工位立即结束历史动作，防止回放被误当成大厅里的新成交。
    if(s.brief?.cue?.replay && (!focused || id!==s.brief.id)) {
      const owner=s.actors.get(s.brief.id);
      if(owner?.cue===s.brief.cue)owner.cue=null;
      s.brief.cue=null;s.brief.until=0;last='';
    }
    if (id!==nearId || blocked) {
      if(nearId)stop();
      nearId=id;arrival=ts;
    }
    const actor=s.actors.get(id),cue=actor?.cue;
    if(!focused && s.person.moving>.23)arrival=ts;
    const checking=focused && ts-arrival<240 && !row?.lastFill && !s.detail && s.page==='summary';
    const entered=!checking && meet(blocked?'':id,ts,focused,s.person.moving>.23);
    if (!blocked && id && !checking) {
      const fresh=cue?.fill && !cue.replay && !cue.announced && cue.until>ts;
      if (fresh && (entered || s.brief?.id===id)) begin(row,ts,cue);
      else if (entered || focused && s.brief?.id!==id) begin(row,ts);
    }
    const report=id && s.brief?.id===id && !blocked?s.brief:null;
    if(report?.cue && ts>Math.max(report.until,report.ts+9000)) {
      report.cue=null;last='';
    }
    if(report && !report.cue && report.until<ts) report.line=briefing(row);
    const speaking=report && report.until>ts && !hidden;
    let active=!!speaking;
    for (const person of s.staff) {
      person.talk=speaking && person.id===id ? Math.max(0,(ts-report.ts)/1000):-1;
      person.action=performanceAt(person.cue,ts);
      if(person.action)active=true;
    }
    const show=focused && !!report && !hidden;
    if (node.hidden===show) node.hidden=!show;
    if (show) {
      const key=report.line+s.voice;
      if(last!==key) {
        node.innerHTML=dialogHTML(row,report,s.voice==='local');
        node.style.setProperty('--person',row.color);last=key;
      }
      if(speaking!==wasActive)node.classList.toggle('talking',!!speaking);
      wasActive=speaking;
    }
    return active || checking || !!id && !blocked && !focused && ts-arrival<300;
  }
  function meeting(item){
    speaker.stop();
    if(s.voice==='local' && speaker.available(item.id)){
      speaker.speak({id:item.id,line:item.line,until:0},persona(item.id));
    }
  }
  return {layout,step,begin,stop,dismiss,meeting,speaking:speaker.busy,available:speaker.available,
    reading:()=>speaker.busy() && s.brief?.until>performance.now()};
}
