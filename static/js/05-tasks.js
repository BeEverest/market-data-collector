/* ===== 05-tasks.js · 任务中心（采集 / 数据处理 / 编排任务） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 任务中心（采集任务 / 数据处理任务 / 编排任务） ---------------- */
/* 删除保护：按入队时间保留最近 7 天，与后端 TaskCenter 一致；时间解析失败按不可删处理 */
const TASK_DELETE_KEEP_DAYS = 7;
function taskDeletable(t){
  if(!t || ['queued','running'].includes(t.status)) return false;
  const raw = String(t.queued_at||'').trim();
  const ms = raw ? new Date(raw.replace(' ','T')).getTime() : NaN;
  if(!Number.isFinite(ms)) return false;
  return ms <= Date.now() - TASK_DELETE_KEEP_DAYS * 86400000;
}
function taskDeleteBtn(t){
  if(!t || ['queued','running'].includes(t.status)) return '';
  const attrs = taskDeletable(t) ? '' : ` disabled title="最近 ${TASK_DELETE_KEEP_DAYS} 天内任务不可删除"`;
  return `<button class="btn btn-sm" data-act="task-delete" data-id="${esc(t.id)}"${attrs}>删除</button>`;
}
function taskForceStopBtn(t){
  if(!t || !['queued','running'].includes(t.status)) return '';
  return `<button class="btn btn-sm btn-danger" data-act="task-force-stop" data-id="${esc(t.id)}" title="立即停止任务并释放任务队列">强制停止</button>`;
}
function exchangeCooldownBar(){
  const cds = (State.TASK_STATE.cooldowns||[]).filter(c=>c && c.active);
  if(!cds.length) return '';
  const items = cds.map(c=>{
    const nm = esc(c.name||c.market);
    if(c.auto_recovery){
      const when = c.until_text ? `将于 ${esc(c.until_text)} 自动恢复后续请求` : '到期自动恢复后续请求';
      return `${nm}（${when}，不自动重跑本次失败任务）`;
    }
    return `${nm}${c.until_text?'（参考至 '+esc(c.until_text)+'）':''}，需手动恢复`;
  }).join('；');
  return `<div class="exchange-cooldown-bar" data-exchange-cooldown>
    <i class="ti ti-alert-triangle"></i>
    <span>交易所采集失败冷却中：${items}。冷却期间采集会跳过该市场请求。</span>
    <span style="flex:1"></span>
    ${cds.map(c=>`<button class="btn btn-sm ${c.auto_recovery?'':'btn-danger'}" data-act="exchange-cooldown-recover" data-market="${esc(c.market)}">${c.auto_recovery?'立即恢复':'手动恢复'}${esc(c.name||c.market)}</button>`).join(' ')}
  </div>`;
}
function stopTaskTimer(){ if(State.TASK_TIMER){ clearInterval(State.TASK_TIMER); State.TASK_TIMER=null; } }
function startTaskTimer(){
  stopTaskTimer();
  // 页面停留时每 3 秒刷新一次，离开自动停，避免后台空转
  State.TASK_TIMER = setInterval(()=>{ if(State.curView==='tasks') loadTasks({silent:true}); else stopTaskTimer(); }, 3000);
}
/* 调度页的「未保存选择」：切换视图或后台刷新会整块重渲染，如果只看已保存配置，
   用户刚勾的步骤会被悄悄重置。这里把 UI 选择单独记一份，保存成功后清空回落服务端值。 */
