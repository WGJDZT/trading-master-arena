/* 股市基咪斗 · ARENA CONTROL v1.5
   双视图巡检上位机：主体总览 ⇄ 单个体档案（hash 路由）
   主体轮询 /api/overview，个体页轮询 /api/status 和 /api/agent/<id>。
   上位机不调用任何会改变个体状态的接口——老板巡查，员工照常干活。
   A 股惯例：涨=红，跌=绿。金额单位「分」，价格单位「厘」。
   v1.3：ETag 条件请求 + gzip，数据不变直接 304 跳过重绘；页面隐藏暂停、
   断线指数退避；综合竞赛积分榜。
   v1.4：行情三档节奏 + 个体帧驱动决策 + 30s 思考心跳；状态灯阈值随节奏联动。
   v1.5：详情页无闪烁（深层 keyed 补丁、曲线骨架常驻、滚动路径恢复、
   新心跳柔和闪入）；详情轮询与主体解耦、巡检时隐藏主体面板不重绘。 */
(() => {
  'use strict';
  const $ = s => document.querySelector(s);
  const INIT = 30000000, MAX_POS = 10, REFRESH_MS = 4000, DETAIL_MS = 4000, MAX_BACKOFF_MS = 30000;
  const S = {
    data: null, status: null, detail: null,
    period: 'day', hidden: new Set(), seen: new Set(), seenHb: null,
    tab: 'overview', view: 'main', agent: '', candidateDay: null,
    lastOk: 0, polls: 0, pollRequest: null, detailRequest: null,
    etag: '', detailEtag: '', etagAgent: '', statusEtag: '', statusRetryAt: 0,
    failStreak: 0, detailFailStreak: 0, nextAt: 0, nextDetailAt: 0,
    routeTimer: null,
    hits: 0, clockBase: null,
    chart: null, chartSig: '', detailCurveSig: '', lastCurveTab: '', detailAt: 0,
    summaryAt: 0, summarySync: false, detailSync: false, preview: false,
    summaryWarming: false, detailWarming: false, summaryPreview: null,
  };
  const navData = () => (S.view !== 'main' && S.status) || S.data || S.status || {agents: []};
  // 仅当前窗口内复用同一个体、同一页的快照。切页仍向服务校验，绝不跨账本套用。
  const details = new Map(), DETAIL_TTL = 30000, SWITCH_MS = 16, SYNC_MS = 1500;
  const serviceKey = o => JSON.stringify([o?.system?.started, o?.system?.version]);
  const fillsSeen = new Map();
  function highestFill(id, service, seq = -1) {
    const prior = fillsSeen.get(id);
    if (prior?.service === service && prior.seq >= seq) return prior.seq;
    fillsSeen.set(id, {service, seq});
    return seq;
  }
  function rememberDetail(key, data, etag, at) {
    details.delete(key);
    details.set(key, {data, etag, at, service: serviceKey(navData())});
    if (details.size > 24) details.delete(details.keys().next().value);
  }

  // 总览轻档只用于进页首帧，不能拿它的 ETag 确认完整账本。其他页若已见更新的
  // 成交序号，旧总览和旧详情都不可回填。跨进程、策略版本变化时同样失效。
  function previewDetail() {
    const key = S.agent + '|' + S.tab;
    const service = serviceKey(navData()), now = Date.now();
    const summary = S.data?.agents?.find(a => a.id === S.agent);
    const profile = S.data?.profiles?.[S.agent];
    const latest = navData().agents.find(a => a.id === S.agent);
    const current = serviceKey(S.data) === service;
    const recent = at => at && now - at >= 0 && now - at < DETAIL_TTL;
    const seq = highestFill(S.agent, service, Math.max(latest?.fill_seq ?? -1,
      current ? summary?.fill_seq ?? -1 : -1));
    const version = latest?.strategy_version || (current && summary?.strategy_version);
    const valid = d => d?.id === S.agent && (d.fill_seq ?? -1) >= seq &&
      (!version || d.strategy_version === version);
    const cached = details.get(key);
    const full = cached?.service === service && recent(cached.at) &&
      cached.data.tab === S.tab && valid(cached.data);
    const light = S.tab === 'overview' && current && recent(S.summaryAt) &&
      valid(summary) && valid(profile) && profile.fill_seq === summary.fill_seq &&
      profile.strategy_version === summary.strategy_version;
    if (full && (!light || cached.at >= S.summaryAt)) {
      S.detail = cached.data; S.detailAt = cached.at;
      S.detailEtag = cached.etag; S.etagAgent = key; S.checking = true;
    } else if (light) {
      S.detail = {...summary, ...profile, tab: 'overview'};
      S.detailAt = S.summaryAt; S.checking = S.preview = true;
    } else if (current && recent(S.summaryAt) && valid(summary)) {
      S.summaryPreview = summary;
    }
  }

  /* ---------- 无闪烁增量补丁 ----------
     定期刷新最容易伤眼睛的是「整块 innerHTML 重建」：节点被销毁后
     入场动画重播、滚动位置归零、hover / 展开状态丢失、列表瞬间跳位。
     这里按 data-k 复用节点，只同步真正变化的属性与子节点内容；
     节点身份稳定 ⇒ 动画不重播、滚动条与焦点保留。 */
  const parseNodes = (html, tag) => {
    const box = document.createElement(tag || 'div');
    box.innerHTML = html;
    return Array.prototype.filter.call(box.childNodes, n => n.nodeType === 1);
  };
  const keyOf = (n, i) => n.getAttribute('data-k') || '#' + i;
  function captureScroll(root, deep) {
    const marks = [];
    /* 记「索引路径」而不是节点引用：即使某个叶子块被 innerHTML 覆盖，
       也能按路径找到新节点把滚动位置放回去（详情页复盘全文/表格的兜底）。 */
    const path = n => {
      const p = []; let c = n;
      while (c && c !== root && c.parentNode)
        { p.unshift(Array.prototype.indexOf.call(c.parentNode.children, c)); c = c.parentNode; }
      return c === root ? p : null;
    };
    // 只读实际可滚动的容器。逐个访问表格单元和 SVG 的 scrollTop 会触发布局。
    const containers = deep && root.querySelectorAll
      ? root.querySelectorAll('.table-scroll,.timeline,.review-full,.days-strip,.incident-more>div')
      : [];
    for (const n of [root, ...containers]) {
      const {scrollTop, scrollLeft} = n;
      if (scrollTop || scrollLeft) {
        const p = path(n); if (p) marks.push([p, scrollTop, scrollLeft]);
      }
    }
    return () => marks.forEach(([p, t, l]) => {
      let n = root;
      for (const i of p) n = n && n.children ? n.children[i] : null;
      if (n && (n.scrollTop !== t || n.scrollLeft !== l)) { n.scrollTop = t; n.scrollLeft = l; }
    });
  }
  function syncNode(dst, src, opts) {
    if (dst === src) return;
    for (const a of src.attributes) {
      if (opts && opts.keepClass && a.name === 'class') continue;
      if (dst.getAttribute(a.name) !== a.value) dst.setAttribute(a.name, a.value);
    }
    for (const a of Array.prototype.slice.call(dst.attributes)) {
      // 展开历史是巡检者的本地选择，轮询刷新时保持原状。
      if (dst.tagName === 'DETAILS' && a.name === 'open') continue;
      if (!src.hasAttribute(a.name)) dst.removeAttribute(a.name);
    }
    const shallow = opts?.shallow?.includes(src.getAttribute('data-k'));
    if (shallow) return;                 // 骨架容器：内部由专门函数维护
    if (dst.isEqualNode?.(src)) return;
    /* 深层补丁：直接子节点带 data-k 时递归 keyed 同步，而不是整块 innerHTML 覆盖。
       详情页的滚动容器（时间线 / 表格）因此保持节点身份，滚动条与 hover 不丢。 */
    if (opts && opts.deep) {
      const kids = n => Array.prototype.some.call(n.children, c => c.hasAttribute('data-k'));
      if (kids(src) || kids(dst)) {
        applyChildren(dst, Array.prototype.slice.call(src.children),
                      Object.assign({}, opts, {_nested: true}));
        return;
      }
    }
    // 没有 DOM 树比较能力时，按键核对完子节点后才比较叶子模板。
    if (!dst.isEqualNode && dst.innerHTML === src.innerHTML) return;
    if (dst.replaceChildren) dst.replaceChildren(...src.childNodes);
    else dst.innerHTML = src.innerHTML;
    if (opts?.keepClass && dst.classList.contains('open')) {
      const label = dst.querySelector?.('.note-more');
      if (label) label.textContent = '▾ 收起复盘全文';
    }
  }
  /** 用 fresh 节点数组增量更新 el 的直接子节点；返回按新顺序排列的节点。 */
  function applyChildren(el, fresh, opts) {
    opts = opts || {};
    const restore = opts._nested || !el.children.length ? () => {} : captureScroll(el, opts.deep);
    const moved = opts.flip && el.animate && fresh.some((n, i) =>
      el.children[i] && keyOf(el.children[i], i) !== keyOf(n, i));
    const before = moved ? new Map() : null;
    if (before) for (const n of el.children)
      if (n.getBoundingClientRect) before.set(keyOf(n, 0), n.getBoundingClientRect().top);
    const old = new Map(), order = [], keep = new Set();
    Array.prototype.forEach.call(el.children, (n, i) => old.set(keyOf(n, i), n));
    fresh.forEach((n, i) => {
      const k = keyOf(n, i);
      let node = old.get(k);
      if (node && node.tagName === n.tagName && !keep.has(node)) { keep.add(node); syncNode(node, n, opts); }
      else { node = n; keep.add(node); }
      order.push(node);
    });
    order.forEach((node, i) => {
      if (el.children[i] !== node) el.insertBefore(node, el.children[i] || null);
    });
    while (el.children.length > order.length) el.removeChild(el.lastElementChild);
    restore();
    // FLIP：排名等顺序变化时让行平滑滑到新位置，而不是瞬间跳格
    if (before && el.animate !== undefined) {
      order.forEach(n => {
        const y0 = before.get(keyOf(n, 0));
        if (y0 == null || !n.getBoundingClientRect) return;
        const dy = y0 - n.getBoundingClientRect().top;
        if (Math.abs(dy) > 1 && n.animate)
          n.animate([{transform: `translateY(${dy}px)`}, {transform: 'none'}],
                   {duration: 380, easing: 'cubic-bezier(.22,.8,.25,1)'});
      });
    }
    return order;
  }
  // 仅保留每个容器最近一帧的实际模板。数组项对应唯一的顶层行或面板，
  // 变动项一次解析，其余保留真实节点、焦点及展开状态。不会按长度或时间猜测内容。
  const rendered = new WeakMap();
  function patch(el, html, opts = {}) {
    const prev = rendered.get(el);
    const tag = opts.tag || (el.tagName === 'TBODY' ? 'tbody' : 'div');
    const rows = Array.isArray(html);
    if (prev && (rows ? Array.isArray(prev.html) && prev.html.length === html.length &&
        html.every((v, i) => prev.html[i] === v) : prev.html === html)) return prev.nodes;
    let fresh;
    if (rows && Array.isArray(prev?.html)) {
      const reusable = new Map(prev.html.map((v, i) => [v, prev.nodes[i]]));
      const changed = [];
      fresh = html.map((v, i) => {
        const node = reusable.get(v);
        if (!node) changed.push(i);
        else reusable.delete(v);
        return node;
      });
      if (changed.length) {
        const parsed = parseNodes(changed.map(i => html[i]).join(''), tag);
        changed.forEach((i, j) => { fresh[i] = parsed[j]; });
      }
    } else fresh = parseNodes(rows ? html.join('') : html, tag);
    const nodes = applyChildren(el, fresh, opts);
    rendered.set(el, {html, nodes});
    return nodes;
  }
  /** 深层补丁：详情页专用，递归复用每一层带 data-k 的节点。 */
  const patchDeep = (el, html, opts) => patch(el, html, Object.assign({deep: true}, opts || {}));
  /** 纯文本/静态块：内容一致则完全不碰 DOM。 */
  const patchText = (el, text) => {
    const s = String(text);
    if (el.textContent !== s) el.textContent = s;
  };

  // ---------- 格式化 ----------
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const moneyFormat = new Intl.NumberFormat('zh-CN',
    {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const yuan = n => moneyFormat.format(Number(n || 0) / 100);
  const signed = n => (n > 0 ? '+' : '') + yuan(n);
  const holdingValue = a => a.position_value ?? a.positions_total?.value ?? (a.equity - a.cash);
  const shareOf = (amount, equity, digits = 2) => equity > 0 && Number.isFinite(amount)
    ? (amount / equity * 100).toFixed(digits) + '%' : '—';
  const px = n => (Number(n || 0) / 1000).toFixed(3);
  const bp = v => (Number(v || 0) / 100).toFixed(2) + '%';
  const cls = n => n > 0 ? 'up' : n < 0 ? 'down' : 'flat';
  const bj = ts => new Date(Number(ts || 0) * 1000 + 8 * 3600 * 1000)
    .toISOString().replace('T', ' ').slice(0, 19);
  const hhmm = ts => bj(ts).slice(11, 16);
  const hhmmss = ts => bj(ts).slice(11, 19);
  const bjDate = ts => bj(ts).slice(0, 10);
  const mm = m => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
  const ago = ts => { const d = Math.max(0, Math.floor(Date.now() / 1000 - (ts || 0)));
    return d < 60 ? d + ' 秒前' : d < 3600 ? Math.floor(d / 60) + ' 分钟前' : Math.floor(d / 3600) + ' 小时前'; };
  const dur = s => { const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    return (h ? h + 'h ' : '') + m + 'm'; };
  const yi = n => (Number(n || 0) / 1e8).toFixed(2) + ' 亿';
  const rankMonth = () => S.data?.system?.month ||
    bjDate(S.data?.system?.now || S.data?.now || Date.now()/1000).slice(0, 7);
  const initial = () => S.data?.system?.initial_cents || INIT;
  // 明确的 null 表示未参评。旧服务未提供 period_value，按同一份总览数据兼容计算。
  function rankVal(a, p) {
    if ('period_value' in a) return a.period_value;
    if (p === 'win') return a.performance?.trades ? a.performance.win_rate : null;
    if (p === 'score') return a.score?.score ?? a.score;
    if (p === 'month') return a.months?.[rankMonth()] ?? 0;
    return p === 'total' ? a.equity - initial() : a.day_pnl;
  }
  const rankTxt = (v, p) => !Number.isFinite(v) ? '—'
    : p === 'win' ? v.toFixed(1) + '%'
    : p === 'score' ? v.toFixed(1) + ' 分' : '¥ ' + signed(v);
  const empty = t => `<div class="empty">${esc(t)}</div>`;

  function toast(msg) {
    const t = $('#toast'); t.textContent = msg; t.classList.add('show');
    clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove('show'), 2400);
  }

  // ---------- 顶栏 ----------
  function runtimeNotice(runtime, offline = false) {
    const el = $('#opsAlert');
    if (!el) return;
    const warnings = Object.values(runtime?.issues || {});
    if (!offline && S.view === 'main' && S.summarySync) warnings.push(syncMessage(S.summaryAt, S.summaryWarming));
    const message = offline
      ? '看板连接中断，正在重试。' + (S.lastOk ? '上次成功连接 ' + bj(S.lastOk / 1000) + '，页面数据可能过期。' : '暂时无法确认个体状态。')
      : warnings.join('　/　');
    el.classList.toggle('disconnected', offline);
    el.hidden = !message;
    patchText(el, message);
  }

  function topbar(o) {
    const sys = o.system || {}, mkt = o.market || {};
    runtimeNotice(sys.runtime);
    const phase = o.phase || '连接中';
    const pill = $('#phase');
    pill.className = 'phase-pill' + (/交易|竞价/.test(phase) ? ' trade'
      : /休市|待核实|结算/.test(phase) ? ' rest' : '');
    // 只在阶段变化时重建状态灯。
    if (pill.dataset.phase !== phase) {
      pill.innerHTML = '<i></i>' + esc(phase);
      pill.dataset.phase = phase;
    }
    patchText($('#policy'), sys.policy || '模拟仓允许一切发生 · 全市场 ±10% 主板');
    patchText($('#brandVer'), 'ARENA CONTROL · v' + (sys.version || '1.5'));
    // 304 命中时不重绘数据，时钟仍需连续走：用上次同步的服务器时间本地推算
    const now = S.clockBase
      ? S.clockBase.now + Math.floor((Date.now() - S.clockBase.at) / 1000)
      : (sys.now || Math.floor(Date.now() / 1000));
    patchText($('#clock'), hhmmss(now));
    patchText($('#date'), '北京时间 · ' + bjDate(now) + ' · ' +
      ['周日','周一','周二','周三','周四','周五','周六'][new Date((now + 8 * 3600) * 1000).getUTCDay()]);

    const dbank = sys.databank || {};
    const lights = [
      ['服务', S.lastOk && Date.now() - S.lastOk < 12000 ? '运行中' : '连接中断',
        S.lastOk && Date.now() - S.lastOk < 12000 ? '' : 'bad'],
      ['行情', (() => {
        const cd = sys.cadence || {}, trading = /交易|竞价|连续/.test(phase);
        const stale = trading ? Math.max(45, (cd.quote || 10) * 4) : Math.max(180, (cd.quote || 60) * 3);
        const lag = mkt.quote_ts ? Date.now() / 1000 - mkt.quote_ts : 1e9;
        if (mkt.quote_ts && trading && lag > stale) return '滞后 ' + Math.floor(lag) + 's';
        return mkt.quote_ts ? ago(mkt.quote_ts) : '等待快照';
      })(), (() => {
        const cd = sys.cadence || {}, trading = /交易|竞价|连续/.test(phase);
        const stale = trading ? Math.max(45, (cd.quote || 10) * 4) : Math.max(180, (cd.quote || 60) * 3);
        const lag = mkt.quote_ts ? Date.now() / 1000 - mkt.quote_ts : 1e9;
        return lag < stale ? '' : trading ? 'bad' : 'warn';
      })()],
      ['日线库', dbank.ready ? `${dbank.codes} 只 / ${dbank.bars} 条` : '同步中', dbank.ready ? '' : 'warn'],
      ['日历', sys.calendar_source || '核实中', sys.is_trading_day === null ? 'warn' : ''],
    ];
    patch($('#lights'), lights.map(([k, v, c]) =>
      `<span class="light ${c}" data-k="${esc(k)}"><i></i>${esc(k)} · ${esc(v)}</span>`).join(''));
    patchText($('#marketSub'), `共享快照 ${mkt.count || 0}/${mkt.pool || 0} 只 · 更新 ${mkt.quote_ts ? hhmmss(mkt.quote_ts) : '--:--:--'}`);
  }

  // ---------- 巡视导航 ----------
  // 放大字号或切换个体时，只调整横向导航，不改变页面纵向位置。
  function revealCurrentAgent() {
    const strip = $('#navAgents').parentElement;
    const item = S.agent ? $('#navAgents .nav-chip.on') : S.view === 'weekly' ? $('#navWeekly') : $('#navMain');
    if (!strip || !item) return;
    if (item.offsetLeft < strip.scrollLeft ||
        item.offsetLeft + item.offsetWidth > strip.scrollLeft + strip.clientWidth) {
      strip.scrollLeft = Math.max(0, item.offsetLeft - (strip.clientWidth - item.offsetWidth) / 2);
    }
  }

  function nav(o) {
    const A = o.agents || [];
    $('#navMain').classList.toggle('on', S.view === 'main');
    const greedyLink = $('#navGreedy');
    if (greedyLink) greedyLink.hidden = S.view !== 'main' || !S.data?.greedy;
    patch($('#navAgents'), A.map(a => {
      const idle = /休市|初始化|待核实|未初始化/.test(a.status || '');
      const err = a.error || /error/i.test(a.status || '');
      return `<button class="nav-chip ${S.view === 'agent' && S.agent === a.id ? 'on' : ''}"
        style="--ac:${a.color}" data-k="${esc(a.id)}" data-id="${esc(a.id)}" title="${esc(a.strategy)} · ${esc(a.status)}">
        <i></i>${esc(a.name)}<span class="st ${err ? 'err' : idle ? 'idle' : ''}"></span></button>`;
    }).join(''));
    const focus = S.agent || S.view;
    if (S.navFocus !== focus && (!S.agent || A.some(a => a.id === S.agent))) {
      S.navFocus = focus;
      revealCurrentAgent();
    }
    $('#viewMain').hidden = S.view !== 'main';
    $('#viewAgent').hidden = S.view !== 'agent';
  }

  function go(hash) {
    if (location.hash === hash) applyRoute();
    else location.hash = hash;
  }
  function applyRoute() {
    const parts = (location.hash || '').replace(/^#\/?/, '').split('/').filter(Boolean);
    const was = S.view, prevAgent = S.agent, prevTab = S.tab;
    S.openGreedy = parts[0] === 'greedy';
    if (was === 'main' && window.scrollY !== undefined) S.mainScroll = window.scrollY;
    S.view = parts[0] === 'weekly' && window.weeklyBook ? 'weekly' :
      (parts[0] === 'agent' && parts[1]) ? 'agent' : 'main';
    window.weeklyBook?.route(S.view === 'weekly', parts[1] || '', parts[2] || '');
    S.agent = S.view === 'agent' ? decodeURIComponent(parts[1]) : '';
    const tabs = ['overview', 'rules', 'selection', 'records', 'quality'];
    S.tab = tabs.includes(parts[2]) ? parts[2] : 'overview';
    if (prevAgent !== S.agent) S.candidateDay = null;
    [...$('#agentTabs').children].forEach(b => b.classList.toggle('on', b.dataset.t === S.tab));
    nav(navData());
    if (was !== S.view) {
      cancelRequest('pollRequest');
      if (S.view !== 'main') pauseJourney();
      S.nextAt = 0; S.failStreak = 0;
    }
    if (S.openGreedy && S.data?.greedy) openGreedy();
    if (prevAgent !== S.agent || prevTab !== S.tab || was === 'weekly') {
      window.tradePoints?.close();
      window.candidateChart?.close();
      window.reviewBook?.close();
      window.tradeStudy?.cancel();
      cancelRequest('historyRequest');
      cancelRequest('trendRequest');
      trendCost.page = 0;
      if (prevAgent !== S.agent) { trendCost.code = ''; trendCost.filter = 'done'; }
      S.history = null; S.historyError = '';
      cancelRequest('detailRequest');
      clearTimeout(S.routeTimer);
      S.detailFailStreak = 0;
      // 切换后立刻移除上一份账本，网络延迟或读取失败时也不能串页。
      S.detail = null; S.seenHb = null; S.detailCurveSig = '';
      S.detailEtag = ''; S.nextDetailAt = 0; S.detailAt = 0;
      S.summaryPreview = null; S.detailWarming = S.detailSync = S.preview = S.checking = false;
      if (S.view === 'agent') previewDetail();
      if (prevAgent !== S.agent && !S.detail && !S.summaryPreview) patch($('#agentHero'), '');
    }
    runtimeNotice(navData().system?.runtime);
    // 切到新个体从顶部看，回到主体恢复上次巡查到的位置
    const y = S.view === 'main' ? (S.mainScroll || 0)
      : (was === 'agent' && prevAgent === S.agent ? undefined : 0);
    if (y !== undefined && window.scrollTo && parts[0] !== 'greedy') {
      const jump = () => { try { window.scrollTo({top: y, behavior: 'instant'}); }
                           catch (e) { window.scrollTo(0, y); } };
      if (typeof requestAnimationFrame === 'function') requestAnimationFrame(jump); else jump();
    }
    // 导航和详情各有一个请求槽。快速切换时合并过渡页，只查询最终目的地。
    if (S.view === 'agent') {
      renderDetail();
      clearTimeout(S.routeTimer);
      S.nextDetailAt = Date.now() + SWITCH_MS;
      S.routeTimer = setTimeout(() => loadDetail(true), SWITCH_MS);
    }
    if (was !== S.view) {
      if (S.view === 'main') rankStamp('正在更新');
      refresh();
    }
  }

  // ---------- KPI ----------
  function lastClose(agents, sys) {
    if (sys?.is_trading_day !== false || !agents.length) return null;
    const day = agents[0].day_settled;
    if (!day) return null;
    let pnl = 0;
    for (const a of agents) {
      const note = a.reviews?.find(r => r.day === day);
      if (day !== a.day_settled || !Number.isFinite(note?.day_pnl)) return null;
      pnl += note.day_pnl;
    }
    return {day,pnl};
  }

  function kpis(o) {
    const A = o.agents || [], mkt = o.market || {}, sys = o.system || {};
    const eq = A.reduce((s, a) => s + a.equity, 0);
    const close = lastClose(A,sys);
    const day = close?.pnl ?? A.reduce((s, a) => s + a.day_pnl, 0);
    const trades = A.reduce((s, a) => s + a.performance.trades, 0);
    const wins = A.reduce((s, a) => s + a.performance.wins, 0);
    const wr = trades ? wins / trades * 100 : 0;
    const holding = A.filter(a => a.positions > 0).length;
    const items = [
      ['总权益', '¥ ' + yuan(eq), `${A.length} 位选手 · 初始 ¥ ${yuan(initial() * A.length)}`, 'var(--cyan)'],
      [close ? '最近收盘盈亏' : '当日盈亏', (day > 0 ? '+' : '') + '¥ ' + yuan(day),
        close ? `${close.day} · 查看周复盘 →` : sys.is_trading_day === false ? '休市 · 等待完整日结' :
        `实时盯市 · 相对基准 ${day / Math.max(1, initial() * A.length) * 10000 | 0} bp`, day > 0 ? 'var(--up)' : 'var(--down)'],
      ['累计平仓胜率', trades ? wr.toFixed(1) + '<small>%</small>' : '—', `${wins} 胜 / ${trades} 轮完整交易`, 'var(--violet)'],
      ['持仓个体', holding + '<small> / ' + A.length + '</small>', `${sys.t0_agents || 0} 个 ETF T+0 · 其余 T+1`, 'var(--gold)'],
      ['涨停 / 跌停', (mkt.limit_up || 0) + '<small> / ' + (mkt.limit_down || 0) + '</small>',
        `涨 ${mkt.advance || 0} · 跌 ${mkt.decline || 0} · 平 ${mkt.flat || 0}`, 'var(--up)'],
      ['池内均涨', (mkt.avg_chg_bp >= 0 ? '+' : '') + bp(mkt.avg_chg_bp || 0).replace('%','').replace('+','') + '<small>%</small>',
        `宽度 ${mkt.breadth || 0}% · 全市场 ${sys.pool || 0} 只`, 'var(--down)'],
    ];
    patch($('#kpis'), items.map(([l, v, e, c], i) => `
      <div class="kpi" data-k="${esc(l)}" style="animation-delay:${i * 45}ms"><div class="glow" style="background:${c}"></div>
        <div class="lab"><i style="background:${c}"></i>${esc(l)}</div>
        <div class="val ${i === 1 ? cls(day) : ''}">${v}</div>
        <div class="ext" title="${esc(e)}">${i === 1 && close ? `<a class="wk-link" href="#/weekly/${encodeURIComponent(close.day)}">${esc(e)}</a>` : esc(e)}</div></div>`).join(''));
  }

  // ---------- 贪心算法 · 独立模拟账户 ----------
  // 复用总览快照。排名和预估由策略端给出，前端不重新排序，也不并入竞赛统计。
  const greedyNum = (n, format = String) => Number.isFinite(n) ? format(n) : '—';
  const greedyHeat = t => greedyNum(t, n => Number(n.toFixed(2)) + '%');
  const greedyStock = s => `<b>${esc(s.name)}</b> <small>${esc(s.code)}</small>`;
  const greedyReturn = v => greedyNum(v, n => (n > 0 ? '+' : '') +
    (n / 100).toFixed(n && Math.abs(n) < .1 ? 6 : 3) + '%');
  const greedyDays = v => greedyNum(v, n => n.toFixed(2) + ' 个交易日');
  function greedyPick(g) {
    const top = g.ranked?.[0];
    if (!Number.isFinite(top?.daily_bp)) return '';
    return `<span class="greedy-pick"><span>${g.position ? '观察首位' : '本轮首选'} ${greedyStock(top)}</span>
      <span>${esc(top.agent)} 推荐</span><span>日均期望 <b>${greedyReturn(top.daily_bp)}</b></span>
      <span>预计持有 ${greedyDays(top.expected_days)}</span>
      <span>校准胜率 ${greedyNum(top.rate_bp, bp)}</span></span>`;
  }
  function greedy(g) {
    const panel = $('#panel-greedy');
    if (!panel) return;
    panel.hidden = !g;
    if (!g) return;
    const stamp = g.quote_ts ? '行情 ' + bj(g.quote_ts) : g.ts ? bj(g.ts) : esc(g.day);
    const heat = Number.isFinite(g.temperature) ? `<i style="--heat:${g.temperature}%"></i>` : '';
    patch($('#greedyHeat'), `<span>市场温度 <b>${greedyHeat(g.temperature)}</b></span>${heat}
      <span>涨 ${greedyNum(g.advancers)} · 跌 ${greedyNum(g.decliners)}</span>
      <time>${stamp}</time>`);
    const metrics = [
      ['初始本金', g.initial], ['总权益', g.equity], ['可用现金', g.cash], ['持仓市值', g.value],
      ['当日盈亏', g.day_pnl, true], ['累计盈亏', g.pnl, true],
    ];
    patch($('#greedyMetrics'), metrics.map(([label, value, change]) =>
      `<div data-k="${label}"><span>${label}（元）</span>
        <b class="${change ? cls(value) : ''}">${greedyNum(value, change ? signed : yuan)}</b>
        ${label === '累计盈亏' && g.initial > 0 && Number.isFinite(value)
          ? `<strong class="${cls(value)}">${gjPercent(value / g.initial)}</strong>` : ''}</div>`));
    patch($('#greedyState'), `<b>${esc(g.status || '等待更新')}</b>
      ${g.position ? `<span>持有 ${greedyStock(g.position)}</span>` : ''}
      <span>${esc(g.reason)}</span>${greedyPick(g)}`);
    if (S.openGreedy) openGreedy();
    if ($('#greedyDetails').open) greedyDetails(g);
  }

  function greedyDetails(g) {
    showJourney(g);
    const p = g.position;
    const outcome = g.closed > 0 && Number.isFinite(g.wins)
      ? `已平仓 ${g.closed} 轮 · ${g.wins} 胜 · 模拟成交胜率 ${(100 * g.wins / g.closed).toFixed(2)}%`
      : '暂无完整平仓记录';
    patchText($('#greedyResults'), outcome);
    patch($('#greedyHolding'), p ? `<div class="greedy-position" data-k="${esc(p.code)}">
      <div>${greedyStock(p)} · ${greedyNum(p.qty)} 股 · ${esc(p.agent)} 推荐
        <span>建仓 ${esc(p.buy_day)} ${p.buy_ts ? hhmm(p.buy_ts) : ''}
        ${p.holding_days > 0 ? ' · 持仓第 ' + esc(p.holding_days) + ' 个交易日' : ''}</span></div>
      <div>成本价 ${greedyNum(p.cost, px)} · 现价 ${greedyNum(p.last, px)} · 市值 ${greedyNum(p.value, yuan)} 元
        <b class="${cls(p.unrealized)}">浮动盈亏 ${greedyNum(p.unrealized, signed)} 元</b></div>
      <div>买入时${Number.isFinite(p.raw_rate_bp) ? '校准胜率' : '预估胜率'} ${greedyNum(p.rate_bp, bp)}${Number.isFinite(p.raw_rate_bp) ? '（原始 ' + bp(p.raw_rate_bp) + '）' : ''} · 综合分 ${greedyNum(p.score)} · 入选强度 ${greedyNum(p.strength)} · 市场温度 ${greedyHeat(p.temperature)}</div>
      ${Number.isFinite(p.daily_bp) ? `<div>买入时日均期望 ${greedyReturn(p.daily_bp)} · 整轮期望 ${greedyReturn(p.expected_bp)} · 预计持有 ${greedyDays(p.expected_days)}
        · 预计平均盈利幅度 ${greedyNum(p.upside_bp, bp)} · 预计平均亏损幅度 ${greedyNum(p.downside_bp, bp)}</div>` : ''}
    </div>` : p === null ? '<p>当前空仓，等待下一次买入机会。</p>' : '<p>等待持仓同步</p>');

    const ranked = g.ranked || [], trades = g.fills || [];
    const legacy = ranked.length && !Number.isFinite(ranked[0].daily_bp);
    patchText($('#greedyCount'), `本轮可买 ${greedyNum(g.eligible)} 只 · 展示 ${ranked.length} 只`
      + (p ? ' · 持仓期间仅供观察' : '') + (legacy ? ' · 旧版快照，保留原排序' : ''));
    patch($('#greedyRanked'), ranked.length ? ranked.map((r, i) => {
      const sample = r.trades > 0 ? `${greedyNum(r.wins)} 胜 / ${greedyNum(r.trades)} 轮` : '无样本 · 仅估计';
      const base = Number.isFinite(r.adjusted_bp) ? `<small>基准 ${bp(r.adjusted_bp)}</small>` : '';
      const seen = Number.isFinite(r.last_m) ? `<small>${mm(r.last_m)} 入选</small>` : '';
      const calibrated = Number.isFinite(r.raw_rate_bp);
      return `<tr data-k="${esc(r.code)}">
        <td>${i + 1} · ${greedyStock(r)}</td>
        <td><b>${greedyReturn(r.daily_bp)}</b><small>整轮 ${greedyReturn(r.expected_bp)}</small></td>
        <td>${greedyDays(r.expected_days)}</td>
        <td>${calibrated ? '校准 ' : ''}${greedyNum(r.rate_bp, bp)}${calibrated ? `<small>原始 ${bp(r.raw_rate_bp)}</small>` : ''}</td>
        <td>盈 ${greedyNum(r.upside_bp, bp)}<small>亏 ${greedyNum(r.downside_bp, bp)}</small></td>
        <td>${esc(r.agent)}<small>顺位 ${r.rank > 0 ? greedyNum(r.rank) : '—'}</small></td>
        <td>${sample}${base}</td><td>${greedyNum(r.score)}<small>强度 ${greedyNum(r.strength)}</small></td>
        <td>${greedyNum(r.last, px)}${seen}</td><td>${esc(r.reason)}</td></tr>`;
    }) : '<tr><td class="empty" colspan="10">暂无入选股票</td></tr>');
    patch($('#greedyFills'), trades.length ? trades.map(f =>
      `<tr data-k="${esc(f.id)}"><td>${greedyStock(f)}</td>
        <td><span class="side ${f.side === '买入' ? 'buy' : 'sell'}">${esc(f.side)}</span></td>
        <td>${f.ts ? bj(f.ts) : esc(f.day)}</td><td>${greedyNum(f.price, px)}</td><td>${greedyNum(f.qty)}</td>
        <td>${greedyNum(f.amount, yuan)}</td><td><b class="${cls(f.pnl)}">${greedyNum(f.pnl, signed)}</b></td>
        <td>${esc(f.reason)}</td></tr>`) : '<tr><td class="empty" colspan="8">暂无成交</td></tr>');
  }

  // 贪心模拟只持有一只股票。用真实成交配对，按账户权益和本轮实投分别计收益。
  const gj = {mode:'return', selected:null, key:'', at:0, history:null, request:null, error:''};
  const gjPercent = n => greedyNum(n, v => (v > 0 ? '+' : '') + (100 * v).toFixed(2) + '%');
  const gjFees = f => f ? f.fee + f.stamp + f.impact : 0;
  const gjMoney = v => greedyNum(v, n => signed(n) + ' 元');
  function entryFromReason(text) {
    // 老记录仅使用成交时写下的数值，不用今天的模型重算。
    const number = re => {
      const s = re.exec(text)?.[1];
      return s == null ? null : Number(s);
    };
    const rate = number(/预估胜率\s*([\d.]+)%/);
    const daily = number(/日均净期望\s*([+-]?[\d.]+)%/);
    return {agent:text.split(' · ')[0], temperature:number(/市场温度\s*([\d.]+)%/),
      strength:number(/选股强度\s*(\d+)/), score:number(/综合分\s*([+-]?[\d.]+)/),
      rate_bp:rate == null ? null : rate * 100, expected_days:number(/预计持有\s*([\d.]+)/),
      daily_bp:daily == null ? null : daily * 100, trades:number(/参考\s*(\d+)\s*轮/)};
  }

  function greedyRounds(g, history) {
    const fills = history?.fills || [...(g.fills || [])].reverse();
    const rounds = [];
    for (let i = 0; i < fills.length; ++i) {
      const buy = fills[i];
      if (buy.side !== '买入') continue;
      const sell = fills[i+1];
      if (sell && (sell.side !== '卖出' || sell.id !== buy.id + 1 ||
          sell.code !== buy.code || sell.qty !== buy.qty)) continue;
      const pos = !sell && g.position?.code === buy.code && g.position.buy_ts === buy.ts ? g.position : null;
      if (!sell && !pos) continue;
      const entry = history?.entries?.[buy.id], fee = gjFees(buy), cost = buy.amount + fee;
      const pnl = sell ? sell.pnl : pos.unrealized, equity = sell ? sell.cash : g.equity;
      if (!Number.isFinite(pnl) || !Number.isFinite(equity) || !(cost > 0)) continue;
      const pick = {...entryFromReason(buy.reason || ''), ...entry?.pick, ...pos};
      rounds.push({id:buy.id, n:(buy.id + 1) / 2, buy, sell, pos, entry, pick, equity, cost, pnl,
        fee:fee + gjFees(sell), rate:pnl / cost, total:(equity - g.initial) / g.initial});
    }
    return rounds;
  }

  function gjChart(g, rows, selected) {
    const net = gj.mode === 'net';
    const fmt = net ? gjMoney : gjPercent;
    const graph = $('#gjGraph');
    if (!rows.length) {
      patch(graph, '<p>首次买入后，将从初始本金开始记录每轮的收益变化。</p>');
      patchText($('#gjLegend'), '');
      return;
    }
    const ix = rows.indexOf(selected);
    const begin = Math.max(0, Math.min(ix - 6, rows.length - 14));
    const visible = rows.slice(begin, begin + 14);
    const first = visible[0];
    const dots = visible.map(r => ({r, val:net ? r.pnl : r.total, label:'第' + r.n + '轮'}));
    if (!net) dots.unshift({val:(first.equity - first.pnl - g.initial) / g.initial,
      label:first.n === 1 ? '本金' : '期初'});
    const vs = dots.map(d => d.val);
    const high = Math.max(0,...vs), low = Math.min(0,...vs);
    const pad = (high - low || (net ? 100 : .01)) * .16;
    const y = n => (high + pad - n) * 100 / (high - low + 2 * pad);
    const x = i => net ? (i+.5)*100/dots.length : i*100/(dots.length-1);
    const line = dots.filter(d => !d.r?.pos).map((d,i) => x(i)+','+y(d.val)).join(' ');
    const last = dots.length - 1;
    const live = dots[last].r?.pos;
    const mark = (i,d) => `${x(i)},${y(d.val)}`;
    const axis = [high,low].filter((v,i,a) => i === a.indexOf(v));
    const height = n => Math.abs(y(n)-y(0));
    const svg = net ? '' : `<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <polyline points="${line}" fill="none" stroke="var(--violet)" stroke-width="3" vector-effect="non-scaling-stroke"/>
      ${live ? `<polyline points="${mark(last-1,dots[last-1])} ${mark(last,dots[last])}" fill="none" stroke="var(--cyan)" stroke-width="2.5" stroke-dasharray="6 4" vector-effect="non-scaling-stroke"/>` : ''}
      </svg>`;
    patch(graph, `<div class="gj-grid" role="group" aria-label="${net ? '逐轮净盈亏' : '累计收益率'}">
      ${axis.map(v => `<span class="gj-axis" style="top:${y(v)}%">${net ? yuan(v) : gjPercent(v)}</span>`).join('')}
      <i class="gj-zero" style="top:${y(0)}%"></i>${svg}
      ${dots.map((d,i) => {
        const r = d.r, active = r === selected;
        const label = `${d.label} ${r?.buy.name || ''} ${r?.pos ? '浮动' : ''}${fmt(d.val)}`;
        const point = `left:${x(i)}%;top:${y(d.val)}%`;
        const tick = (i === 0 || i === last || (active && (last < 6 || (i > 1 && i < last-1))) || last < 4);
        return `${net ? `<i class="gj-bar ${cls(d.val)}" style="left:${x(i)}%;top:${Math.min(y(0),y(d.val))}%;height:${height(d.val)}%;width:${Math.min(12,56/dots.length)}%"></i>` : ''}
          ${r ? `<button class="gj-dot${r.pos ? ' live' : ''}" type="button" data-gj-id="${r.id}" style="${point}" aria-pressed="${active}" aria-label="${esc(label)}" title="${esc(label)}"></button>` :
            `<i class="gj-origin" style="${point}"></i>`}
          ${tick ? `<span class="gj-tick" style="left:${x(i)}%">${d.label}</span>` : ''}`;
      }).join('')}
    </div>`);
    patch($('#gjLegend'), `<span>${net ? '每轮均已扣费' : '按轮次连接平仓权益'}${live ? (net ? ' · 青色点为浮动' : ' · 虚线含持仓浮动') : ''}</span>
      <b class="${cls(net ? selected.pnl : selected.total)}">第 ${selected.n} 轮 · ${fmt(net ? selected.pnl : selected.total)}</b>`);
  }

  function gjStats(g, rows, history) {
    const closed = rows.filter(r => r.sell);
    const open = g.position ? g.position.unrealized : 0;
    const full = closed.length === g.closed && rows.length === g.closed + (g.position ? 1 : 0);
    const fees = full ? rows.reduce((n,r) => n+r.fee, 0) : null;
    const wins = g.closed > 0 ? (100*g.wins/g.closed).toFixed(1) + '%' : '—';
    const realised = g.pnl - open;
    patchText($('#gjCount'), `已平仓 ${g.closed || 0} 轮 · ${g.wins || 0} 胜`);
    const stats = [['已实现', gjMoney(realised), realised], ['持仓浮动', gjMoney(open), open],
      ['平仓胜率', wins], ['每轮平均净收益', g.closed ? gjMoney(realised / g.closed) : '—'],
      ['费用已扣', greedyNum(fees, n => yuan(n) + ' 元')], ['最大回撤', greedyNum(history?.max_dd_bp, bp)]];
    patch($('#gjOutcomes'), stats.map(([k,v,n]) =>
      `<div><span>${k}</span><b class="${n == null ? '' : cls(n)}">${v}</b></div>`));
    const note = !g.closed ? '平仓后统计胜率与每轮净收益。'
      : g.closed === 1 ? '仅 1 轮已平仓，尚不能判断效果是否稳定。'
      : '胜率只统计已平仓轮次，持平计入分母。';
    patchText($('#gjNote'), note + (history?.peak != null ? ' 盘中最高权益 ' + yuan(history.peak) + ' 元，回撤取盘中记录。' : ''));
  }
  function gjDecision(row) {
    const e = row.entry, p = row.pick, other = e?.alternatives?.[0];
    if (!e?.eligible) return '仅展示成交时记录的依据，暂无入场候选快照。';
    if (e.eligible === 1) return '当时只有 1 只符合条件的股票。';
    if (!other) return `当时有 ${e.eligible} 只符合条件的股票。`;
    const compare = [['daily_bp','日均期望更高'], ['rate_bp','校准胜率更高'],
      ['score','综合分更高'], ['rank','推荐顺位更靠前'], ['code','按股票代码排序在前']];
    const diff = compare.find(([k]) => p[k] !== other[k]);
    const why = diff ? (diff[0] === 'daily_bp' ? diff[1] : '日均期望相同，' + diff[1]) : '按入场时的排序取首位';
    return `当时 ${e.eligible} 只可买，和第二名 ${esc(other.code)} 相比，${why}。`;
  }

  function gjReview(g, r) {
    if (!r) {
      patch($('#gjReview'), '<p>暂无可配对的交易。首轮成交后可回看选股依据和资金变化。</p>');
      return;
    }
    const {buy:b, sell:s, pos, pick:p, entry:e} = r;
    const label = s ? '已平仓' : '持仓中';
    const when = f => f.ts ? bj(f.ts) : esc(f.day);
    const days = s ? e?.days : pos?.holding_days > 0 ? pos.holding_days - 1 : null;
    const actual = s ? '实际' : '截至当前';
    const why = String(b.reason || '').split(' · ');
    const reason = why.length >= 5 && /选股强度/.test(why[1]) ? why[why.length-1] : b.reason;
    const vs = s && Number.isFinite(p.expected_bp)
      ? ` · 较预期 ${(r.rate*10000 >= p.expected_bp ? '高 ' : '低 ') + Math.abs(r.rate*100 - p.expected_bp/100).toFixed(2)} 个百分点` : '';
    const outcome = s ? `卖价 ${px(s.price)} 元 · 卖出费用 ${yuan(gjFees(s))} 元` :
      `现价 ${greedyNum(pos.last, px)} 元 · 市值 ${yuan(pos.value)} 元`;
    const other = (e?.alternatives || []).map((a,i) =>
      `<span>${i+2}. ${esc(a.name || a.code)} · ${esc(a.agent || a.agent_id)} · 日均 ${greedyReturn(a.daily_bp)}</span>`).join('');
    patch($('#gjReview'), `<div class="gj-title">
      <span class="gj-round">第 ${r.n} 轮</span>${greedyStock(b)}
      <span>${esc(p.agent || '—')} 推荐</span><span>${label}</span>
      <strong class="${cls(r.pnl)}">${s ? '净收益' : '浮动盈亏'} ${gjMoney(r.pnl)}　${gjPercent(r.rate)}</strong>
      </div>
      <div class="gj-flow">
       <div><b>入选依据</b>
          <span>强度 ${greedyNum(p.strength)} · 入场温度 ${greedyHeat(e?.temperature ?? p.temperature)} · 综合分 ${greedyNum(p.score)}</span>
          <span>${Number.isFinite(p.raw_rate_bp) ? '原始胜率 ' + bp(p.raw_rate_bp) + ' → 校准 ' : '预估胜率 '}${greedyNum(p.rate_bp,bp)}</span>
          <span>日均期望 ${greedyReturn(p.daily_bp)} · 参考 ${greedyNum(p.trades)} 轮</span>
          <small>${esc(reason)}</small>
       </div>
       <div><b>买入</b><time>${when(b)}</time>
          <span>${px(b.price)} 元 × ${b.qty} 股 · 买入费用 ${yuan(gjFees(b))} 元</span>
          <span>实投 ${yuan(r.cost)} 元 · 剩余 ${yuan(b.cash)} 元</span>
          <small>预计跨 ${greedyNum(p.expected_days,n=>n.toFixed(2))} 个交易日 · 整轮期望 ${greedyReturn(p.expected_bp)}</small>
       </div>
       <div><b>${s ? '清仓' : '跟踪持仓'}</b><time>${s ? when(s) : g.ts ? bj(g.ts) : esc(g.day)}</time>
          <span>${outcome}</span>
          <span>${actual}${Number.isFinite(days) ? '跨 ' + days + ' 个交易日 · ' : ' · '}${s ? '清仓后' : '账户'}权益 ${yuan(r.equity)} 元</span>
          <small>${esc(s ? s.reason : g.reason)}</small>
       </div>
      </div>
      <div class="gj-verdict"><span>${gjDecision(r)}</span>${other}
        <span>单票按含费实投计算${vs}。账户累计收益率 <b class="${cls(r.total)}">${gjPercent(r.total)}</b></span></div>`);
  }

  function gjTable(rows) {
    const groups = new Map(), closed = rows.filter(r => r.sell);
    for (const r of closed) {
      const k = r.pick.agent || '来源未记录';
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(r);
    }
    function segment(title, list) {
      if (!list.length) return '';
      const pnl = list.reduce((n,r)=>n+r.pnl,0);
      const rated = list.filter(r=>Number.isFinite(r.pick.rate_bp));
      const estimated = rated.length === list.length ? bp(rated.reduce((n,r)=>n+r.pick.rate_bp,0)/rated.length) : '—';
      const win = (100*list.filter(r=>r.pnl>0).length/list.length).toFixed(1)+'%';
      return `<div><b>${esc(title)}</b>${list.length} 轮 · 平均预估胜率 ${estimated} · 实际 ${win} · <strong class="${cls(pnl)}">${gjMoney(pnl)}</strong></div>`;
    }
    patch($('#gjGroups'), segment('最近平仓',closed.slice(-5)) + segment('再前一组',closed.slice(-10,-5))
      + [...groups].map(([name, list]) => segment(name,list)).join('') +
      '<small>每组最多 5 轮，推荐来源按全部已平仓统计。单票净收益率以含费实投为分母，账户累计以初始本金为分母，持仓浮动未扣未来卖出费用。</small>');
    patch($('#gjRounds'), [...rows].reverse().map(r=>`<tr data-k="${r.id}"><td><button type="button" data-gj-id="${r.id}">第${r.n}轮 · ${esc(r.buy.name)}</button></td>
      <td>${esc(r.pick.agent)}</td><td>${esc(r.buy.day)} → ${r.sell ? esc(r.sell.day) : '持有中'}</td>
      <td>${greedyNum(r.pick.rate_bp,bp)}</td><td>${greedyReturn(r.pick.expected_bp)}</td>
      <td class="${cls(r.rate)}">${gjPercent(r.rate)}</td><td class="${cls(r.pnl)}">${r.sell ? '' : '浮动 '}${gjMoney(r.pnl)}</td>
      <td class="${cls(r.total)}">${gjPercent(r.total)}</td></tr>`));
  }

  function showJourney(g) {
    if (!$('#greedyJourney') || !g) return;
    const seq = g.fills?.[0]?.id || 0, key = serviceKey(S.data)+'|'+seq;
    if (key !== gj.key) {
      gj.request?.abort();
      Object.assign(gj,{key,at:0,history:null,request:null,error:''});
    }
    if (seq && S.data?.greedy_history && typeof fetch === 'function' && typeof AbortController !== 'undefined' &&
        !gj.request && Date.now() - gj.at > 30000 && !document.hidden && S.view === 'main') {
      const req = gj.request = new AbortController();
      gj.at = Date.now();
      readJson('/api/greedy-history','',req).then(({data})=>{
        if (gj.request !== req || req.signal.aborted) return;
        if (data?.seq === seq && Array.isArray(data.fills)) {
          gj.history = data;
          gj.error = '';
        } else gj.error = '历史同步中';
      }).catch(err=>{
        if (gj.request === req && !req.signal.aborted) gj.error = err.status === 404 ? '当前使用成交摘要' : '历史暂不可用';
      }).finally(()=>{
        if (gj.request !== req) return;
        gj.request = null;
        if (!req.signal.aborted && $('#greedyDetails').open && S.view === 'main') showJourney(S.data?.greedy);
      });
    }
    const rows = greedyRounds(g,gj.history);
    const selected = rows.find(r=>r.id === gj.selected) || rows[rows.length-1];
    const ix = rows.indexOf(selected);
    const full = rows.length === g.closed + (g.position ? 1 : 0);
    const status = gj.error || (gj.request && !gj.history ? '读取入场快照中' :
      seq && !S.data?.greedy_history ? '成交摘要 · 新版后台启动后补充候选对照、回撤和分时' : '');
    patchText($('#gjHistory'), [full ? `共 ${rows.length} 轮` : `仅显示最近 ${rows.length} 轮`,status].filter(Boolean).join(' · '));
    $('#gjOlder').disabled = ix <= 0;
    $('#gjNewer').disabled = $('#gjLatest').disabled = ix < 0 || ix === rows.length-1;
    $('#gjMore').hidden = !rows.length;
    gj.rows = rows;
    gj.index = ix;
    gjStats(g,rows,gj.history);
    gjChart(g,rows,selected);
    gjReview(g,selected);
    traceLoad(g,selected);
    if ($('#gjMore').open) gjTable(rows);
  }

  $('#greedyJourney')?.addEventListener('click', event => {
    const btn = event.target.closest('button');
    if (!btn || !gj.rows) return;
    if (btn.dataset.gjMode) {
      gj.mode = btn.dataset.gjMode;
      for (const b of document.querySelectorAll('[data-gj-mode]'))
        b.setAttribute('aria-pressed', String(b === btn));
    } else if (btn.dataset.gjId) gj.selected = Number(btn.dataset.gjId);
    else if (btn.id === 'gjLatest') gj.selected = null;
    else gj.selected = gj.rows[gj.index + (btn.id === 'gjOlder' ? -1 : 1)]?.id;
    showJourney(S.data?.greedy);
    if (btn.closest('#gjRounds')) $('#gjReview').scrollIntoView({block:'center'});
  });
  $('#gjMore')?.addEventListener('toggle', () => {
    if ($('#gjMore').open && gj.rows) gjTable(gj.rows);
  });

  // 成交点来自流水，中间点用持有期内的分钟价估算，不跨缺口、午休或隔夜连线。
  const trace = {key:'', at:0, data:null, req:null, index:null, points:[]};
  function traceCursor(i) {
    const points = trace.points;
    if (!points.length || !$('#gjSlider')) return;
    i = Math.max(0,Math.min(i,points.length - 1));
    const [ts,pnl] = points[i];
    $('#gjPin').style.left = (i * 100 / (points.length - 1)) + '%';
    $('#gjSlider').value = i;
    const what = !i ? '买入' : i === points.length-1 ? trace.end : '浮动';
    trace.index = i === points.length-1 ? null : i;
    patchText($('#gjReading'), bj(ts) + ' · ' + what + ' ' + gjMoney(pnl));
  }
  function traceDraw(g,r,data) {
    const end = r.sell?.ts || g.ts;
    const mid = data.points.filter(([ts])=>ts>r.buy.ts && ts<end);
    trace.end = r.sell ? '清仓' : '持仓';
    const points = trace.points = [[r.buy.ts,-gjFees(r.buy)],...mid,[end,r.pnl]];
    const values = points.map(p=>p[1]);
    const hi = Math.max(0,...values), lo = Math.min(0,...values);
    const x = i => (i * 100 / (points.length-1)).toFixed(3);
    const y = v => (88 - 76 * (v-lo) / (hi-lo || 1)).toFixed(2);
    const path = points.map(([ts,p],i)=>{
      const span = i ? ts-points[i-1][0] : 0;
      return (span > 0 && span <= (i===1 || i===points.length-1 ? 120 : 60) ? 'L' : 'M') + x(i)+','+y(p);
    }).join(' ');
    const limits = [...new Set([hi,lo])].map(v=>
      `<span class="gj-axis" style="top:${y(v)}%">${yuan(v)}</span>`).join('');
    const high = mid.length ? Math.max(...mid.map(p=>p[1])) : null;
    const low = mid.length ? Math.min(...mid.map(p=>p[1])) : null;
    const slider = `<input type="range" id="gjSlider" min="0" max="${points.length-1}" aria-label="逐点查看持仓盈亏" value="${points.length-1}">`;
    patch($('#gjLine'), `<div class="gj-trace">
      <div class="gj-readout"><b>第 ${r.n} 轮 · ${esc(r.buy.name)}</b>
        ${mid.length ? `<span>分钟最高 ${gjMoney(high)}　最低 ${gjMoney(low)}</span>` : '<span>暂无区间分钟记录，仅列成交与末点</span>'}
        <output id="gjReading" for="gjSlider"></output></div>
      <div class="gj-grid gj-curve" id="gjTraceArea">
        ${limits}<i class="gj-zero" style="top:${y(0)}%"></i>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <path d="${path}" stroke="var(--cyan)" fill="none" stroke-width="2" vector-effect="non-scaling-stroke"/>
        </svg>
        <i class="gj-pin" id="gjPin"></i>
        <b class="gj-mark up" style="left:0;top:${y(values[0])}%">B</b>
        <b class="gj-mark ${r.sell?'down':'live'}" style="left:100%;top:${y(r.pnl)}%">${r.sell?'S':'现'}</b>
        <span class="gj-edge">${bj(r.buy.ts).slice(5,16)}</span><span class="gj-edge">${bj(end).slice(5,16)}</span>
      </div>
      ${slider}
      <small>按采样顺序排列，可拖动逐点查看。中间 ${mid.length} 个点按分钟价估算浮盈，缺档不补线。买入扣买费，清仓点扣除双边费用。</small>
    </div>`);
    traceCursor(trace.index ?? points.length-1);
  }
  function traceLoad(g,r) {
    const panel = $('#gjMinutes');
    if (!panel) return;
    panel.hidden = !r || !gj.history;
    const key = r ? gj.key + '|' + r.id : '';
    const active = g && !panel.hidden && panel.open && $('#greedyDetails').open && S.view === 'main' && !document.hidden;
    if (key !== trace.key || !active) {
      trace.req?.abort();
      Object.assign(trace,{key,at:0,data:null,req:null,index:null,points:[]});
    }
    if (!active) return;
    if (trace.data) traceDraw(g,r,trace.data);
    if (trace.req || Date.now()-trace.at < (r.sell && trace.data ? 300000 : 30000)) return;
    if (!trace.data) patch($('#gjLine'),'<p>正在读取持仓期间的分钟记录…</p>');
    const req = trace.req = new AbortController();
    trace.at = Date.now();
    readJson('/api/greedy-path?buy='+r.id,'',req).then(({data})=>{
      if (trace.req !== req || req.signal.aborted) return;
      if (data?.id !== r.id || data.code !== r.buy.code || data.buy_ts !== r.buy.ts ||
          data.sell_ts !== (r.sell?.ts ?? null) || !Array.isArray(data.points)) throw Error('stale');
      trace.data = data;
      traceDraw(S.data.greedy,gj.rows[gj.index],data);
    }).catch(()=>{
      if (trace.req === req && !req.signal.aborted && !trace.data)
        patch($('#gjLine'),'<p>分时记录暂不可用，收起后重新展开可重试。</p>');
    }).finally(()=>{if (trace.req === req) trace.req=null;});
  }
  $('#gjMinutes')?.addEventListener('toggle',()=>{
    if (gj.rows) traceLoad(S.data?.greedy,gj.rows[gj.index]);
  });
  $('#gjLine')?.addEventListener('input',event=>{
    if (event.target.id === 'gjSlider') traceCursor(+event.target.value);
  });
  $('#gjLine')?.addEventListener('pointermove',event=>{
    const box = event.target.closest('#gjTraceArea')?.getBoundingClientRect();
    if (box?.width) traceCursor(Math.round((event.clientX-box.left)/box.width*(trace.points.length-1)));
  });

  // ---------- SVG ----------
  const sparks = [];
  function cardSparkline(a, i) {
    const key = JSON.stringify([a.color, a.curve]);
    if (sparks[i]?.key !== key)
      sparks[i] = {key, svg: sparkline(a.curve, a.color, 'sg' + i)};
    return sparks[i].svg;
  }
  function sparkline(pts, color, id) {
    if (!pts || pts.length < 2) return '<svg viewBox="0 0 200 34"></svg>';
    const v = pts.map(p => p[1]), lo = Math.min(...v), hi = Math.max(...v), span = Math.max(1, hi - lo);
    const X = i => i / (pts.length - 1) * 200, Y = x => 30 - (x - lo) / span * 26;
    const d = pts.map((p, i) => (i ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join(' ');
    return `<svg viewBox="0 0 200 34" preserveAspectRatio="none">
      <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${color}" stop-opacity=".32"/>
        <stop offset="100%" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
      <path d="${d} L200 34 L0 34 Z" fill="url(#${id})"/>
      <path d="${d}" fill="none" stroke="${color}" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/>
      <circle cx="${X(pts.length - 1).toFixed(1)}" cy="${Y(v[v.length - 1]).toFixed(1)}" r="2.4" fill="${color}"/></svg>`;
  }

  // 以图表实际宽度绘制坐标轴，避免小窗口把文字跟随 SVG 一起缩小。
  function chartLayout(box, detail) {
    const W = Math.max(210, Math.round(box?.clientWidth || 860));
    const root = typeof getComputedStyle === 'function'
      ? parseFloat(getComputedStyle(document.documentElement).fontSize) || 16 : 16;
    const font = Math.round(root * .875);
    const H = detail ? Math.max(226, font * 15) : Math.max(280, font * 18);
    return {W, H, font, P:{l:Math.ceil(font * 4.75 + 7), r:Math.round(font * 1.75), t:18, b:font + 18}};
  }

  function visibleTimes(values, x, font) {
    const out = [];
    for (const minute of [...new Set(values)]) {
      if (!out.length || x(minute) - x(out[out.length-1]) >= font * 3.85) out.push(minute);
    }
    if (out.length > 1 && values.length) out[out.length-1] = values[values.length-1];
    return out;
  }

  function equityChart(A) {
    if (window.tradeStudy?.funds($('#fundMain'), $('#chart'), A, true, () => equityChart(A))) return;
    const {W,H,font,P} = chartLayout($('#chart'), false);
    const visible = A.filter(a => (a.curve || []).length > 0 && !S.hidden.has(a.id));
    const sig = JSON.stringify([W, font, visible.map(a => [a.id, a.name, a.color, a.curve])]);
    if (sig === S.chartSig && $('#eqSvg')) return;
    const series = visible.map(a => ({id: a.id, name: a.name, color: a.color,
      pts: a.curve.filter(p => p[1] > 0 && p[0] >= 540 && p[0] <= 900)})).filter(s => s.pts.length);
    const box = $('#chart');
    const skeleton = () => {
      box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" id="eqSvg"><g id="eqBody"></g>
        <line id="cross" x1="0" y1="${P.t}" x2="0" y2="${H - P.b}" stroke="rgba(34,211,238,.5)"
          stroke-dasharray="3 3" style="display:none"/></svg>
        <div id="tip" style="position:absolute;display:none;pointer-events:none;z-index:5;padding:9px 11px;
          border-radius:9px;background:rgba(9,15,26,.96);border:1px solid rgba(34,211,238,.3);
          box-shadow:0 12px 30px rgba(0,0,0,.5);font-size:.875rem;min-width:180px"></div>
        <div class="chart-empty" id="chartEmpty" style="display:none">等待交易时段生成分钟级资金曲线 · 每个个体一条独立曲线</div>`;
      const svg = $('#eqSvg'), cross = $('#cross'), tip = $('#tip');
      let hovered, minute;
      svg.addEventListener('mousemove', e => {
        const c = S.chart; if (!c) return;
        const r = svg.getBoundingClientRect();
        const vx = (e.clientX - r.left) / r.width * c.W;
        const m = Math.round(c.M0 + (vx - c.P.l) / (c.W - c.P.l - c.P.r) * (c.M1 - c.M0));
        cross.setAttribute('x1', vx); cross.setAttribute('x2', vx); cross.style.display = '';
        if (hovered !== c || minute !== m) {
          hovered = c; minute = m;
          let rows = `<div style="color:#8b9bb7;font:.875rem var(--mono);margin-bottom:5px">${mm(Math.max(c.M0, Math.min(c.M1, m)))}</div>`;
          c.series.forEach(s => {
            const best = s.pts.find(p => p[0] === m);
            if (!best) return;
            rows += `<div style="display:flex;gap:8px;justify-content:space-between;margin:2px 0">
              <span><i style="display:inline-block;width:7px;height:7px;border-radius:2px;background:${s.color};margin-right:5px"></i>${esc(s.name)}</span>
              <b style="font-family:monospace;color:${best[1] >= INIT ? '#ff5b6e' : '#22c58b'}">${yuan(best[1])}</b></div>`;
          });
          tip.innerHTML = rows;
        }
        tip.style.display = 'block';
        const rect = box.getBoundingClientRect();
        tip.style.left = Math.max(0, Math.min(e.clientX - rect.left + 14, rect.width - tip.offsetWidth - 4)) + 'px';
        tip.style.top = Math.max(4, e.clientY - rect.top - 80) + 'px';
      });
      svg.addEventListener('mouseleave', () => { cross.style.display = 'none'; tip.style.display = 'none'; });
      S.chartSig = '';
    };
    if (!$('#eqSvg')) skeleton();
    $('#tip').style.display = 'none';
    $('#cross').style.display = 'none';
    if (!series.length) {
      $('#eqSvg').style.display = 'none';
      $('#chartEmpty').style.display = '';
      $('#eqBody').innerHTML = '';
      S.chart = null; S.chartSig = sig;
      return;
    }
    $('#eqSvg').style.display = '';
    $('#chartEmpty').style.display = 'none';
    $('#eqSvg').setAttribute('viewBox', `0 0 ${W} ${H}`);
    $('#cross').setAttribute('y2', H - P.b);
    const all = series.flatMap(s => s.pts.map(p => p[1]));
    let lo = Math.min(INIT, ...all), hi = Math.max(INIT, ...all);
    const pad = Math.max((hi - lo) * .18, 60000);
    lo -= pad; hi += pad;
    const M0 = 540, M1 = 900;
    const X = m => P.l + Math.max(0, Math.min(1, (m - M0) / Math.max(1, M1 - M0))) * (W - P.l - P.r);
    const Y = e => P.t + (hi - e) / (hi - lo) * (H - P.t - P.b);
    let g = '';
    for (let i = 0; i <= 4; i++) {
      const e = hi - (hi - lo) * i / 4, y = Y(e);
      g += `<line x1="${P.l}" y1="${y.toFixed(1)}" x2="${W - P.r}" y2="${y.toFixed(1)}"
        stroke="rgba(148,163,184,.11)" stroke-dasharray="3 5"/>
        <text x="${P.l - 8}" y="${(y + 3.5).toFixed(1)}" text-anchor="end"
        fill="#a6b8d3" font-size="${font}" font-family="monospace">${(e / 100 / 10000).toFixed(2)}万</text>`;
    }
    visibleTimes([540, 600, 660, 720, 780, 840, 900], X, font).forEach(m => {
      g += `<line x1="${X(m).toFixed(1)}" y1="${P.t}" x2="${X(m).toFixed(1)}" y2="${H - P.b}"
        stroke="rgba(148,163,184,.06)"/>
        <text x="${X(m).toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="#a6b8d3"
        font-size="${font}" font-family="monospace">${mm(m)}</text>`;
    });
    g += `<line x1="${P.l}" y1="${Y(INIT).toFixed(1)}" x2="${W - P.r}" y2="${Y(INIT).toFixed(1)}"
      stroke="rgba(251,191,36,.35)" stroke-dasharray="6 5"/>
      <text x="${W - P.r - 4}" y="${(Y(INIT) - 6).toFixed(1)}" text-anchor="end"
      fill="#fbbf24" font-size="${font}" font-family="monospace">基准 30 万</text>`;
    series.forEach(s => {
      const d = s.pts.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join(' ');
      g += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="5" opacity=".10" stroke-linejoin="round"/>
        <path d="${d}" fill="none" stroke="${s.color}" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"/>
        <circle cx="${X(s.pts[s.pts.length-1][0]).toFixed(1)}" cy="${Y(s.pts[s.pts.length-1][1]).toFixed(1)}"
          r="3" fill="${s.color}"/>`;
    });
    S.chart = {series, W, H, P, M0, M1};
    $('#eqBody').innerHTML = g; S.chartSig = sig;
  }

  /** 单个体资金曲线（个体巡检页用），带基准线与网格。 */
  /** 单个体权益曲线：只产出 <g> 内容，SVG 骨架常驻 ⇒ 刷新不重建图表。 */
  function singleCurve(curve, color, {W,H,font,P}) {
    const pts = (curve || []).filter(p => p[1] > 0 && p[0] >= 540 && p[0] <= 900);
    if (!pts.length) return null;
    const v = pts.map(p => p[1]);
    let lo = Math.min(INIT, ...v), hi = Math.max(INIT, ...v);
    const pad = Math.max((hi - lo) * .2, 40000); lo -= pad; hi += pad;
    const M0 = 540, M1 = 900;
    const X = m => P.l + (m - M0) / Math.max(1, M1 - M0) * (W - P.l - P.r);
    const Y = e => P.t + (hi - e) / (hi - lo) * (H - P.t - P.b);
    let g = '';
    for (let i = 0; i <= 4; i++) {
      const e = hi - (hi - lo) * i / 4, y = Y(e);
      g += `<line x1="${P.l}" y1="${y.toFixed(1)}" x2="${W-P.r}" y2="${y.toFixed(1)}"
        stroke="rgba(148,163,184,.11)" stroke-dasharray="3 5"/>
        <text x="${P.l-8}" y="${(y+3.5).toFixed(1)}" text-anchor="end" fill="#a6b8d3"
        font-size="${font}" font-family="monospace">${(e/100/10000).toFixed(2)}万</text>`;
    }
    visibleTimes([540, 600, 660, 720, 780, 840, 900], X, font).forEach(m => {
      g += `<text x="${X(m).toFixed(1)}" y="${H-8}" text-anchor="middle" fill="#a6b8d3"
        font-size="${font}" font-family="monospace">${mm(m)}</text>`;
    });
    g += `<line x1="${P.l}" y1="${Y(INIT).toFixed(1)}" x2="${W-P.r}" y2="${Y(INIT).toFixed(1)}"
      stroke="rgba(251,191,36,.4)" stroke-dasharray="6 5"/>
      <text x="${W-P.r-4}" y="${(Y(INIT)-6).toFixed(1)}" text-anchor="end" fill="#fbbf24"
      font-size="${font}" font-family="monospace">基准 30 万</text>`;
    const d = pts.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join(' ');
    g += `<path d="${d} L${X(pts[pts.length-1][0]).toFixed(1)} ${H-P.b} L${X(pts[0][0]).toFixed(1)} ${H-P.b} Z"
      fill="${color}" opacity=".09"/>
      <path d="${d}" fill="none" stroke="${color}" stroke-width="2.2" stroke-linejoin="round"/>
      <circle cx="${X(pts[pts.length-1][0]).toFixed(1)}" cy="${Y(v[v.length-1]).toFixed(1)}"
      r="3.5" fill="${color}"/>`;
    return g;
  }

  function detailCurve(d) {
    const slot = $('#dtCurve'); if (!slot) return;
    if (window.tradeStudy?.funds($('#fundDetail'), slot, [d], false, () => detailCurve(d))) return;
    const c = d.curve || [];
    const layout = chartLayout(slot, true);
    const sig = JSON.stringify([layout.W, layout.font, d.id, d.color, c]);
    if (sig === S.detailCurveSig) return;
    S.detailCurveSig = sig;
    const g = singleCurve(c, d.color, layout);
    if (!g) {
      const msg = '<div class="chart-empty" style="height:190px">当日权益曲线将在交易时段按分钟生成</div>';
      if (slot.innerHTML !== msg) slot.innerHTML = msg;
      return;
    }
    if (!$('#dtSvg')) slot.innerHTML =
      '<svg id="dtSvg" viewBox="0 0 860 200" style="width:100%;height:auto;display:block"><g id="dtBody"></g></svg>';
    $('#dtSvg').setAttribute('viewBox', `0 0 ${layout.W} ${layout.H}`);
    const body = $('#dtBody');
    if (body.innerHTML !== g) body.innerHTML = g;
  }

  /** 新增心跳条目单独做一次柔和闪入；老条目节点复用，动画绝不重播。 */
  function markTimelineNew() {
    const box = $('#agentContent .timeline[data-k="timeline"]');
    if (!box) return;
    const first = !S.seenHb;
    const seen = S.seenHb || (S.seenHb = new Set());
    Array.prototype.forEach.call(box.children, n => {
      const k = n.getAttribute('data-k'); if (!k) return;
      if (!first && !seen.has(k)) n.classList.add('tl-new');
      seen.add(k);
    });
  }

  function legend(A) {
    patch($('#legend'), A.map(a => `<span class="lg ${S.hidden.has(a.id) ? 'off' : ''}"
      data-k="${esc(a.id)}" data-id="${esc(a.id)}"><i style="background:${a.color}"></i>${esc(a.name)}</span>`).join(''));
  }

  // ---------- 主体视图：市场 / 个体 / 排名 / 心跳 / 流水 / 笔记 / 控制台 ----------
  function market(m) {
    m = m || {};
    const total = Math.max(1, (m.advance || 0) + (m.decline || 0) + (m.flat || 0));
    const w = n => (n / total * 100).toFixed(1) + '%';
    const mv = (x, up) => {
      const p = Math.min(100, Math.abs(x.chg_bp) / 1000 * 100);
      return `<div class="mv ${up ? 'up' : 'down'}"><div class="fill" style="width:${p}%"></div>
        <span class="nm">${esc(x.name || x.code)}</span>
        <span class="pc">${x.chg_bp >= 0 ? '+' : ''}${bp(x.chg_bp)}</span></div>`;
    };
    patch($('#market'), `
      <div class="breadth" data-k="breadth"><div class="breadth-nums">
        <span class="u">▲ 上涨 ${m.advance || 0}</span><span class="f">— 平盘 ${m.flat || 0}</span>
        <span class="d">▼ 下跌 ${m.decline || 0}</span></div>
        <div class="bar"><span class="bu" style="width:${w(m.advance || 0)}"></span>
          <span class="bf" style="width:${w(m.flat || 0)}"></span>
          <span class="bd" style="width:${w(m.decline || 0)}"></span></div></div>
      <div class="market-stats" data-k="stats">
        <div class="mstat"><b class="${cls(m.avg_chg_bp)}">${m.avg_chg_bp >= 0 ? '+' : ''}${bp(m.avg_chg_bp || 0).replace('%','')}%</b><small>全市场均涨幅</small></div>
        <div class="mstat"><b class="up">${m.limit_up || 0}</b><small>涨停封板</small></div>
        <div class="mstat"><b class="down">${m.limit_down || 0}</b><small>跌停封板</small></div></div>
      <div class="movers" data-k="movers"><div><h4>领涨 TOP</h4>${(m.leaders || []).map(x => mv(x, true)).join('') || empty('暂无快照')}</div>
        <div><h4>领跌 TOP</h4>${(m.laggards || []).map(x => mv(x, false)).join('') || empty('暂无快照')}</div></div>`);
  }

  function agents(A) {
    sparks.length = A.length;
    patchText($('#agentCount'), A.length + ' 个独立个体');
    patch($('#agents'), A.map((a, i) => {
      const bad = a.error || /error/i.test(a.status || '');
      const idle = /休市|初始化|待核实|未初始化/.test(a.status || '');
      const wr = a.performance.win_rate || 0;
      const ratio = a.base ? a.day_pnl / a.base * 10000 : 0;
      return `<div class="agent" data-k="${esc(a.id)}" data-id="${esc(a.id)}" style="--ac:${a.color};animation-delay:${i * 30}ms">
        <div class="a-top"><span class="av" style="background:${a.color}">${esc(a.avatar)}</span>
          <span class="a-name"><b>${esc(a.name)}</b><small>${esc(strategyGuide(a).tag || a.strategy)} · ${esc(a.market_label || '')}</small></span>
          <i class="dot ${bad ? 'err' : idle ? 'idle' : ''}" title="${esc(a.status)}"></i></div>
        <div class="a-eq">¥ ${yuan(a.equity)}</div>
        <div class="a-pnl ${cls(a.day_pnl)}">${signed(a.day_pnl)} 元 <span style="opacity:.65">(${ratio >= 0 ? '+' : ''}${(ratio/100).toFixed(2)}%)</span></div>
        <div class="a-holding"><span>持仓市值 · ${shareOf(holdingValue(a), a.equity, 1)}</span><b>¥ ${yuan(holdingValue(a))}</b></div>
        <div class="a-spark">${cardSparkline(a, i)}</div>
        ${window.reviewBook?.badge(a) || ''}
        <div class="a-foot"><span class="wr">胜率 ${a.performance.trades ? wr.toFixed(1) + '%' : '—'}
          <span class="track"><i style="width:${Math.min(100, wr)}%;background:${a.color}"></i></span></span>
          <span class="badge ${a.positions ? 'hold' : ''}">${a.sizing ? '持 ' + a.positions + ' · 限 ' + a.sizing.limit : (a.positions ? a.positions + '/' + MAX_POS + ' 仓' : '空仓')} · 平仓 ${a.performance.trades} 笔</span></div>
      </div>`;
    }), {flip: true});
  }

  function rankStamp(warning = '') {
    const stamp = $('#rankStamp');
    const sys = S.data?.system || {};
    const ts = S.data?.agents?.[0]?.valuation_ts ?? (sys.quote_ts || S.data?.market?.quote_ts);
    const now = S.clockBase ? S.clockBase.now + (Date.now() - S.clockBase.at) / 1000 : sys.now;
    const delayed = /交易|竞价/.test(S.data?.phase || '') &&
        (!ts || now - ts > Math.max(45, (sys.cadence?.quote || 10) * 4));
    const state = warning || (S.summarySync ? syncMessage(S.summaryAt, S.summaryWarming) : delayed ? '行情滞后' : '');
    const time = ts ? '行情 ' + bj(ts) + '（北京时间）' : '等待行情快照';
    stamp.classList.toggle('stale', !!state);
    patchText(stamp, [state, time].filter(Boolean).join(' · '));
  }

  function rank(list, switched = false) {
    const p = S.period;
    const hints = {
      day: '当日盈亏 = 当前权益 − 日初权益',
      month: rankMonth() + ' · 本月各交易日盈亏合计',
      total: '累计收益 = 当前权益 − 初始资金 ¥ ' + yuan(initial()),
      win: '胜率 = 盈利笔数 ÷ 已平仓笔数 · 暂无平仓记录时不排名',
      score: '综合评分 =（收益分 + 胜率分 − 回撤扣分）× 置信系数',
    };
    patchText($('#rankHint'), hints[p]);
    const root = $('#rankList');
    if (switched) root.scrollTop = 0;
    const values = list.map(a => rankVal(a, p));
    const max = p === 'win' ? 100 : Math.max(1, ...values.filter(Number.isFinite).map(Math.abs));
    patch(root, list.length ? list.map((a, i) => {
      const v = values[i], valid = Number.isFinite(v);
      const place = valid ? ('rank' in a ? a.rank : i + 1) : null;
      const medal = ['', 'gold', 'silver', 'bronze'][place] || '';
      const perf = a.performance || {}, trades = perf.trades || 0;
      const score = a.score_detail || a.score;
      const ret = score?.ret_bp ?? ((a.equity - initial()) / initial() * 10000);
      const secondary = p === 'win'
        ? (trades ? `${perf.wins || 0} 胜 / ${trades} 笔已平仓` : '暂无已平仓交易')
        : p === 'score'
          ? `收益率 ${bp(ret)} · 回撤 ${bp(perf.max_dd_bp)}` +
            (score?.confidence != null ? ` · 置信系数 ${score.confidence.toFixed(2)}` : '')
          : `${a.strategy} · 已平仓 ${trades} 笔 · 回撤 ${bp(perf.max_dd_bp)}`;
      const width = valid ? Math.min(1, Math.abs(v) / max) * (p === 'win' ? 100 : 50) : 0;
      const left = p === 'win' ? 0 : (v < 0 ? 50 - width : 50);
      return `<a class="rk-row" data-k="${esc(a.id)}" href="#/agent/${encodeURIComponent(a.id)}/overview">
        <span class="rk ${medal}">${place ?? '—'}</span>
        <span class="av" style="background:${a.color}">${esc(a.avatar)}</span>
        <div class="rk-info"><b>${esc(a.name)}</b><small>${esc(secondary)}</small></div>
        <b class="rk-val ${p === 'win' ? '' : cls(v)}">${rankTxt(v, p)}</b>
        <span class="rbar ${p === 'win' ? 'wr' : cls(v)}" style="left:${left}%;width:${width}%"></span></a>`;
    }) : empty('暂无排名数据'), {flip: !switched});
  }

  // 两个视图共用成交口径。策略依据里的候选代码不能当成成交或当前持仓。
  function heartbeatAction(action) {
    const a = action || '观望';
    const ac = a === '买入' ? 'buy' : a === '卖出' ? 'sell'
      : a === '买卖成交' ? 'mixed' : a === '部分成交' || a === '未成交' ? 'warn' : 'watch';
    return `<span class="act ${ac}">${esc(a === '买入' || a === '卖出' ? a + '成交' : a)}</span>`;
  }

  function heartbeatBody(h, prefix) {
    const thought = h.thought ? `<div class="${prefix}-thought">${esc(h.thought)}</div>` : '';
    if (!h.detail) return thought;
    const detail = esc(String(h.detail).replace(/(^| · )候选 (\d+\/\d+)$/, '$1扫描范围 $2'));
    return thought + `<div class="${prefix}-detail" tabindex="0" title="${detail}">${detail}</div>`;
  }

  function heart(rows) {
    patchText($('#beatCount'), rows.length);
    const fresh = new Set();
    patch($('#heartList'), rows.length ? rows.map(h => {
      const key = h.ts + '|' + h.agent_id;
      const isNew = S.seen.size && !S.seen.has(key);
      fresh.add(key);
      return `<div class="hb ${isNew ? 'new' : ''}" data-k="${esc(key)}" style="--ac:${h.color}">
        <div class="hb-main"><div class="hb-top"><b>${esc(h.agent_name)}</b>
          <time>${bj(h.ts)}</time>${heartbeatAction(h.action)}
          ${h.theme ? `<span class="tag">${esc(h.theme)}</span>` : ''}</div>
          ${heartbeatBody(h, 'hb')}</div></div>`;
    }) : empty('暂无心跳'), {flip: true});
    S.seen = fresh;
  }

  function fills(rows) {
    patchText($('#fillCount'), rows.length + ' 笔');
    patch($('#fillBody'), rows.length ? rows.map(r => `<tr data-k="${esc([r.agent_id || r.agent_name, r.id ?? r.ts, r.code, r.side].join('|'))}">
      <td class="mono">${bj(r.ts).slice(5)}</td>
      <td><span class="av" style="display:inline-grid;width:20px;height:20px;border-radius:6px;font-size:.8125rem;
        background:${r.color};vertical-align:middle;margin-right:5px">${esc(r.avatar)}</span>${esc(r.agent_name)}</td>
      <td class="mono">${pointLink(r, r.agent_id, r.agent_name)}</td>
      <td><span class="side ${r.side === '买入' ? 'buy' : 'sell'}">${esc(r.side)}</span></td>
      <td class="mono">${px(r.price)}</td><td class="mono">${r.qty}</td>
      <td class="mono">${yuan(r.amount)}</td>
      <td class="mono ${r.pnl == null ? '' : cls(r.pnl)}">${r.pnl == null ? '—' : signed(r.pnl)}</td>
      <td class="reason" title="${esc(r.reason)}">${esc(r.reason)}</td></tr>`) :
      '<tr><td colspan="9" class="empty">暂无成交，交易时段自动生成</td></tr>');
  }

  function reviewWin(r) {
    return (r.trades ?? (r.wins + r.losses)) === 0 ? '暂无完整平仓' : '累计胜率 ' + r.win_rate + '%';
  }

  function notes(rows) {
    if (rows.length && window.reviewBook) {
      patch($('#noteList'), rows.map(n => window.reviewBook.card(n, {})));
      return;
    }
    // keepClass：复盘全文的展开/收起是用户状态，刷新不能把它合上
    patch($('#noteList'), rows.length ? rows.map((n, i) => `<div class="note" data-k="${esc(n.ts + '|' + n.agent_name)}" data-i="${i}" style="--ac:${n.color}">
      <div class="note-h"><span class="av" style="width:22px;height:22px;border-radius:7px;font-size:.8125rem;
        background:${n.color}">${esc(n.avatar)}</span><b>${esc(n.agent_name)}</b>
        <span style="color:var(--dim);font:.875rem var(--mono)">${esc(n.day)}</span>
        <time>${hhmm(n.ts)}</time></div>
      <div class="note-sum">${esc(n.summary)}</div>
      <div class="chips"><span class="chip">${reviewWin(n)}</span>
        <span class="chip ${n.pnl >= 0 ? 'ok' : ''}">累计 ¥ ${yuan(n.pnl)}</span>
        <span class="chip">回撤 ${n.max_dd_bp}bp</span></div>
      <div class="chips"><span class="chip">调参 ${esc(n.tuning || '参数维持')}</span></div>
      <div class="note-more">▸ 展开复盘全文</div><pre class="note-full">${esc(n.report)}</pre></div>`) :
      empty('每日 15:30 自动生成复盘笔记并上报主体'), {keepClass: true});
  }

  function console_(o) {
    const s = o.system || {}, d = s.databank || {}, m = o.market || {};
    const w = s.watchdog || {}, lc = s.ledger_check, cd = s.cadence || {};
    const items = [
      ['服务版本', 'v' + (s.version || '-'), ''],
      ['运行检查', ({ready:'正常', starting:'正在初始化', degraded:'有异常，请查看顶部提示'})[s.runtime?.state] || '等待检查',
        s.runtime?.ready ? 'ok' : 'warn'],
      ['运行时长', dur(s.uptime || 0), 'ok'],
      ['交易日判定', s.is_trading_day === true ? '是' : s.is_trading_day === false ? '否' : '待核实',
        s.is_trading_day === true ? 'ok' : 'warn'],
      ['日历依据', s.calendar_source || '-', ''],
      ['行情快照', m.quote_ts ? hhmmss(m.quote_ts) : '等待', m.quote_ts ? 'ok' : 'warn'],
      ['公共日线库', d.ready ? `${d.day} · ${d.codes} 只 · ${d.bars} 条` : '同步中', d.ready ? 'ok' : 'warn'],
      ['独立个体', `${s.agents || 0} 个（${s.t0_agents || 0} 个 T+0）`, ''],
      ['全市场池', `${s.pool || 0} 只 ±10% 主板 + ${s.etf || 0} 只 ETF`, ''],
      ['日线覆盖', d.coverage || '-', ''],
      ['行情节奏', `交易 ${cd.quote_trade || 10}s · 竞价/尾盘 ${cd.quote_pre || 15}s · 休市 ${cd.quote_idle || 60}s`, ''],
      ['决策节奏', `帧驱动 · 唤醒 ${cd.decision || 10}s · 思考 ${cd.heartbeat || 30}s · 面板 ${s.phase==='已复盘'?12:(cd.ui || 4)}s`, 'ok'],
      ['个体守护', `${w.alive == null ? s.agents || 0 : w.alive}/${w.total || s.agents || 0} 存活 · 自动重启 ${w.restarts || 0} 次`,
        w.alive == null || w.alive >= (w.total || s.agents || 0) ? 'ok' : 'warn'],
      ['账本自检', lc ? `${lc.ok}/${lc.checked} 通过 · ${hhmm(lc.ts)}` : '收盘后自动只读核对',
        lc ? (lc.ok === lc.checked ? 'ok' : 'warn') : ''],
      ['每日账本备份', s.ledger_backup ? (({ready:'校验通过',running:'备份中',waiting:'待复盘',error:'备份异常',idle:'等待收盘'})[s.ledger_backup.state] || '等待') + ' · ' + s.ledger_backup.ok + '/' + s.ledger_backup.total + ' · ' + s.ledger_backup.day : '盘后自动校验', s.ledger_backup?.state === 'error' ? 'warn' : ''],
      ['巡检省流', `304 命中 ${S.hits} 次 · 页面隐藏暂停`, 'ok'],
      ['运行模式', '自动 · 无需启停', 'ok'],
    ];
    patch($('#console'), items.map(([k, v, c]) =>
      `<div class="citem" data-k="${esc(k)}"><small>${esc(k)}</small><b class="${c}">${esc(v)}</b></div>`).join(''));
  }

  function universe(u) {
    if (!u) return;
    const q = u.quotes || {}, p = u.pool || {}, b = u.bars || {};
    const items = [
      ['标的池日更', p.day || '-', p.ready ? 'ok' : 'warn'],
      ['枚举来源', p.source || '-', ''],
      ['共享快照', `${q.count || 0} 只（股 ${q.stock || 0} / ETF ${q.etf || 0}）`, 'ok'],
      ['快照分批', `${q.batches || 0} 批 · ${q.cost || 0}s · 累计 ${q.rounds || 0} 帧`, ''],
      ['刷新节奏', `当前 ${q.interval || '-'}s · 交易 ${q.interval_trade || 10}s / 竞价 ${q.interval_pre || 15}s / 休市 ${q.interval_idle || 60}s`, ''],
      ['日线覆盖', `${b.codes || 0} 只 / ${b.bars || 0} 条（${b.coverage || '-'}）`, b.ready ? 'ok' : 'warn'],
    ];
    patch($('#universe'), items.map(([k, v, c]) =>
      `<div class="citem" data-k="${esc(k)}"><small>${esc(k)}</small><b class="${c}">${esc(v)}</b></div>`).join(''));
  }

  // ---------- 个体巡检页 ----------
  function pointLink(row, agent, name, label = '', today = false) {
    const title = row.code ? esc(row.code) + ' ' + esc(row.name) : '';
    if (!agent || !window.tradePoints) return label ? '' : title;
    return `<button type="button" class="trade-link" data-agent="${esc(agent)}" data-trader="${esc(name)}"
      data-point="${esc(row.code || '')}" data-ticket="${esc(row.id || '')}" aria-haspopup="dialog"
      ${today ? 'data-today="1"' : ''} title="查看${esc(name)} ${title} 的分时与买卖点">${label || title + ' <small>B/S</small>'}</button>`;
  }

  function hero(d) {
    const guide = strategyGuide(d);
    const A = navData().agents;
    const i = A.findIndex(a => a.id === S.agent);
    const prev = A[(i - 1 + A.length) % A.length], next = A[(i + 1) % A.length];
    const ok = !d.error && !/error/i.test(d.status || '');
    patchDeep($('#agentHero'), `
      <div class="hero" data-k="hero" style="--ac:${d.color}">
        <span class="av" style="background:${d.color}">${esc(d.avatar)}</span>
        <div class="hero-txt" data-k="txt"><h1>${esc(d.name)}
          <span class="tag2">${esc(guide.tag || '')}</span>
          ${Number.isFinite(d.score) ? `<span class="tag2">综合 ${d.score} 分</span>` : Number.isFinite(d.score?.score) ? `<span class="tag2" title="收益 ${d.score.parts?.return_pt ?? 0} + 胜率 ${d.score.parts?.win_pt ?? 0} − 回撤 ${Math.abs(d.score.parts?.drawdown_pt ?? 0)}，置信度 ${d.score.confidence}">综合 ${d.score.score} 分</span>` : ''}
          <span class="tag2" style="color:${ok ? '#7ce6b4' : '#ff8a98'}">${esc(d.status || '')}</span></h1>
          ${S.tab === 'rules' ? '' : `<p>${esc(guide.summary || '')}</p>`}
          <p class="rule">策略版本 ${esc(d.strategy_version || '—')}
            ｜ ${esc(d.market_rule || '')}</p>
          ${window.reviewBook?.badge(d, true) || ''}</div>
        <div class="hero-nav" data-k="nav">
          <button data-go="main">← 主体总览</button>
          <a class="btn" href="#/weekly/latest/${encodeURIComponent(d.id)}">个体周复盘</a>
          ${pointLink({}, d.id, d.name, 'B/S 买卖点')}
          ${prev ? `<button data-go="${esc(prev.id)}" title="${esc(prev.name)}">‹ ${esc(prev.name)}</button>` : ''}
          ${next ? `<button data-go="${esc(next.id)}" title="${esc(next.name)}">${esc(next.name)} ›</button>` : ''}
          <a class="btn" href="/api/export.csv?agent=${encodeURIComponent(S.agent)}"
            download="${esc(S.agent)}-成交流水.csv">导出 CSV</a>
        </div></div>
      <div class="hero-kpis" data-k="kpis"></div>`, {shallow: ['kpis']});
    patch($('#agentHero').children[1], heroKpis(d).map(([k, v, e, c], j) => `
      <div class="hk" data-k="${esc(k)}" style="animation-delay:${j*40}ms">
        <small>${esc(k)}</small><b class="${c || ''}">${v}</b><em title="${esc(e)}">${esc(e)}</em></div>`).join(''));
  }

  function heroKpis(d) {
    const p = d.performance || {}, c = d.candidates || {};
    const close = lastClose([d], navData().system);
    return [
      ['当前权益', '¥ ' + yuan(d.equity), `初始 ¥ ${yuan(INIT)} · 累计 ${(d.equity - INIT >= 0 ? '+' : '') + yuan(d.equity - INIT)} 元`, cls(d.equity - INIT)],
      close ? ['最近收盘盈亏', signed(close.pnl) + ' 元', close.day + ' · 已结算', cls(close.pnl)] :
        ['当日盈亏（实时）', signed(d.day_pnl) + ' 元', `日基准 ¥ ${yuan(d.base || 0)} · 盯市估值`, cls(d.day_pnl)],
      ['综合胜率', p.trades ? (p.win_rate || 0).toFixed(1) + '%' : '—', `${p.wins || 0} 胜 / ${p.losses || 0} 负 · 已平仓 ${p.trades || 0} 笔`, ''],
      ['最大回撤', (p.max_dd_bp || 0) + ' bp', `已运行 ${p.days || 0} 个结算日`, ''],
      [`持仓总市值 · ${shareOf(holdingValue(d), d.equity, 1)}`, '¥ ' + yuan(holdingValue(d)),
        `持 ${d.positions || 0} 只 · 现金 ¥ ${yuan(d.cash)}`, ''],
      ['扫描范围', (c.focus ?? d.focus_size ?? 0) + ' / ' + (c.frame ?? d.frame_size ?? 0),
        '本帧扫描范围 / 本市场可见标的', ''],
    ];
  }

  function panel(title, en, sub, body, clsName, extra) {
    return `<section class="dpanel ${clsName}" data-k="${esc(title)}" ${extra || ''}><div class="phead"><div>
      <h2>${esc(title)} <em>${esc(en)}</em></h2><p class="sub">${esc(sub)}</p></div></div>${body}</section>`;
  }

  function incidentsHtml(d) {
    const current = d.incidents?.current ?? (d.error ? [{message: d.error}] : []);
    const history = [...(d.incidents?.history || [])];
    if (d.incidents?.legacy) history.push({message: d.incidents.legacy, legacy: true,
      evidence: d.incidents.legacy_evidence});
    // 后端尚未升级时，只能确认旧版曾记录异常，不从当前线程状态推断恢复时间。
    const unverified = !d.incidents && d.last_error_meta && d.last_error_meta !== d.error;
    const when = (event, key) => event[key] > 0 ? bj(event[key]) : event.legacy ? '旧版未记录' : '未记录';
    const evidence = ref => !ref ? '' : `<div class="incident-ref">
      ${ref.first_log_at && ref.last_log_at ? `<div>同类服务日志 ${bj(ref.first_log_at)} 至 ${bj(ref.last_log_at)}</div>` : ''}
      ${ref.next_heartbeat_at ? `<div>其后首条心跳 ${bj(ref.next_heartbeat_at)}</div>` : ''}
    </div>`;
    const item = (e, active, i) => `
      <div class="incident ${active ? 'active' : 'resolved'}" data-k="${active ? 'active' : 'resolved'}-${i}">
        <div class="incident-h"><b>${active ? '当前异常' : '已恢复'}</b>
          ${e.count > 1 ? `<span>累计 ${Number(e.count)} 次 · 最近发生 ${when(e, 'last_at')}</span>` : ''}</div>
        <div class="incident-message">${esc(e.message)}</div>
        <div class="incident-dates"><span>发生时间 <time>${when(e, 'started_at')}</time></span>
          <span>恢复时间 <time>${active ? '尚未恢复' : when(e, 'recovered_at')}</time></span></div>
        ${e.legacy ? evidence(e.evidence) : ''}
      </div>`;
    return `<div class="incidents" data-k="incidents">
      ${current.length ? current.map((e, i) => item(e, true, i)).join('')
        : '<div class="incident-ok" data-k="ok">当前异常 <b>无</b></div>'}
      <div class="history-h" data-k="history-h">历史异常${history.length ? '' : unverified ? ' · 旧版未记录恢复状态' : ' · 暂无'}</div>
      ${unverified ? `<div class="incident-message" data-k="old">${esc(d.last_error_meta)}</div>` : ''}
      ${history.length ? item(history[0], false, 0) : ''}
      ${history.length > 1 ? `<details class="incident-more" data-k="older">
        <summary data-k="title">更早的恢复记录（${history.length - 1}）</summary>
        <div data-k="list">${history.slice(1).map((e, i) => item(e, false, i + 1)).join('')}</div>
      </details>` : ''}
    </div>`;
  }

  // 趋势做 T 逐轮核对成交。金额用分，账面均价用厘，直到展示才换算为元。
  const TREND_PAGE = 6;
  const trendCost = {source:'', seq:-1, rows:[], result:null, failed:'', retryAt:0,
    filter:'done', code:'', page:0, clock:''};
  const isTrend = d => d?.id === 'trend' && d.strategy_key === 'trend_t';
  const trendSource = d => serviceKey(navData()) + '|' + d.strategy_version;
  const trendKey = d => trendSource(d) + '|' + d.fill_seq;
  const trendResult = d => isTrend(d) && trendCost.seq === d.fill_seq && trendCost.source === trendSource(d)
    ? trendCost.result : null;
  const trendFees = f => f.fee + f.stamp + f.impact;
  function trendRounds(rows) {
    const positions = new Map(), pending = new Map(), rounds = [], tickets = new Map();
    for (const f of rows) {
      const {code, qty, amount, side, day} = f;
      const buy = side === '买入';
      if ((!buy && side !== '卖出') || !code || !day || !Number.isSafeInteger(f.ts) ||
          ![qty, f.price, amount].every(v => Number.isSafeInteger(v) && v > 0) ||
          ![f.fee, f.stamp, f.impact].every(v => Number.isSafeInteger(v) && v >= 0))
        throw Error('成交或费用不完整');
      const pos = positions.get(code) || {qty:0, avg:0, net:0, saved:0, count:0};
      const cover = buy && f.reason === '正T回落接回';
      const open = pending.get(code);
      if (open && (!cover || open.sell.day !== day)) pending.delete(code);
      const fees = trendFees(f);
      if (buy) {
        const paid = amount + fees;
        pos.avg = Math.floor((pos.avg * pos.qty + paid * 10) / (pos.qty + qty));
        pos.net += paid;
        pos.qty += qty;
        if (pending.has(code)) {
          open.covers.push(f);
          tickets.set(f.id, open);
          open.paid += paid;
          open.left -= qty;
          open.fees += fees;
          if (open.left <= 0) pending.delete(code);
          if (!open.left && pos.qty === open.held) {
            open.saved = open.received - open.paid;
            open.afterAvg = pos.avg;
            open.afterNet = pos.net;
            pos.saved += open.saved;
            pos.count++;
          }
        }
      } else {
        if (qty > pos.qty) throw Error('底仓记录不完整');
        const received = amount - fees;
        if (f.reason?.startsWith('冲高做T卖出')) {
          const r = {sell:f, covers:[], held:pos.qty, beforeAvg:pos.avg, beforeNet:pos.net,
            received, fees, left:qty, paid:0, saved:null};
          rounds.push(r);
          tickets.set(f.id, r);
          if (qty < pos.qty) pending.set(code, r);
        }
        pos.qty -= qty;
        pos.net -= received;
      }
      if (pos.qty) positions.set(code, pos);
      else positions.delete(code);
    }
    // 以最后一笔成交排序，便于直接看到刚刚配齐的轮次。
    const last = r => (r.covers.at(-1) || r.sell).id;
    return {rounds:rounds.sort((a,b) => last(b) - last(a)), positions, pending, tickets};
  }

  // 首次补齐历史，后续只取新增成交。限定序号上界，避免翻页期间的新成交混入本次快照。
  async function trendRows(d, cached, request) {
    const recent = [];
    let next = d.fill_seq;
    if (!Number.isSafeInteger(next) || next < 0) throw Error('缺少成交序号');
    while (next > cached.length) {
      let page = next === d.fill_seq && d.fills?.length ? d.fills : null;
      if (!page) {
        const {data} = await readJson('/api/ledger-page?agent=trend&before=' + (next + 1), '', request);
        if (request.signal.aborted || data?.id !== d.id || !(data.fill_seq >= d.fill_seq))
          throw Error('流水尚未同步');
        page = data.fills;
      }
      if (!Array.isArray(page) || !page.length) throw Error('缺少成交流水');
      for (const f of page) {
        if (next === cached.length) break;
        if (f.id !== next) throw Error('成交序号不连续');
        recent.push(f);
        next--;
      }
    }
    return cached.concat(recent.reverse());
  }
  function trendClock() {
    const base = S.clockBase;
    const now = base ? base.now + (Date.now() - base.at) / 1000 : Date.now() / 1000;
    return bjDate(now) + (hhmm(now) < '15:00' ? '|open' : '|closed');
  }
  async function ensureTrend(d) {
    if (!isTrend(d) || S.agent !== d.id || S.view !== 'agent' || !['records','overview'].includes(S.tab) ||
        document.visibilityState === 'hidden' || S.checking || !navData().system?.started) return;
    if (trendResult(d)) {
      if (trendCost.clock !== trendClock()) renderDetail();
      return;
    }
    const source = trendSource(d), key = trendKey(d);
    if (S.trendRequest?.key === key || (trendCost.failed === key && Date.now() < trendCost.retryAt)) return;
    cancelRequest('trendRequest');
    const request = S.trendRequest = new AbortController();
    request.key = key;
    const cached = trendCost.source === source && trendCost.seq <= d.fill_seq ? trendCost.rows : [];
    try {
      const rows = await trendRows(d, cached, request);
      if (S.trendRequest !== request || !S.detail || trendKey(S.detail) !== key) return;
      const result = trendRounds(rows);
      Object.assign(trendCost, {rows, result, seq:d.fill_seq, source, failed:''});
    } catch {
      if (S.trendRequest === request) {
        trendCost.failed = key;
        trendCost.retryAt = Date.now() + 15000;
      }
    } finally {
      if (S.trendRequest === request) {
        S.trendRequest = null;
        if (S.detail && trendKey(S.detail) === key) renderDetail();
      }
    }
  }

  const trendAmount = cents => (cents > 0 ? '降本 ' : cents < 0 ? '增本 ' : '持平 ') + yuan(Math.abs(cents)) + ' 元';
  function trendUnit(cents, qty) {
    const n = Math.abs(cents) / (100 * qty);
    return (cents > 0 ? '降 ' : cents < 0 ? '增 ' : '') +
      (n && n < 0.000001 ? '不足 0.000001' : n.toFixed(n && n < 0.001 ? 6 : 4)) + ' 元';
  }
  function trendPosition(d, p) {
    const pos = trendResult(d)?.positions.get(p.code);
    if (!pos?.count || pos.qty !== p.qty || pos.avg !== p.cost) return '';
    return `<button type="button" class="tc-position" data-k="tc" data-tc="stock" data-code="${esc(p.code)}">
      本次持仓 · 做 T ${pos.count} 轮 <b class="${cls(pos.saved)}">${trendAmount(pos.saved)}</b> 查看该股历史 ›</button>`;
  }
  function trendTicket(result, id) {
    const r = result?.tickets.get(id);
    if (!r) return '—';
    // 同一轮只在最后一笔回补显示净额，其他成交仅提供跳转。
    const settled = r.saved != null && id === r.covers.at(-1).id;
    const label = settled ? trendAmount(r.saved) : r.saved != null ? '已配对' : '未配齐';
    return `<button type="button" class="tc-ticket ${settled ? cls(r.saved) : ''}" data-tc="locate"
      data-id="${r.sell.id}" title="定位本轮做 T 明细">${label} ›</button>`;
  }
  function trendRow(d, result, r) {
    const f = r.sell, complete = r.saved != null;
    const waiting = result.pending.get(f.code) === r && trendCost.clock === f.day + '|open';
    const status = r.left < 0 ? '超量回补' : waiting ? '待回补' : '未配齐';
    const trade = x => {
      const label = `<b class="${x === f ? 'down' : 'up'}">${x === f ? 'S' : 'B'}</b> ${px(x.price)} <time>${hhmmss(x.ts)}</time>`;
      return pointLink(x, d.id, d.name, label) || `<span>${label}</span>`;
    };
    const cost = n => (n / (100 * r.held)).toFixed(Math.abs(r.saved) < r.held / 10 ? 6 : 4);
    const avg = complete ? `<div><span>整仓摊薄成本 · 元/股</span><b>${cost(r.beforeNet)} → ${cost(r.afterNet)}</b></div>
        <div><span>账面均价 · 元/股</span><b>${px(r.beforeAvg)} → ${px(r.afterAvg)}</b></div>` : '';
    const basis = complete ? `整仓摊薄成本按本次持仓的累计买入实付减卖出实收，再除以股数。每股变动用未取整的金额计算。账面均价只在买入时加权，做 T 降本后仍可能上升。`
      : r.left < 0 ? '回补数量超过本轮卖出数量，已排除。'
      : `剩余 ${r.left} 股${waiting ? '尚未回补' : '未接回，按减仓处理'}，本轮不计入累计降本。`;
    return `<article class="tc-row" data-k="t${f.id}">
      <div class="tc-line" data-k="main">
        <div><button type="button" class="tc-name" data-tc="stock" data-code="${esc(f.code)}"
          title="筛选这只股票">${esc(f.name)} <small>${esc(f.code)}</small></button><time>${esc(f.day)}</time></div>
        <div class="tc-trades">${trade(f)}${r.covers.map(trade).join('') || '<span>尚未接回</span>'}</div>
        <div><span>本轮净额</span><strong class="${complete ? cls(r.saved) : 'tc-wait'}">${complete ? trendAmount(r.saved) : status}</strong></div>
        <div><span>做 T 每股 · ${f.qty} 股</span><b>${complete ? trendUnit(r.saved, f.qty) : `已补 ${f.qty - r.left} 股`}</b></div>
        <div><span>整仓每股 · ${r.held} 股</span><b>${complete ? trendUnit(r.saved, r.held) : '暂不计入'}</b></div>
      </div>
      <details data-k="calc"><summary>核对费用与成本</summary>
        <div class="tc-math">
          <div><span>卖出实收</span><b>${yuan(r.received)} 元</b></div>
          <div><span>回补实付</span><b>${r.covers.length ? yuan(r.paid) + ' 元' : '—'}</b></div>
          <div><span>已扣费用合计</span><b>${yuan(r.fees)} 元</b></div>${avg}
        </div>
        ${[f,...r.covers].map(x => `<p>${hhmmss(x.ts)} ${x === f ? '卖出' : '回补'} ${x.qty} 股 · 成交 ${yuan(x.amount)} 元 · 佣金 ${yuan(x.fee)} 元 · 印花税 ${yuan(x.stamp)} 元 · 冲击成本 ${yuan(x.impact)} 元</p>`).join('')}
        <p>${basis}</p>
      </details></article>`;
  }
  function trendPanel(d) {
    if (!isTrend(d)) return '';
    const wrap = body => panel('做 T 降本明细', 'T COST',
      '同股当日等量接回才计入。净降本 = 卖出实收 − 回补实付，已扣双边费用。', body, 'd12 tc-panel', 'id="trendCost"');
    const result = trendResult(d);
    if (!result) return wrap(trendCost.failed === trendKey(d)
      ? '<div class="tc-tools" role="status">未能核齐成交流水，暂不计算。<button data-tc="retry">重试</button></div>'
      : '<div class="sub" role="status">正在核对高抛与计划回补…</div>');
    trendCost.clock = trendClock();
    const {code,filter} = trendCost;
    const all = result.rounds.filter(r => !code || r.sell.code === code);
    const done = all.filter(r => r.saved != null);
    const more = done.filter(r => r.saved < 0);
    const open = all.filter(r => r.saved == null);
    const total = done.reduce((s,r) => s + r.saved, 0);
    const rows = {done,more,open,all}[filter];
    const mini = S.tab === 'overview', size = mini ? 2 : TREND_PAGE;
    const pages = Math.max(1, Math.ceil(rows.length / size));
    const page = trendCost.page = Math.max(0, Math.min(trendCost.page, pages - 1));
    const tabs = [['done','已配对',done],['more','增本',more],['open','未配齐',open],['all','全部',all]];
    const selected = code ? `<button data-tc="clear" class="tc-clear" title="清除股票筛选">${esc(all[0]?.sell.name || code)} ×</button>` : '';
    const foot = pages > 1 ? `<button data-tc="prev" ${page ? '' : 'disabled'}>上一页</button>
      <span>${page + 1} / ${pages}</span><button data-tc="next" ${page + 1 < pages ? '' : 'disabled'}>下一页</button>` : '';
    return wrap(`<div class="tc-head" data-k="stats">
        <div><span>${code ? esc(all[0]?.sell.name || code) : '全部股票'} · 累计净额</span>
          <strong class="${cls(total)}">${done.length ? trendAmount(total) : '—'}</strong></div>
        <div><span>等量接回</span><b>${done.length} 轮</b></div>
        <div><span>降本 / 增本 / 持平</span><b>${done.filter(r => r.saved > 0).length} / ${more.length} / ${done.filter(r => !r.saved).length} 轮</b></div>
        <div><span>未配齐 · 不计入</span><b>${open.length} 轮</b></div>
      </div>
      <div class="tc-tools" data-k="filters">${selected}${tabs.map(([key,title,list]) =>
        `<button data-tc="${key}" aria-pressed="${key === filter}">${title} ${list.length}</button>`).join('')}
        ${mini ? '<a href="#/agent/trend/records">进入交易与复盘 ›</a>' : '<button class="tc-jump" data-tc="ledger">跳至成交流水 ↓</button>'}</div>
      <div data-k="rounds">${rows.slice(page * size, page * size + size).map(r => trendRow(d, result, r)).join('') ||
        empty(filter === 'done' ? '暂无等量接回的做 T 交易' : '当前筛选下没有记录')}</div>
      <div class="tc-tools tc-foot" data-k="pages">${foot}</div>`);
  }
  function trendAction(button) {
    const action = button.dataset.tc;
    if (action === 'ledger') {
      $('#ledgerScroll')?.closest('section')?.scrollIntoView({block:'start'});
      return;
    }
    if (action === 'locate') {
      const result = trendResult(S.detail), id = Number(button.dataset.id);
      const round = result?.tickets.get(id);
      if (!round) return;
      trendCost.code = '';
      trendCost.filter = 'all';
      trendCost.page = Math.floor(result.rounds.indexOf(round) / TREND_PAGE);
      renderDetail();
      const row = $(`#trendCost [data-k="t${id}"]`);
      if (row) {
        row.querySelector('details').open = true;
        row.querySelector('summary').focus({preventScroll:true});
        row.scrollIntoView({block:'center'});
      }
      return;
    }
    if (action === 'prev' || action === 'next') trendCost.page += action === 'prev' ? -1 : 1;
    else if (action === 'retry') trendCost.failed = '';
    else {
      trendCost.page = 0;
      if (action === 'stock' || action === 'clear') {
        trendCost.code = action === 'stock' ? button.dataset.code : '';
        trendCost.filter = 'done';
      } else trendCost.filter = action;
    }
    renderDetail();
    if (action === 'stock' || action === 'prev' || action === 'next')
      $('#trendCost')?.scrollIntoView({block:'start'});
  }

  function positionsHtml(d) {
    const ps = d.positions_detail;
    if (!Array.isArray(ps) || ps.length !== d.positions)
      return empty('持仓明细暂未同步，正在重新读取账本');
    const cost = p => p.cost_value ?? (p.value - p.unrealized);
    const totals = d.positions_total ?? ps.reduce((t, p) => ({
      value: t.value + p.value, cost: t.cost + cost(p), unrealized: t.unrealized + p.unrealized,
    }), {value: 0, cost: 0, unrealized: 0});
    const estimated = ps.filter(p => p.price_source && p.price_source !== 'quote').length;
    const summary = `<div class="pos-totals" data-k="totals">
      <div><small>持仓总市值</small><b>¥ ${yuan(totals.value)}</b></div>
      <div><small>持仓总成本</small><b>¥ ${yuan(totals.cost)}</b></div>
      <div><small>浮动盈亏合计</small><b class="${cls(totals.unrealized)}">${signed(totals.unrealized)} 元</b></div>
    </div>`;
    if (!ps.length) return summary + empty('当前空仓');
    return summary + '<p class="pos-age-note" data-k="age-note">持仓天数按交易日计算，建仓日计第 1 个交易日，休市日不增加。</p>'
      + (estimated ? `<p class="pos-estimate" data-k="estimate">${estimated} 只缺少行情，按卡片所示价格估值。</p>` : '')
      + `<div class="pos-grid" data-k="pos-grid">${ps.map(p => {
        const source = {last: '按最近有效价估值', cost: '按成本价估值'}[p.price_source];
        const duration = Number.isSafeInteger(p.holding_days) && p.holding_days > 0
          ? `<b class="pos-age">持仓第 ${p.holding_days} 个交易日</b>` : '<span>持仓天数暂缺</span>';
        const availability = !p.sellable ? 'T+1 锁定'
          : p.sellable_qty > 0 && p.sellable_qty < p.qty ? '可卖 ' + Number(p.sellable_qty).toLocaleString('zh-CN') + ' 股'
          : d.strategy_key === 'full_board' ? '可整仓卖出' : '可卖';
        return `
      <div class="pos-card" data-k="${esc(p.code)}" style="--pc:${d.color}">
        <div class="pos-h" data-k="h"><b>${esc(p.name)}</b><code>${esc(p.code)}</code>
          <span class="st ${p.sellable ? '' : 'lock'}">${availability}</span></div>
        <div class="pos-value" data-k="value"><span>持仓市值${d.equity > 0 ? ' · 占权益 ' + shareOf(p.value, d.equity, 1) : ''}</span><b>¥ ${yuan(p.value)}</b></div>
        <div class="pos-nums" data-k="n">
          <div><small>持仓数量</small><b>${Number(p.qty).toLocaleString('zh-CN')} ${p.t0 ? '份' : '股'}</b></div>
          <div><small class="${source ? 'pos-estimate' : ''}">${source || '现价 / 当日涨跌'}</small>
            <b class="${source ? '' : cls(p.chg_bp)}">${px(p.last)}${source ? '' : ` · ${p.chg_bp >= 0 ? '+' : ''}${bp(p.chg_bp)}`}</b></div>
          <div><small>单位成本</small><b>${px(p.cost)}</b></div>
          <div><small>持仓成本</small><b>¥ ${yuan(cost(p))}</b></div>
          <div><small>成本收益</small><b class="${cls(p.gain_bp)}">${p.gain_bp >= 0 ? '+' : ''}${bp(p.gain_bp)}</b></div>
          <div><small>浮动盈亏</small><b class="${cls(p.unrealized)}">${signed(p.unrealized)} 元</b></div>
        </div>
        ${trendPosition(d, p)}
        ${window.tradeStudy?.plan(p) || ''}
        <div class="pos-entry" data-k="entry"><span>建仓 ${esc(p.buy_day || '—')}${p.buy_ts > 0 ? ' ' + hhmm(p.buy_ts) : ''}</span>
          ${duration}</div>
        <div class="pos-foot" data-k="f1"><span>峰值 ${px(p.peak)}</span>
          <span>${p.t0 ? 'T+0 当日可卖' : 'T+1 次日可卖'}</span>
          ${pointLink(p, d.id, d.name, '今日分时 · B/S 买卖点', true)}</div>
      </div>`; }).join('')}</div>`;
  }

  function timelineHtml(rows, color) {
    if (!rows || !rows.length) return empty('暂无心跳');
    return `<div class="timeline" data-k="timeline">${rows.map(h => {
      return `<div class="tl" data-k="${esc(h.id ?? h.ts)}" style="--ac:${color}"><div class="tl-main" data-k="main">
        <div class="tl-top"><time>${bj(h.ts)}</time>${heartbeatAction(h.action)}
          <span class="tag">当时持仓 ${h.positions} 只 · 权益 ¥ ${yuan(h.equity)}</span></div>
        ${heartbeatBody(h, 'tl')}</div></div>`;
    }).join('')}</div>`;
  }

  /* 四个页签只返回面板集合；外层 .detail-grid 由 #agentContent 的常驻骨架提供。
     再次包一层网格会让 12 栏布局把内容挤进第 1 栏——v1.5 的布局回归点。 */
  function sizingClimate(s) {
    const e = s?.environment;
    if (!e) return '';
    if (e.state === 'fixed' || e.state === 'independent') {
      const note = e.state === 'fixed'
        ? '单票全仓规则优先，市场和竞价不调整买入金额。'
        : 'ETF 独立交易，主板涨跌和个股竞价不调整买入金额。';
      return `<div class="env-note" data-k="market-sizing">${note}</div>`;
    }
    const live = e.state === 'live';
    const paused = e.state === 'rest' && !e.count;
    const phase = e.minute < 570 ? '开盘前' : e.minute < 780 ? '午间休市' : '收盘后';
    const pool = e.count ? `涨 ${e.up} · 跌 ${e.down} · 共 ${e.count} 只`
      : paused ? '交易时段按新报价计算' : '等待有效报价';
    const change = n => (n > 0 ? '+' : '') + bp(n);
    const caption = {rest:'非交易时段', thin:'有效行情不足', stale:'行情过期'}[e.state];
    const impact = live ? change(e.market_bp) : '不调整';
    const marker = Math.max(0, Math.min(100, 50 + (e.level || 0) / 200));
    const auction = !e.opening_cap_bp ? '不使用' : e.opening_count ? `${e.opening_count} 只`
      : e.minute < 565 ? '等待撮合' : e.minute < 570 ? '采集中' : '无有效快照';
    const status = !e.opening_cap_bp ? '按本策略交易时段执行'
      : e.minute >= 610 ? '10:10 后不再调整'
      : !e.opening_count ? '缺失时竞价权重为零'
      : `逐股核对 · 最多 ±${bp(e.opening_cap_bp)}`;
    const target = e.base_weight_bp !== s.weight_bp ? `${bp(e.base_weight_bp)} → ${bp(s.weight_bp)}` : bp(s.weight_bp);
    return `<div class="env-strip" data-k="market-sizing">
        <div><small>${paused ? '主板行情' : '主板等权涨跌'} ${e.ts ? '· ' + hhmmss(e.ts) : ''}</small>
          <b class="${cls(e.mean_bp)}">${e.count ? change(e.mean_bp) : paused ? phase : '—'}</b><span>${pool}</span></div>
        <div><small>大盘对新仓的调整</small>
          <b class="${live ? cls(e.market_bp) : ''}">${impact}</b>
          <span>${live ? `相对原目标 · 上限 ±${bp(e.market_cap_bp)}` : caption || '等待行情'}</span>
          ${live ? `<div class="env-meter" aria-hidden="true"><i style="left:clamp(.3rem,${marker}%,100% - .3rem)"></i></div>` : ''}</div>
        <div><small>开盘竞价快照</small><b>${auction}</b><span>${status}</span></div>
        <div><small>示例目标占权益</small><b>${target}</b><span>按 50 分演示 · 逐股预算见选股视野</span></div>
      </div>`;
  }
  function climateHelp(s) {
    const e = s?.environment;
    if (!e?.market_cap_bp) return '';
    return `<p><b>大盘调整</b>　用同一帧主板行情，涨跌家数差占比权重 60%，等权平均涨跌幅权重 40%（±2% 达到满幅）。只缩放新仓目标，幅度不超过原目标的 ±${bp(e.market_cap_bp)}。行情过期或覆盖不足沿用原预算。实际金额仍受单票上下限、可用资金和整手取整影响。</p>
      ${e.opening_cap_bp ? `<p><b>竞价调整</b>　仅使用 09:25 至 09:30 前已收到且与开盘价一致的撮合快照。现价高于撮合价调高，跌破则调低，偏离 1% 达到满幅。撮合额低于 300 万元按比例减轻，最多 ±${bp(e.opening_cap_bp)}，从 09:30 起逐渐减到 10:10 的零。缺失时不作竞价调整。大盘与竞价相加，合计不超过原目标的 ±12%。</p>` : ''}`;
  }
  function candidateClimate(w, target) {
    if (w.base_weight_bp == null) return '';
    const delta = n => (n > 0 ? '+' : '') + bp(n);
    const opening = w.opening_price
      ? `<small>竞价 ${px(w.opening_price)} · ${(w.opening_amount / 10000).toFixed(1)} 万元</small>` : '';
    const diff = target && (w.market_bp || w.opening_used)
      ? `<small>原目标 ${bp(w.base_weight_bp)} · 大盘 ${delta(w.market_bp)}${w.opening_used ? ' · 竞价 ' + delta(w.opening_bp) : ''}</small>` : '';
    const base = target && w.budget > 0 && w.base_budget !== w.budget && w.base_budget != null
      ? `<small>调整前 ¥ ${yuan(w.base_budget)}</small>` : '';
    return base + diff + opening;
  }

  function sizingPanel(d, explain = false) {
    const s = d.sizing;
    if (!s) return '';
    const trend = d.strategy_key === 'trend_t';
    const single = d.strategy_key === 'full_board';
    const modern = s.cap_bp != null;
    const floor = s.cash_floor || 0, cover = s.cover || 0;
    const free = Math.max(0, s.available ?? ((d.cash || 0) - floor - cover));
    const room = s.room ?? Math.max(0, s.limit - s.held);
    const status = single ? (!room ? '已持有 1 只，清仓前不加仓、不开新仓'
      : free ? '当前空仓，下一次只买打板首选，按全部可用现金计算股数' : '当前空仓，暂无可用资金')
      : !room ? '持仓数量已达上限，暂停开新仓'
      : !free ? '扣除预留后暂无新仓资金'
      : `还有 ${room} 个空位` + (modern ? '，逐只按信号强度、顺位和历史表现分配资金' : '，有买入信号时才开仓');
    const history = s.trades ? s.wins + ' 胜 / ' + s.trades + ' 笔 · ' + (100 * s.wins / s.trades).toFixed(1) + '%' : '尚无完整平仓记录';
    const stats = [
      ['实际仓位', shareOf(holdingValue(d), d.equity), `持有 ${s.held} / ${s.limit} 只 · 市值 ¥ ${yuan(holdingValue(d))}`],
      ['现金预留目标', '¥ ' + yuan(floor + cover), trend
        ? `固定 ${bpv(s.reserve_bp)} · 待回补 ¥ ${yuan(cover)}`
        : s.reserve_bp ? '占权益 ' + bpv(s.reserve_bp) : '不设固定现金预留'],
      single ? ['现金余额', '¥ ' + yuan(d.cash), room ? '全部纳入开仓预算' : '整手取整后的余额不追加买入']
        : ['新仓可用', '¥ ' + yuan(room ? free : 0), !room ? '没有空位' : '占权益 ' + shareOf(free, d.equity)],
      ['策略平滑胜率', bp(s.rate_bp), history],
      ...(single ? [['单票开仓比例', '100%', '只持有 1 只 · 计入费用后按整手买入']]
        : modern ? [['单票开仓上限', bpv(s.cap_bp), '按当前权益计算，最高 ¥ ' + yuan(Math.floor(d.equity * s.cap_bp / 10000))]] : []),
      single ? ['全仓买入预算', '¥ ' + yuan(room ? s.budget : 0), room ? '信号强度和胜率不影响金额' : '清仓后重新计算']
      : [modern ? '首选预算示例' : '新仓预算示例', '¥ ' + yuan(s.budget),
        modern ? `信号强度 ${s.strength ?? 50} 分 · 占权益 ${shareOf(s.budget, d.equity)}` : '未计同标的历史和整手取整']
    ];
    return panel('智能仓位', 'POSITION SIZING', status + (trend ? '。回补资金单独预留，按实际减仓股数接回。' : '。'),
      `<div class="sizing-grid${modern ? ' by-signal' : ''}" data-k="sizing">${stats.map(([label,value,note]) =>
        `<div data-k="${esc(label)}"><small>${esc(label)}</small><b>${esc(value)}</b><span>${esc(note)}</span></div>`).join('')}</div>
      ${sizingClimate(s)}
      ${explain ? `<div class="sizing-help" data-k="formula">
        <p><b>历史胜率</b>　取本个体最近 50 笔完整平仓，扣费后盈利才算胜。${single ? '' : '分批卖出和回补不重复计数。'}策略平滑胜率为（胜笔数 + 4）÷（平仓笔数 + 8），暂无记录时从 50% 起步。</p>
        ${modern ? `<p><b>信号强弱</b>　入选后按本策略的选股条件打分。0～39 分为弱，40～69 分为中，70～100 分为强。完整平仓后，按开仓时的强度计入对应档位。没有记录强度的旧交易不分档。</p>
        <p><b>调整胜率</b>　从其他记录的平滑胜率起步，依次纳入同档其他标的、同标的胜负，每一步将上一步的胜率折算为 8 笔。每笔交易只归入一组。</p>
        ${single ? '<p><b>全仓打板</b>　空仓时只买第一顺位。信号强度、顺位和历史胜率不改变买入预算。卖出信号触发后，一次卖出全部可卖股数。</p>'
          : `<p><b>单票预算</b>　信号越强、调整胜率越高，越接近单票上限。${d.params?.engine === 'volatility' || d.id === 'qvol' ? '低波轮动的同分顺位来自股票代码，不影响预算。' : '同轮顺位靠后时调低增配金额。'}胜率只影响金额，持仓数量上限为 ${esc(s.limit)} 只。</p>`}
        ${d.strategy_key === 'dragon_board' ? '<p><b>龙头打板</b>　增配时对信号强度比例取平方根，再向下取整到整数百分比。例如 64 分按 80% 的强度计算增配，历史分档仍用原始 64 分。</p>' : ''}` : ''}
        ${climateHelp(s)}
        <p><b>实际成交</b>　${single ? '以全部可用现金支付股款和买入费用，按每手 100 股向下取整。余额可能不足一手，实际仓位会随股价变化。'
          : '每笔成交后重算可用资金，扣除预留后按整手向下取整。'}卖一缺失或预算不足一手及费用时跳过。各票预算见「选股视野」的候选明细。</p>
      </div>` : ''}`, 'd12');
  }

  function tabOverview(d, asPanels = false) {
    const parts = [panel('资金曲线', 'EQUITY CURVE', '北京时间 09:00–15:00 · 收盘后固定',
        `<div id="fundDetail" data-k="fundDetail"></div><div class="curve-slot" id="dtCurve" data-k="dtCurve"></div>`, 'd7'),
      panel('运行档案', 'PROFILE', '异常时间按北京时间显示',
        `<div class="profile-facts" data-k="facts">${[
          ['运行状态', d.status || '-'], ['运行线程', 'agent-' + S.agent],
          ['策略版本', d.strategy_version || '-'], ['市场制度', d.market_label || '-'],
          [d.read_only ? '只读账本' : '账本', `data/agents/${S.agent}/paper.sqlite3`],
        ].map(([k,v]) => `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join('')}</div>
        ${incidentsHtml(d)}`, 'd5'),
      trendPanel(d),
      sizingPanel(d),
      panel('当前持仓', 'POSITIONS', '持仓总市值 + 可用现金 = 当前权益',
        positionsHtml(d), 'd12'),
      panel('思考心跳', 'THOUGHT TIMELINE', S.preview ? '总览快照 · 正在核对完整记录' : '最近 60 条决策记录 · 逐笔成交见「交易与复盘」',
        timelineHtml(d.recent_heartbeat, d.color), 'd7'),
      candidatePanel(d, true)].filter(Boolean);
    return asPanels ? parts : parts.join('');
  }

  // 仅解释接口返回的当前参数。这里没有下单、调参或写入操作。
  const bpv = v => Number(v) / 100 + '%';
  const pct = v => Number(v) + '%';
  const amt = v => v >= 10000 && v % 10000 === 0
    ? (v / 10000).toLocaleString('zh-CN') + ' 万元' : Number(v).toLocaleString('zh-CN') + ' 元';
  // 只读说明。以本次返回的参数为准，百分比、时间等转换只用于文字展示。
  function strategyGuide(d) {
    const key = d.strategy_key, p = d.params || {};
    if (key === 'tail_overnight') return {
      title: '尾盘隔夜', tag: '尾盘择强',
      summary: '尾盘优先选择相对日内均价更强的股票，隔夜持有，次日按价格和时间决定何时卖出。',
      entry: [
        '14:50 开始选股，14:57 起停止新开仓。',
        `报价有效，至少有 6 条日线，当日成交额不低于 ${amt(p.min_amount ?? 5000000)}。`,
        `现价相对日内均价的涨幅至少为 ${bpv(p.min_strength_bp ?? 0)}，涨幅越大越优先。`,
      ],
      exit: [
        `次日起，以成本上浮 ${bpv(p.target_bp ?? 80)} 为目标价，下浮 ${bpv(p.stop_bp ?? 60)} 为止损价。触及止损线优先卖出。`,
        '高于成本和昨收、守住开盘价且距日高回落不超过 1% 时跟随强势。转弱时达到目标即可兑现，09:45 后有浮盈也可兑现。',
        '到期日 11:20 起卖出弱势仓。强势仓在 14:55 起尝试出清，因无法成交跨日的仓位优先补办。',
      ],
      risk: [
        '当日买入受 T+1 限制。报价无效或仍在跌停时，等待下一次评估。',
        '换手率是预留参数。持仓期限按交易日累计，买入日计为第 0 日。',
      ],
    };
    if (key === 'low_dig') return {
      title: '低位挖掘', tag: '低位贴均线',
      summary: '先看现价在近期收盘价区间中的位置，再看它是否靠近均线。两项都达标时，优先选择位置更低的股票。',
      entry: [
        `报价有效，至少有 ${p.lookback ?? 20} 条日线，当日成交额不低于 ${amt(p.min_amount ?? 5000000)}。`,
        `以近 ${p.lookback ?? 20} 日最低、最高收盘价为区间两端，现价所在位置不超过 ${pct(p.max_pct ?? 35)}。`,
        `现价与 10 日或 ${p.lookback ?? 20} 日收盘均线的偏差不超过 ${bpv(p.ma_tol_bp ?? 60)}，贴近任一条即可。`,
        '区间位置按原值筛选，再按保留一位小数的结果从低到高选择。',
      ],
      exit: [
        `T+1 可卖后，现价达到按成本上浮 ${bpv(p.target_bp ?? 600)} 的目标价，触发止盈。`,
        `现价跌至按成本下浮 ${bpv(p.stop_bp ?? 250)} 的止损价，触发止损。`,
        '第 5 日起，14:30 后若未盈利、低于前 5 个完整交易日的收盘均价，且存在符合原筛选条件的其他候选，尝试换出。第 10 日起无需等待候选，第 20 日 14:30 起到期。',
      ],
      risk: [
        '跌破区间最低收盘价时，位置可以为负。贴近均线并不保证价格已止跌。',
        '入选后仍需有可用仓位、有效卖一报价，且单仓预算能覆盖一手股票及费用。',
      ],
    };
    const single = key === 'full_board';
    if (key === 'dragon_board' || single) return {
      title: single ? '全仓打板' : '龙头打板', tag: single ? '单票全仓' : '强势接力',
      summary: single ? '空仓时只买入打板首选，用全部可用现金按整手买入。持仓期间不加仓，触发退出条件时一次清仓。'
        : '在大幅上涨的股票中，优先选近期连续收在当日高位的股票，次日起跟踪封板和回落。',
      entry: [
        '09:30 起至 14:40 前，在连续交易时段内选股。',
        `报价有效且昨收为正。现价较昨收上涨 ${bpv(p.min_pct ?? 700)} 至 ${bpv(p.max_pct ?? (single ? 980 : 1005))}，含两端，并且不低于卖一价。`,
        '跳过最新一条日线，向前连续统计收盘价达到当日最高价 99.5% 的天数。',
        '有卖一报价的优先，再按连续天数、涨幅、股票代码从大到小选择。缺少卖一的候选只备案。',
        ...(single ? ['只买第一顺位，单笔预算为可用现金的 100%。扣除费用后按整手买入最大股数。'] : []),
      ],
      exit: [
        `次日起可卖。现价相对成本的涨跌幅不高于 ${bpv(p.stop_bp ?? -500)} 时，触发止损。`,
        '首次复核日 09:50 起，涨停时继续持有。未封板时，若仍盈利、涨幅至少 5%、守住开盘价且距日高回落不超过 1%，可持有至第 5 日。',
        ...(single ? ['触发止损或持有期复核转弱时，一次卖出全部可卖股数。'] : []),
      ],
      risk: [
        ...(single ? ['每次只持有 1 只股票，股价波动会影响几乎全部权益。'] : []),
        '近期连续收在高位有助于提高排序，即使没有连板记录也可能入选。',
        '受 T+1 限制。缺少有效报价或仍在跌停时暂不卖出。',
        '买入需要有效卖一报价，卖出需要有效买一报价。',
      ],
    };
    // 老版本的只读快照沿用当时的执行情况。
    const legacySnapshot = d.strategy_version === '1.0';
    if (key === 'trend_t') return {
      title: '趋势做T', tag: '均线选股',
      summary: '选择站上收盘均线且不低于日内均价的股票。持有底仓，冲高时减仓，回落时接回。',
      entry: [
        '09:35 起至 14:30 前，在连续交易时段内选股。',
        `报价有效，至少有 ${Number(p.ma_window ?? 10) + 1} 条日线。现价须高于 ${p.ma_window ?? 10} 日收盘均线，且不低于日内均价。`,
        '按现价与收盘均线的比值从高到低选择。',
      ],
      exit: [
        `T+1 可卖后，即使正在等待回补，现价跌至按成本下浮 ${bpv(p.stop_bp ?? 180)} 的止损价就尝试卖出。`,
        `持仓至少 200 股且现价较成本上涨至少 ${bpv(p.trend_bp ?? 300)} 时，触发冲高卖出。`,
        '第 5 日起，14:30 后跌破此前 10 日收盘均线且均线下行时退出。第 30 日起均线无须下行，超过第 30 日全天复核。底仓退出优先于回补。',
        `从高抛成交价回落至少 ${bpv(p.t_gap_bp ?? 35)}，且持仓可卖时，发出回补信号。`,
      ],
      risk: legacySnapshot ? [
        '该快照对应的旧引擎未应用做 T 比例，高抛会按全部持仓撮合。',
      ] : [
        `高抛按持仓的 ${pct(Math.round((p.t_frac ?? 0.3) * 10000) / 100)} 减仓，向下取整手，至少一手，不超过可卖股数。止损卖出全部可卖股数。`,
        '只按实际卖出的股数回补。即使仓位已满也可接回，资金不足时当日保留待补股数，收盘后未接回的部分按实际减仓处理。',
        '当天回补的股票当天不可再卖。未成交的高抛不会启动回补。',
      ],
    };
    if (key === 'quant') {
      const engine = p.engine ?? 'factor_multi';
      const windowRule = '09:40 至 11:30、13:00 至 14:40 寻找买点，不含结束时刻。';
      const execution = '入选股票须有有效报价。按卖一价模拟买入，满仓时只记候选。';
      const exit = [
        '买入当天不能卖出。次日起，交易时段有新行情就逐仓检查。',
        `现价达到按成本上浮 ${bpv(p.target_bp ?? 400)} 的目标价，发出清仓信号。`,
        `现价降至按成本下浮 ${bpv(p.stop_bp ?? 200)} 的止损价，或不高于日内均价的 97%，也发出清仓信号。`,
        '触发价向下取到 0.001 元。卖出按买一价模拟成交，缺少有效报价时等待。'
      ];
      if (engine === 'factor_multi') return {
        title: '多因子', tag: '四项综合排名',
        summary: '把中期涨势、短期回落、低波动和成交量放到同一尺度上比较，选综合得分最高的一只。',
        entry: [
          windowRule,
          '对齐上一完整交易日，用 21 个收盘价计算 20 日涨幅。20 日涨幅越大、近 5 日回落越多，得分越高。',
          '20 个日收益率的样本标准差越小、最近完整交易日成交量与含当日在内的 20 日均量之比越大，得分越高。',
          '在股票之间分别将四项指标标准化，等权相加后取第一名。'
        ],
        exit,
        risk: [
          '综合分无需大于零。即使整体偏弱，第一名仍可入选。',
          '持仓复核使用前一完整交易日的排名。日线不足时保留原有止盈止损。',
          execution
        ]
      };
      if (engine === 'pair_trading') return {
        title: '配对回归', tag: '比价偏低时买入',
        summary: '比较两只股票的收盘价比值。只有比值明显偏低时才考虑买入第一只，不卖空另一只。',
        entry: [
          windowRule,
          p.universe?.length ? `限定标的为 ${p.universe.join('、')}，先后顺序按日线数据排列。` : '按日线数据顺序取前两只股票。',
          '按共同交易日计算第一只与第二只的收盘价之比，至少需要 61 个有效比值。',
          '最新比值严格小于此前 60 个比值的均值减去两倍标准差，才发出买入信号。'
        ],
        exit,
        risk: [
          '配对不齐、有效数据不足或标准差为零，均不发出买入信号。',
          '只对第一只股票发出买入信号。回归时结合持仓时间和所持股票的五日均线判断。',
          execution
        ]
      };
      if (engine === 'volatility') return {
        title: '低波轮动', tag: '历史波动分位',
        summary: '将每只股票最近 20 个日收益率的波动与自身历史比较，筛选处在低波动区间的股票。',
        entry: [
          windowRule,
          '至少需要 25 条日线。每期用 21 个收盘价计算 20 个日收益率，与此前最多 120 期波动率比较。',
          '历史波动率中小于或等于当前值的占比，必须严格低于 20%。',
          '若多只股票同时符合条件，优先选代码排序靠后的股票。'
        ],
        exit,
        risk: legacySnapshot ? [
          '该快照对应的旧引擎只取了 20 个收盘价，缺少一个日收益率，无法开仓。'
        ] : [
          '跳过不完整的历史窗口。最新窗口无效或没有可比较的历史记录时，不发出买入信号。',
          '相同波动率也计入分位。恰好为 20% 时不会买入。复核持仓只用此前完整日线。',
          execution
        ]
      };
      if (engine === 'seasonality') return {
        title: '日历效应', tag: '按月筛选',
        summary: '只在指定月份寻找新仓，按近 20 日涨幅选出表现最好的一只股票。',
        entry: [
          windowRule,
          '仅在 1、2、3、11、12 月考虑开仓。当前未启用星期筛选。',
          '至少需要 21 个收盘价。用最新收盘价与 20 个交易日前比较，选涨幅最高的一只。'
        ],
        exit,
        risk: [
          '即使全部下跌，跌幅最小的股票仍可能入选。',
          '第 3 日起同时复核月份。排名下降本身不触发卖出。',
          execution
        ]
      };
    }
    if (key === 'momentum_break') {
      const days = p.lookback ?? 20;
      return {
        title: '突破追涨', tag: '放量接近前高',
        summary: `在接近或突破前 ${days} 日高点的股票中，优先选放量上涨、现价站稳日内均价的股票。`,
        entry: [
          `09:35 起至 14:30 前，较昨收涨幅在 ${bpv(p.min_chg_bp ?? 300)} 至 ${bpv(p.max_chg_bp ?? 1000)} 之间，含两端。`,
          `成交额至少 ${amt(p.min_amount ?? 8000000)}，现价不低于日内均价。`,
          `跳过最新一根日线，现价须达到此前 ${days} 日最高价的 99.8%。`,
          `当日成交量至少为这段时间最后 ${Math.min(5, days)} 日均量的 ${p.vol_ratio ?? 1.1} 倍。`,
          '将涨幅和均价偏离换算成基点，加上量比乘 100 的整数部分。每轮取最高分。'
        ],
        exit: [
          `可卖后，现价较成本上涨达到 ${bpv(p.target_bp ?? 500)} 时止盈。`,
          `较成本下跌达到 ${bpv(p.stop_bp ?? 250)}，或现价低于日内均价的 98.5% 时止损。`,
          '11:20 起检查动量。仍有浮盈、高于昨收和开盘、守住均价且距日高回落不超过 1% 时续持，否则退出。第 2 日起回落至昨收或更低也退出。'
        ],
        risk: [
          `至少需要 ${days + 1} 根日线。接近前高即可入选，价格未必已创新高。`,
          '按 T+1 执行，买入当天不能卖出。跌停时等待开板。',
          '有剩余仓位才尝试买入，报价无效或预算不足一手时无法成交。'
        ]
      };
    }
    if (key === 'limit_down_bounce') {
      const days = p.drop_days ?? 3, rebound = bpv(p.rebound_bp ?? 60);
      return {
        title: '跌停反核', tag: '超跌反弹',
        summary: '在累计跌幅较大或盘中接近跌停的股票里，寻找已从低点反弹、现价接近日内均价的标的。',
        entry: [
          `09:45 起至 14:30 前，成交额至少 ${amt(p.min_amount ?? 5000000)}，此前 ${days} 个交易日的收盘价须完整。`,
          `从上一交易日往前数，第 ${days} 个交易日的收盘价为基准。现价相对基准的涨跌幅 ≤ ${bpv(p.drop_bp ?? -700)}，或日内最低价 ≤ 跌停价的 100.2%。`,
          `现价高出跌停价的幅度须大于 ${rebound}，且从日内低点反弹至少 ${rebound}。`,
          '现价须达到日内均价的 98.5%。',
          '用反弹幅度减去累计涨跌幅的四分之一，每轮选得分最高的股票。'
        ],
        exit: [
          `可卖后，现价较成本上涨达到 ${bpv(p.target_bp ?? 350)} 时止盈，下跌达到 ${bpv(p.stop_bp ?? 220)} 时止损。`,
          '11:25 起检查反弹。仍有浮盈、较昨收涨幅至少 2%、高于开盘、守住均价且距日高回落不超过 1% 时可续持。第 2 日起回落至昨收或更低也退出。'
        ],
        risk: [
          '累计跌幅按起点和现价计算，期间允许有上涨日。',
          '按 T+1 执行。再次跌停时等待开板，无法保证按止损价卖出。',
          '入选后还要检查剩余仓位、有效报价和单仓预算，满足后才可能成交。'
        ]
      };
    }
    if (key === 'gap_momentum') {
      const [start, end] = p.window ?? [570, 610];
      return {
        title: '竞价高开', tag: '开盘动量',
        summary: '开盘后筛选高开且能守住日内均价的股票，优先选择高开幅度和盘中强度合计较高的标的。',
        entry: [
          `从 ${mm(start)} 开始筛选，${mm(end)} 起停止新开仓。`,
          `开盘价较昨收高 ${bpv(p.min_gap_bp ?? 200)} 至 ${bpv(p.max_gap_bp ?? 1000)}，含两端。`,
          `成交额至少 ${amt(p.min_amount ?? 3000000)}，现价不低于日内均价，也不低于开盘价的 99.5%。`,
          '将高开幅度与现价高于日内均价的幅度相加，每轮选得分最高的股票。'
        ],
        exit: [
          `可卖后，以成本上浮 ${bpv(p.target_bp ?? 350)} 为目标价，下跌达到 ${bpv(p.stop_bp ?? 200)} 时止损。`,
          '开盘不低于昨收，现价高于成本及昨收、守住开盘和均价且距日高回落不超过 1% 时可越过止盈目标续持。转弱后达标兑现，或曾达标后自持仓峰值回落至少 1% 且仍有浮盈时兑现。11:20 起退出弱势仓，第 2 日起回落至昨收或更低也退出。'
        ],
        risk: [
          '高开幅度看开盘价，日内均价用于筛选买入机会。',
          '按 T+1 执行，买入当天不能卖出。跌停时等待开板。',
          '入选后仍须有可用仓位、有效卖一报价和足够支付一手及费用的预算。'
        ]
      };
    }
    if (key === 'etf_hft') {
      const stop = p.stop_bp ?? 35, seconds = p.hold_seconds ?? 1200;
      return {
        title: '高频做T', tag: 'ETF 日内交易',
        summary: '在 ETF 中筛选买卖价差小、价格靠近日内均价的品种，按开盘以来的涨幅和日内位置等指标择优交易。',
        entry: [
          '上午 09:33 起至 11:20 前，下午 13:03 起至 14:45 前可开仓。',
          `成交额至少 ${amt(p.min_amount ?? 2000000)}，买一、卖一均有效，价差占现价的比例 ≤ ${bpv(p.max_spread_bp ?? 12)}。`,
          `现价相对日内均价的偏离在 ${bpv(-stop)} 至 ${bpv(p.max_deviation_bp ?? 90)} 之间，含两端。`,
          `从日内最低价到最高价，现价所在位置取整后须在 ${pct(p.min_position_pct ?? 20)} 至 97% 之间。`,
          '开盘以来涨幅和日内位置加分，买卖价差和偏离均价的幅度扣分。每轮选最高分。'
        ],
        exit: [
          '14:50 起优先尝试清仓。此前依次检查止盈、止损和持仓时长。',
          `按买一价相对成本计算，盈利达到 ${bpv(p.profit_bp ?? 45)} 时止盈，亏损达到 ${bpv(stop)} 时止损。`,
          `若现价比日内均价低超过 ${bpv(stop)}，也会触发止损。`,
          `基准为 ${seconds % 60 === 0 ? (seconds / 60) + ' 分钟' : seconds + ' 秒'}，午休不计时。持仓峰值未达到止盈目标一半时，时限取基准的 75%。买一价已达一半且最新价还在峰值时取 150%，其余取基准。每帧重算，范围为 5 至 30 交易分钟。`
        ],
        risk: [
          '同一只 ETF 清仓成交后等待 120 秒，期满再按信号评估。其他 ETF 可照常交易。每笔都计入佣金和模拟滑点。',
          '开仓要有剩余仓位和足够预算。无有效买一报价时，即使触发清仓也可能无法卖出。'
        ]
      };
    }
    const legacy = d.rules || {};
    return {...legacy, title:legacy.title || d.name || d.strategy, tag:legacy.tag || key,
      summary:legacy.summary || d.note || '暂无说明'};
  }

  function parameterRows(d) {
    const p = d.params || {}, dragon = d.strategy_key === 'dragon_board' || d.strategy_key === 'full_board';
    const labels = {
      target_bp:'相对成本的止盈幅度', stop_bp:dragon ? '相对成本的止损线' : '止损幅度',
      max_hold_days:dragon ? '首次强度复核日' : '隔夜持仓到期日', min_turnover_bp:'最低换手率',
      min_amount:'最低成交额', min_strength_bp:'现价相对日内均价的最低涨幅',
      lookback:'回看日线长度', max_pct:dragon ? '涨幅上限' : '收盘价区间位置上限',
      ma_tol_bp:'与均线的最大偏差', min_pct:'涨幅下限', t_frac:'高抛减仓比例',
      t_gap_bp:'等待回补的回落幅度', trend_bp:'冲高卖出的涨幅门槛',
      ma_window:'均线长度', min_chg_bp:'涨幅下限', max_chg_bp:'涨幅上限', vol_ratio:'最低量比',
      drop_days:'计算累计涨跌幅的回看天数', drop_bp:'累计涨跌幅上限',
      rebound_bp:'从低点反弹及离开跌停价的门槛', min_gap_bp:'高开下限', max_gap_bp:'高开上限',
      window:'开仓时间（不含结束时刻）', engine:'量化引擎', universe:'限定股票代码',
      profit_bp:'买一价止盈幅度', hold_seconds:'基准持仓时长', max_deviation_bp:'高于均价的最大幅度',
      max_spread_bp:'买卖价差上限', min_position_pct:'日内价格区间位置下限',
    };
    const unused = {tail_overnight:['min_turnover_bp'], trend_t:d.strategy_version === '1.0' ? ['t_frac'] : []};
    const format = (k,v) => {
      if (k === 'engine') return ({factor_multi:'多因子', pair_trading:'配对回归',
        volatility:'低波轮动', seasonality:'日历效应'})[v] || v;
      if (k === 'window' && Array.isArray(v)) return v.map(mm).join('–');
      if (Array.isArray(v)) return v.join('、');
      if (k === 'min_amount') return amt(v);
      if (k === 'hold_seconds') return v % 60 ? v + ' 秒' : v / 60 + ' 分钟';
      if (k === 't_frac') return pct(Math.round(v * 10000) / 100);
      if (k === 'min_position_pct' || (k === 'max_pct' && !dragon)) return pct(v);
      if (k.endsWith('_bp') || (dragon && ['min_pct','max_pct'].includes(k))) return bpv(v);
      if (['ma_window','lookback','drop_days','max_hold_days'].includes(k)) return v + ' 日';
      if (k === 'vol_ratio') return v + ' 倍';
      return v;
    };
    const items = d.params_explained?.length ? d.params_explained : Object.keys(p).map(key => ({key}));
    return items.map(item => {
      const k = item.key, v = p[k] ?? item.value;
      const label = labels[k] || item.label || k;
      const inactive = unused[d.strategy_key]?.includes(k);
      return `<tr data-k="${esc(k)}"><td>${esc(label)}
        <small class="param-key">${esc(k)}</small></td>
        <td>${inactive ? '<span class="inactive">预留，当前未使用</span>' : '使用中'}</td>
        <td>${esc(format(k,v))}</td></tr>`;
    }).join('');
  }

  function tabRules(d) {
    const r = strategyGuide(d);
    const box = (title, k, css) => `<div class="rule-box ${css}" data-k="${esc(k)}"><h4><i></i>${esc(title)}</h4>
      <ul>${(r[k] || []).map(x => `<li>${esc(x)}</li>`).join('') || '<li>—</li>'}</ul></div>`;
    const tuning = (d.reviews_full || []).filter(x => x.tuning).slice(0, 8);
    const regime = d.market_rule || d.rules?.universe || d.market_label || '—';
    return `${panel('策略说明书', 'STRATEGY', '按当前参数展示，时间均为北京时间。选中候选后，仍需满足模拟成交条件。',
        `<div class="rule-hero" data-k="hero"><h3>${esc(r.title)}<span>${esc(r.tag)}</span></h3>
          <p>${esc(r.summary)}</p>
          ${d.rules?.holding ? `<p class="holding-rule"><b>动态持仓周期</b>　${esc(d.rules.holding)}${d.strategy_key==='etf_hft'?'':' 买入日计为第 0 日，按交易日计算。'}</p>` : ''}</div>
        <div class="rule-cols" data-k="cols">${box('如何筛选与买入', 'entry', '')}${box('何时卖出', 'exit', 'exit')}${box('执行限制与风险', 'risk', 'risk')}</div>
        <div class="rule-terms" data-k="terms">
          <span><b>交易范围</b>${esc(regime)}</span>
          <span><b>评估时间</b>09:30–11:30 和 13:00–15:00，仅在收到新一轮行情时评估。</span>
          <span><b>执行顺序</b>${d.strategy_key === 'full_board' ? '有仓时只管理这一只，其他候选仅备案。清仓后才能开新仓。'
            : '先卖出，再回补，最后按原信号顺序开新仓。达到当前上限时只记录候选。'}</span>
        </div>`, 'd12')}
      ${sizingPanel(d, true)}
      ${panel('当前参数', 'PARAMETERS', '比例按百分比显示，100 个基点等于 1%。预留参数仅供核对。',
        `<table class="param-table"><thead><tr><th>参数含义</th><th>执行状态</th><th style="text-align:right">当前值</th></tr></thead>
        <tbody data-k="rows">${parameterRows(d)
          || '<tr data-k="empty"><td colspan="3" class="empty">使用默认参数</td></tr>'}</tbody></table>`, 'd7')}
      ${panel('参数调整记录', 'TUNING HISTORY', '只读展示收盘后复盘时记录的参数变化',
        tuning.length ? `<div class="timeline" data-k="timeline">${tuning.map(x => `<div class="tl" data-k="${esc(x.day + '|' + x.ts)}" style="--ac:${d.color}">
          <div class="tl-main" data-k="main"><div class="tl-top"><b>${esc(x.day)}</b><time>${hhmm(x.ts)}</time>
            <span class="tag">${reviewWin(x)}</span></div>
          <div class="tl-thought">${esc(x.tuning || '参数维持')}</div></div></div>`).join('')}</div>`
          : empty('尚无参数调整记录'), 'd5')}`;
  }

  // 选股列表只查公开日线，不绑定成交编号、持仓或 B/S 入口。
  function candidateCode(row, group) {
    const code = esc(row.code);
    if (!window.candidateChart || !/^\d{6}$/.test(row.code)) return code;
    return `<button type="button" class="candidate-link" data-candidate="${code}" data-group="${group}"
      aria-haspopup="dialog" aria-label="查看 ${code} ${esc(row.name)} 的日 K 线">${code} <small>日 K</small></button>`;
  }

  // 表格和日 K 上一只 / 下一只共用同一组、同一顺序的标的。
  function candidateRows(c, group) {
    if (group === 'market') return c.market_top || [];
    if (group === 'previous') c = c.previous;
    if (S.preview || c?.count == null || c.available === false) return [];
    return (c.top || []).slice(0, group === 'brief' ? 12 : 100);
  }

  function watchRow(d, w, group = 'top') {
    const brief = group === 'brief', sized = group === 'top' && d.sizing;
    const single = d.strategy_key === 'full_board';
    const blocked = w.held ? '已持仓' : w.rank === 0 ? '无卖一'
      : single && (sized?.room === 0 || w.rank !== 1) ? '仅备案'
      : sized?.room === 0 ? '没有空位' : w.budget === 0 ? '无可用资金' : '';
    const reason = w.reason || w.thought || '';
    const sample = (wins, n) => n ? `${esc(wins)} 胜 / ${esc(n)} 笔` : '暂无';
    const band = w.strength >= 70 ? '强' : w.strength >= 40 ? '中' : '弱';
    const target = !w.held && w.rank !== 0 && w.weight_bp != null && !(single && blocked);
    const budget = blocked || (w.budget == null ? '—' :
      `<b>¥ ${yuan(w.budget)}</b><small>占权益 ${shareOf(w.budget, d.equity)}</small>`);
    const price = w.last ? px(w.last) : '—';
    return `<tr data-k="${esc(w.code)}" title="${esc(reason)}">
      <td class="watch-stock"><b>${esc(w.name || w.code)}</b><small>${candidateCode(w, group)}</small></td>
      <td>${w.strength == null ? '—' : `${esc(w.strength)} 分 · ${band}`}
        <small>${w.rank ? '第 ' + esc(w.rank) + ' 顺位' : w.rank === 0 ? '无卖一' : '—'}</small></td>
      <td class="mono">${w.last_m != null ? mm(w.last_m) : '—'}
        <small>${esc(w.hits ?? '—')} 次${!brief && w.first_m != null ? ' · 首次 ' + mm(w.first_m) : ''}${group !== 'previous' && !sized && w.held ? ' · 已持仓' : ''}</small></td>
      <td class="mono">${price}<small class="${cls(w.chg_bp)}">${w.chg_bp != null ? (w.chg_bp >= 0 ? '+' : '') + bp(w.chg_bp) : '—'}</small></td>
      ${brief ? '' : `<td class="reason">${esc(reason || '—')}</td>`}
      ${sized ? `<td class="mono watch-budget">${budget}${candidateClimate(w, target)}</td>
        <td class="mono">${target ? `${bp(w.weight_bp)}
          <span class="watch-weight" aria-hidden="true"><i style="width:${Math.min(100,Math.max(0, w.weight_bp / (sized.cap_bp || 10000) * 100))}%"></i></span>` : '—'}</td>
        <td class="mono">${w.adjusted_bp == null ? '—' : bp(w.adjusted_bp)}</td>
        <td>同档 ${sample(w.band_wins, w.band_trades)}<small>同票 ${sample(w.symbol_wins, w.symbol_trades)}</small></td>` : ''}
    </tr>`;
  }

  function candidateDates(today, previous, historical) {
    const choice = (day, label, active) => {
      const count = !day || day.available === false ? '未留档' :
        day.partial && !day.count ? '记录不全' : (day.partial ? '可核实 ' : '') + day.count + ' 只';
      return `<button type="button" data-k="${label}" data-candidate-day="${esc(day?.day)}"
        aria-pressed="${active}" ${day ? '' : 'disabled'}>${label}
        <span>${day ? esc(day.day) + ' · ' : ''}${esc(count)}</span></button>`;
    };
    return `<div class="candidate-dates" data-k="dates" role="group" aria-label="候选日期">
      ${choice(today, '当日', !historical)}${choice(previous, '上一交易日', historical)}</div>`;
  }

  function candidatePanel(d, brief) {
    const today = d.candidates || {}, selected = S.candidateDay;
    const previous = today.previous?.day < today.day ? today.previous : null;
    const loading = S.preview || today.count == null;
    const historical = !brief && !loading && !!previous &&
      (selected && selected.id === d.id && selected.today === today.day
        ? selected.day === previous.day : !today.count && previous.available);
    const group = brief ? 'brief' : historical ? 'previous' : 'top';
    const c = historical ? previous : today;
    const rows = candidateRows(today, group);
    const title = brief ? '候选速览' : '候选明细';
    const dates = brief || loading ? '' : candidateDates(today, previous, historical);
    const period = historical ? '上一交易日' : '当日';
    const unavailable = historical && !c.available;
    const sub = loading ? '本策略当日入选' : [
      c.day, unavailable ? '未留档' : c.partial && !rows.length ? '本策略' + period + '入选' : `本策略${c.partial ? '可核实' : ''}入选 ${c.count} 只`,
      rows.length && c.count > rows.length ? `展示前 ${rows.length} 只` : '',
      rows.length ? '按最近入选时的强度排序' : '',
      rows.length && window.candidateChart ? '点击任一行看日 K' : '',
    ].filter(Boolean).join(' · ');
    const gap = !loading && !unavailable && c.partial ? `<div class="candidate-gap" data-k="gap">${period}记录不完整${c.since_m != null
      ? '，仅展示 ' + mm(c.since_m) + ' 起可核实的记录' : '，仅保留部分时段的记录'}</div>` : '';
    const note = brief || historical || !rows.length ? '' : d.strategy_key === 'full_board' ? `<div class="sizing-note" data-k="hero">
      <b>单票全仓</b>　空仓时只买当轮第一顺位，预算为全部可用现金，含费按整手买入。持仓期间其他候选仅备案。
      顺位来自入选当轮。强度和胜率仅供复盘，历史候选的预算不能相加。</div>`
      : d.sizing?.cap_bp != null ? `<div class="sizing-note" data-k="hero">
      <b>单票上限 ${bpv(d.sizing.cap_bp)}</b>　顺位取自入选当轮有卖一的候选。同档只统计其他标的。
      目标仓位条以单票上限为满格。预算按当前行情和可用资金逐只估算，不能相加。开仓时的实际调整见成交流水。实际成交按整手取整并计入费用。</div>` : '';
    const empty = loading ? '正在读取本策略的入选记录…' : unavailable
      ? '上一交易日未留存候选明细，无法确认入选情况' : c.partial
      ? `暂无可核实的入选记录，成交可在<a href="#/agent/${encodeURIComponent(d.id || S.agent)}/records">交易与复盘</a>中核对`
      : historical ? '本策略上一交易日没有入选标的' : '本策略当日暂无入选标的';
    const body = rows.length ? `<div class="table-scroll" tabindex="0" aria-label="${title}" data-k="scroll" style="max-height:460px">
      <table class="cand-table watch-table" data-k="watch-table"><thead><tr>
        <th>标的</th><th>信号强度</th><th>最近入选</th><th>入选价 / 涨跌</th>${brief ? '' : '<th>入选依据</th>'}
        ${group === 'top' && d.sizing ? '<th>新仓预算</th><th>目标仓位</th><th>调整胜率</th><th>平仓记录</th>' : ''}
      </tr></thead><tbody data-k="rows">${rows.map(w => watchRow(d, w, group)).join('')}</tbody></table></div>`
      : `<div class="empty" data-k="empty">${empty}</div>`;
    const coverage = brief && !loading && c.scan_universe != null ? `<div class="candidate-coverage" data-k="cov">
      可扫 ${esc(c.scan_universe)} 只 · 本帧可见 ${esc(c.frame)} 只 · 扫描范围 ${esc(c.focus)} 只 · 日线覆盖 ${esc(c.bars_covered)} 只
      <a href="#/agent/${encodeURIComponent(d.id || S.agent)}/selection">查看选股视野</a></div>` : '';
    return panel(title, brief ? 'SELECTION SNAPSHOT' : 'CANDIDATE BOARD', sub, dates + gap + note + body + coverage, brief ? 'd5' : 'd12');
  }

  function tabSelection(d) {
    const c = d.candidates || {}, sys = navData().system || {};
    const q = sys.quotes || {}, b = sys.databank || {}, p = sys.universe || {};
    return `${panel('选股链路', 'SELECTION PIPELINE', '各策略共用行情快照，分别按自己的交易条件选股',
        `<div class="cov-grid" data-k="cov">${[
          ['全市场标的池', c.scan_universe || 0, p.day || ''],
          ['共享快照本帧', c.frame || 0, `全帧 ${q.count || 0} 只`],
          ['本帧扫描范围', c.focus || 0, '只'],
          ['公共日线覆盖', c.bars_covered || 0, `${c.bars_coverage || '-'} · ${b.bars || 0} 条`],
          ['策略限定池', (c.fixed || []).length, '永不裁掉'],
          ['持仓保护', (c.holding || []).length, '永不裁掉'],
        ].map(([k,v,e]) => `<div class="cov" data-k="${esc(k)}"><small>${esc(k)}</small><b>${esc(v)}</b><em>${esc(e)}</em></div>`).join('')}</div>
        <div class="rule-hero" data-k="hero" style="margin:0"><h3>哪些标的会入选</h3>
          <p>股票按成交额结合振幅排名，策略扫描前 ${esc(c.focus_limit || '-')} 只，并保留持仓和策略限定标的。ETF 策略扫描全部可见 ETF。
          只有本策略实际发出开仓信号的标的才进入当日候选明细。同一标的重复入选会更新强度和次数，满仓或无卖一时也会记录。实际成交见「交易与复盘」。</p></div>
        ${(c.fixed || []).length || (c.holding || []).length
          ? `<div class="chips" data-k="chips" style="margin-top:12px">${(c.holding || []).map(x => `<span class="chip" style="background:var(--up-bg);color:var(--up)">持仓 ${esc(x)}</span>`).join('')}
            ${(c.fixed || []).map(x => `<span class="chip">限定 ${esc(x)}</span>`).join('')}</div>` : ''}`, 'd12')}
      ${candidatePanel(d, false)}
      ${panel('公共活跃榜', 'MARKET ACTIVITY', '本市场当前成交额前 24 只 · 均价偏离相对日内 VWAP' + (window.candidateChart ? ' · 点击任一行看日 K' : ''),
        `<div class="table-scroll" data-k="scroll" style="max-height:520px"><table class="cand-table"><thead><tr>
          <th>#</th><th>代码</th><th>名称</th><th>现价</th><th>涨跌</th><th>成交额</th>
          <th>换手</th><th>均价偏离</th><th>标记</th></tr></thead><tbody data-k="rows">
        ${candidateRows(c, 'market').map((x, i) => `<tr data-k="${esc(x.code)}">
          <td class="mono" style="color:var(--dim)">${i+1}</td><td class="mono">${candidateCode(x, 'market')}</td>
          <td>${esc(x.name)}</td><td class="mono">${px(x.last)}</td>
          <td class="mono ${cls(x.chg_bp)}">${x.chg_bp >= 0 ? '+' : ''}${bp(x.chg_bp)}</td>
          <td class="mono">${yi(x.amount)}</td><td class="mono">${bp(x.turnover_bp)}</td>
          <td class="mono ${cls(x.vwap_dev_bp)}">${x.vwap_dev_bp >= 0 ? '+' : ''}${bp(x.vwap_dev_bp)}</td>
          <td>${x.holding ? '<span class="flag hold">持仓</span>' : ''}${x.fixed ? '<span class="flag fixed">限定池</span>' : ''}
            ${x.limit_up ? '<span class="flag lu">涨停</span>' : ''}${x.limit_down ? '<span class="flag ld">跌停</span>' : ''}</td></tr>`).join('')
          || '<tr data-k="empty"><td colspan="9" class="empty">等待本市场行情快照</td></tr>'}</tbody></table></div>`, 'd12')}`;
  }

  async function loadHistory(direction) {
    const detail = S.detail;
    if (S.tab !== 'records' || !detail || S.historyRequest) return;
    const cursors = S.history?.cursors || [];
    const before = (S.history?.fills || detail.fills || []).at(-1)?.id;
    const next = direction === 'older' ? cursors.concat(before)
      : direction === 'newer' ? cursors.slice(0,-1) : [];
    S.historyError = '';
    const update = renderDetail;
    if (!next.length) { S.history = null; update(); return; }
    const request = S.historyRequest = new AbortController();
    update();
    try {
      const r = await readJson('/api/ledger-page?agent=' + encodeURIComponent(S.agent) +
        '&before=' + next.at(-1), '', request);
      if (S.historyRequest !== request) return;
      if (!r || r.data.id !== detail.id || !r.data.fills.length) throw Error('bad page');
      S.history = {...r.data, cursors:next};
      const box = $('#ledgerScroll');
      if (box) box.scrollTop = 0;
    } catch {
      if (S.historyRequest === request) S.historyError = '历史流水读取失败，可重试';
    } finally {
      if (S.historyRequest === request) { S.historyRequest = null; update(); }
    }
  }

  function entryEffect(f) {
    if (f.side !== '买入') return '';
    const found = / · 目标 ([\d.]+%) · 原目标 ([\d.]+%) · (大盘 [+-][\d.]+%(?: · 竞价 [+-][\d.]+%)?)$/.exec(f.reason || '');
    return found ? `<small class="env-receipt">目标 ${found[2]} → ${found[1]}<br>${found[3]}</small>` : '';
  }

  function tabRecords(d, asPanels = false) {
    const rt = d.round_trips || [], days = d.days || [], rv = d.reviews_full || [];
    const history = S.history?.id === d.id ? S.history : null;
    const entries = history?.fills || d.fills || [];
    const costs = trendResult(d), trend = isTrend(d);
    const more = history ? history.has_more : d.fill_seq > entries.length;
    const pager = (history || more) && window.tradePoints ? `<div class="pt-history" data-k="pager">
      <span role="status">${S.historyRequest ? '正在读取…' : S.historyError ||
        (history ? '历史流水 · 第 ' + (history.cursors.length + 1) + ' 页' : '最近 ' + entries.length + ' 笔')}</span>
      ${history ? '<button data-pager="latest">回到最新</button><button data-pager="newer">上一页</button>' : ''}
      ${more ? '<button data-pager="older">下一页</button>' : ''}</div>` : '';
    const parts = [trendPanel(d),
      panel('成交流水', 'EXECUTION TAPE', window.tradePoints ? '点击任意一笔，查看成交当日分时和 B/S 买卖点' : '该个体最近 60 笔 · 逐笔可核对',
        `<div class="table-scroll" id="ledgerScroll" data-k="scroll" style="max-height:430px"><table class="tape"><thead><tr>
          <th>时间</th><th>日期</th><th>标的</th><th>方向</th><th>价格</th><th>数量</th>
          <th>金额</th><th>费用</th><th>已实现</th>${trend ? '<th>做 T 净额</th>' : ''}<th>决策依据</th></tr></thead><tbody data-k="rows">
        ${entries.map(f => `<tr data-k="${esc(f.id ?? [f.ts, f.code, f.side].join('|'))}"><td class="mono">${hhmmss(f.ts)}</td><td class="mono">${esc(f.day)}</td>
          <td class="mono">${pointLink(f, d.id, d.name)}</td>
          <td><span class="side ${f.side === '买入' ? 'buy' : 'sell'}">${esc(f.side)}</span></td>
          <td class="mono">${px(f.price)}</td><td class="mono">${f.qty}</td>
          <td class="mono">${yuan(f.amount)}</td>
          <td class="mono" style="color:var(--dim)">${yuan((f.fee||0)+(f.stamp||0)+(f.impact||0))}</td>
          <td class="mono ${f.pnl == null ? '' : cls(f.pnl)}">${f.pnl == null ? '—' : signed(f.pnl)}</td>
          ${trend ? `<td>${trendTicket(costs, f.id)}</td>` : ''}
          <td class="reason" title="${esc(f.reason)}">${esc(f.reason)}${entryEffect(f)}</td></tr>`).join('')
          || `<tr data-k="empty"><td colspan="${trend ? 11 : 10}" class="empty">暂无成交</td></tr>`}</tbody></table></div>${pager}`, 'd12'),
      panel('配对交易', 'ROUND TRIPS', rt.some(t => t.id == null) ? '旧版配对记录' : '从建仓至清仓算一笔 · 含双边费用',
        `<div class="table-scroll" data-k="scroll" style="max-height:330px"><table class="tape"><thead><tr>
          <th>标的</th><th>买入</th><th>卖出</th><th>数量</th><th>净盈亏</th><th>出场依据</th></tr></thead><tbody data-k="rows">
        ${rt.map(t => `<tr data-k="${esc(t.id ?? [t.code, t.entry, t.exit, t.qty].join('|'))}"><td class="mono">${pointLink(t, d.id, d.name)}</td>
          <td class="mono">${px(t.buy)}</td><td class="mono">${px(t.sell)}</td><td class="mono">${t.qty}</td>
          <td class="mono ${cls(t.pnl)}">${signed(t.pnl)}</td>
          <td class="reason" title="${esc(t.reason)}">${esc(t.reason)}</td></tr>`).join('')
          || '<tr data-k="empty"><td colspan="6" class="empty">暂无完整配对交易</td></tr>'}</tbody></table></div>`, 'd7'),
      panel('每日结算', 'DAILY SETTLEMENT', '收盘后自动落账 · 只读展示',
        days.length ? `<div class="days-strip" data-k="strip">${days.map(x => `<div class="day-cell" data-k="${esc(x.day)}">
          <small>${esc(x.day)}</small><b class="${cls(x.pnl)}">${signed(x.pnl)}</b>
          <em>权益 ¥ ${yuan(x.equity)} · ${x.trades} 笔 · 回撤 ${x.max_dd_bp}bp</em></div>`).join('')}</div>`
          : empty('首个交易日收盘后生成'), 'd5'),
      panel('复盘笔记', 'REVIEW NOTES', '点击查看盈亏来源、交易成本、资金曲线与复盘全文',
        rv.length && window.reviewBook ? `<div class="rv-list" data-k="reviews">${rv.map(x => window.reviewBook.card(x, d)).join('')}</div>` :
        rv.length ? rv.map(x => `<div class="note" data-k="${esc(x.day + '|' + x.ts)}" style="--ac:${d.color};margin-bottom:10px">
          <div class="note-h"><b>${esc(x.day)} 复盘</b><time>${hhmm(x.ts)}</time></div>
          <div class="note-sum">${esc(x.summary)}</div>
          <div class="chips"><span class="chip">${reviewWin(x)}</span>
            <span class="chip ${x.pnl >= 0 ? 'ok' : ''}">累计 ¥ ${yuan(x.pnl)}</span>
            <span class="chip">调参 ${esc(x.tuning || '参数维持')}</span></div>
          <div class="review-full" data-k="full" style="margin-top:9px">${esc(x.report)}</div></div>`).join('')
          : empty('每日 15:30 自动生成复盘笔记'), 'd12')].filter(Boolean);
    return asPanels ? parts : parts.join('');
  }

  function renderDetail() {
    const d = S.detail;
    const box = $('#agentContent');
    if (S.view !== 'agent') return;
    // 由 patch 按实际显示内容判断变化，同一毫秒的两份数据也不能相互覆盖。
    if (S.lastCurveTab !== S.tab) { S.detailCurveSig = ''; S.lastCurveTab = S.tab; }
    detailStamp();
    if (!d || !d.id) {
      const summary = S.summaryPreview;
      if (summary) {
        hero(summary);
        patchText($('#detailStamp'), `总览快照 · ${hhmmss(S.summaryAt / 1000)} · 正在核对个体账本`);
      }
      patch(box, '<div class="detail-grid" data-k="grid"></div>', {shallow: ['grid']});
      patch(box.firstElementChild, panel('个体档案', 'AGENT', '只读', empty('正在读取该个体的独立账本…'), 'd12'));
      return;
    }
    // 状态和评分不变时，现金、盈亏与持仓仍可能变化。hero 内部按键增量更新。
    hero(d);
    const fn = {overview: tabOverview, rules: tabRules, selection: tabSelection, records: tabRecords,
                quality: row => window.tradeStudy.quality(row, {panel, pointLink, signed, yuan, cls, esc, empty})}[S.tab];
    const panels = fn(d, true);
    /* 三层复用：grid → .dpanel → 面板内每个带 data-k 的块（滚动容器/表格/时间线/笔记）。
       骨架 dtCurve 用 shallow 保留，图表只由 detailCurve 更新 <g>。 */
    patchDeep(box, '<div class="detail-grid" data-k="grid"></div>', {shallow: ['grid']});
    patchDeep(box.firstElementChild, panels, {shallow: ['dtCurve','fundDetail']});
    detailCurve(d);
    markTimelineNew();
    void ensureTrend(d);
  }

  // ---------- 轮询 ----------
  function syncMessage(at, warming = false) {
    const prefix = at ? '快照 · ' + bj(at / 1000) + ' · ' : '';
    return prefix + (warming ? '正在生成首份快照…' : '正在同步…');
  }
  function detailStamp() {
    const d = S.detail, label = $('#detailStamp');
    label.classList.toggle('stale', !!(S.checking || S.detailSync));
    patchText(label, S.detailSync ? syncMessage(S.detailAt, S.detailWarming)
      : !d ? '正在读取该个体的独立账本…' : S.checking
      ? (S.preview ? '总览快照' : '上次快照') + ' · ' + hhmmss(S.detailAt / 1000) + ' · 正在核对个体账本'
      : `只读档案 · 第 ${d.frame_version || 0} 帧 · 更新 ${hhmmss(S.detailAt / 1000)}`);
  }

  function render(o) {
    topbar(o); nav(o); kpis(o); market(o.market); agents(o.agents); legend(o.agents);
    equityChart(o.agents); rank(o.rankings[S.period] || []); rankStamp(); heart(o.heartbeat || []);
    fills(o.fills || []); notes(o.reviews || []); console_(o);
    greedy(o.greedy);
    window.tradeStudy?.overlap(o.agents);
    // 覆盖面板只用这三组现成字段，无须再请求全市场排名和明细。
    universe({quotes: o.system.quotes, pool: o.system.universe, bars: o.system.databank});
  }

  // 取消旧页面请求时先释放请求槽。过期响应及其 finally 均不能覆盖新页面。
  function cancelRequest(slot) {
    const request = S[slot];
    S[slot] = null;
    if (slot === 'pollRequest') cancelRequest('startupRequest');
    if (request) request.abort();
  }

  async function readJson(url, etag, request) {
    // 截止时间覆盖响应体的读取，避免一直收不到完整 JSON 时永久锁死轮询。
    const timer = setTimeout(() => request.abort(), 15000);
    try {
      const response = await fetch(url, {
        cache: 'no-store', signal: request.signal,
        headers: etag ? {'If-None-Match': etag} : {},
      });
      const sync = response.headers?.get?.('X-Arena-Sync') === '1';
      const at = sync ? Number(response.headers?.get?.('X-Arena-At')) * 1000 : 0;
      // JSON 内 now 是快照生成时间，不能当成服务器当前时间。
      const received = Date.now(), stamp = Date.parse(response.headers?.get?.('Date') || '');
      const clock = {now: Math.floor((Number.isFinite(stamp) ? stamp : received) / 1000), at: received};
      const meta = {sync, at: Number.isFinite(at) && at > 0 ? at : 0, clock};
      // 304 未给 Date 时，沿用上一次对时的本机时差，避免突然跳到不同步的本机时钟。
      if (response.status === 304) return {...meta, clock: Number.isFinite(stamp) ? clock : S.clockBase};
      if (sync && response.status === 503) return {...meta, warming: true};
      if (!response.ok) {
        const error = new Error('HTTP ' + response.status);
        error.status = response.status; throw error;
      }
      const data = await response.json();
      return {...meta, data, etag: response.headers.get('ETag') || ''};
    } finally { clearTimeout(timer); }
  }

  // 收盘复盘后交易已结束，降低整页自动读取频率，手动刷新和切页立即执行。
  function pollMs(detail=false) {
    const s=navData()?.system;
    if (s?.phase !== '已复盘') return detail ? DETAIL_MS : REFRESH_MS;
    return 12000;
  }

  const retryDelay = (base, fails) => Math.min(MAX_BACKOFF_MS, base * 2 ** Math.min(3, fails));

  async function loadDetail(force) {
    if (document.visibilityState === 'hidden' || S.view !== 'agent' || !S.agent) return;
    if (S.detailRequest || (!force && Date.now() < S.nextDetailAt)) return;
    clearTimeout(S.routeTimer);
    const request = S.detailRequest = new AbortController();
    try {
      const key = S.agent + '|' + S.tab;
      const same = S.etagAgent === key && S.detailEtag;
      const result = await readJson('/api/agent/' + encodeURIComponent(S.agent) +
        '?tab=' + encodeURIComponent(S.tab), same, request);
      if (S.detailRequest !== request) return;
      S.detailFailStreak = 0;
      S.detailSync = result.sync; S.detailWarming = !!result.warming;
      if (result.warming) {
        detailStamp();
        if (!S.detail) patch($('#agentContent').firstElementChild,
          panel('个体档案', 'AGENT', '只读', empty('正在生成首份快照…'), 'd12'));
        return;
      }
      if (!result.data) {
        if (!S.detail || !same) throw new Error('账本尚未获取');
        S.checking = false;
        S.detailAt = result.sync ? result.at || S.detailAt : Date.now();
        if (!result.sync) rememberDetail(key, S.detail, same, S.detailAt);
        detailStamp();
        if (S.tab === 'overview') window.tradeStudy?.resume?.(false);
        void ensureTrend(S.detail);
        return;
      }
      const d = result.data;
      if (d.id !== S.agent || d.tab !== S.tab) throw new Error('详情页与请求不符');
      // 总览核验时刻可能晚于详情的生成时间。新成交优先于时钟，切页时也不能倒退。
      const seq = highestFill(d.id, serviceKey(navData()), d.fill_seq);
      const olderTime = result.at && result.at < S.detailAt && !(d.fill_seq > S.detail?.fill_seq);
      if (d.fill_seq < seq || (result.sync && S.detail && (olderTime ||
          (S.detail.strategy_version && S.detail.strategy_version !== d.strategy_version)))) {
        S.detailSync = true; S.detailEtag = '';
        detailStamp();
        return;
      }
      S.detailEtag = result.etag;
      S.etagAgent = key;
      S.detail = d; S.detailAt = result.sync ? result.at : Date.now();
      S.summaryPreview = null; S.checking = S.preview = false;
      if (!result.sync) rememberDetail(key, d, result.etag, S.detailAt);
      renderDetail();
      window.tradePoints?.check(d);
    } catch (e) {
      if (S.detailRequest !== request) return;
      S.detailSync = false; S.detailFailStreak++;
      details.delete(S.agent + '|' + S.tab);
      if (!S.detail) patch($('#agentHero'), '');
      S.detailEtag = '';  // 恢复时强制获取完整数据以清除过期提示
      const warning = S.detailAt
        ? `刷新失败 · 当前显示的是 ${bj(S.detailAt / 1000)} 的旧数据，正在重试`
        : '账本读取失败，正在重试';
      $('#detailStamp').classList.add('stale');
      patchText($('#detailStamp'), warning);
      if (!S.detail) patch($('#agentContent').firstElementChild,
        panel('个体档案', 'AGENT', '只读', empty(warning), 'd12'));
    } finally {
      if (S.detailRequest === request) {
        S.detailRequest = null;
        S.nextDetailAt = Date.now() + (S.detailSync ? SYNC_MS : retryDelay(pollMs(true), S.detailFailStreak));
      }
    }
  }

  // 冷启动只在总览没有及时返回时补取导航。此接口不读任何账本，
  // 切到个体立即取消总览，迟到的简报不能覆盖完整响应。
  async function startupNav(poll) {
    if (S.pollRequest !== poll || S.view !== 'main' || S.data || S.status) return;
    const request = S.startupRequest = new AbortController();
    try {
      const response = await readJson('/api/status', '', request);
      if (S.startupRequest !== request || S.pollRequest !== poll || S.data || S.view !== 'main') return;
      const brief = response?.data;
      if (!brief?.system || !brief.agents?.length) return;
      S.status = brief; S.lastOk = Date.now(); S.clockBase = response.clock;
      nav(brief); topbar(brief);
      patchText($('#marketSub'), '正在汇总各个体账本，可先从顶部进入个体');
    } catch {
      // 首屏仍由完整的总览请求负责错误提示及重试。
    } finally {
      if (S.startupRequest === request) S.startupRequest = null;
    }
  }

  async function refresh(manual) {
    if (manual && S.view === 'weekly') window.weeklyBook?.reload();
    if (document.visibilityState === 'hidden' || S.pollRequest) return;
    const request = S.pollRequest = new AbortController();
    const inAgent = S.view === 'agent' || S.view === 'weekly';
    let syncing = false;
    const startup = !inAgent && !S.data && !S.status
      ? setTimeout(() => startupNav(request), 200) : null;
    try {
      let result, brief = inAgent && Date.now() >= S.statusRetryAt;
      if (brief) {
        try { result = await readJson('/api/status', S.statusEtag, request); }
        catch (error) {
          // 页面已更新而旧服务仍在运行时，暂用旧接口做导航，不覆盖总览的缓存。
          if (error.status !== 404 || S.pollRequest !== request) throw error;
          S.statusRetryAt = Date.now() + 60000;
          brief = false;
          S.statusEtag = '';
        }
      }
      if (!brief) {
        result = await readJson('/api/overview', inAgent ? '' : S.etag, request);
      }
      if (S.pollRequest !== request) return;
      syncing = result.sync;
      if (!inAgent) {
        S.summarySync = syncing; S.summaryWarming = !!result.warming;
      }
      if (!result.data) {
        S.polls++; S.lastOk = Date.now(); S.failStreak = 0; S.clockBase = result.clock;
        if (!result.warming) S.hits++;
        if (!inAgent && !result.warming) {
          S.summaryAt = syncing ? result.at || S.summaryAt : Date.now();
        }
        if (S.data || S.status) topbar(navData());
        else runtimeNotice(null);
        if (!inAgent) {
          rankStamp();
          if (!S.data && result.warming) patchText($('#marketSub'), syncMessage(0, true));
          if (S.data) window.tradeStudy?.resume?.(true);
        }
        if (manual && !syncing) toast('数据无变化，未触发重绘');
        return;
      }
      const o = result.data;
      if (!Array.isArray(o.agents) || !o.system) throw new Error('bad payload');
      S.lastOk = Date.now(); S.polls++; S.failStreak = 0;
      S.clockBase = result.clock;
      const service = serviceKey(o);
      for (const a of o.agents) highestFill(a.id, service, a.fill_seq);
      if (inAgent) {
        const before = navData().agents, prev = navData().system || {};
        const restart = serviceKey(navData()) !== serviceKey(o);
        const selected = o.agents.find(a => a.id === S.agent);
        const preview = S.checking ? S.detail : S.summaryPreview;
        S.status = o;
        topbar(o); nav(o);
        if (preview && (restart || selected?.fill_seq > preview.fill_seq ||
            (selected?.strategy_version && selected.strategy_version !== preview.strategy_version))) {
          S.detail = S.summaryPreview = null; S.detailAt = 0; S.detailEtag = '';
          S.preview = S.checking = false;
          cancelRequest('detailRequest');
          patch($('#agentHero'), ''); renderDetail(); loadDetail(true);
        } else if (S.detail && S.tab === 'selection' &&
            (prev.quotes?.count !== o.system.quotes?.count ||
             prev.databank?.bars !== o.system.databank?.bars ||
             prev.universe?.day !== o.system.universe?.day)) {
          renderDetail();
        } else if (S.detail && (before.length !== o.agents.length ||
            before.some((a, i) => a.id !== o.agents[i].id || a.name !== o.agents[i].name))) hero(S.detail);
        if (restart && isTrend(S.detail) && ['overview','records'].includes(S.tab)) {
          if (prev.started) {
            cancelRequest('trendRequest');
            cancelRequest('detailRequest');
            S.detail = null; S.detailEtag = '';
            renderDetail(); loadDetail(true);
          } else void ensureTrend(S.detail);
        }
        if (brief) S.statusEtag = result.etag;
      } else {
        S.data = o; S.summaryAt = syncing ? result.at : Date.now();
        render(o);
        S.etag = result.etag;
        S.status = null; S.statusEtag = '';
        if (window.tradePoints) o.agents.forEach(a => window.tradePoints.check(a));
      }
      if (manual) toast(syncing ? '正在同步…' : '数据已刷新');
    } catch (e) {
      if (S.pollRequest !== request) return;
      syncing = false; S.failStreak++;
      runtimeNotice(null, true);
      if (!inAgent) rankStamp(S.data ? '刷新失败，显示上次排名' : '排名读取失败，正在重试');
      const pill = $('#phase'); pill.className = 'phase-pill rest'; pill.innerHTML = '<i></i>连接失败';
      pill.dataset.phase = '';
      patch($('#lights'), '<span class="light bad"><i></i>服务 · 连接中断</span>');
    } finally {
      clearTimeout(startup);
      if (S.pollRequest === request) {
        cancelRequest('startupRequest');
        S.pollRequest = null;
        S.nextAt = Date.now() + (syncing ? SYNC_MS : retryDelay(pollMs(), S.failStreak));
      }
    }
  }

  /** 自适应轮询：页面隐藏暂停、断线指数退避、恢复立即可刷。 */
  function tickPoll() {
    if (document.visibilityState === 'hidden') return;
    if (Date.now() >= S.nextAt) refresh();
    if (S.view === 'agent' && Date.now() >= S.nextDetailAt) loadDetail();
  }

  // ---------- 交互 ----------
  $('#agentContent').addEventListener('click', e => {
    const tcButton = e.target.closest('[data-tc]');
    if (tcButton && isTrend(S.detail)) { e.stopPropagation(); trendAction(tcButton); return; }
    const dateButton = e.target.closest('[data-candidate-day]');
    if (dateButton && S.tab === 'selection' && S.detail?.id === S.agent) {
      const day = dateButton.dataset.candidateDay, c = S.detail.candidates;
      if (day && (day === c.day || day === c.previous?.day)) {
        S.candidateDay = {id:S.agent, today:c.day, day};
        renderDetail();
      }
      return;
    }
    const link = e.target.closest('[data-candidate]') ||
      e.target.closest('.cand-table tbody tr')?.querySelector('[data-candidate]');
    if (link && window.candidateChart && S.view === 'agent' && S.detail?.id === S.agent) {
      if (!e.target.closest('button') && window.getSelection?.()?.toString()) return;
      const {candidate, group} = link.dataset, d = S.detail;
      window.candidateChart.open(d.id, d.name, candidateRows(d.candidates || {}, group), candidate);
      return;
    }
    const action = e.target.closest('[data-pager]');
    if (action) loadHistory(action.dataset.pager);
  });
  $('#navMain').addEventListener('click', () => go('#/'));
  function openGreedy() {
    if (S.view !== 'main' || !S.data?.greedy) return;
    S.openGreedy = false;
    $('#greedyDetails').open = true;
    $('#greedyToggle').focus({preventScroll: true});
    $('#panel-greedy').scrollIntoView({block: 'start'});
  }
  function pauseJourney() {
    if (gj.request) { gj.request.abort(); gj.request = null; gj.at = 0; }
    traceLoad(null,null);
  }
  $('#navGreedy')?.addEventListener('click', openGreedy);
  $('#greedyDetails')?.addEventListener('toggle', () => {
    if ($('#greedyDetails').open && S.data?.greedy) greedyDetails(S.data.greedy);
    else pauseJourney();
  });
  $('#navAgents').addEventListener('click', e => {
    const b = e.target.closest('.nav-chip'); if (b) go('#/agent/' + encodeURIComponent(b.dataset.id));
  });
  $('#navAgents').addEventListener('dblclick', () => go('#/'));
  $('#agentTabs').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    go('#/agent/' + encodeURIComponent(S.agent) + '/' + b.dataset.t);
  });
  $('#agentHero').addEventListener('click', e => {
    const b = e.target.closest('[data-go]'); if (!b || b.tagName === 'A') return;
    const v = b.dataset.go;
    go(v === 'main' ? '#/' : '#/agent/' + encodeURIComponent(v));
  });
  window.addEventListener('hashchange', applyRoute);
  $('#rankTabs').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (S.period === b.dataset.p) return;
    S.period = b.dataset.p;
    [...$('#rankTabs').children].forEach(x => {
      x.classList.toggle('on', x === b);
      x.setAttribute('aria-pressed', String(x === b));
    });
    rank(S.data?.rankings?.[S.period] || [], true);
  });
  $('#legend').addEventListener('click', e => {
    const el = e.target.closest('.lg'); if (!el || !S.data) return;
    const id = el.dataset.id;
    if (S.hidden.has(id)) S.hidden.delete(id); else S.hidden.add(id);
    legend(S.data.agents); equityChart(S.data.agents);
  });
  $('#agents').addEventListener('click', e => {
    const el = e.target.closest('.agent'); if (el) go('#/agent/' + encodeURIComponent(el.dataset.id));
  });
  $('#noteList').addEventListener('click', e => {
    const n = e.target.closest('.note');
    if (n && e.target.closest('.note-more')) {
      n.classList.toggle('open');
      e.target.closest('.note-more').textContent = n.classList.contains('open') ? '▾ 收起复盘全文' : '▸ 展开复盘全文';
    }
  });
  document.addEventListener('keydown', e => {
    if (window.tradePoints?.active() || window.candidateChart?.active() || window.reviewBook?.active()) return;
    if (e.target.matches('input,textarea,select') || e.target.closest?.('[data-fund]')) return;
    const A = navData().agents;
    if (e.key === 'Escape' || e.key === '0' || e.key.toLowerCase() === 'm') { go('#/'); return; }
    if (e.key.toLowerCase() === 'r') {
      refresh(true); if (S.view === 'agent') loadDetail(true); return;
    }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === '[' || e.key === ']') {
      const back = e.key === 'ArrowLeft' || e.key === '[';
      if (!A.length || S.view !== 'agent') return;
      const i = A.findIndex(a => a.id === S.agent);
      const j = (i + (back ? -1 : 1) + A.length) % A.length;
      go('#/agent/' + encodeURIComponent(A[j].id));
      e.preventDefault(); return;
    }
    if (/^[1-9]$/.test(e.key) && A[Number(e.key) - 1])
      go('#/agent/' + encodeURIComponent(A[Number(e.key) - 1].id));
  });
  $('#btnRefresh').addEventListener('click', () => {
    refresh(true); if (S.view === 'agent') loadDetail(true);
  });
  $('#btnFull').addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen?.();
  });
  $('#btnVerify').addEventListener('click', async () => {
    const out = $('#verifyOut'); out.classList.add('show');
    out.innerHTML = '正在逐笔复算账本…';
    try {
      const r = await fetch('/api/maintenance', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action: 'verify', ...(S.view === 'agent' ? {agent_id: S.agent} : {})})});
      const d = await r.json();
      out.innerHTML = `<div class="vrow">核对完成：${d.ok}/${d.checked} 个账本账实相符 · ${hhmmss(d.ts)}</div>` +
        (d.details || []).map(x => `<div class="vrow"><b class="${x.ok ? 'down' : 'up'}">${x.ok ? '✓' : '✗'}</b>
          ${esc(x.id)} ${esc(x.name)} · ${esc(x.msg)}</div>`).join('');
    } catch (e) { out.innerHTML = '核对请求失败'; }
  });

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      if (S.view === 'main' && $('#greedyDetails')?.open && S.data?.greedy) showJourney(S.data.greedy);
      S.nextAt = 0; S.nextDetailAt = 0; tickPoll();
    } else {
      pauseJourney();
      clearTimeout(S.routeTimer);
      cancelRequest('pollRequest'); cancelRequest('detailRequest');
      cancelRequest('trendRequest');
    }
  });

  // 仅在当前浏览器记住字号，主看板与预览各自独立。
  const sizeControl = $('#fontSize');
  const prefKey = 'arena.readingSize';
  let resizeTask;
  function fitCharts() {
    clearTimeout(resizeTask);
    resizeTask = setTimeout(() => {
      revealCurrentAgent();
      if (S.view === 'main' && S.data) equityChart(S.data.agents);
      else if (S.view === 'agent' && S.tab === 'overview' && S.detail) detailCurve(S.detail);
    }, 100);
  }
  if (sizeControl) {
    let size;
    try { size = localStorage.getItem(prefKey); } catch {}
    const initialSize = window.matchMedia?.('(min-width: 1800px)').matches ? 'large' : 'normal';
    sizeControl.value = ['normal','large','larger'].includes(size) ? size : initialSize;
    document.documentElement.dataset.font = sizeControl.value;
    sizeControl.addEventListener('change', () => {
      document.documentElement.dataset.font = sizeControl.value;
      try { localStorage.setItem(prefKey, sizeControl.value); } catch {}
      fitCharts();
    });
    window.addEventListener('resize', fitCharts);
  }

  // 倒计时环与本地时钟。只读预览在此截断，不参与启动器应答和后台轮询。
  setInterval(() => {
    if (document.visibilityState === 'hidden') return;
    const remain = S.pollRequest ? 0 : Math.max(0, S.nextAt - Date.now());
    patchText($('#countdown'), Math.ceil(remain / 1000) || '·');
    const c = $('#ring');
    if (c) c.style.strokeDashoffset = (94.25 * Math.min(1, remain / pollMs())).toFixed(1);
    if (S.clockBase) patchText($('#clock'), hhmmss(S.clockBase.now +
      Math.floor((Date.now() - S.clockBase.at) / 1000)));
  }, 1000);

  // 以当前 HTML 的标记为准，避免首次请求恰好跨过后台更新而漏掉刷新。
  function watchLaunch() {
    let baseline = document.documentElement.dataset.launch;
    let pending, interval, reloading = false, manual = false, lastInput = 0;
    const sleep = $('#sleepNow');
    async function power(action) {
      const res = await fetch('/api/power', {method:'POST', cache:'no-store',
        headers:{'Content-Type':'application/json', 'X-Arena-Power':'manual'},
        body:JSON.stringify({action})});
      if (!res.ok) throw Error();
      return res.json();
    }
    sleep?.addEventListener('click', async () => {
      if (!manual || reloading) return;
      sleep.disabled = true;
      try {
        if ((await power('sleep')).mode === 'standby') {
          reloading = true;
          location.reload();
        }
      } catch { toast('未能进入待机，请查看当前运行时段'); }
      finally { sleep.disabled = false; }
    });
    // 仅认用户真实操作。后台刷新、可见性切换和悬停均不会延长手动运行。
    function activity(event) {
      if (!manual || !event.isTrusted || reloading || document.visibilityState !== 'visible' ||
          event.target === sleep) return;
      const at = Date.now();
      if (at - lastInput < 15000) return;
      lastInput = at;
      power('activity').catch(() => { lastInput = 0; });
    }
    for (const type of ['pointerdown','keydown','wheel']) {
      document.addEventListener(type, activity, {capture:true, passive:true});
    }
    async function check() {
      const visible = document.visibilityState === 'visible';
      if (pending || reloading || (!visible && baseline)) return;
      const req = pending = new AbortController();
      const timer = setTimeout(() => req.abort(), 2500);
      try {
        const res = await fetch('/api/launch-state' + (visible ? '?page=1' : ''),
          {cache: 'no-store', signal: req.signal});
        // 旧后台已提供新版静态文件但尚无启动接口，首次切换成功时也要换页。
        if (!baseline && !req.signal.aborted && res.status === 404) baseline = 'legacy';
        if (!res.ok) return;
        const {revision, refresh, power:session} = await res.json();
        if (req.signal.aborted || typeof revision !== 'string' || !revision ||
            typeof refresh !== 'string') return;
        manual = session?.mode === 'manual';
        if (sleep) sleep.hidden = !manual;
        if (session?.mode === 'standby' && document.visibilityState === 'visible') {
          reloading = true;
          location.reload();
          return;
        }
        const mark = revision + ':' + refresh;
        if (!baseline) baseline = mark;
        if (baseline !== mark && document.visibilityState === 'visible') {
          reloading = true;
          location.reload();  // 保留当前个体及子页的 hash 路由
        }
      } catch {
        // 后台切换期间保留页面和原标记，等下次成功响应。
      } finally {
        clearTimeout(timer);
        if (pending === req) pending = null;
      }
    }
    function syncVisibility() {
      clearInterval(interval);
      pending?.abort();
      pending = null;
      if (document.visibilityState === 'visible') interval = setInterval(check, 3000);
      check();
    }
    document.addEventListener('visibilitychange', syncVisibility);
    syncVisibility();
  }

  applyRoute();
  refresh();
  setInterval(tickPoll, 500);
  watchLaunch();
})();