function schedUiPipeline(){
  return State.SCHED_UI.pipeline || State.S.scheduler?.pipeline || 'collect_process';
}
function schedUiStages(){
  if(State.SCHED_UI.stages) return State.SCHED_UI.stages.slice();
  return (State.S.scheduler?.flow||[]).map(f=>f.stage);
}
/* 从调度页勾选框读出自定义编排步骤：按后端给的阶段顺序排列，避免勾选顺序影响执行顺序 */
function currentSchedFlow(){
  const order = (State.S.scheduler?.stages||[]).map(s=>s.stage);
  const picked = $$('[data-sched-stage]').filter(x=>x.checked).map(x=>x.dataset.schedStage);
  return order.filter(s=>picked.includes(s)).map(s=>({stage:s, on_error:'stop'}));
}
async function loadTasks(opts){
  opts = opts || {};
  const q = new URLSearchParams();
  if(['collect','process','flow'].includes(State.TASK_STATE.filter)) q.set('category', State.TASK_STATE.filter);
  else if(State.TASK_STATE.filter==='running') q.set('status','running');
  else if(State.TASK_STATE.filter==='failed') q.set('status','failed');
  q.set('page', String(State.TASK_STATE.page));
  q.set('page_size', String(State.TASK_STATE.pageSize));
  try{
    const [res, cd] = await Promise.all([
      api('/api/tasks?'+q.toString()),
      // 交易所采集失败冷却状态（需手动恢复）；旧后端/接口异常时不影响列表
      api('/api/tasks/exchange-cooldown').catch(()=>({cooldowns:[]})),
    ]);
    State.TASK_STATE.tasks = res.tasks||[];
    State.TASK_STATE.cooldowns = (cd && cd.cooldowns)||[];
    State.TASK_STATE.counts = res.counts||{};
    State.TASK_STATE.running = !!res.running;
    State.TASK_STATE.total = res.total||0;
    State.TASK_STATE.pages = res.pages||1;
    // 后端会把越界页码钳到最后一页，这里同步回来，分页条才不会显示不存在的页
    if(res.page) State.TASK_STATE.page = res.page;
    if(State.curView==='tasks') rerenderView('tasks');
  }catch(e){ if(!opts.silent) toast('任务列表加载失败：'+e.message,'err'); }
}
async function openTaskDetail(id){
  let t;
  try { t = await api('/api/tasks/'+encodeURIComponent(id)); }
  catch(e){ toast('任务详情加载失败：'+e.message,'err'); return; }
  const esc2 = x => esc(x==null?'':String(x));
  const logs = (t.logs||[]).slice(-300).map(l=>
    `<div class="log-line"><span class="t">${esc2(l.time)}</span> <span class="${esc2(l.level)}">${esc2(l.message)}</span></div>`).join('');
  const err = t.error ? `<div class="clean-result" style="border-color:var(--err);color:var(--err)">${esc2(t.error)}</div>` : '';
  const params = JSON.stringify(t.params||{}, null, 2);
  // 编排任务：每步的开始/结束、耗时、结果单独展示，一眼看出卡在哪一步
  const steps = t.steps||[];
  const stepTag = st => {
    const map = {pending:['等待','bg-secondary'],running:['执行中','bg-blue'],
                 success:['成功','bg-green'],failed:['失败','bg-red'],
                 skipped:['已跳过','bg-secondary'],cancelled:['已取消','bg-secondary']};
    const [txt,cls] = map[st] || [st||'—','bg-secondary'];
    return `<span class="tag ${cls}">${esc(txt)}</span>`;
  };
  const stepBlock = steps.length ? `<div class="card" style="margin:10px 0 0"><div class="card-header">
      <h3><i class="ti ti-sitemap" style="color:var(--blue)"></i> 编排步骤</h3>
      <span class="sub">共 ${steps.length} 步 · 串行执行</span></div><div class="card-body">
      <div class="table-responsive"><table class="table table-sm"><thead><tr>
        <th style="width:40px">#</th><th>步骤</th><th>状态</th><th>开始</th><th>耗时</th><th>结果 / 错误</th>
      </tr></thead><tbody>${steps.map((s,i)=>`<tr>
        <td>${i+1}</td><td>${esc2(s.name||s.stage)}</td><td>${stepTag(s.status)}</td>
        <td>${esc2(s.start_at||'—')}</td>
        <td>${s.duration_ms==null?'—':(s.duration_ms<1000?s.duration_ms+' ms':(s.duration_ms/1000).toFixed(1)+' s')}</td>
        <td>${esc2(s.error||s.result||'—')}</td></tr>`).join('')}</tbody></table></div></div></div>` : '';
  const body = `<div class="table-responsive"><table class="table table-sm"><tbody>
      <tr><th style="width:110px">任务ID</th><td><code>${esc2(t.id)}</code></td></tr>
      <tr><th>类型</th><td>${esc2(t.name||t.kind)}（${esc2(t.category==='process'?'数据处理任务':(t.category==='flow'?'编排任务':'采集任务'))}）</td></tr>
      <tr><th>触发方式</th><td>${esc2(t.trigger)}</td></tr>
      <tr><th>状态</th><td>${esc2(t.status)}</td></tr>
      <tr><th>入队 / 开始 / 结束</th><td>${esc2(t.queued_at)} / ${esc2(t.start_at)} / ${esc2(t.end_at)}</td></tr>
      <tr><th>耗时</th><td>${t.duration_ms==null?'—':t.duration_ms+' ms'}</td></tr>
      <tr><th>结果</th><td>${esc2(t.result||'—')}</td></tr>
      <tr><th>参数</th><td><pre style="margin:0;white-space:pre-wrap;font-size:11px">${esc2(params)}</pre></td></tr>
    </tbody></table></div>
    ${stepBlock}
    ${err}
    <div class="log-panel" style="display:block;margin-top:10px"><div class="log-head"><span>执行日志 · 最近 ${(t.logs||[]).length} 条</span></div>
      <div class="log-body-wrap" style="max-height:320px;overflow:auto"><div>${logs || '<div class="hint" style="padding:10px">暂无日志</div>'}</div></div></div>`;
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box" style="max-width:860px">
    <div class="modal-head"><i class="ti ti-list-check" style="color:var(--blue)"></i>任务详情</div>
    <div class="modal-body">${body}</div>
    <div class="modal-foot">${taskForceStopBtn(t)}${taskDeleteBtn(t)}<button class="btn btn-sm" data-act="modal-cancel">关闭</button></div>
  </div></div>`;
  byId('modalRoot')._onOk = null;
  // 运行中的任务每 2 秒自动刷新详情，能看着步骤一步步往前走
  if(['queued','running'].includes(t.status)){
    stopTaskDetailTimer();
    State.TASK_DETAIL_ID = id;
    State.TASK_DETAIL_TIMER = setInterval(()=>{
      if(!State.TASK_DETAIL_ID) return;
      const cur = State.TASK_STATE.tasks.find(x=>x.id===State.TASK_DETAIL_ID);
      // 列表里已结束就停轮询；列表还没刷新到则继续刷新详情
      if(cur && !['queued','running'].includes(cur.status)){ stopTaskDetailTimer(); return; }
      openTaskDetail(State.TASK_DETAIL_ID);
    }, 2000);
  } else {
    stopTaskDetailTimer();
  }
}
function stopTaskDetailTimer(){
  if(State.TASK_DETAIL_TIMER){ clearInterval(State.TASK_DETAIL_TIMER); State.TASK_DETAIL_TIMER = null; }
  State.TASK_DETAIL_ID = null;
}

/* ==========================================================================
 * 真实数据加载层：把后端 API 响应映射为视图函数所需的变量
 * ========================================================================== */
async function loadStatus(){
  try {
    const status = await api('/api/status');
    State.S = status;
    applyStatusToSummaryCards(status);
    State.LAST = State.S.last_trade_date || '';
    State.WEEK_START = shiftDate(TODAY, -6);
    // 运维监控按运行日期筛选，默认最近一周且上限为今天；仅初始化，用户改动后不覆盖
    Object.values(State.MONITOR_STATE).forEach(st=>{
      if(!st.start && !st.end && State.WEEK_START){ st.start = State.WEEK_START; st.end = TODAY; }
    });
    const scheduler = State.S.scheduler || {};
    if($('#dpSchedEnabled')) $('#dpSchedEnabled').checked = !!scheduler.enabled;
    if($('#dpSchedTime') && scheduler.time) $('#dpSchedTime').value = scheduler.time;
    if($('#dpSchedRunType') && scheduler.run_type) $('#dpSchedRunType').value = scheduler.run_type;
    if($('#dpSchedLookback') && scheduler.macro_lookback_months != null) $('#dpSchedLookback').value = scheduler.macro_lookback_months;
    if($('#dpSchedNext')) $('#dpSchedNext').textContent = scheduler.next_run || '-';
    const hdStatus = $('#hdStatus');
    if(hdStatus) hdStatus.textContent = State.S.running ? '任务正在运行' : '系统正常';
  } catch(e){ console.warn('loadStatus', e); }
}
/* 把最新 /api/status 原地上到两张汇总卡片；初次加载、任务完成、定时刷新共用，避免只改全局状态不改 DOM。 */
function applyStatusToSummaryCards(d){
  if(!d) return;
  State.S.macro_rows=d.macro_rows; State.S.index_rows=d.index_rows; State.S.etf_rows=d.etf_rows;
  State.S.trade_raw_rows=d.trade_raw_rows||{}; State.S.today_new=d.today_new||{}; State.S.today_written=d.today_written||{};
  const wrap = byId('summaryCardsWrap'); if(!wrap) return;
  const stock = {macro:State.S.macro_rows, index:State.S.index_rows, etf:State.S.etf_rows, trade:tradeRawTotal()};
  const net = todayNewByCat();
  const cards = wrap.querySelectorAll('.summary-card');
  [[stock,0],[net,1]].forEach(([vals,i])=>{
    const card = cards[i]; if(!card) return;
    card.querySelectorAll('[data-summary-cell]').forEach(el=>{
      const k = el.getAttribute('data-summary-cell');
      const nv = fmt(vals?.[k]??0);
      if(el.textContent !== nv) el.textContent = nv;
    });
  });
  const sub = cards[1]?.querySelector('.summary-sub');
  if(sub && sub.textContent !== NET_SUMMARY_SUB) sub.textContent = NET_SUMMARY_SUB;
}
/* 定时刷新采集数量卡片：只拉 /api/status 并原地更新数值，不重建视图、不打断操作。
   api() 已禁用浏览器缓存，定时调度在后台完成时页面停留也能拿到最新值。 */
async function refreshSummaryCards(){
  try {
    applyStatusToSummaryCards(await api('/api/status'));
  } catch(e){ /* 刷新失败静默，下次重试 */ }
}
const AMAC_GROUP_CODE = '（聚合）';  // 宏观配置页「公募基金行业」聚合行标记（友好展示）
async function loadCatalog(){
  try {
    State.CATALOG = await api('/api/catalog');
    // 宏观指标：code / name / category(推断) / source / granularity
    const items = (State.CATALOG.macro||[]);
    // 公募基金相关指标（category=公募基金行业）在配置页合并为一个条目展示，
    // 不逐条铺开；采集仍按 catalog 全量执行，合并只影响展示层。
    const grouped = items.filter(x=>x.category === '公募基金行业');
    const rest = items.filter(x=>x.category !== '公募基金行业');
    State.MACRO_INDS = rest.map(x=>[
      x.code, x.name, x.category || x.granularity || '', x.source || '', (x.granularity||'').replace('月度','月').replace('季度','季')
    ]);
    if(grouped.length){
      const src = grouped[0].source || '';
      State.MACRO_INDS.unshift([AMAC_GROUP_CODE, `公募基金行业（${grouped.length} 项）`, '公募基金行业', src, '月']);
    }
  } catch(e){ console.warn('loadCatalog', e); }
}
async function loadConfigs(){
  try {
    State.MACRO_CFG = await api('/api/macro/config');
  } catch(e){ console.warn('macro cfg', e); }
  try {
    State.ETF_CFG = await api('/api/etf/config');
    State.ETF_ITEMS = (State.ETF_CFG.items||[]).map(x=>[x.code, x.name, (x.tags||[]).join('/')||'—', x.listing_date||'—', '—']);
  } catch(e){ console.warn('etf cfg', e); }
  try {
    State.INDEX_CFG = await api('/api/index/config');
    State.INDEX_ITEMS = (State.INDEX_CFG.items||[]).map(x=>[x.code, x.name, '—','—','—']);
  } catch(e){ console.warn('index cfg', e); }
  try {
    State.TRADE_CFG = await api('/api/trade/config');
  } catch(e){ console.warn('trade cfg', e); }
}
async function loadTradeLatest(){
  try {
    const res = await api('/api/trade/latest');
    const L = res.latest || {};
    const val = (code, divisor=1) => {
      const it = (res.indicators||[]).find(x=>x.code===code);
      const v = L[code.toLowerCase()];
      return v==null ? '—' : (typeof v==='number'
        ? (v/divisor).toLocaleString('zh-CN',{maximumFractionDigits:2}) : v);
    };
    State.TRADE_LATEST = [
      ['TOTAL_AMOUNT','全A成交额', val('TOTAL_AMOUNT'),'亿元','交易所'],
      ['CONCENTRATION5','成交集中度(前5%)', val('CONCENTRATION5'),'%','乐咕/插值'],
      ['MARGIN_BALANCE','两融余额', val('MARGIN_BALANCE'),'亿元','交易所'],
      ['MARGIN_FINANCING_RATIO','融资保证金比例', val('MARGIN_FINANCING_RATIO'),'%','政策阶梯'],
      ['FINANCING_TO_FLOAT_MV','融资余额占流通市值比', val('FINANCING_TO_FLOAT_MV'),'%','计算'],
      ['FINANCING_BUY_PCT','融资买入额占比', val('FINANCING_BUY_PCT'),'%','计算'],
      ['TURNOVER_RATE','自由流通换手率', val('TURNOVER_RATE'),'%','计算'],
      ['AVG_MAINTENANCE_RATIO','平均维持担保比例', val('margin_ratio'),'%','交易所'],
      ['ACTIVE_INVESTORS','参与交易投资者数', val('active_investors', 1e4),'万名','交易所'],
      ['UP_COUNT','上涨家数', val('up_count'),'家','快照'],
      ['DOWN_COUNT','下跌家数', val('down_count'),'家','快照'],
    ];
  } catch(e){ console.warn('trade latest', e); }
}
/* 权益溢价百分位：单元格悬浮显示该窗口有效样本天数（与后端 n_* 列一致） */
function premiumPctCell(v, n){
  if(v==null || v==='' || Number.isNaN(Number(v))) return '—';
  const text = Number(v).toFixed(2) + '%';
  const tip = `样本数 ${n==null ? '—' : fmt(n)} 天`;
  return `<span class="pct-val" title="${esc(tip)}">${text}</span>`;
}
async function loadMonitor(sections){
  try {
    // 首屏只要「运行总览」（几 KB）；调用明细/采集量统计近 1MB，进运维页才拉全量
    const q = sections && sections.length ? ('?section='+sections.join(',')) : '';
    const rep = await api('/api/monitor/report'+q);
    const map = {overview:'运行总览', failures:'失败明细', health:'接口健康度', detail:'调用明细', stats:'采集量统计'};
    Object.entries(map).forEach(([k,cn])=>{
      if(!(cn in rep)) return;
      const rows = (rep[cn]||[]).filter(r=>!r['提示']);
      State.MONITOR_RAW[k] = rows;
      State.MONITOR_DATA[k] = rows.map(r=>Object.values(r).map(v=>v==null?'—':v));
    });
    const box = $('[data-recent-runs]'); if(box) box.innerHTML = recentRunsTable();
  } catch(e){ console.warn('loadMonitor', e); }
}
/* 看板接口耗时：加载汇总 + 明细分页，不混入采集监控报表 */
async function loadApiTiming(){
  const st=State.TIMING_STATE;
  const qs=new URLSearchParams({page:st.page,page_size:st.size});
  // 默认口径真正参与查询：日期框为空时也按最近 3 天取数，而不是拉全表
  qs.set('start', st.start || TIMING_DEFAULT_START);
  if(st.end) qs.set('end',st.end);
  if(st.cache_status) qs.set('cache_status',st.cache_status);
  if(st.keyword) qs.set('keyword',st.keyword);
  try{
    const rep=await api('/api/monitor/api-timing?'+qs.toString());
    State.TIMING_SUMMARY=rep.summary||{};
    State.TIMING_DATA={rows:rep.rows||[],total:rep.total||0,pages:rep.pages||1,
                 page:rep.page||1,page_size:rep.page_size||st.size};
    // 翻页 / 筛选后，选中项只保留仍在本页的，避免删掉看不见的记录
    const visible=new Set(State.TIMING_DATA.rows.map(r=>String(r.biz_key)));
    for(const k of [...State.TIMING_SELECTED]) if(!visible.has(k)) State.TIMING_SELECTED.delete(k);
  }catch(e){ console.warn('loadApiTiming', e); }
}
const TIMING_CACHE_LABEL={memory:'内存缓存',ads:'ADS 快照',miss:'实算',direct:'子接口直读',error:'错误'};
/* 耗时格式化：<1s 用 ms，≥1s 用 s。timingView 与 renderTimingTable 共用，必须放在模块级 */
function fmtMs(v){
  if(v==null||v==='') return '—';
  const n=Number(v);
  if(!Number.isFinite(n)) return '—';
  return n>=1000 ? (n/1000).toFixed(2)+' s' : Math.round(n)+' ms';
}
function timingView(){
  const sm=State.TIMING_SUMMARY||{};
  const ms=fmtMs;
  const cacheOpts=[['','全部缓存状态'],['memory','内存缓存'],['ads','ADS 快照'],['miss','实算'],['direct','子接口直读'],['error','错误']];
  const opt=(arr,val)=>arr.map(([v,l])=>`<option value="${esc(v)}" ${v===val?'selected':''}>${l}</option>`).join('');
  const quantileRows=[['平均',sm.avg_ms],['P50',sm.p50_ms],['P90',sm.p90_ms],['P95',sm.p95_ms],['P99',sm.p99_ms],['最大',sm.max_ms],['最小',sm.min_ms]]
    .map(([k,v])=>`<tr><td>${k}</td><td>${ms(v)}</td></tr>`).join('');
  const hitRate=sm.cache_hit_rate==null?'—':Number(sm.cache_hit_rate).toFixed(1)+'%';
  const byPath=(sm.by_path||[]).map(r=>`<tr><td>${esc(r.path)}</td><td>${fmt(r.calls)}</td><td>${ms(r.avg_ms)}</td><td>${ms(r.p95_ms)}</td><td>${ms(r.max_ms)}</td></tr>`).join('');
  return statRow(
      statCard('api','ic-blue',fmt(sm.total||0),'总调用',`成功 ${fmt(sm.success||0)} · 失败 ${fmt(sm.failed||0)}`,'')+
      statCard('clock','ic-green',ms(sm.avg_ms),'平均耗时',`P95 ${ms(sm.p95_ms)}`,'')+
      statCard('bolt','ic-purple',hitRate,'缓存命中率',`内存 ${fmt(sm.memory_hits||0)} · 快照 ${fmt(sm.ads_hits||0)}`,'t-green')+
      statCard('gauge','ic-orange',ms(sm.max_ms),'最慢请求',`P99 ${ms(sm.p99_ms)}`,'t-orange'))
    +`<div class="grid-2">
      <div class="card"><div class="card-header"><h3><i class="ti ti-chart-bar" style="color:var(--blue)"></i> 耗时分位数</h3><span class="sub">端到端耗时（毫秒）</span></div>
        <div class="card-body">${quantileRows?tableShell('', quantileRows):'<p class="hint">暂无数据</p>'}</div></div>
      <div class="card"><div class="card-header"><h3><i class="ti ti-list" style="color:var(--purple)"></i> 按接口汇总</h3></div>
        <div class="card-body">${byPath?tableShell('<thead><tr><th>接口</th><th>调用</th><th>平均</th><th>P95</th><th>最大</th></tr></thead>', byPath):'<p class="hint">暂无数据</p>'}</div></div>
    </div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-activity" style="color:var(--green)"></i> 调用明细</h3>
      <button class="btn btn-sm btn-danger" style="margin-left:auto" data-act="timing-delete" disabled title="删除勾选的耗时记录"><i class="ti ti-trash"></i> 删除选中<span data-tm-del-count></span></button>
      <button class="btn btn-sm" data-act="export" data-k="apitiming"><i class="ti ti-file-export"></i> 导出耗时</button></div>
      <div class="card-body">
        <div class="ctl-params" style="margin-bottom:10px" data-timing-filter>
          <input class="prec-input" data-tm-keyword placeholder="接口 / 参数关键词" style="width:200px" value="${esc(State.TIMING_STATE.keyword)}">
          <select class="form-select" data-tm-cache style="width:140px">${opt(cacheOpts,State.TIMING_STATE.cache_status)}</select>
          <label class="prec-field">时间</label><input class="prec-input" type="date" data-tm-start style="width:125px" value="${esc(State.TIMING_STATE.start||TIMING_DEFAULT_START)}">
          <span class="hint">~</span><input class="prec-input" type="date" data-tm-end style="width:125px" value="${esc(State.TIMING_STATE.end)}">
          <select class="form-select" data-tm-size style="width:88px">${[25,50,100].map(n=>`<option value="${n}" ${n===State.TIMING_STATE.size?'selected':''}>${n} 行/页</option>`).join('')}</select>
          <button class="btn btn-primary btn-sm" data-act="timing-filter"><i class="ti ti-filter"></i> 筛选</button>
          <button class="btn btn-sm" data-act="timing-reset">重置</button>
          <span class="hint">共 ${fmt(State.TIMING_DATA.total)} 行</span></div>
        <div data-timing-table></div><div data-timing-pager></div></div></div>`;
}
/* 勾选状态同步：不重建整页，避免筛选输入框被收起/清空 */
function syncTimingSelection(){
  const rows=[...document.querySelectorAll('[data-tm-key]')];
  const all=document.querySelector('[data-tm-all]');
  if(all){
    const n=rows.filter(x=>x.checked).length;
    all.checked=rows.length>0 && n===rows.length;
    all.indeterminate=n>0 && n<rows.length;
  }
  const btn=document.querySelector('[data-act="timing-delete"]');
  if(btn){
    btn.disabled=State.TIMING_SELECTED.size===0;
    const s=btn.querySelector('[data-tm-del-count]');
    if(s) s.textContent=State.TIMING_SELECTED.size?` (${State.TIMING_SELECTED.size})`:'';
  }
}
/* 批量删除勾选的耗时记录：删除后汇总卡片与明细一起刷新 */
async function deleteSelectedTiming(){
  const keys=[...State.TIMING_SELECTED];
  if(!keys.length){ toast('请先勾选要删除的耗时记录','warn'); return; }
  if(!window.confirm(`确认删除选中的 ${keys.length} 条耗时记录？删除后不可恢复。`)) return;
  try{
    const rep=await delJSON('/api/monitor/api-timing',{biz_keys:keys});
    State.TIMING_SELECTED.clear();
    toast(`已删除 ${rep.deleted} 条耗时记录`,'ok');
    await loadApiTiming();
    rerenderView('mon-timing');
    renderTimingTable();
  }catch(e){ toast('删除失败：'+e.message,'err'); }
}
function renderTimingTable(){
  const box=document.querySelector('[data-timing-table]'); if(!box) return;
  const rows=State.TIMING_DATA.rows||[];
  if(!rows.length){ box.innerHTML='<p class="hint">暂无耗时记录，刷新一次数据看板后即可看到</p>'; return; }
  const body=rows.map(r=>{
    const cs=r.cache_status||'';
    const cls=cs==='error'?'failed':(cs==='miss'?'':'success');
    const label=TIMING_CACHE_LABEL[cs]||esc(cs);
    const dur=Number(r.duration_ms||0);
    const slow=dur>=1000;
    const build=r.build_ms==null?'—':fmtMs(r.build_ms);
    const key=String(r.biz_key||'');
    return `<tr class="${slow?'row-fail':''}">
      <td><input type="checkbox" data-tm-key="${esc(key)}" style="width:auto" ${State.TIMING_SELECTED.has(key)?'checked':''} title="勾选删除"></td>
      <td><div class="cell-clip" title="${esc(r.req_time)}">${esc(r.req_time)}</div></td>
      <td>${esc(r.path)}</td>
      <td><span class="tag ${cls}">${label}</span></td>
      <td class="${slow?'down':''}">${fmtMs(dur)}</td>
      <td>${build}</td>
      <td>${r.resp_bytes==null?'—':fmt(r.resp_bytes)}</td>
      <td>${r.status_code}</td>
      <td><div class="cell-clip" title="${esc(r.params||'')}">${esc(r.params||'—')}</div></td></tr>`;
  }).join('');
  box.innerHTML=tableShell(`<thead><tr>
    <th style="width:36px"><input type="checkbox" data-tm-all style="width:auto" title="全选本页"></th>
    <th>时间</th><th>接口</th><th>缓存</th><th>耗时</th><th>构建耗时</th><th>响应字节</th><th>状态</th><th>参数</th>
  </tr></thead>`, body);
  const pager=document.querySelector('[data-timing-pager]');
  if(pager) pager.innerHTML=pagerBar(State.TIMING_DATA.total,State.TIMING_DATA.page,State.TIMING_DATA.pages,'timing',State.TIMING_DATA.page_size);
  syncTimingSelection();
}
function timingGo(page,size){
  State.TIMING_STATE.page=Math.max(1,Number(page)||1);
  if(size) State.TIMING_STATE.size=Math.min(Number(size)||25,100);
  loadApiTiming().then(()=>{ renderTimingTable(); });
}
async function loadOverviewSummary(days){
  try{
    State.OV_SUMMARY = await api('/api/overview/summary?days='+encodeURIComponent(days||14));
  }catch(e){ console.warn('loadOverviewSummary', e); }
}
/* 任务成功率：编排任务按步骤算(成功步/已执行步)，单步任务按整体状态算 */
function recentRunSuccessRate(t){
  const steps=t.steps||[];
  if(steps.length){
    const done=steps.filter(s=>['success','failed','cancelled'].includes(s.status));
    if(!done.length) return '<span class="muted-inline">—</span>';
    const ok=done.filter(s=>s.status==='success').length;
    const pct=Math.round(ok/done.length*100);
    return `<span class="${pct>=100?'up':'down'}">${pct}%</span>`;
  }
  // 无 steps 的单步任务：整体成功/失败直接映射
  if(t.status==='success') return '<span class="up">100%</span>';
  if(t.status==='failed') return '<span class="down">0%</span>';
  return '<span class="muted-inline">—</span>';
}
/* 最近运行表：读取任务中心的真实任务运行记录 */
function recentRunsTable(){
  const rows=(State.OV_SUMMARY?.recent_tasks||[]).slice(0,6).map(t=>{
    const statusMap={success:'成功',failed:'失败',running:'运行中',queued:'排队中',cancelled:'已取消'};
    const st=t.status||'';
    const cls=st==='success'?'success':st==='failed'?'failed':'';
    const dur=t.duration_ms==null?'—':(t.duration_ms>=1000?(t.duration_ms/1000).toFixed(1)+'s':t.duration_ms+'ms');
    const trigger=t.trigger==='schedule'?'调度':t.trigger==='api'?'接口':'手动';
    return [esc((t.name||t.kind||'—').slice(0,24)), esc(trigger),
      `<span class="tag ${cls}">${statusMap[st]||esc(st)}</span>`, recentRunSuccessRate(t), dur,
      esc(String(t.queued_at||'').slice(5,16))];
  });
  return rows.length ? tbl(['任务','触发','状态','成功率','耗时','时间'], rows)
    : '<p class="hint">暂无任务运行记录（任务中心为空）</p>';
}
const OV_CAT_COLORS = {macro:'#4c8bf5', etf:'#2fb37a', index:'#8b6ce9', trade:'#f08a24'};
function ovProgress(cat){
  const a=cat.actual||0, e=cat.expected||0, pct=e?Math.min(100,Math.round(a/e*100)):0;
  return `<div class="ov-pbar"><i class="${pct>=100?'ok':pct>=60?'warn':'bad'}" style="width:${pct}%"></i></div>`;
}
/* 总览近一周两张图表卡：走服务端专用聚合接口 /api/overview/flow-windows，
 * 一次拿回「近一周每日申赎净流入」（汇金/黄金/宽基）与「近一周每日市场成交与两融净增」
 * 的逐日数据、周合计、周日均与近20日均。响应仅数 KB，服务端按数据版本缓存。 */
const OV_FLOW_DIMS = [['huijin','汇金','#4c8bf5'],['gold','黄金','#f5b85c'],['broad','宽基','#f472b6']];
const OV_MARGIN_KPIS = [['week_avg','周日均成交'],['ma20','近20日均成交'],['margin_net','两融周净增']];
const ovFmt2 = v => Number(v||0).toLocaleString('zh-CN',{minimumFractionDigits:2, maximumFractionDigits:2});
const ovSigned2 = (v, unit) => {
  const n = Number(v||0);
  return `<span class="${n>=0?'up':'down'}">${n>=0?'+':''}${ovFmt2(n)} <small>${unit}</small></span>`;
};
function ovFlowSkeleton(){
  return OV_FLOW_DIMS.map(([dim,label])=>`<div class="ov-kpi" data-ov-flow-kpi="${dim}">
    <div class="ov-kpi-k">周合计 · ${label}</div><div class="ov-kpi-v muted-inline">—</div></div>`).join('');
}
/* 两融卡片骨架：周日均成交 / 近20日均成交 / 两融周净增。 */
function ovMarginSkeleton(){
  return OV_MARGIN_KPIS.map(([key,label])=>`<div class="ov-kpi" data-ov-margin-kpi="${key}">
    <div class="ov-kpi-k">${label}</div><div class="ov-kpi-v muted-inline">—</div></div>`).join('');
}
function ovNiceStep(raw, steps){
  steps = steps || [1,1.5,2,2.5,3,4,5,6,8,10];
  if(!(raw>0) || !Number.isFinite(raw)) return 1;
  const exp = Math.floor(Math.log10(raw));
  const base = Math.pow(10, exp);
  const f = raw / base;
  const pick = steps.find(x=>f <= x + 1e-9) || 10;
  return pick * base;
}
/* 左轴（汇金/宽基）与右轴（黄金）双轴零线对齐：两轴取同一 0 线比例（有负值 25%，
 * 全非负则 0 贴底），并按整齐步长返回 min/max/interval。 */
function ovZeroAlignedAxes(leftVals, rightVals){
  const nums = arr => arr.map(Number).filter(v=>Number.isFinite(v));
  const stat = vals => {
    let p=0, n=0;
    vals.forEach(v=>{ if(v>=0) p=Math.max(p,v); else n=Math.max(n,-v); });
    return {p,n};
  };
  const L = stat(nums(leftVals)), R = stat(nums(rightVals));
  const hasNeg = L.n>0 || R.n>0;
  const build = st => {
    if(!hasNeg){
      const step = ovNiceStep(Math.max(st.p,1)*1.05/4);
      return {min:0, max:Number((step*4).toFixed(6)), interval:step};
    }
    const need = Math.max(st.p/0.75, st.n/0.25, 1) * 1.08;
    const step = ovNiceStep(need/4);
    return {min:-step, max:Number((step*3).toFixed(6)), interval:step};
  };
  return {left:build(L), right:build(R)};
}
function ovTurnoverRange(vals){
  const nums = vals.filter(v=>v!=null && Number.isFinite(v));
  if(!nums.length) return {min:0, max:1, interval:0.2};
  const lo = Math.min(...nums), hi = Math.max(...nums);
  const span = Math.max(hi-lo, Math.abs(hi)*0.04, 0.05);
  let step;
  if(span < 0.08) step = 0.05;
  else if(span < 0.3) step = 0.1;
  else if(span < 0.8) step = 0.2;
  else if(span < 2) step = 0.5;
  else step = ovNiceStep(span/4);
  const pad = span*0.35;
  const min = Math.floor((lo-pad)/step)*step;
  const max = Math.ceil((hi+pad)/step)*step;
  return {min:Number(min.toFixed(6)), max:Number(max.toFixed(6)), interval:step};
}
function ovMarginRange(vals){
  const nums = vals.filter(v=>v!=null && Number.isFinite(v));
  const hi = Math.max(0, ...nums), lo = Math.min(0, ...nums);
  const maxAbs = Math.max(hi, Math.abs(lo), 1);
  const step = ovNiceStep(maxAbs/2, [1,2,2.5,5,10]);
  const top = Math.ceil((Math.max(hi, maxAbs)*1.15)/step)*step;
  const bottom = lo < 0 ? -Math.ceil((Math.abs(lo)*1.15)/step)*step : 0;
  return {min:Number(bottom.toFixed(6)), max:Number(top.toFixed(6)), interval:step};
}
function ovChartMsg(node, msg){
  if(!node) return;
  const ins = (typeof echarts !== 'undefined') ? echarts.getInstanceByDom(node) : null;
  if(ins) ins.dispose();
  node.innerHTML = `<div class="hint" style="padding:24px 0;text-align:center">${esc(msg)}</div>`;
}
function ovChartInit(node){
  if(!node || typeof echarts === 'undefined') return null;
  const ins = echarts.getInstanceByDom(node);
  if(!ins) node.innerHTML = '';
  return initChart(node);
}
function ovFlowAxis(pos, range, name){
  return {
    type:'value', position:pos, min:range.min, max:range.max, interval:range.interval,
    name, nameGap:10, axisLine:{show:false}, axisTick:{show:false},
    axisLabel:{fontSize:10, color:'#9bb0cc', formatter:v=>v},
    splitLine: pos==='left' ? {lineStyle:{color:'rgba(148,163,184,.10)'}} : {show:false},
  };
}
function ovRenderFlowChart(node, data){
  if(!node) return;
  const dateSet = new Set();
  OV_FLOW_DIMS.forEach(([dim])=>{ (data[dim]?.daily||[]).forEach(r=>{ if(r && r.date) dateSet.add(r.date); }); });
  const dates = [...dateSet].sort();
  if(!dates.length){ ovChartMsg(node, '暂无数据'); return; }
  const valOf = dim => {
    const rows = data[dim]?.daily || [];
    const m = new Map(rows.map(r=>[r.date, r.net]));
    return dates.map(d=> (m.has(d) && m.get(d)!=null) ? Number(m.get(d)) : null);
  };
  const hui = valOf('huijin'), gold = valOf('gold'), broad = valOf('broad');
  const range = ovZeroAlignedAxes(hui.concat(broad), gold);
  const ins = ovChartInit(node); if(!ins) return;
  ins.setOption({
    animationDuration:500,
    grid:{left:58,right:58,top:42,bottom:26},
    legend:{top:2,left:'center',itemWidth:14,itemHeight:9,itemGap:22,
      textStyle:{fontSize:10},data:['汇金（左轴）','宽基（左轴）','黄金（右轴）']},
    tooltip:{
      trigger:'axis', axisPointer:{type:'shadow',shadowStyle:{color:'rgba(91,155,255,.06)'}},
      backgroundColor:'rgba(10,24,43,.96)', borderColor:'#2c486e', borderWidth:1, textStyle:{fontSize:11},
      formatter(ps){
        const i = ps[0].dataIndex;
        const rows = ps.map(p=>{
          const v = p.value;
          if(v==null) return `<div style="display:flex;justify-content:space-between;gap:18px;margin-top:3px"><span>${p.marker}${p.seriesName}</span><span>—</span></div>`;
          const c = Number(v)>=0 ? '#ff3b30' : '#00d47e';
          const s = (Number(v)>=0 ? '+' : '') + Number(v).toFixed(2);
          return `<div style="display:flex;justify-content:space-between;gap:18px;margin-top:3px"><span>${p.marker}${p.seriesName}</span><b style="color:${c}">${s} 亿元</b></div>`;
        }).join('');
        return `<div style="font-weight:600;margin-bottom:2px">${esc(dates[i])}</div>${rows}`;
      }
    },
    xAxis:{type:'category',data:dates.map(d=>d.slice(5)),axisTick:{show:false},
      axisLine:{lineStyle:{color:'#243a59'}},axisLabel:{fontSize:10,color:'#9bb0cc'}},
    yAxis:[ovFlowAxis('left', range.left, '汇金 / 宽基 (亿元)'),
           ovFlowAxis('right', range.right, '黄金 (亿元)')],
    series:[
      {name:'汇金（左轴）',type:'bar',yAxisIndex:0,barWidth:16,barGap:'22%',
       itemStyle:{color:'#4c8bf5',borderRadius:[3,3,0,0]},data:hui},
      {name:'宽基（左轴）',type:'bar',yAxisIndex:0,barWidth:16,
       itemStyle:{color:'#f472b6',borderRadius:[3,3,0,0]},data:broad},
      {name:'黄金（右轴）',type:'bar',yAxisIndex:1,barWidth:12,
       itemStyle:{color:'#f5b85c',borderRadius:[3,3,0,0]},data:gold},
    ]
  }, true);
}
function ovRenderMarginChart(node, margin){
  if(!node) return;
  const daily = margin?.daily || [];
  if(!daily.length){ ovChartMsg(node, '暂无数据'); return; }
  const dates = daily.map(r=>r.date);
  const amt = daily.map(r=>r.amount==null ? null : Number(r.amount)/1e4);
  const chg = daily.map(r=>r.margin_chg==null ? null : Number(r.margin_chg));
  const summary = margin.summary || {};
  const amtValid = amt.filter(v=>v!=null && Number.isFinite(v));
  const weekAvg = summary.amount_avg ? Number(summary.amount_avg)/1e4
    : (amtValid.length ? amtValid.reduce((a,b)=>a+b,0)/amtValid.length : 0);
  const weekAvgVal = Number.isFinite(weekAvg) ? Number(weekAvg.toFixed(4)) : 0;
  const rangeL = ovTurnoverRange(amt.concat([weekAvgVal]));
  const rangeR = ovMarginRange(chg);
  const dec = rangeL.interval >= 0.1 ? 1 : 2;
  const ins = ovChartInit(node); if(!ins) return;
  const series = [
    {name:'全A成交额（左轴）',type:'bar',yAxisIndex:0,barWidth:22,
     itemStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,[
       {offset:0,color:'#4f8ff7'},{offset:1,color:'rgba(79,143,247,.45)'}
     ]),borderRadius:[4,4,0,0]},
     data:amt},
    {name:'周日均成交',type:'line',yAxisIndex:0,symbol:'none',z:4,
     lineStyle:{color:'#22d3ee',width:1.6,type:'dashed'},itemStyle:{color:'#22d3ee'},
     data:dates.map(()=>weekAvgVal)},
    {name:'两融净增（右轴）',type:'line',yAxisIndex:1,smooth:false,z:6,
     symbol:'circle',symbolSize:9,connectNulls:false,
     lineStyle:{color:'#f59e0b',width:2},
     itemStyle:{color:p=>Number(p.value)>=0 ? '#ff3b30' : '#00d47e',
       borderColor:'#0e2038',borderWidth:1.5},
     label:{show:true,position:'top',distance:6,fontSize:10,color:'#9bb0cc',
       formatter:p=>p.value==null ? '' : (Number(p.value)>=0?'+':'')+Number(p.value).toFixed(0)},
     data:chg},
  ];
  const lastIdx = chg.length - 1;
  if(lastIdx >= 0 && chg[lastIdx] == null){
    series.push({
      name:'待披露',type:'line',yAxisIndex:1,symbol:'emptyCircle',symbolSize:11,
      showSymbol:true,connectNulls:false,lineStyle:{width:0,opacity:0},
      itemStyle:{color:'#e8f0fb',borderWidth:1.8},tooltip:{show:false},z:10,
      label:{show:true,position:'bottom',distance:7,fontSize:9.5,color:'#dbe7f7',formatter:'待披露'},
      data:chg.map((_,i)=> i===lastIdx ? 0 : null),
    });
  }
  ins.setOption({
    animationDuration:500,
    grid:{left:52,right:56,top:42,bottom:26},
    legend:{top:2,left:'center',itemWidth:12,itemHeight:8,itemGap:14,textStyle:{fontSize:10},
      data:['全A成交额（左轴）','周日均成交','两融净增（右轴）']},
    tooltip:{
      trigger:'axis', axisPointer:{type:'cross',crossStyle:{color:'rgba(91,155,255,.35)'}},
      backgroundColor:'rgba(10,24,43,.96)',borderColor:'#2c486e',borderWidth:1,textStyle:{fontSize:11},
      formatter(ps){
        const i = ps[0].dataIndex;
        const m = chg[i];
        const row = (k,v,c)=>`<div style="display:flex;justify-content:space-between;gap:18px;margin-top:3px"><span>${k}</span><b${c?` style="color:${c}"`:''}>${v}</b></div>`;
        const mHtml = m==null
          ? row('两融余额净增','待披露（T+1）','#9bb0cc')
          : row('两融余额净增',(m>=0?'+':'')+m.toFixed(2)+' 亿元',m>=0?'#ff3b30':'#00d47e');
        return `<div style="font-weight:600;margin-bottom:2px">${esc(dates[i])}</div>`
          + row('全A成交额', amt[i]==null ? '—' : amt[i].toFixed(2)+' 万亿元')
          + row('周日均成交', weekAvgVal.toFixed(2)+' 万亿元', '#22d3ee')
          + mHtml;
      }
    },
    xAxis:{type:'category',data:dates.map(d=>d.slice(5)),axisTick:{show:false},
      axisLine:{lineStyle:{color:'#243a59'}},axisLabel:{fontSize:10,color:'#9bb0cc'}},
    yAxis:[
      {type:'value',position:'left',min:rangeL.min,max:rangeL.max,interval:rangeL.interval,
       name:'成交额 (万亿元)',nameGap:10,axisLine:{show:false},axisTick:{show:false},
       axisLabel:{fontSize:10,color:'#9bb0cc',formatter:v=>v.toFixed(dec)},
       splitLine:{lineStyle:{color:'rgba(148,163,184,.10)'}}},
      {type:'value',position:'right',min:rangeR.min,max:rangeR.max,interval:rangeR.interval,
       name:'两融净增 (亿元)',nameGap:10,splitLine:{show:false},
       axisLine:{show:false},axisTick:{show:false},
       axisLabel:{fontSize:10,color:'#9bb0cc',formatter:v=>v}},
    ],
    series: series
  }, true);
}
/* 把数据写进当前 DOM：渲染时重新查节点，不持有 await 之前的引用。
 * 这样无论初始化 60ms 钩子、fillDeferredData 末尾补跑，还是切页回来，
 * 只要拿到数据就能落到当下的节点上，不受 renderViews 重建影响。 */
function paintOverviewFlow(data){
  const view = byId('v-ovCollect'); if(!view || !data) return;
  const weekOf = dim => (data[dim]?.windows||[]).find(w=>w.key==='week');
  const ref = weekOf('huijin') || OV_FLOW_DIMS.map(([d])=>weekOf(d)).find(Boolean);
  const sub = view.querySelector('[data-ov-flow-sub]');
  if(sub) sub.textContent = ref ? `${ref.from} ~ ${ref.to} · ${ref.days} 个交易日` : '—';
  const statsBox = view.querySelector('[data-ov-flow-stats]');
  if(statsBox){
    statsBox.innerHTML = OV_FLOW_DIMS.map(([dim,label])=>{
      const w = weekOf(dim);
      const val = w && w.netDays ? ovSigned2(w.net,'亿元') : '<span class="muted-inline">—</span>';
      return `<div class="ov-kpi" data-ov-flow-kpi="${dim}"><div class="ov-kpi-k">周合计 · ${label}</div><div class="ov-kpi-v">${val}</div></div>`;
    }).join('');
  }
  paintOverviewMargin(data.__margin);
  const chartNode = view.querySelector('[data-ov-flow-chart]');
  if(chartNode) ovRenderFlowChart(chartNode, data);
}
/* 市场成交与两融净增：summary 提供周日均/近20日均/两融周净增与窗口起止。 */
function paintOverviewMargin(margin){
  const view = byId('v-ovCollect'); if(!view) return;
  const s = margin?.summary || null;
  const sub = view.querySelector('[data-ov-margin-sub]');
  if(sub) sub.textContent = (s && s.days) ? `${s.from} ~ ${s.to} · ${s.days} 个交易日` : '—';
  const statsBox = view.querySelector('[data-ov-margin-stats]');
  if(statsBox){
    if(!s || !s.days){
      statsBox.innerHTML = ovMarginSkeleton();
    }else{
      statsBox.innerHTML = `
        <div class="ov-kpi" data-ov-margin-kpi="week_avg"><div class="ov-kpi-k">周日均成交</div><div class="ov-kpi-v">${ovFmt2((s.amount_avg||0)/1e4)}<small>万亿元</small></div></div>
        <div class="ov-kpi" data-ov-margin-kpi="ma20"><div class="ov-kpi-k">近20日均成交</div><div class="ov-kpi-v">${ovFmt2((s.amount_ma20||0)/1e4)}<small>万亿元</small></div></div>
        <div class="ov-kpi" data-ov-margin-kpi="margin_net"><div class="ov-kpi-k">两融周净增（${s.margin_days||0} 日）</div><div class="ov-kpi-v">${ovSigned2(s.margin_net||0,'亿元')}</div></div>`;
    }
  }
  const chartNode = view.querySelector('[data-ov-margin-chart]');
  if(chartNode) ovRenderMarginChart(chartNode, margin);
}
async function loadOverviewFlow(force){
  // 有缓存先落旧值再决定是否刷新；DOM 刚被重建时也能立刻看到数字
  if(State.OV_FLOW_DATA) paintOverviewFlow(State.OV_FLOW_DATA);
  if(!force && State.OV_FLOW_DATA) return;
  if(!force && State.OV_FLOW_PROMISE) return State.OV_FLOW_PROMISE;
  const seq = ++State.OV_FLOW_SEQ;
  State.OV_FLOW_PROMISE = (async()=>{
    try{
      const res = await apiRetry('/api/overview/flow-windows', {}, 3, 15000);
      if(seq !== State.OV_FLOW_SEQ) return;
      State.OV_FLOW_DATA = res.dims || {};
      // 两融与成交和申赎同接口返回，挂在 dims 上随缓存一起回填。
      State.OV_FLOW_DATA.__margin = res.margin || null;
      paintOverviewFlow(State.OV_FLOW_DATA);
    }catch(e){
      if(seq !== State.OV_FLOW_SEQ) return;
      const view = byId('v-ovCollect'); if(!view) return;
      const err = esc(e.message||e);
      const fsBox = view.querySelector('[data-ov-flow-stats]');
      if(fsBox) fsBox.innerHTML = `<div class="hint">资金流卡片加载失败：${err}</div>`;
      const msBox = view.querySelector('[data-ov-margin-stats]');
      if(msBox) msBox.innerHTML = `<div class="hint">市场成交与两融加载失败：${err}</div>`;
      const fsub = view.querySelector('[data-ov-flow-sub]');
      if(fsub) fsub.textContent = '加载失败';
      const msub = view.querySelector('[data-ov-margin-sub]');
      if(msub) msub.textContent = '加载失败';
      ovChartMsg(view.querySelector('[data-ov-flow-chart]'), '加载失败');
      ovChartMsg(view.querySelector('[data-ov-margin-chart]'), '加载失败');
    }finally{
      State.OV_FLOW_PROMISE = null;
    }
  })();
  return State.OV_FLOW_PROMISE;
}
/* ---------- 总览「近一周 · 股指期货净持仓走势 + 主要指数估值」 ----------
 * 走 /api/overview/market-watch 独立聚合，按数据版本缓存，失败不影响上方资金流卡片。 */
const OV_FUT_COLORS = {IF:'#5b9bff', IH:'#22d3ee', IC:'#f5b85c', IM:'#a78bfa'};
const OV_VAL_COLORS = {risk_premium:'#f5b85c', pe:'#5b9bff', pb:'#35c98b', roe:'#a78bfa'};
function ovFutSkeleton(){
  return ['四品种合计净持仓','周变动','净空最大','基差均值（最新）'].map(label=>
    `<div class="ov-kpi"><div class="ov-kpi-k">${label}</div><div class="ov-kpi-v muted-inline">—</div></div>`).join('');
}
function ovValTitle(it){
  const ms = (it.metrics || [it]).filter(Boolean);
  const parts = [];
  ms.forEach(m=>{
    const ws = [];
    [['5y','近5年'],['10y','近10年'],['3y','近3年'],['1y','近1年']].forEach(([w,label])=>{
      const v = m['pct_'+w];
      if(v!=null && Number.isFinite(Number(v))) ws.push(`${label} ${Number(v).toFixed(2)}%`);
    });
    if(ws.length) parts.push(`${m.label || m.metric_label || ''}：${ws.join(' · ')}`);
  });
  return parts.join(' ｜ ');
}
function ovValMetrics(it){
  const ms = (Array.isArray(it.metrics) && it.metrics.length) ? it.metrics : [{
    metric: it.metric, label: it.metric_label, unit: it.unit, value: it.value,
    pct_5y: it.pct_5y, pct_10y: it.pct_10y, pct_3y: it.pct_3y, pct_1y: it.pct_1y,
  }];
  return ms;
}
function ovRenderValTable(val){
  const items = val?.items || [];
  const head = `<div class="ov-val-row ov-val-head"><div>指数</div><div class="num">点位</div><div class="num">最新涨幅</div><div class="num">估值指标</div><div></div></div>`;
  if(!items.length) return head + '<div class="hint" style="padding:24px 0;text-align:center">暂无数据</div>';
  const rows = items.map(it=>{
    const important = !!it.important;
    const ms = ovValMetrics(it);
    const main = ms[0] || {};
    const color = important ? '#8cc0ff' : (OV_VAL_COLORS[main.metric] || '#5b9bff');
    const pct = main.pct_5y;
    const hasPct = pct!=null && Number.isFinite(Number(pct));
    const w = hasPct ? Math.max(0, Math.min(100, Number(pct))) : 0;
    const point = it.point==null ? '—'
      : Number(it.point).toLocaleString('zh-CN',{minimumFractionDigits:2, maximumFractionDigits:2});
    const chg = it.change_pct;
    const hasChg = chg!=null && Number.isFinite(Number(chg));
    const chgTxt = hasChg ? ((Number(chg)>0?'+':'') + Number(chg).toFixed(2) + '%') : '—';
    const chgCls = !hasChg ? '' : (Number(chg)>0 ? 'up' : (Number(chg)<0 ? 'down' : 'flat'));
    const metricHtml = ms.map(m=>{
      const val = m.value==null ? '—' : Number(m.value).toFixed(2);
      const u = m.unit ? `<small>${esc(m.unit)}</small>` : '';
      return `<span class="ov-val-m"><span class="m-label">${esc(m.label || m.metric_label || '')}</span><b>${val}${u}</b></span>`;
    }).join('');
    const title = ovValTitle(it);
    return `<div class="ov-val-row${important ? ' ov-val-important' : ''}" data-ov-val-row="${esc(it.key)}"${title ? ` title="${esc(title)}"` : ''}>
      <div class="ov-val-name">${important ? '<span class="ov-val-star">★</span>' : ''}${esc(it.name)}<span class="code">${esc(it.code)}</span></div>
      <div class="num">${point}</div>
      <div class="num ov-val-chg ${chgCls}" data-ov-val-chg>${chgTxt}</div>
      <div class="ov-val-metric" data-ov-val-metric>${metricHtml}</div>
      <div class="ov-val-pct">
        <div class="ov-val-track"><span class="ov-val-fill" style="width:${w}%;background:${color}"></span>${hasPct?`<span class="ov-val-mark" style="left:${w}%;border-color:${color}"></span>`:''}</div>
        <span class="ov-val-num" style="color:${color}">${hasPct ? Number(pct).toFixed(2)+'%' : '—'}</span>
      </div>
    </div>`;
  }).join('');
  return head + rows;
}
/* 净持仓轴范围：围绕 0 轴留白，全负时上限为 0（与 0 轴参考线贴合）。 */
function ovFutNetRange(vals){
  const nums = vals.filter(v=>v!=null && Number.isFinite(Number(v))).map(Number);
  if(!nums.length) return {min:-1, max:0, interval:0.5};
  const lo = Math.min(0, ...nums), hi = Math.max(0, ...nums);
  const need = Math.max(Math.abs(lo)*1.18, hi*1.18, 1);
  const step = ovNiceStep(need/4);
  const min = lo < 0 ? -Math.ceil((-lo*1.18)/step)*step : 0;
  const max = hi > 0 ? Math.ceil((hi*1.18)/step)*step : 0;
  return {min:Number(min.toFixed(6)), max:Number(max.toFixed(6)), interval:step};
}
function ovBasisRange(vals){
  const nums = vals.filter(v=>v!=null && Number.isFinite(Number(v))).map(Number);
  const hi = nums.length ? Math.max(...nums) : 0;
  const step = ovNiceStep(Math.max(hi*1.15, 1)/4);
  const max = Math.max(step, Math.ceil((hi*1.15)/step)*step);
  return {min:0, max:Number(max.toFixed(6)), interval:step};
}
function ovRenderFutChart(node, fut){
  if(!node) return;
  const dates = fut?.dates || [];
  const vars = fut?.varieties || [];
  if(!dates.length || !vars.length){ ovChartMsg(node, '暂无数据'); return; }
  const axisStyle = {
    axisLine:{lineStyle:{color:'#243a59'}}, axisTick:{show:false},
    axisLabel:{color:'#9bb0cc',fontSize:10},
    splitLine:{lineStyle:{color:'rgba(148,163,184,.10)'}},
  };
  const netRange = ovFutNetRange(vars.flatMap(v=>v.net||[]));
  const basisRange = ovBasisRange(vars.flatMap(v=>v.basis||[]));
  const bars = vars.map(v=>({
    name:`${v.code} 基差`, type:'bar', yAxisIndex:1, barWidth:6, barGap:'25%', z:1,
    itemStyle:{color:OV_FUT_COLORS[v.code]||'#5b9bff', opacity:.26, borderRadius:[2,2,0,0]},
    emphasis:{itemStyle:{opacity:.45}},
    data:v.basis||[],
  }));
  const lines = vars.map((v, idx)=>{
    const color = OV_FUT_COLORS[v.code]||'#5b9bff';
    const net = v.net||[];
    const data = net.map((val, i)=>{
      if(i !== net.length - 1) return val;
      return {value:val, label:{show:val!=null, position:idx<2?'top':'bottom', distance:5,
        color, fontSize:10, fontWeight:700, formatter:val==null?'':Number(val).toFixed(2)}};
    });
    const s = {
      name:v.name, type:'line', yAxisIndex:0, data, symbol:'circle', symbolSize:6,
      lineStyle:{color, width:2}, itemStyle:{color, borderColor:'#0e2038', borderWidth:1.2},
      emphasis:{focus:'series'}, z:6,
    };
    if(idx === 0){
      s.markLine = {silent:true, symbol:['none','none'],
        lineStyle:{color:'rgba(155,176,204,.45)', type:'dashed', width:1},
        label:{show:false}, data:[{yAxis:0}]};
    }
    return s;
  });
  const ins = ovChartInit(node); if(!ins) return;
  ins.setOption({
    animationDuration:500,
    grid:{left:58,right:62,top:46,bottom:28},
    legend:{top:2,left:'center',itemWidth:14,itemHeight:8,itemGap:16,
      textStyle:{fontSize:10}, data:vars.map(v=>v.name)},
    tooltip:{
      trigger:'axis', backgroundColor:'rgba(10,24,43,.96)', borderColor:'#2c486e',
      borderWidth:1, textStyle:{fontSize:11},
      axisPointer:{type:'shadow', shadowStyle:{color:'rgba(91,155,255,.06)'}},
      formatter(ps){
        const i = ps.length ? ps[0].dataIndex : 0;
        const rows = vars.map(v=>{
          const n = (v.net||[])[i], b = (v.basis||[])[i];
          const color = OV_FUT_COLORS[v.code]||'#5b9bff';
          const nc = (n!=null && n>=0) ? '#ff3b30' : '#00d47e';
          const ntxt = n==null ? '—' : `${n>=0?'+':''}${Number(n).toFixed(2)} 万手`;
          const btxt = b==null ? '—' : `${b>=0?'+':''}${Number(b).toFixed(2)} 点`;
          return `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:4px;align-items:baseline">`
            + `<span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${color};margin-right:5px"></span>${esc(v.name)}</span>`
            + `<span><b style="color:${nc}">${ntxt}</b><span style="color:#9bb0cc;margin-left:10px">基差 ${btxt}</span></span></div>`;
        }).join('');
        return `<div style="font-weight:600;margin-bottom:2px">${esc(dates[i]||'')}</div>${rows}`;
      }
    },
    xAxis:Object.assign({}, axisStyle, {type:'category', data:dates.map(d=>d.slice(5)),
      axisLine:{lineStyle:{color:'#243a59'}}}),
    yAxis:[
      Object.assign({}, axisStyle, {type:'value', min:netRange.min, max:netRange.max,
        interval:netRange.interval, name:'净持仓（万手）', nameGap:10,
        axisLabel:{color:'#9bb0cc',fontSize:10,formatter:v=>Number(v).toFixed(1)}}),
      Object.assign({}, axisStyle, {type:'value', min:basisRange.min, max:basisRange.max,
        interval:basisRange.interval, name:'基差（点）', nameGap:10, splitLine:{show:false}}),
    ],
    series:bars.concat(lines),
  }, true);
}
/* ---------- 总览第三行：近一周 10 年期中美国债收益率（左轴中债 / 右轴美债，不显示利差） ---------- */
const OV_BOND_COLORS = {cn:'#5b9bff', us:'#f5b85c'};
function ovBondSkeleton(){
  return ['中国 10 年期国债收益率','美国 10 年期国债收益率','最新中美利差（美 − 中）'].map(label=>
    `<div class="ov-kpi"><div class="ov-kpi-k">${label}</div><div class="ov-kpi-v muted-inline">—</div></div>`).join('');
}
function ovBondNum(v, digits){
  if(v==null || !Number.isFinite(Number(v))) return '—';
  return Number(v).toFixed(digits==null?2:digits);
}
/* 周变动文案里的起止值：最多 3 位小数并去掉尾随 0（1.501 / 1.515 / 4.84 / 5.02）。 */
function ovBondTrim(v){
  if(v==null || !Number.isFinite(Number(v))) return '—';
  return String(Number(Number(v).toFixed(3)));
}
/* 双轴各自围绕数据范围留白并按整齐步长取整，保证两条曲线都能看清自身波动。 */
function ovBondRange(vals){
  const nums = (vals||[]).filter(v=>v!=null && Number.isFinite(Number(v))).map(Number);
  if(!nums.length) return {min:0, max:1, interval:0.25};
  const lo = Math.min(...nums), hi = Math.max(...nums);
  const span = hi - lo;
  const pad = span > 0 ? span*0.28 : Math.max(Math.abs(hi)*0.005, 0.01);
  const step = ovNiceStep((span + pad*2)/3, [1,2,2.5,5,10]);
  const min = Number((Math.floor((lo-pad)/step)*step).toFixed(6));
  const max = Number((Math.ceil((hi+pad)/step)*step).toFixed(6));
  return {min, max, interval:step};
}
function ovBondKpiHtml(s, idx){
  const latest = s.latest==null ? '—' : `${ovBondNum(s.latest)}<small>%</small>`;
  const chg = s.change_bp;
  let cls = 'flat', chgTxt = '周变动 —';
  if(chg!=null && Number.isFinite(Number(chg))){
    cls = chg>0 ? 'up' : chg<0 ? 'down' : 'flat';
    chgTxt = `周变动 ${chg>0?'+':''}${Number(chg).toFixed(1)}bp（${ovBondTrim(s.first)} → ${ovBondTrim(s.latest)}）`;
  }
  return `<div class="ov-kpi" data-ov-bond-kpi="${esc(s.key||idx)}">
    <div class="ov-kpi-k">${esc(s.name||'')}</div>
    <div class="ov-kpi-v">${latest}</div>
    <div class="ov-bond-chg ${cls}">${esc(chgTxt)}</div>
  </div>`;
}
/* 最新中美利差 = 美债 10Y − 中债 10Y（百分点），由卡片两张收益率最新值 / 首日值现算，
   仅用于卡片展示；图形保持双轴两条收益率曲线不变（接口不新增利差字段）。 */
function ovBondSpreadStat(series){
  const byKey = {};
  (series||[]).forEach(s=>{ if(s && s.key) byKey[s.key] = s; });
  const cn = byKey.cn, us = byKey.us;
  if(!cn || !us || cn.latest==null || us.latest==null) return null;
  const num = v => (v==null || v==='' || !Number.isFinite(Number(v))) ? null : Number(v);
  const cnL = num(cn.latest), usL = num(us.latest);
  if(cnL==null || usL==null) return null;
  const latest = usL - cnL;
  let prev = null, chg = null;
  const cnF = num(cn.first), usF = num(us.first);
  if(cnF!=null && usF!=null){
    prev = usF - cnF;
    chg = (latest - prev) * 100;
  }else if(num(cn.change_bp)!=null && num(us.change_bp)!=null){
    chg = num(us.change_bp) - num(cn.change_bp);
  }
  return {latest, prev, chg};
}
function ovBondSpreadKpiHtml(series){
  const st = ovBondSpreadStat(series);
  if(!st){
    return `<div class="ov-kpi" data-ov-bond-kpi="spread"><div class="ov-kpi-k">最新中美利差（美 − 中）</div>`
      + `<div class="ov-kpi-v muted-inline">—</div><div class="ov-bond-chg flat">—</div></div>`;
  }
  const chg = st.chg;
  let cls = 'flat', txt = '最新利差（美 − 中）';
  if(chg!=null && Number.isFinite(chg)){
    cls = chg>0 ? 'up' : chg<0 ? 'down' : 'flat';
    txt = `周变动 ${chg>0?'+':''}${chg.toFixed(1)}bp（${ovBondTrim(st.prev)} → ${ovBondTrim(st.latest)}）`;
  }
  return `<div class="ov-kpi" data-ov-bond-kpi="spread">
    <div class="ov-kpi-k">最新中美利差（美 − 中）</div>
    <div class="ov-kpi-v">${ovBondNum(st.latest)}<small>%</small></div>
    <div class="ov-bond-chg ${cls}">${esc(txt)}</div>
  </div>`;
}
function ovRenderBondChart(node, bonds){
  if(!node) return;
  const dates = bonds?.dates || [];
  const list = bonds?.series || [];
  if(!dates.length || !list.length || !list.some(s=>(s.values||[]).some(v=>v!=null))){
    ovChartMsg(node, '暂无数据'); return;
  }
  const axisStyle = {
    axisLine:{lineStyle:{color:'#243a59'}}, axisTick:{show:false},
    axisLabel:{color:'#9bb0cc',fontSize:10},
    splitLine:{lineStyle:{color:'rgba(148,163,184,.10)'}},
  };
  const series = list.map((s, idx)=>{
    const color = OV_BOND_COLORS[s.key] || (idx===0?'#5b9bff':'#f5b85c');
    const vals = s.values || [];
    // 中债标签朝上、美债标签朝下，避免两者同在各自高位时互相遮挡
    const pos = idx===0 ? 'top' : 'bottom';
    const data = vals.map((v, i)=>{
      if(i !== vals.length - 1) return v;
      return {value:v, label:{show:v!=null, position:pos, distance:5,
        color, fontSize:10, fontWeight:700, backgroundColor:'rgba(7,22,40,.82)',
        padding:[2,4], borderRadius:3,
        formatter: v==null ? '' : `${idx===0?'中':'美'} ${ovBondNum(v)}%`}};
    });
    return {
      name:`${s.name}（${idx===0?'左轴':'右轴'}）`,
      type:'line', yAxisIndex:idx, data, symbol:'circle', symbolSize:6, z:6,
      lineStyle:{color, width:2.2}, itemStyle:{color, borderColor:'#0e2038', borderWidth:1.2},
      emphasis:{focus:'series'},
    };
  });
  const yAxis = list.map((s, idx)=>{
    const range = ovBondRange(s.values||[]);
    const color = OV_BOND_COLORS[s.key] || (idx===0?'#5b9bff':'#f5b85c');
    return Object.assign({}, axisStyle, {
      type:'value', position: idx===0 ? 'left' : 'right',
      min:range.min, max:range.max, interval:range.interval,
      name: idx===0 ? '中债（%）' : '美债（%）', nameGap:12,
      nameTextStyle:{color, fontSize:10, padding:[0,0,0,0]},
      splitLine: idx===0 ? {lineStyle:{color:'rgba(148,163,184,.10)'}} : {show:false},
      axisLabel:{color:'#9bb0cc', fontSize:10, formatter:v=>Number(v).toFixed(2)},
    });
  });
  const ins = ovChartInit(node); if(!ins) return;
  ins.setOption({
    animationDuration:500,
    grid:{left:58,right:62,top:46,bottom:26},
    legend:{top:2,left:'center',itemWidth:16,itemHeight:8,itemGap:20,
      textStyle:{fontSize:10}, data:series.map(x=>x.name)},
    tooltip:{
      trigger:'axis', backgroundColor:'rgba(10,24,43,.96)', borderColor:'#2c486e',
      borderWidth:1, textStyle:{fontSize:11},
      axisPointer:{type:'line', lineStyle:{color:'rgba(91,155,255,.35)'}},
      formatter(ps){
        const i = ps.length ? ps[0].dataIndex : 0;
        const rows = list.map((s, idx)=>{
          const vals = s.values || [];
          const raw = vals[i], prevRaw = i>0 ? vals[i-1] : null;
          const v = raw==null ? null : Number(raw);
          const prev = prevRaw==null ? null : Number(prevRaw);
          const color = OV_BOND_COLORS[s.key] || (idx===0?'#5b9bff':'#f5b85c');
          let chg = '';
          if(v!=null && Number.isFinite(v) && prev!=null && Number.isFinite(prev)){
            const d = (v - prev)*100;
            chg = Math.abs(d) < 0.05 ? ' 较前日 0.0bp' : ` 较前日 ${d>0?'+':''}${d.toFixed(1)}bp`;
          }
          const txt = (v!=null && Number.isFinite(v)) ? ovBondNum(v)+'%' : '—';
          return '<div style="display:flex;justify-content:space-between;gap:18px;margin-top:4px;align-items:baseline">'
            + `<span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${color};margin-right:5px"></span>${esc(s.name)}（${idx===0?'左轴':'右轴'}）</span>`
            + `<span><b style="font-variant-numeric:tabular-nums">${txt}</b>`
            + `<span style="color:#9bb0cc;font-size:10px">${chg}</span></span></div>`;
        }).join('');
        return `<div style="font-weight:600;margin-bottom:2px">${esc(dates[i]||'')}</div>${rows}`;
      }
    },
    xAxis:Object.assign({}, axisStyle, {
      type:'category', data:dates.map(d=>d.slice(5)),
      boundaryGap:false, axisLine:{lineStyle:{color:'#243a59'}}
    }),
    yAxis,
    series,
  }, true);
}
function paintOverviewMarketWatch(data){
  const view = byId('v-ovCollect'); if(!view || !data) return;
  const fut = data.futures || {}, val = data.valuation || {};
  const bonds = data.bonds || {};
  const sum = fut.summary || {};
  const fsub = view.querySelector('[data-ov-fut-sub]');
  if(fsub) fsub.textContent = sum.days
    ? `${sum.from} ~ ${sum.to} · ${sum.days} 个交易日 · 线=净持仓 / 柱=基差` : '—';
  const fstats = view.querySelector('[data-ov-fut-stats]');
  if(fstats){
    if(!sum.days){
      fstats.innerHTML = ovFutSkeleton();
    }else{
      const firstLabel = String(sum.from||'').slice(5);
      const ms = sum.max_short || {};
      const msVal = ms.value==null ? '<span class="muted-inline">—</span>' : ovSigned2(ms.value,'万手');
      fstats.innerHTML =
        `<div class="ov-kpi" data-ov-fut-kpi="total_net"><div class="ov-kpi-k">四品种合计净持仓</div><div class="ov-kpi-v">${ovSigned2(sum.total_net,'万手')}</div></div>`
        + `<div class="ov-kpi" data-ov-fut-kpi="week_change"><div class="ov-kpi-k">周变动（较 ${esc(firstLabel)}）</div><div class="ov-kpi-v">${ovSigned2(sum.week_change,'万手')}</div></div>`
        + `<div class="ov-kpi" data-ov-fut-kpi="max_short"><div class="ov-kpi-k">净空最大 · ${esc(ms.code||'—')}</div><div class="ov-kpi-v">${msVal}</div></div>`
        + `<div class="ov-kpi" data-ov-fut-kpi="basis_avg"><div class="ov-kpi-k">基差均值（最新）</div><div class="ov-kpi-v">${ovFmt2(sum.basis_avg||0)}<small>点</small></div></div>`;
    }
  }
  const vsub = view.querySelector('[data-ov-val-sub]');
  if(vsub) vsub.textContent = val.as_of
    ? `${val.as_of} · PE(TTM) / PB / ROE / 风险溢价率 · 百分位为近 5 年` : '—';
  const vtable = view.querySelector('[data-ov-val-table]');
  if(vtable) vtable.innerHTML = ovRenderValTable(val);
  const bsub = view.querySelector('[data-ov-bond-sub]');
  if(bsub) bsub.textContent = bonds.days
    ? `${bonds.from} ~ ${bonds.to} · ${bonds.days} 个交易日 · 左轴=中债 / 右轴=美债（%）` : '—';
  const bstats = view.querySelector('[data-ov-bond-stats]');
  if(bstats){
    const series = bonds.series || [];
    bstats.innerHTML = (bonds.days && series.length)
      ? series.map(ovBondKpiHtml).join('') + ovBondSpreadKpiHtml(series) : ovBondSkeleton();
  }
  const fnode = view.querySelector('[data-ov-fut-chart]');
  if(fnode) ovRenderFutChart(fnode, fut);
  const bnode = view.querySelector('[data-ov-bond-chart]');
  if(bnode) ovRenderBondChart(bnode, bonds);
}
async function loadOverviewMarketWatch(force){
  if(State.OV_MW_DATA) paintOverviewMarketWatch(State.OV_MW_DATA);
  if(!force && State.OV_MW_DATA) return;
  if(!force && State.OV_MW_PROMISE) return State.OV_MW_PROMISE;
  const seq = ++State.OV_MW_SEQ;
  State.OV_MW_PROMISE = (async()=>{
    try{
      const res = await apiRetry('/api/overview/market-watch', {}, 3, 15000);
      if(seq !== State.OV_MW_SEQ) return;
      State.OV_MW_DATA = res || {};
      paintOverviewMarketWatch(State.OV_MW_DATA);
    }catch(e){
      if(seq !== State.OV_MW_SEQ) return;
      const view = byId('v-ovCollect'); if(!view) return;
      const err = esc(e.message||e);
      const fstats = view.querySelector('[data-ov-fut-stats]');
      if(fstats) fstats.innerHTML = `<div class="hint">股指期货净持仓加载失败：${err}</div>`;
      const vtable = view.querySelector('[data-ov-val-table]');
      if(vtable) vtable.innerHTML = `<div class="hint" style="padding:24px 0;text-align:center">主要指数估值加载失败：${err}</div>`;
      const fsub = view.querySelector('[data-ov-fut-sub]'); if(fsub) fsub.textContent = '加载失败';
      const vsub = view.querySelector('[data-ov-val-sub]'); if(vsub) vsub.textContent = '加载失败';
      const bstats = view.querySelector('[data-ov-bond-stats]');
      if(bstats) bstats.innerHTML = `<div class="hint">国债收益率加载失败：${err}</div>`;
      const bsub = view.querySelector('[data-ov-bond-sub]'); if(bsub) bsub.textContent = '加载失败';
      ovChartMsg(view.querySelector('[data-ov-fut-chart]'), '加载失败');
      ovChartMsg(view.querySelector('[data-ov-bond-chart]'), '加载失败');
    }finally{
      if(seq === State.OV_MW_SEQ) State.OV_MW_PROMISE = null;
    }
  })();
  return State.OV_MW_PROMISE;
}
function ovTodayCards(){
  const cats=State.OV_SUMMARY?.categories||[];
  if(!cats.length) return '<p class="hint">汇总数据加载中…</p>';
  const icons={macro:'chart-area',etf:'coins',index:'chart-dots',trade:'scale'};
  return statRow(...cats.map(c=>`<div class="col-sm-6 col-lg-3"><div class="stat-card">
    <div class="ic ic-blue"><i class="ti ti-${icons[c.key]||'database'}"></i></div>
    <div class="val">${fmt(c.actual)}<small style="font-size:13px;color:#8fa6c4"> / ${fmt(c.expected)}</small></div>
    <div class="lbl">${esc(c.name)}当日采集</div>${ovProgress(c)}
    <div class="hint" style="margin-top:4px">细分 ${c.sub_done||0}/${c.sub_total||0} 口径完成 · 存量 ${fmt(c.rows)} 行</div>
  </div></div>`));
}
function ovDailyTable(){
  const rows=State.OV_SUMMARY?.daily||[], cats=State.OV_SUMMARY?.categories||[];
  if(!rows.length) return '<p class="hint">暂无采集统计</p>';
  const head=['日期'].concat(cats.map(c=>c.name),['合计','细分']);
  const body=rows.map(d=>{
    let totalA=0,totalE=0;
    const cells=cats.map(c=>{
      const x=(d.categories||{})[c.key]||{}, a=x.actual||0, e=x.expected||0;
      totalA+=a; totalE+=e;
      return `<td class="num"><span class="tag ${e&&a>=e?'success':'failed'}">${a}/${e}</span></td>`;
    }).join('');
    return `<tr class="ov-daily-row" data-ov-date="${esc(d.date)}"><td>${esc(d.date)}</td>${cells}`
      + `<td class="num"><b>${totalA}/${totalE}</b></td>`
      + `<td><button type="button" class="btn btn-sm ov-daily-toggle" data-date="${esc(d.date)}">展开</button></td></tr>`
      + `<tr class="ov-daily-detail-row" data-ov-detail="${esc(d.date)}" hidden><td colspan="${head.length}"></td></tr>`;
  }).join('');
  return `<div class="table-wrap"><table><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function ovDailyDetailHtml(date){
  const d=(State.OV_SUMMARY?.daily||[]).find(x=>x.date===date); if(!d) return '';
  return (State.OV_SUMMARY?.categories||[]).map(c=>{
    const subs=((d.categories||{})[c.key]||{}).subs||[];
    return `<div class="ov-detail-group"><h4>${esc(c.name)}</h4><div class="table-wrap"><table><thead><tr><th>细分口径</th><th>实际</th><th>预期</th><th>完成度</th></tr></thead><tbody>${subs.map(s=>{
      const pct=s.expected?Math.min(100,Math.round((s.actual||0)/s.expected*100)):0;
      return `<tr><td>${esc(s.name)}</td><td class="num">${s.actual||0}</td><td class="num">${s.expected||0}</td><td class="num"><div class="ov-pbar"><i class="${pct>=100?'ok':pct>=60?'warn':'bad'}" style="width:${pct}%"></i></div></td></tr>`;
    }).join('')}</tbody></table></div></div>`;
  }).join('');
}
async function loadDerived(month){
  try {
    month = month || '';
    const res = await api('/api/derived' + (month ? '?month='+encodeURIComponent(month) : ''));
    State.DERIVED_MONTH = res.month || '';
    // 请求月份无数据时接口会回落到最近有数据的月份，同步输入框避免显示与实际数据不一致
    if(State.DERIVED_MONTH){
      ['data-derived-view-month','data-derived-recalc-month'].forEach(attr=>{
        const el = document.querySelector(`.view.active [${attr}]`);
        if(el && el.value !== State.DERIVED_MONTH) el.value = State.DERIVED_MONTH;
      });
    }
    State.DERIVED_ROWS = res.rows || [];
    State.US_MACRO_ROWS = res.us_rows || [];
    const box = $('.view.active [data-derived-body]');
    if(box){
      const groups = {};
      // 美国宏观观测（东财口径）与 14 项中国派生指标同卡片展示，分组名区分
      State.DERIVED_ROWS.concat(State.US_MACRO_ROWS).forEach(r=>{ (groups[r.grp||'其他'] ||= []).push(r); });
      box.innerHTML = Object.entries(groups).map(([title,items])=>`<div class="ind-group"><h4>${esc(title)}</h4><div class="indicator-card-grid">${items.map(x=>`<div class="indicator-card">
        <div class="ic-top"><span class="code">${esc(x.code)}</span><span class="mini_tag">${esc(x.unit||'')}</span></div>
        <div class="ic-name">${esc(x.name)}</div>
        <div class="ic-value">${esc(x.value==null?'—':x.value)} <small>${esc(x.unit||'')}</small></div>
        <div class="ic-formula" title="${esc(x.formula||'')}">${esc(x.formula||'口径未提供')}</div>
        <div class="ic-source">${esc(x.source||'')} · ${esc(x.date||month)}</div>
      </div>`).join('')}</div></div>`).join('') || '<p class="hint">该月暂无宏观指标数据</p>';
      box.dataset.filled='1';
    }
    const formulaBox = $('.view.active [data-derived-formulas]');
    if(formulaBox){
      const seen = new Map();
      State.DERIVED_ROWS.forEach(r=>{ if(r.code && !seen.has(r.code)) seen.set(r.code, r); });
      formulaBox.innerHTML = seen.size
        ? `<div class="formula-grid">${Array.from(seen.values()).map(x=>`<div class="formula-item"><b>${esc(x.name)}</b><span>${esc(x.formula||'口径未提供')}</span></div>`).join('')}</div>`
        : '<p class="hint">当前月份暂无口径说明，可切换月份查看。</p>';
    }
  } catch(e){ console.warn('loadDerived', e); }
}
const ETF_CALC_DIMS = [['huijin','汇金'],['broad','宽基']];
// 宽基「指数类型」条件筛选：默认全部，按 ETF 标签二次过滤宽基成分后重新汇总
const ETF_CALC_INDEX_TYPES = [['all','全部'],['上证50','上证50'],['沪深300','沪深300'],
  ['中证500','中证500'],['中证1000','中证1000'],['科创50','科创50'],['创业板','创业板']];
function etfCalcIndexType(){
  const v = State.etfCalcIndexType || 'all';
  return ETF_CALC_INDEX_TYPES.some(x=>x[0]===v) ? v : 'all';
}
function etfCalcScopeLabel(kind, indexType){
  if(kind!=='broad') return '汇金';
  const t = indexType || 'all';
  return t==='all' ? '宽基' : (ETF_CALC_INDEX_TYPES.find(x=>x[0]===t)?.[1] || t);
}
const ETF_CALC_DETAIL_CFG = {
  huijin:{row:'etf-huijin-calc-row', detail:'etf-huijin-calc-detail-row', toggle:'etf-huijin-calc-toggle',
          close:'etf-huijin-detail-close', prev:'etf-huijin-detail-prev', next:'etf-huijin-detail-next', dim:'huijin', label:'汇金'},
  broad:{row:'etf-broad-calc-row', detail:'etf-broad-calc-detail-row', toggle:'etf-broad-calc-toggle',
         close:'etf-broad-detail-close', prev:'etf-broad-detail-prev', next:'etf-broad-detail-next', dim:'broad', label:'宽基'},
};
function syncEtfCalcDimTabs(view){
  const root = view || activeView() || document;
  $$('[data-calc-dim]',root).forEach(b=>b.classList.toggle('active', b.dataset.calcDim===State.etfCalcDim));
  $$('[data-calc-pane]',root).forEach(p=>{ p.hidden = p.dataset.calcPane !== State.etfCalcDim; });
  const typeSel = root.querySelector('[data-calc-index-type]');
  if(typeSel) typeSel.value = etfCalcIndexType();
}
function etfCalcParams(view){
  const months = readQuickMonths(view, 12);
  const range = chartRange(view);
  return {months:String(months), start:range.start, end:range.end};
}

/* ---------------- 汇金 / 黄金 / 宽基 资金流四窗口卡片 ----------------
 * 顶部四张卡片：近半年 / 近一个月 / 近一周 / 最近一个交易日，
 * 每张给出「申赎净流入」与「份额变化」，并标注实际起止日期；口径署名（如「汇金合计」）在头部右侧。
 *
 * 三个维度共用同一套卡片与口径，只有标的集合与署名不同；切换维度时按 dim 分别取数并缓存。
 *
 * 口径说明（与明细表、看板图完全一致，避免同一页面出现两套数字）：
 *  - 份额变化 = 当日份额 − 上一交易日份额，来自后端「份额变化(亿份)」列；
 *  - 申赎净流入 = 份额变化 × 当日单位净值，来自后端「净流入(亿元)」列；
 *  - 区间值 = 区间内各交易日逐日累加（即 backend 的 cum_share / cum_net 末值）。
 *
 * 窗口按「自然日历回推」：以最新交易日为终点往前 6 个月 / 1 个月 / 7 天。
 * 注意 end 当天是包含的，故回推天数用 6 天（一周）与自然月偏移一致地处理。
 */
const ETF_FLOW_WINDOWS = [
  // 从左到右按时间由近及远排列，第一张即最近一个交易日
  {key:'day',       label:'最近一个交易日', months:0, days:0, icon:'calendar-event'},
  {key:'week',      label:'近一周',   months:0, days:6,  icon:'calendar-week'},
  {key:'month',     label:'近一个月', months:1, days:0,  icon:'calendar-month'},
  {key:'half_year', label:'近半年',   months:6, days:0,  icon:'calendar-stats'},
];
const ETF_FLOW_LABELS = {huijin:'汇金', gold:'黄金', broad:'宽基'};

/* 卡片内部布局：头部（图标 + 窗口名 + 口径徽标）→ 两行指标 → 底部（日期 + 交易日数）
 * 两个指标改为上下分行、标签靠左数值右对齐，卡片内不再有任何竖线（中部贯通线、
 * 底部交易日分隔线、左侧蓝色竖条全部去掉），避免深色卡面上出现突兀的「一条杠」。
 * 「XX合计」作为整组卡片的统一口径放在头部右侧一次，交易日数随日期落在底部右下角。 */
function etfFlowCardsSkeleton(label){
  const scope = `${label||'汇金'}合计`;
  return ETF_FLOW_WINDOWS.map(w=>`<div class="flow-card">
      <div class="fc-head"><span class="fc-ic"><i class="ti ti-${w.icon}"></i></span>
        <span class="fc-name">${w.label}</span><span class="fc-scope">${scope}</span></div>
      <div class="fc-body">
        <div class="fc-row"><span class="fc-k">申赎净流入</span><span class="fc-v muted-inline">—</span></div>
        <div class="fc-row"><span class="fc-k">份额变化</span><span class="fc-v muted-inline">—</span></div>
      </div>
      <div class="fc-foot"><i class="ti ti-calendar"></i><span class="fc-period">计算中…</span>
        <span class="fc-days">…</span></div>
    </div>`).join('');
}

/* 窗口汇总由后端 /api/dashboard/etf-flow 直接给出（day/week/month/half_year），
 * 前端不再持有逐日明细，也不再本地累加，避免每次拉 435KB 全量 JSON。 */
function etfFlowCardsHtml(windows, label){
  const scope = `${label||'汇金'}合计`;
  return windows.map(raw=>{
    // 后端只回汇总字段（key/from/to/net/change/days…），label 与 icon 在前端窗口定义里，
    // 按 key 合并一份，保持卡片标题与图标不丢。
    const spec = ETF_FLOW_WINDOWS.find(x=>x.key===raw.key) || {};
    const w = {...spec, ...raw};
    const netNull = w.netDays === 0;
    const span = w.from === w.to ? w.from : `${w.from} ~ ${w.to}`;
    const netHtml = netNull
      ? '<span class="muted-inline" style="font-size:13px">无有效净值</span>'
      : signed(w.net, '亿元');
    // 份额变化为 0 时仍按中性灰显示，避免 0 被红色误读成上涨
    const zero = Math.abs(Number(w.change||0)) < 1e-9;
    const changeHtml = zero ? `<span class="muted-inline">${fmtNum(0)} <small>亿份</small></span>`
                            : signed(w.change, '亿份');
    return `<div class="flow-card" data-flow-window="${w.key}">
      <div class="fc-head"><span class="fc-ic"><i class="ti ti-${w.icon}"></i></span>
        <span class="fc-name">${w.label}</span><span class="fc-scope">${scope}</span></div>
      <div class="fc-body">
        <div class="fc-row"><span class="fc-k">申赎净流入</span><span class="fc-v">${netHtml}</span></div>
        <div class="fc-row"><span class="fc-k">份额变化</span><span class="fc-v">${changeHtml}</span></div>
      </div>
      <div class="fc-foot"><i class="ti ti-calendar"></i><span class="fc-period">${esc(span)}</span>
        <span class="fc-days">${w.days} 个交易日</span></div>
    </div>`;
  }).join('');
}

/* 四窗口卡片取数：走后端聚合接口，只拿「半年/月/周/日」四个窗口的汇总。
 * 原先拉 etf-daily?months=0 全量逐日（约 2400 行 / 435KB）再本地聚合，单次几秒、
 * 切维度还要重拉一遍；现在响应约 2KB，聚合在服务端一次完成。
 * 仍保留 2 分钟内存缓存，切维度或切回页面不重复请求；「刷新图表」时整体清空。 */
const ETF_FLOW_TTL = 120000;
const _flowInflight = new Map();
async function etfFlowData(dim, force){
  const now = Date.now();
  const hit = State.ETF_FLOW_CACHE.get(dim);
  if(!force && hit && now - hit.at < ETF_FLOW_TTL) return hit.data;
  if(!force && _flowInflight.has(dim)) return _flowInflight.get(dim);
  const task = (async ()=>{
    try{
      const qs = new URLSearchParams({months:'6', dim});
      const res = await apiRetry('/api/dashboard/etf-flow?'+qs.toString(), {}, 3, 15000);
      const data = (res.dims||{})[dim] || {windows:[], latest:''};
      State.ETF_FLOW_CACHE.set(dim, {at:Date.now(), data});
      return data;
    } finally { _flowInflight.delete(dim); }
  })();
  _flowInflight.set(dim, task);
  return task;
}
async function loadEtfFlowCards(box, force){
  if(!box || box.hidden) return;
  // 维度在此刻快照：await 期间用户可能切维度，回调里不能再读 etfDim
  const dim = State.etfDim in ETF_FLOW_LABELS ? State.etfDim : 'huijin';
  const label = ETF_FLOW_LABELS[dim];
  const seq = ++State.ETF_FLOW_SEQ;
  // 维度变了就换骨架与署名（四张卡的窗口名不变，只有口径徽标与单位口径跟着维度）
  if(box.dataset.dim !== dim){
    box.dataset.dim = dim;
    box.dataset.sig = '';
    box.innerHTML = etfFlowCardsSkeleton(label);
  }else if(!box.children.length){
    box.innerHTML = etfFlowCardsSkeleton(label);
  }
  try{
    const data = await etfFlowData(dim, force);
    if(seq !== State.ETF_FLOW_SEQ || !box.isConnected || box.hidden) return;
    const windows = data.windows||[], latest = data.latest||'';
    if(!windows.length){
      box.innerHTML = `<div class="hint">暂无${label}每日数据</div>`;
      return;
    }
    // 内容签名带维度：日/周/月切换会重新走 renderDash，数据没变就不重绘，避免闪烁
    const sig = dim + '|' + latest + '|' + windows.map(w=>
      `${w.key}:${w.days}:${(Number(w.net)||0).toFixed(4)}:${(Number(w.change)||0).toFixed(4)}`).join(',');
    if(box.dataset.sig === sig) return;
    box.dataset.sig = sig;
    box.innerHTML = etfFlowCardsHtml(windows, label);
  }catch(e){
    if(seq !== State.ETF_FLOW_SEQ) return;
    if(box.isConnected) box.innerHTML = `<div class="hint">${label}资金流卡片加载失败：${esc(e.message||e)}</div>`;
  }
}
/* 汇金 / 黄金 / 宽基三个维度都展示，各自按 dim 取数；切换时旧请求由序号作废 */
function syncEtfFlowCards(view, force){
  const box = (view||activeView())?.querySelector('[data-etf-flow-cards]');
  if(!box) return;
  box.hidden = false;
  loadEtfFlowCards(box, force);
}

function etfCalcSummaryCfg(kind, indexType){
  const c = ETF_CALC_DETAIL_CFG[kind], label = etfCalcScopeLabel(kind, indexType);
  const cols = ['交易日', `${label}总份额(亿份)`, `${label}总规模(亿元)`, '份额变化(亿份)',
                '申赎净流入(亿元)', '累计份额变化(亿份)', '累计申赎净流入(亿元)'];
  if(kind==='huijin') cols.push('累计规模变化(亿元)');
  cols.push('ETF数','当日明细');
  const netCell = r => r.net==null?'<span class="muted-inline">折算日</span>':signed(r.net,'');
  const row = r => `<tr class="${c.row}" data-date="${esc(r.date)}"><td>${esc(r.date)}</td>`
    + `<td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num">${fmtNum(r.cap)}</td>`
    + `<td class="num">${signed(r.change??0,'')}</td><td class="num">${netCell(r)}</td>`
    + `<td class="num">${signed(r.cum_share??0,'')}</td><td class="num">${signed(r.cum_net??0,'')}</td>`
    + (kind==='huijin'?`<td class="num">${signed(r.cum_cap??0,'')}</td>`:'')
    + `<td class="num">${r.count}</td>`
    + `<td><button type="button" class="btn btn-sm ${c.toggle}" data-date="${esc(r.date)}">展开</button></td></tr>`
    + `<tr class="${c.detail}" data-calc-detail-date="${esc(r.date)}" data-${kind}-detail-date="${esc(r.date)}" hidden><td colspan="${cols.length}"></td></tr>`;
  return {cols,row};
}
/* 汇金「每日总份额」表格口径：数据处理页（分页）与看板卡片（全量）共用一套列/行模板，
 * 避免两处文案漂移。calcMode=数据处理页勾选了规模/净流入列。 */
function etfSharesTableCfg(calcMode){
  if(calcMode){
    return {cols:['交易日期','汇金总份额(亿份)','汇金总规模(亿元)','较上日变化(亿份)','累计份额变化(亿份)','累计申赎净流入(亿元)','ETF数','当日明细'],
      row:r=>`<tr class="etf-shares-row" data-date="${esc(r.date)}"><td>${esc(r.date)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num">${fmtNum(r.cap)}</td><td class="num">${r.change==null?'—':signed(r.change,'')}</td><td class="num">${signed(r._cum??0,'')}</td><td class="num">${signed(r.cum_net??0,'')}</td><td class="num">${r.count}</td><td><button type="button" class="btn btn-sm etf-shares-toggle" data-date="${esc(r.date)}">展开</button></td></tr><tr class="etf-shares-detail-row" data-detail-date="${esc(r.date)}" hidden><td colspan="8"></td></tr>`};
  }
  return {cols:['交易日期','汇金总份额(亿份)','较上日变化(亿份)','累计份额变化(亿份)','ETF数','当日明细'],
    row:r=>`<tr class="etf-shares-row" data-date="${esc(r.date)}"><td>${esc(r.date)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num"><span class="${(r.change||0)>=0?'up':'down'}">${r.change==null?'—':((r.change>=0?'+':'')+fmtNum(r.change))}</span></td><td class="num"><span class="${r._cum>=0?'up':'down'}">${r._cum>=0?'+':''}${fmtNum(r._cum)}</span></td><td class="num">${r.count}</td><td><button type="button" class="btn btn-sm etf-shares-toggle" data-date="${esc(r.date)}">展开</button></td></tr><tr class="etf-shares-detail-row" data-detail-date="${esc(r.date)}" hidden><td colspan="6"></td></tr>`};
}
function etfSharesTableHtml(rows, calcMode){
  const cfg = etfSharesTableCfg(calcMode);
  return rows.length
    ? `<div class="table-wrap"><table><thead><tr>${cfg.cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.map(cfg.row).join('')}</tbody></table></div>`
    : '<p class="hint">当前范围暂无数据</p>';
}
function renderEtfCalcTable(kind){
  const st = State.ETF_CALC_TABLES[kind];
  const box = $(kind==='huijin' ? '[data-etfcalc-huijin-body]'
              : kind==='broad' ? '[data-etfcalc-broad-body]'
              : '[data-etfcalc-shares-body]');
  const pagerBox = $(`[data-etfcalc-pager="${kind}"]`);
  if(!st || !box) return;
  const pg = paginate(st.rows, st.page, st.size);
  st.total = pg.total;
  st.pages = pg.pages;
  st.page = pg.page;
  const slice = pg.slice;
  let cfg;
  if(kind==='huijin' || kind==='broad'){
    cfg = etfCalcSummaryCfg(kind, st.rangeParams?.index_type || 'all');
  }else{
    cfg = etfSharesTableCfg(!!st.calcMode);
  }
  box.innerHTML = slice.length
    ? `<div class="table-wrap"><table><thead><tr>${cfg.cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${slice.map(cfg.row).join('')}</tbody></table></div>`
    : '<p class="hint">当前范围暂无数据</p>';
  if(pagerBox) pagerBox.innerHTML = pagerBar(st.total, st.page, st.pages, 'calc:'+kind, st.size);
  if(kind==='shares'){
    box.querySelectorAll('.etf-shares-toggle').forEach(b=>b.addEventListener('click',()=>etfToggleSharesDayDetail(b.dataset.date, box, st.rangeParams)));
  }
  if(kind==='huijin' || kind==='broad'){
    const c = ETF_CALC_DETAIL_CFG[kind];
    box.querySelectorAll('.'+c.toggle).forEach(b=>b.addEventListener('click',()=>etfToggleCalcDayDetail(b.dataset.date, box, st.rangeParams, kind)));
  }
}
async function loadEtfCalc(){
  const seq = ++State.ETF_CALC_SEQ;
  const view = activeView();
  if(!view || State.curView!=='etfcalc') return;
  syncEtfCalcDimTabs(view);
  const p = etfCalcParams(view);
  const kind = State.etfCalcDim;
  const indexType = kind==='broad' ? etfCalcIndexType() : 'all';
  const rangeParams = {months:p.months, dim:kind};
  if(kind==='broad' && indexType!=='all') rangeParams.index_type = indexType;
  if(p.start) rangeParams.start = p.start;
  if(p.end) rangeParams.end = p.end;
  const label = etfCalcScopeLabel(kind, indexType);
  const tableSel = kind==='broad' ? '[data-etfcalc-broad-body]' : '[data-etfcalc-huijin-body]';
  const tableBox = view.querySelector(tableSel);
  if(!tableBox) return;
  tableBox.innerHTML = '<div class="hint">加载中…</div>';
  try{
    const qs = new URLSearchParams({...rangeParams, view:'total'});
    const res = await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq!==State.ETF_CALC_SEQ || State.curView!=='etfcalc') return;
    const cur = activeView() || view;
    const sumBox = cur.querySelector(kind==='broad'?'[data-etfcalc-broad-summary]':'[data-etfcalc-summary]');
    const count = cur.querySelector('[data-etfcalc-count]');
    const rows = res.rows||[], t = res.total||{};
    if(count) count.textContent = `共 ${fmtNum(rows.length)} 个交易日 · ${res.range||''}`;
    const etfCount = kind==='broad' ? ` · 共 ${fmtNum(rows[0]?.count||0)} 只 ETF` : '';
    if(sumBox) sumBox.innerHTML = `${label}合计最新总份额 <b>${fmtNum(t.shares)}</b> 亿份 · 总规模 <b>${fmtNum(t.cap)}</b> 亿元 · 区间累计份额变化 ${signed(t.cum_share??0,'亿份')} · 累计申赎净流入 ${signed(t.cum_net??0,'亿元')}${kind==='huijin'?` · 累计规模变化 ${signed(t.cum_cap??0,'亿元')}`:''}${etfCount}`;
    Object.assign(State.ETF_CALC_TABLES[kind],{rows,page:1,total:rows.length,rangeParams});
    State.ETF_CALC_DETAIL[kind].clear();
    renderEtfCalcTable(kind);
  }catch(e){
    const box = activeView()?.querySelector(tableSel) || tableBox;
    box.innerHTML = `<div class="hint">${label}汇总加载失败：${esc(e.message||e)}</div>`;
  }
}
function downloadEtfCalcCsv(){
  const view = activeView() || byId('v-etfcalc'); if(!view) return;
  const p = etfCalcParams(view), kind = State.etfCalcDim;
  const indexType = kind==='broad' ? etfCalcIndexType() : 'all';
  const qs = new URLSearchParams({dim:kind, months:p.months});
  if(kind==='broad' && indexType!=='all') qs.set('index_type', indexType);
  if(p.start) qs.set('start',p.start);
  if(p.end) qs.set('end',p.end);
  const sharecode = new URLSearchParams(location.search).get('sharecode');
  if(sharecode) qs.set('sharecode',sharecode);
  const label = etfCalcScopeLabel(kind, indexType);
  fetch('/api/export/etfcalc?'+qs.toString(), {cache:'no-store'})
    .then(r=>{
      if(!r.ok) throw new Error(`HTTP ${r.status}`);
      const m = (r.headers.get('Content-Disposition')||'').match(/filename="([^"]+)"/);
      return r.blob().then(blob=>({blob,name:m?m[1]:`etfcalc_${kind}.csv`}));
    })
    .then(({blob,name})=>{
      const u = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = u; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(()=>URL.revokeObjectURL(u), 1000);
      toast(`已按当前时间区间导出${label} CSV`,'ok');
    })
    .catch(e=>toast('导出失败：'+e.message,'err'));
}
async function loadFinancingPreview(opts={}){
  const st = State.PREVIEW_STATE.financing;
  const table = opts.table!==undefined ? (opts.table||'market_total') : (st.table||'market_total');
  const page = opts.page!==undefined ? opts.page : (st.page||1);
  const size = opts.page_size!==undefined ? opts.page_size : (st.size||25);
  const startYear = opts.start_year!==undefined ? opts.start_year : (st.startYear||'');
  const endYear = opts.end_year!==undefined ? opts.end_year : (st.endYear||'');
  const params = new URLSearchParams({table:String(table), page:String(page||1), page_size:String(size||25)});
  if(startYear) params.set('start_year', startYear);
  if(endYear) params.set('end_year', endYear);
  const res = await api('/api/data/financing?' + params.toString());
  Object.assign(st, {
    table: res.table||table,
    tables: res.tables||[],
    title: res.title||'',
    columns: res.columns||[],
    rows: res.rows||[],
    total: res.total??0,
    pages: res.pages||1,
    page: res.page||1,
    size: res.page_size||size||25,
    years: res.years||[],
    startYear: res.start_year||'',
    endYear: res.end_year||'',
  });
  return res;
}
async function loadPreview(kind, opts={}){
  if(kind==='financing'){
    try { return await loadFinancingPreview(opts); }
    catch(e){ console.warn('loadPreview financing', e); toast('融资回报加载失败：'+e.message,'err'); }
    return;
  }
  try {
    if(kind==='files'){
      const res = await api('/api/files');
      const fileRows = (res.files||[]).map(f=>[f.name, f.size, f.mtime, `<a class="link" href="/api/download?name=${encodeURIComponent(f.name)}">下载</a>`]);
      State.DATA_TABS.files = [['文件名','大小(KB)','修改时间','操作'], fileRows];
      Object.assign(State.PREVIEW_STATE.files,{page:1,pages:1,total:fileRows.length,page_size:fileRows.length||25});
      return;
    }
    // 视图切换走的是无参调用：沿用上次的表名/区间/排序，
    // 否则切走再回来会被重置成默认表（日交易尤其明显：明明在看两融，回来变交易所概况）
    if(opts.page===undefined && opts.code===undefined){
      const prev = State.PREVIEW_STATE[kind] || {};
      opts = {...opts, page:prev.page||1, page_size:prev.size||25,
              code:prev.code, start:prev.start, end:prev.end, order:prev.order,
              variety:prev.variety||''};
    }
    const table = String(opts.code||'exchange').toLowerCase();
    if(kind==='tradepct'){
      // 权益溢价百分位（交易计算页）：独立分页接口，长表格式（一行 = 交易日 × 指标），6 窗口 + 样本数 tooltip
      const pctParams = new URLSearchParams({page:String(opts.page||1), page_size:String(opts.page_size||25),
                                             order: opts.order || 'desc'});
      if(opts.start) pctParams.set('start', opts.start);
      if(opts.end) pctParams.set('end', opts.end);
      if(opts.variety) pctParams.set('series', opts.variety);
      const pr = await api('/api/data/premium-percentile?' + pctParams.toString());
      if(State.PREVIEW_STATE[kind]) Object.assign(State.PREVIEW_STATE[kind],{
        page:pr.page||1, pages:pr.pages||1, total:pr.total||0,
        page_size:pr.page_size||State.PREVIEW_STATE[kind].size,
        code:'premium_percentile', start:opts.start||'', end:opts.end||'',
        order:opts.order||State.PREVIEW_STATE[kind].order, variety:opts.variety||'',
      });
      const wins = pr.windows || [];
      const cols = pr.columns || ['交易日期','指标','当日值',
        '近半年','近1年','近3年','近5年','近10年','全部'];
      const picked = (pr.rows||[]).map(r=>{
        const unit = r.unit === '倍' ? ' 倍' : (r.unit || '%');
        const out = [esc(r.trade_date), esc(r.series_name||r.series_code),
          r.value==null ? '—' : fmtNum(r.value)+unit];
        wins.forEach(w=>out.push(premiumPctCell(r[w.pct_col], r[w.n_col])));
        return out;
      });
      State.DATA_TABS[kind] = [cols, picked];
      return pr;
    }
    const params = new URLSearchParams({page:String(opts.page||1), page_size:String(opts.page_size||25)});
    if(opts.code) params.set('code', opts.code);
    if(opts.start) params.set('start', opts.start);
    if(opts.end) params.set('end', opts.end);
    if(opts.order) params.set('order', opts.order);
    if(opts.variety) params.set('variety', opts.variety);
    const res = await api(`/api/data/${kind}?` + params.toString());
    if(State.PREVIEW_STATE[kind]) Object.assign(State.PREVIEW_STATE[kind],{
      page:res.page||1, pages:res.pages||1, total:res.total||0, page_size:res.page_size||State.PREVIEW_STATE[kind].size,
      code:opts.code||'', start:opts.start||'', end:opts.end||'', order:opts.order||State.PREVIEW_STATE[kind].order,
      variety:opts.variety||'',
    });
    const colsMap = {
      macro:['日期','指标代码','指标名称','数值','单位','数据源','采集时间'],
      etf:['交易日期','基金代码','基金简称','份额(亿份)','单位净值(元)','净流入(亿元)','采集时间'],
      index:['交易日期','指数代码','指数名称','开盘价','最高价','最低价','收盘价','涨跌幅(%)','采集时间'],
      mktcap:['交易日期','沪市总市值(万亿)','深市总市值(万亿)','A股总市值(万亿)'],
    };
    // 日交易各原始表列集合不同：按接口实际返回字段动态渲染，不能沿用 exchange 固定列。
    // 业务键是内部主键，不进入预览；首列保持交易日期以兼容日期排序入口。
    // 两融账户的列名与单位已在后端按东财「融资融券账户统计」逐列对齐（见 state.TRADE_MARGIN_COLUMNS_CN），
    // 这里的 fallback 只在接口没返回行时兜底，文案与后端保持一致。
    const tradeColsFallback = {
      exchange:['交易日期','沪市成交额(万亿)','沪市成交量(手)','沪市流通市值(万亿)','沪市总市值(万亿)','深市成交额(万亿)','深市流通市值(万亿)','深市总市值(万亿)','数据来源','采集时间'],
      margin:['日期','融资余额(亿)','融券余额(亿)','融资买入额(亿)','融券卖出额(亿)','证券公司数量(家)','营业部数量(家)','个人投资者数量(万名)','机构投资者数量(家)','参与交易的投资者数量(万名)','有融资融券负债的投资者数量(万名)','担保物总价值(亿)','平均维持担保比例','数据来源','采集时间'],
      snapshot:['交易日期','代码','名称','涨跌幅(%)','成交量(手)','成交额(百万)','最新价','数据来源','采集时间'],
      breadth:['交易日期','上涨家数','下跌家数','平盘家数','数据来源','采集时间'],
      index_roe:['交易日期','上证指数ROE(%)','沪深300ROE(%)','科创50ROE(%)','创业板指ROE(%)','中证红利ROE(%)','中证500ROE(%)','科创综指ROE(%)','中证1000ROE(%)','中证2000ROE(%)','纳斯达克100ROE(%)','标普500ROE(%)','数据来源','采集时间'],
      high_low:['交易日期','20日新高家数','20日新低家数','60日新高家数','60日新低家数','120日新高家数','120日新低家数','数据来源','采集时间'],
      ma_stats:['交易日期','5日均线上方占比(%)','20日均线上方占比(%)','60日均线上方占比(%)','5日均线上方家数(家)','20日均线上方家数(家)','60日均线上方家数(家)','当日参与统计股票数(只)','自算成分股总数(只)','数据来源','采集时间'],
      hs300_dd:['交易日期','回撤超50%占比(%)','回撤超50%只数(家)','有效样本数(只)','沪深300收盘(点)','数据来源','采集时间'],
      fear_greed:['交易日期','恐贪指数','情绪档位','数据来源','采集时间'],
      congestion:['交易日期','收盘价','前5%成交额(万亿)','全A成交额(万亿)','成交集中度前5%(%)','数据来源','采集时间'],
      risk_premium:['交易日期','万得全A风险溢价(%)','万得全A股息溢价(%)','沪深300风险溢价(%)','沪深300股息溢价(%)','中证红利风险溢价(%)','中证红利股息率(%)','中证红利股息溢价(%)','万得全A收盘','沪深300收盘','中证红利收盘','数据来源','采集时间'],
      index_pe:['交易日期','科创50PE(倍)','创业板指PE(倍)','上证指数PE(倍)','科创综指PE(倍)','中证500PE(倍)','中证1000PE(倍)','中证2000PE(倍)','纳斯达克100PE(倍)','标普500PE(倍)','沪深300PE(倍)','中证红利PE(倍)','万得全APE(倍)','数据来源','采集时间'],
      index_pb:['交易日期','科创50PB(倍)','创业板指PB(倍)','上证指数PB(倍)','科创综指PB(倍)','中证500PB(倍)','中证1000PB(倍)','中证2000PB(倍)','纳斯达克100PB(倍)','标普500PB(倍)','沪深300PB(倍)','中证红利PB(倍)','万得全APB(倍)','数据来源','采集时间'],
      bond_yield:['交易日期','中国国债收益率1年(%)','中国国债收益率5年(%)','中国国债收益率10年(%)','中国国债收益率30年(%)','美国国债收益率1年(%)','美国国债收益率5年(%)','美国国债收益率10年(%)','美国国债收益率30年(%)','数据来源','采集时间'],
      index_futures:['交易日期','品种','品种名称','基准指数代码','主力合约','多单量(手)','多单增减(手)','空单量(手)','空单增减(手)','净仓位(手)','期指结算价(点)','基准指数(点)','指数涨跌(点)','基差(点)','数据来源','采集时间'],
    };
    let cols;
    if(kind==='trade'){
      const table = String(opts.code||'exchange').toLowerCase();
      const actual = Object.keys(res.rows?.[0]||{}).filter(k=>k!=='业务键');
      cols = actual.length ? actual : (tradeColsFallback[table]||tradeColsFallback.exchange);
    } else {
      cols = colsMap[kind] || Object.keys(res.rows?.[0]||{});
    }
    const cellFmt = (v,k) => {
      if(typeof v==='number' && k==='恐贪指数') return v.toFixed(2);
      if(typeof v==='number' && typeof k==='string' && k.startsWith('回撤超50%占比')) return v.toFixed(2);
      if(typeof v==='number' && typeof k==='string' && k.includes('占比(%)')) return v.toFixed(1);
      if(typeof v==='number') return Number.isInteger(v)?fmt(v):v.toLocaleString('zh-CN',{maximumFractionDigits:2});
      return (v==null||v==='')?'—':v;
    };
    const isFgPreview = kind==='trade' && String(opts.code||'').toLowerCase()==='fear_greed';
    // 恐贪指数预览：情绪档位按五档配色区分（徽标 + 数值同色），与图1/注释口径一致
    const picked = (res.rows||[]).map(r=>{
      const mood = isFgPreview ? breadthMoodMeta(r['情绪档位']) : null;
      return cols.map(k=>{
        if(isFgPreview && k==='情绪档位' && r[k] != null && r[k] !== '')
          return breadthMoodBadgeHtml(r[k]);
        if(isFgPreview && mood && k==='恐贪指数' && typeof r[k]==='number')
          return `<span class="fg-num" style="color:${mood.color}">${r[k].toFixed(2)}</span>`;
        return cellFmt(r[k], k);
      });
    });
    State.DATA_TABS[kind] = [cols, picked];
    return res;
  } catch(e){ console.warn('loadPreview '+kind, e); }
}
const DASH_GROUP_BY_VIEW = {
  dashmacro:'macro', dashmacro_us:'macro_us', dashfund:'fund', dashetf:'etf',
  dashtrade:'trade', dashglance:'glance', dashfutures:'futures', dashbreadth:'breadth', dashbond:'bond',
  dashval:'valuation', dashfinancing:'financing',
};
// 前端分组标识与 URL 片段的映射：macro_us 在 REST 路径里用连字符
const DASH_GROUP_PATH = {macro_us:'macro-us'};

function applyIndexOptions(options){
  if(!options || !options.length) return;
  $$('[data-act="overlay-index"]').forEach(sel=>{
    const cur = sel.value;
    sel.innerHTML = options.map(o=>`<option value="${o.code}">${esc(o.name)}</option>`).join('');
    if(cur) sel.value = cur;
  });
}
async function loadDashboardMeta(force){
  if(!force && State.DASH_META) return State.DASH_META;
  try{
    State.DASH_META = await api('/api/dashboard/meta');
    applyIndexOptions(State.DASH_META.index_options);
  }catch(e){ console.warn('loadDashboardMeta', e); }
  return State.DASH_META;
}
function dashGroupParams(group){
  if(group==='financing') return '';  // 年度序列：不随日期区间/时间窗口筛选
  if(group==='glance') return '';  // 市场速览：固定最新快照，不随日期区间/时间窗口变化
  const view = activeView();
  const months = readQuickMonths(view, 12);
  const range = chartRange(view);
  const q = new URLSearchParams();
  if(group==='etf'){
    const overlay = view?.querySelector('[data-act="overlay-index"]')?.value || '000001';
    const dim = ETF_DIMS.some(x=>x[0]===State.etfDim) ? State.etfDim : 'huijin';
    q.set('months', String(months)); q.set('period', State.etfPeriod);
    q.set('overlay_index', overlay); q.set('dim', dim);
  }else{
    q.set('months', String(months));
    if(group==='valuation'){
      // 估值接口只返回当前 Tab 的数据，切 Tab 需带 dim 重新请求
      const dim = VAL_DIMS.some(x=>x[0]===State.valDim) ? State.valDim : 'overview';
      q.set('dim', dim);
      // 估值总览为固定近3/5/10年窗口，不随顶部日期区间变化，不带 start/end
      if(dim==='overview') return q.toString();
    }
    // 日交易与其它看板一致：由 months + start/end 驱动，6 图共用所选日期区间
  }
  if(range.start) q.set('start', range.start);
  if(range.end) q.set('end', range.end);
  return q.toString();
}
/* 同参数请求去重：switchView / 维度切换 / 刷新可能在同一帧里都调到这里，
 * 实测一次进入宏观会发两次 /api/dashboard/macro（内容完全一样）。
 * 用 in-flight 表把并发调用折叠成一次，后来者直接复用同一 Promise。 */
const _dashGroupInflight = new Map();
function loadDashboardGroup(group, force){
  const key = dashGroupParams(group);
  if(!force && State.DASH_GROUP_KEYS[group] === key && State.DB[group]){ renderDash(); return Promise.resolve(); }
  if(!force && _dashGroupInflight.has(key)) return _dashGroupInflight.get(key);
  const task = _loadDashboardGroupOnce(group, key, force)
    .finally(()=>{ if(_dashGroupInflight.get(key) === task) _dashGroupInflight.delete(key); });
  _dashGroupInflight.set(key, task);
  return task;
}
async function _loadDashboardGroupOnce(group, key, force){
  const seq = ++State.dashLoadSeq;
  try{
    const path = DASH_GROUP_PATH[group] || group;
    const res = await api('/api/dashboard/' + path + (key ? '?' + key : ''));
    if(seq !== State.dashLoadSeq) return;  // 过期请求：视图已切换，丢弃
    if(res.index_options) applyIndexOptions(res.index_options);
    const data = group==='bond'
      ? {charts:res.charts||[], terms:res.terms||[], default_terms:res.default_terms||[]}
      : group==='valuation'
        ? {charts:res.charts||[], summary:res.summary||{}, meta:res.meta||{}, overview:res.overview||null}
        : group==='glance'
          ? {charts:res.charts||[], glance:res.glance||null}
          : {charts:res.charts||[]};
    State.DB[group] = data;
    State.DASH_GROUP_KEYS[group] = key;
    renderDash();
    // 宽基维度：主图与累计图先出，六大宽基各 2 图在后台串行补齐
    if(group==='etf' && State.etfDim==='broad') loadEtfBroadSubDims(force);
  }catch(e){ console.warn('loadDashboardGroup ' + group, e); }
}

/* 宽基六大子维度：dim=broad 只回主图+累计图（2 图 / 30KB），再由一次 bundle 补齐。 */
const ETF_BROAD_SUB_DIMS = ['broad-hs300','broad-kc50','broad-cyb',
                            'broad-sz50','broad-a500','broad-a1000'];
async function loadEtfBroadSubDims(force){
  /* 宽基六大子维度：一次 bundle 取回 6 组，取代原先「一组一个请求」的串行瀑布。
   * 实测改造前 6 个请求依次发出（8849→10033ms），服务端每次只要 24–100ms，
   * 1.18s 全花在往返排队上；合并后一次 40–60ms。 */
  const view0 = State.curView, dim0 = State.etfDim, period0 = State.etfPeriod;
  const view = activeView();
  const range = chartRange(view);
  const overlay = view?.querySelector('[data-act="overlay-index"]')?.value || '000001';
  const months = String(readQuickMonths(view, 12));
  /* 子图内容取决于日期框/快捷区间、时间维度、叠加指数与 months，旧缓存只按 dim 索引：
   * 主图换了新日期，子图却还是上一次的 6 张，看起来「日期框没联动」。
   * 口径签名变了就整批作废，与新主图同一轮重新取。 */
  const sig = [period0, overlay, months, range.start||'', range.end||''].join('|');
  if(State.ETF_SUB_SIG !== sig){
    State.ETF_SUB_CACHE.clear();
    State.ETF_SUB_SIG = sig;
  }
  const seq = ++State.ETF_SUB_SEQ;
  const needFetch = force || ETF_BROAD_SUB_DIMS.some(d => !State.ETF_SUB_CACHE.get(d));
  if(!needFetch){
    ETF_BROAD_SUB_DIMS.forEach(d => appendEtfSubCharts(State.ETF_SUB_CACHE.get(d)));
    return;
  }
  const parts = ETF_BROAD_SUB_DIMS.map(d => `etf:${d}:${period0}:${overlay}`);
  const qs = new URLSearchParams({ months, parts: parts.join(',') });
  if(range.start) qs.set('start', range.start);
  if(range.end) qs.set('end', range.end);
  let payloads = {};
  try{
    const res = await apiRetry('/api/dashboard/bundle?' + qs.toString(), {}, 3, 20000);
    payloads = res.parts || {};
  }catch(e){ console.warn('etf broad bundle', e); return; }
  for(const dim of ETF_BROAD_SUB_DIMS){
    if(seq !== State.ETF_SUB_SEQ || State.curView!==view0 || State.etfDim!==dim0
       || State.ETF_SUB_SIG!==sig) return;  // 已切走/换了日期，丢弃过期结果
    const charts = payloads[`etf:${dim}:${period0}:${overlay}`]?.charts || [];
    if(charts.length){ State.ETF_SUB_CACHE.set(dim, charts); }
    appendEtfSubCharts(charts);
  }
}
function appendEtfSubCharts(charts){
  const view = $('.view.active');
  if(!view || State.curView!=='dashetf') return;
  const box = view.querySelector('[data-dash-charts]'); if(!box) return;
  const fresh = (charts||[]).filter(c=>c && c.id && !box.querySelector(`[data-chart-card="${c.id}"]`));
  if(!fresh.length) return;
  // 并入 DB，切走再切回时 renderDash 不会丢这些图
  if(State.DB.etf && Array.isArray(State.DB.etf.charts)){
    const ids = new Set(State.DB.etf.charts.map(c=>c.id));
    fresh.forEach(c=>{ if(!ids.has(c.id)) State.DB.etf.charts.push(c); });
  }
  const html = (fresh.length===2 && fresh[0].pair && fresh[0].pair===fresh[1].pair)
    ? `<div class="chart-row-pair">${fresh.map(dashCardHtml).join('')}</div>`
    : fresh.map(dashCardHtml).join('');
  box.insertAdjacentHTML('beforeend', html);
  const months = readQuickMonths(view, 12);
  scheduleChartPaint(box, fresh, months);
  const meta = view.querySelector('[data-dash-meta]');
  if(meta){
    const dimLabel = ETF_DIMS.find(x=>x[0]===State.etfDim)?.[1]||'';
    const periodLabel = ETF_PERIODS.find(x=>x[0]===State.etfPeriod)?.[1]||'日';
    meta.textContent = `当前维度：${dimLabel} · 时间维度：${periodLabel} · 已渲染 ${box.querySelectorAll('[data-chart-card]').length} 图`;
  }
}
async function loadDashboard(force){
  const group = DASH_GROUP_BY_VIEW[State.curView];
  if(!group) return;
  await loadDashboardGroup(group, force);
}
async function loadAllBase(){
  // 监控报表单独按需加载：首屏只要 overview，完整报表留到进入运维页时再拉
  await Promise.allSettled([loadStatus(), loadCatalog(), loadConfigs(), loadTradeLatest(),
                            loadDashboardMeta(), loadScheduleWindows(), loadScheduledTasks(),
                            loadMonitor(['overview'])]);
}
