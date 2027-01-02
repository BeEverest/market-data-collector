/*! 自动生成，请勿直接编辑 —— 源文件在 static/js/*.js，重新生成：python -m tools.build_frontend
 * 合并顺序与依赖关系见 tools/build_frontend.py 的 JS_ORDER。
 */

/* ===== 00-state.js ===== */
/* ===== 00-state.js · 应用状态（唯一可变状态容器） =====
 * 契约：
 *   1. 所有跨模块共享、运行期可变的状态都挂在 State 上，禁止再声明顶层 let 全局；
 *   2. 纯静态表（CLR / NAV / VIEWS / 各类选项数组）是常量，留在各自模块，不进 State；
 *   3. 读写统一写成 State.xxx，状态的出处与作用域一眼可见。
 * 依赖持久化或其它常量的默认值（债券期限 / 基金类型 / 侧边栏 / 派生月份）
 * 在各自模块加载时赋值，避免这里反向依赖业务常量。
 */
const State = {
  /* ---------------- 身份与权限 ---------------- */
  AUTH: {id:null, username:null, display_name:'预览用户',
         role:'preview', role_name:'预览用户', modules:['dashboard']},
  AUTH_USERS: [],

  /* ---------------- 采集状态与数据（/api/status 等） ---------------- */
  S: { last_run:{}, last_counts:{}, failed_total:0, today_calls:0, macro_rows:0, macro_indicators:0,
       etf_rows:0, etf_codes:0, index_rows:0, index_codes:0, trade_rows:0, trade_raw_rows:{},
       today_new:{}, scheduler:{enabled:false,time:'',run_type:'full',macro_lookback_months:2,next_run:'-',history:[]},
       running:false, server_time:'', last_trade_date:'' },
  DB: { macro:{charts:[]}, macro_us:{charts:[]}, fund:{charts:[]}, etf:{charts:[]},
        trade:{charts:[]}, glance:{charts:[],glance:null}, breadth:{charts:[]}, bond:{charts:[],terms:[],default_terms:[]},
        valuation:{charts:[],summary:{},overview:null} },
  LAST: '', WEEK_START: '',
  // 股指期货看板口径：current=当前主力单合约（默认）/ rolling=滚动主力
  futuresMode: 'current',
  // 估值看板顶部 Tab：overview=估值总览（默认）/ wind_a=万得全A / hs300=沪深300 / sh=上证指数 / csi_dividend=中证红利 / tech / mid / overseas
  valDim: 'overview',

  /* ---------------- 定时调度 ---------------- */
  SCHED_WINDOWS: {macro:{start:'',end:'',months:1}, etf:{start:'',end:'',days:1}, index:{start:'',end:''}, trade:{start:'',end:''}, last_trade_date:''},
  SCHED_TASKS: {tasks:[], kinds:[]},
  SCHED_UI: {pipeline:null, stages:null},

  /* ---------------- 配置与目录 ---------------- */
  CATALOG: {macro:[],etf:[],index:[]},
  MACRO_INDS: [], ETF_ITEMS: [], INDEX_ITEMS: [], TRADE_LATEST: [],
  MACRO_CFG: {start:'',end:''},
  ETF_CFG: {codes:[],items:[]},
  INDEX_CFG: {codes:[],items:[],start_date:'',end_date:'',lookback_days:1},
  TRADE_CFG: {sources:[], start_date:'', end_date:'', catalog:[]},

  /* ---------------- 数据资产（表 / 采集指标 / 数据质量） ---------------- */
  /* 三块数据各自缓存，切页不重复请求；SORT/GROUP 是表清单的排序与分组筛选，
     QDAYS 是质量页的采集健康窗口（天）。 */
  ASSETS: { TABLES:null, METRICS:null, QUALITY:null,
            ERR:{tables:'',metrics:'',quality:''},
            GROUP:'', SORT:'size', QDAYS:7, MDAYS:30 },

  /* ---------------- 表格 / 分页 / 预览 ---------------- */
  DATA_TABS: {macro:[['日期','指标代码','指标名称','数值','单位','数据源','采集时间'],[]],
    etf:[['交易日期','基金代码','基金简称','份额(亿份)','单位净值(元)','净流入(亿元)','采集时间'],[]],
    index:[['交易日期','指数代码','指数名称','开盘价','最高价','最低价','收盘价','涨跌幅(%)','采集时间'],[]],
    trade:[[],[]],
    /* 交易计算页的权益溢价百分位长表（与数据预览的 trade 表状态隔离） */
    tradepct:[[],[]],
    mktcap:[[],[]],
    financing:[['年份','指标分类','指标名称','数值','单位','口径备注'],[]],
    files:[['文件名','大小(KB)','修改时间','操作'],[]]},
  ETF_CFG_STATE: {page:1, size:10, keyword:'', tag:''},
  PREVIEW_STATE: {
    ...Object.fromEntries(['macro','etf','index','trade','files'].map(k=>
      [k,{page:1,size:25,pages:1,total:0,code:'',start:'',end:'',order:'desc',variety:''}])),
    tradepct:{page:1,size:25,pages:1,total:0,code:'premium_percentile',start:'',end:'',order:'desc',variety:''},
    mktcap:{page:1,size:25,pages:1,total:0,code:'',start:'',end:'',order:'desc',variety:''},
    financing:{page:1,size:25,pages:1,total:0,table:'market_total',
      startYear:'',endYear:'',years:[],tables:[],title:'',columns:[],rows:[]},
  },

  /* ---------------- 派生指标 ---------------- */
  DERIVED_ROWS: [], US_MACRO_ROWS: [], DERIVED_MONTH: '',

  /* ---------------- 采集监控 ---------------- */
  MONITOR_DATA: {overview:[],failures:[],health:[],detail:[],stats:[]},
  MONITOR_RAW: {overview:[],failures:[],health:[],detail:[],stats:[]},
  MONITOR_STATE: Object.fromEntries(['overview','failures','health','detail','stats'].map(k=>
    [k,{page:1,size:25,keyword:'',run_type:'',category:'',subcode:'',status:'',start:'',end:''}])),

  /* ---------------- 看板接口耗时监控 ---------------- */
  TIMING_SUMMARY: null,
  TIMING_DATA: {rows:[],total:0,pages:1,page:1,page_size:25},
  TIMING_STATE: {page:1,size:25,keyword:'',cache_status:'',start:'',end:''},
  TIMING_SELECTED: new Set(),

  /* ---------------- 总览 ---------------- */
  OV_SUMMARY: null,
  OV_FLOW_SEQ: 0,
  OV_FLOW_DATA: null,
  OV_FLOW_PROMISE: null,
  OV_MW_SEQ: 0,
  OV_MW_DATA: null,
  OV_MW_PROMISE: null,

  /* ---------------- 任务中心 ---------------- */
  TASK_STATE: {tasks:[], counts:{}, running:false, filter:'all',
               page:1, pages:1, total:0, pageSize:20, cooldowns:[]},
  TASK_TIMER: null,
  TASK_DETAIL_TIMER: null, TASK_DETAIL_ID: null,

  /* ---------------- 看板（宏观 / ETF 计算 / 汇总图） ---------------- */
  dashLoadSeq: 0,
  DASH_META: null,
  DASH_GROUP_KEYS: {},
  etfCalcDim: 'huijin',
  etfCalcIndexType: 'all',   // 宽基「指数类型」条件筛选：all=全部 / 上证50 / 沪深300 / 中证500 / 中证1000 / 科创50 / 创业板
  ETF_CALC_TABLES: {
    huijin:{rows:[], page:1, size:25, pages:1, total:0, rangeParams:{}},
    shares:{rows:[], page:1, size:25, pages:1, total:0, rangeParams:{}, calcMode:false}, // 汇金卡片口径
    broad:{rows:[], page:1, size:25, pages:1, total:0, rangeParams:{}},
  },
  ETF_CALC_DETAIL: {huijin:new Map(), broad:new Map()},   // dim -> date -> {page, size}
  ETF_CALC_SEQ: 0,
  ETF_FLOW_SEQ: 0,
  ETF_FLOW_CACHE: new Map(),                              // dim -> {at, data}
  ETF_SUB_CACHE: new Map(),                               // dim -> charts（仅当前日期/维度/叠加口径有效）
  ETF_SUB_SIG: '',                                        // period|overlay|months|start|end，变了就清缓存
  ETF_SUB_SEQ: 0,

  /* ---------------- ETF 明细交互 ---------------- */
  etfDim: 'huijin',
  etfPeriod: 'day',
  etfDetailState: {code:'', page:1, start:'', end:''},
  etfBroadRankStates: new Map(),                          // chartId -> {code,page,start,end,seq}

  /* ---------------- 宏观图表筛选（持久化到 localStorage） ---------------- */
  bondTerms: [],
  fundTypes: [],

  /* ---------------- 表单草稿 ---------------- */
  ETF_TAG_EDIT_PICK: [],
  ETF_ADD_DRAFT: {},
  MACRO_ADD_DRAFT: {},
  INDEX_ADD_DRAFT: {},
  TRADE_ADD_DRAFT: {},

  /* ---------------- 视图 / 日志 ---------------- */
  curMod: 'overview',
  curView: 'ovCollect',
  sidebarCollapsed: false,
  liveLogSeq: 0,
  /* 已渲染日志的内存副本：renderViews() 会重建全部视图 DOM（含 #logBody），
     若不回放，首屏 poll 消费掉的日志会永久丢失（seq 已推进，增量再拉不到）。 */
  LIVE_LOG_BUFFER: [],

  /* ---------------- 明细异步取数序号（作废过期响应） ---------------- */
  etfDailySeq: 0,
  etfSharesSeq: 0,
  etfDetailTimer: null,
};
;

/* ===== 01-core.js ===== */
/* ===== 01-core.js · 常量 / DOM 工具 / 格式化 / 图表封装 / 权限状态 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ==========================================================================
 * 投研大盘数据平台 · 生产版（Tabler 风格 UI + 真实 API）
 * 生产静态资源：Tabler 风格 UI，数据层与动作层均对接后端接口。
 * ========================================================================== */
const CLR = ['#2563eb','#16a36a','#ea8c28','#8056d8','#e0484b','#0d9a9a','#db2777','#64748b'];
// 宏观增量类柱状图：正值红、负值绿，使用高对比色确保深浅主题下都容易区分（与表格 .up/.down 同色）
const SIGN_UP = '#ff3b30', SIGN_DOWN = '#00d47e';
const CHART_INK = '#d7e3f4';
const CHART_GRID = '#223852';
function darkenChartOption(opt){
  if(!opt || typeof opt!=='object') return opt;
  const o = {...opt};
  o.backgroundColor = 'transparent';
  o.textStyle = {...(o.textStyle||{}), color: CHART_INK};
  if(o.title) o.title = {...o.title, textStyle:{...(o.title.textStyle||{}), color:'#eaf1fb'}};
  if(o.legend) o.legend = {...o.legend, textStyle:{...(o.legend.textStyle||{}), color:'#a8bad4'}};
  if(o.tooltip) o.tooltip = {...o.tooltip, backgroundColor:'#0d1d33', borderColor:'#2b4467', textStyle:{...(o.tooltip.textStyle||{}), color:'#eaf1fb'}};
  const darkAxis = a => {
    if(!a) return a;
    const x = {...a};
    x.axisLabel = {...(x.axisLabel||{}), color:(x.axisLabel&&x.axisLabel.color)||'#9fb3d1'};
    x.nameTextStyle = {...(x.nameTextStyle||{}), color:(x.nameTextStyle&&x.nameTextStyle.color)||'#9fb3d1'};
    if(x.splitLine) x.splitLine = {...x.splitLine, lineStyle:{...(x.splitLine.lineStyle||{}), color:CHART_GRID}};
    return x;
  };
  ['xAxis','yAxis'].forEach(k=>{
    if(Array.isArray(o[k])) o[k] = o[k].map(darkAxis);
    else if(o[k]) o[k] = darkAxis(o[k]);
  });
  if(o.dataZoom) o.dataZoom = (Array.isArray(o.dataZoom)?o.dataZoom:[o.dataZoom]).map(z=>({
    ...z, backgroundColor:z.backgroundColor||'#10243d', fillerColor:z.fillerColor||'rgba(91,155,255,.18)',
    borderColor:z.borderColor||'#2b4467', textStyle:{...(z.textStyle||{}), color:(z.textStyle&&z.textStyle.color)||'#9fb3d1'}
  }));
  return o;
}
/* ECharts 画布分辨率上限。Retina/200% 缩放屏上 devicePixelRatio=2，画布像素是 CSS
 * 尺寸的 4 倍；看板 ETF 图密集（242 点 × 3 序列 + 双轴 + 缩放条），实测首图绘制
 * 191ms（DPR2）→ 156ms（DPR1.5），宽基主图 317ms→230ms。1.5 的折中：文字仍清晰，
 * 像素量只有 DPR2 的 56%，不再为了「更锐」付出翻倍的主线程时间。 */
const CHART_MAX_DPR = 1.5;
function initChart(node){
  const dpr = Math.min(window.devicePixelRatio || 1, CHART_MAX_DPR);
  const ins = echarts.getInstanceByDom(node) || echarts.init(node, null, {devicePixelRatio: dpr});
  if(!ins.__darkReady){
    const rawSet = ins.setOption.bind(ins);
    ins.setOption = (opt, ...rest) => rawSet(darkenChartOption(opt), ...rest);
    ins.__darkReady = true;
  }
  return ins;
}
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => Array.from(r.querySelectorAll(s));
const byId = id => document.getElementById(id);
const fmt = n => (n == null ? 0 : n).toLocaleString('zh-CN');
const esc = s => String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const now = () => new Date().toLocaleTimeString('zh-CN', {hour12:false});
const pad = n => String(n).padStart(2, '0');
/* 统一的「日期 + 时间」时间戳：顶部时钟与实时监控日志共用，避免两套格式。 */
const nowStamp = () => {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
};
const runId = () => `20261126_${now().replace(/:/g,'')}_manual`;

/* ---------------- 权限状态 ---------------- */
/* 未登录自动降级为 preview：只见数据看板，且只能读白名单接口。
   开关由服务端按部署配置注入到页面；未启用鉴权时（AUTH_ON=false）所有模块照常可见。 */
const AUTH_ON = window.__AUTH_ENABLED__ === true;
const ALL_MODULES = ['overview','collect','derived','dashboard','assets','ops','users'];
const authModules = () => AUTH_ON ? (State.AUTH.modules||[]) : ALL_MODULES;
const canMod = mod => authModules().includes(mod);
const isPreview = () => AUTH_ON && State.AUTH.role==='preview';
const isAdmin = () => !AUTH_ON || State.AUTH.role==='admin';
;

/* ===== 02-api.js ===== */
/* ===== 02-api.js · API 层：api / apiRetry / postJSON / delJSON =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- API 层 ---------------- */
async function api(url, opts={}) {
  const r = await fetch(url, {...opts, cache:'no-store'});
  let body;
  try { body = await r.json(); } catch { body = {}; }
  if (!r.ok) throw new Error(body.detail || body.error || `HTTP ${r.status}`);
  return body;
}
/* 带超时与重试的请求：看板等并发加载场景，个别请求可能在连接复用时被丢弃/挂起，
   这里用 AbortController 限时，失败后重试，保证首屏明细一定能加载出来。 */
async function apiRetry(url, opts={}, attempts=3, timeoutMs=6000){
  let lastErr;
  for(let i=0;i<attempts;i++){
    let ctrl, tid;
    try{
      ctrl = new AbortController();
      tid = setTimeout(()=>ctrl.abort(), timeoutMs);
      const r = await fetch(url, {...opts, cache:'no-store', signal:ctrl.signal});
      clearTimeout(tid);
      let body; try{ body = await r.json(); }catch{ body={}; }
      if(!r.ok) throw new Error(body.detail||body.error||`HTTP ${r.status}`);
      return body;
    }catch(e){
      if(tid) clearTimeout(tid);
      lastErr = e;
      if(i<attempts-1) await new Promise(res=>setTimeout(res, 250*(i+1)));
    }
  }
  throw lastErr;
}
const postJSON = (url, payload) => api(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload||{})});
const delJSON = (url, payload) => api(url, {method:'DELETE', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload||{})});

/* 定时调度采集窗口：从后端按真实配置计算，前端不硬编码 */
async function loadScheduleWindows(){
  try { State.SCHED_WINDOWS = await api('/api/schedule-windows'); } catch(e){ console.warn('loadScheduleWindows', e); }
}
/* 可管理的定时任务清单：任务类型/参数提示全部来自后端目录，前端不硬编码 */
async function loadScheduledTasks(){
  try { State.SCHED_TASKS = await api('/api/scheduled-tasks'); } catch(e){ console.warn('loadScheduledTasks', e); }
}
function shiftDate(iso, days){
  if(!iso) return '';
  const d = new Date(`${String(iso).slice(0,10)}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + Number(days||0));
  return d.toISOString().slice(0,10);
}
function shiftMonth(iso, months){
  if(!iso) return '';
  const d = new Date(`${String(iso).slice(0,10)}T00:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + Number(months||0));
  return d.toISOString().slice(0,10);
}
const CURRENT_MONTH = new Date().toISOString().slice(0,7);
/* 数据处理·宏观指标导航默认上一个月（宏观数据次月发布）；「本月」按钮仍可回到当前月 */
const PREV_MONTH = shiftMonth(CURRENT_MONTH+'-01', -1).slice(0,7);
/* 本地自然日：运维监控按运行日期筛选，需覆盖当日（不能截到最近交易日） */
const TODAY = (()=>{const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;})();
/* 派生月份默认取上一个月：依赖上面的 PREV_MONTH，只能在此处赋值 */
State.DERIVED_MONTH = PREV_MONTH;
/* 定时调度宏观滚动窗口：当前月往前 lookback 个月（默认 2），返回 YYYY-MM 起止 */
function macroSchedWindow(){
  const lb = Number(State.S.scheduler?.macro_lookback_months ?? 2);
  const end = CURRENT_MONTH;
  const [y,mo] = end.split('-').map(Number);
  const total = y*12 + (mo-1) - Math.max(0,Math.min(lb,12));
  const start = `${Math.floor(total/12).toString().padStart(4,'0')}-${(total%12+1).toString().padStart(2,'0')}`;
  return {start, end};
}
// 调用明细默认查最近 3 天（含今天）；与 shiftDate / 后端 req_date 口径一致
const TIMING_DEFAULT_START = shiftDate(TODAY, -2);
const LIVE_DOM_LIMIT = 10000;
const num = v => (v==null || v==='' ? '—' : (typeof v === 'number' ? (Number.isInteger(v)?fmt(v):v.toLocaleString('zh-CN',{maximumFractionDigits:2})) : v));
;

/* ===== 03-ui.js ===== */
/* ===== 03-ui.js · 反馈组件：toast / modal / 通用交互 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 反馈组件 ---------------- */
function toast(msg, type='info'){
  const box = byId('toastBox');
  const ic = {info:'info-circle', ok:'circle-check', warn:'alert-triangle', err:'circle-x'}[type] || 'info-circle';
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `<i class="ti ti-${ic}"></i><div>${esc(msg)}</div>`;
  box.appendChild(el);
  setTimeout(()=>{ el.style.opacity='0'; el.style.transform='translateX(16px)'; setTimeout(()=>el.remove(), 260); }, 3400);
}
function modal(title, body, onOk, okText='确认'){
  const root = byId('modalRoot');
  root.innerHTML = `<div class="modal-mask"><div class="modal-box">
    <div class="modal-head"><i class="ti ti-help-circle" style="color:var(--blue)"></i>${esc(title)}</div>
    <div class="modal-body">${body}</div>
    <div class="modal-foot"><button class="btn btn-sm" data-act="modal-cancel">取消</button><button class="btn btn-primary btn-sm" data-act="modal-ok">${esc(okText)}</button></div>
  </div></div>`;
  root._onOk = onOk;
}
function closeModal(){
  if(typeof stopTaskDetailTimer === 'function') stopTaskDetailTimer();
  byId('modalRoot').innerHTML = '';
}

/* ETF 分组标签：可多选枚举（与后端 /api/etf/config 的 tag_options 保持一致，作为回退） */
const ETF_TAG_OPTIONS = ["汇金", "上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板", "黄金", "宽基"];
function openEtfTagEditor(idx){
  const item = (State.ETF_CFG.items||[])[idx]; if(!item) return;
  const opts = State.ETF_CFG.tag_options||ETF_TAG_OPTIONS;
  const cur = item.tags||[];
  const curSet = new Set(cur);
  // 配置中已有的非枚举标签也一并展示，避免编辑其它标的时静默丢失
  const extra = cur.filter(t=>!opts.includes(t));
  const all = [...opts, ...extra];
  State.ETF_TAG_EDIT_PICK = cur.slice();
  const body = `<div class="etf-tag-picker" style="display:flex;flex-wrap:wrap;gap:9px 16px;padding:4px 0">
    ${all.map(t=>`<label style="display:inline-flex;align-items:center;gap:5px;font-size:13px;cursor:pointer"><input type="checkbox" value="${esc(t)}" ${curSet.has(t)?'checked':''} style="width:auto"> ${esc(t)}${extra.includes(t)?' <small style="color:#8fa6c4">(历史)</small>':''}</label>`).join('')}
  </div><p class="hint" style="margin-top:10px">可多选，保存后立即写入配置；看板「汇金」「黄金」「宽基」维度按此标签归类。</p>`;
  modal(`配置标签 · ${item.code}${item.name?' '+item.name:''}`, body, ()=>{
    item.tags = State.ETF_TAG_EDIT_PICK.slice();
    saveEtfConfigUI(byId('v-etfcfg'), true).then(ok=>{
      if(ok){ rerenderView('etfcfg'); toast(`已更新 ${item.code} 的标签`,'ok'); }
    });
  }, '保存标签');
  byId('modalRoot').querySelectorAll('.etf-tag-picker input').forEach(el=>{
    el.addEventListener('change', ()=>{
      State.ETF_TAG_EDIT_PICK = [...byId('modalRoot').querySelectorAll('.etf-tag-picker input:checked')].map(x=>x.value);
    });
  });
}

/* 新增 ETF：代码 / 名称 / 标签(多选) / 上市日期 一次填齐，全部写入 SQLite */
function openEtfAddModal(preCode=''){
  const opts = State.ETF_CFG.tag_options||ETF_TAG_OPTIONS;
  State.ETF_ADD_DRAFT = {code:preCode||'', name:'', listing:'', tags:[]};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:70px">基金代码</span><input class="prec-input" data-add-code maxlength="6" placeholder="6 位基金代码" value="${esc(preCode)}" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:70px">基金名称</span><input class="prec-input" data-add-name placeholder="如：沪深300ETF华泰" style="flex:1"></label>
    <div style="font-size:13px"><div style="margin-bottom:6px">分组标签 <span class="hint">（可多选）</span></div>
      <div class="etf-tag-picker" style="display:flex;flex-wrap:wrap;gap:8px 14px">
      ${opts.map(t=>`<label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer"><input type="checkbox" value="${esc(t)}" style="width:auto"> ${esc(t)}</label>`).join('')}
      </div></div>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:70px">上市日期</span><input class="prec-input" type="date" data-add-listing style="flex:1"><span class="hint">可留空</span></label>
  </div>`;
  modal('新增 ETF 标的', body, ()=>{
    const {code, name, listing, tags} = State.ETF_ADD_DRAFT;
    if(!/^\d{1,6}$/.test(code)){ toast('请输入 1~6 位数字的基金代码','warn'); return; }
    const normalized = code.padStart(6,'0');
    if((State.ETF_CFG.items||[]).some(x=>x.code===normalized)){ toast(`${normalized} 已存在`,'warn'); return; }
    if(!name){ toast('请填写基金名称','warn'); return; }
    // 一次性构造完整标的并整体提交，确保四项都落到 SQLite
    State.ETF_CFG.items = State.ETF_CFG.items||[];
    State.ETF_CFG.items.push({code:normalized, name, listing_date:listing, tags});
    saveEtfConfigUI(byId('v-etfcfg'), true).then(ok=>{
      if(ok){ rerenderView('etfcfg'); toast(`已新增 ${normalized} ${name}`,'ok'); }
      else { State.ETF_CFG.items = State.ETF_CFG.items.filter(x=>x.code!==normalized); rerenderView('etfcfg'); }
    });
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.ETF_ADD_DRAFT.code = (root.querySelector('[data-add-code]')?.value||'').trim();
    State.ETF_ADD_DRAFT.name = (root.querySelector('[data-add-name]')?.value||'').trim();
    State.ETF_ADD_DRAFT.listing = (root.querySelector('[data-add-listing]')?.value||'').trim();
    State.ETF_ADD_DRAFT.tags = [...root.querySelectorAll('.etf-tag-picker input:checked')].map(x=>x.value);
  };
  root.querySelectorAll('input').forEach(el=>{
    el.addEventListener('input', sync);
    el.addEventListener('change', sync);
  });
  root.querySelector('[data-add-code]')?.focus();
}

/* 新增宏观指标：代码/名称/类别/数据源/频率 弹窗填写 */
function openMacroAddModal(){
  State.MACRO_ADD_DRAFT = {code:'', name:'', cat:'', src:'', freq:''};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">指标代码</span><input class="prec-input" data-m-code placeholder="如：M1_YOY" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-m-name placeholder="如：M1 同比" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">类别</span><input class="prec-input" data-m-cat placeholder="如：金融/景气" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">数据源</span><input class="prec-input" data-m-src placeholder="如：央行/同花顺" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">频率</span><input class="prec-input" data-m-freq placeholder="月 / 季 / 日" value="月" style="flex:1"></label>
  </div>`;
  modal('新增宏观指标', body, ()=>{
    const d = State.MACRO_ADD_DRAFT;
    const code = (d.code||'').trim(), name = (d.name||'').trim();
    if(!code || !name){ toast('请填写指标代码与名称','warn'); return; }
    if((State.MACRO_INDS||[]).some(r=>String(r[0]).trim()===code)){ toast(`${code} 已存在`,'warn'); return; }
    State.MACRO_INDS.push([code, name, (d.cat||'').trim()||'自定义', (d.src||'').trim()||'手动', (d.freq||'').trim()||'月']);
    rerenderView('maccfg');
    toast(`已加入配置表：${name}`,'ok');
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.MACRO_ADD_DRAFT.code = (root.querySelector('[data-m-code]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.name = (root.querySelector('[data-m-name]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.cat = (root.querySelector('[data-m-cat]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.src = (root.querySelector('[data-m-src]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.freq = (root.querySelector('[data-m-freq]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-m-code]')?.focus();
}

/* 新增指数标的：代码/名称 弹窗填写 */
const INDEX_PRESETS = [
  ['000001','上证指数'], ['000300','沪深300'], ['000688','科创50'], ['399006','创业板指'],
  ['000905','中证500'], ['000852','中证1000'], ['000016','上证50'],
  ['399001','深证成指'], ['399330','深证100'],
  ['990001','COMEX黄金'], ['990002','美元指数'],
];
function indexPresetOptions(){
  // 常用预设 + 后端目录里尚未配置的标的（如新增的 COMEX）；已配置的不再重复列出。
  // 目录外代码仍可手填，后端按 000/399 前缀推断交易所后即可采集。
  const used = new Set((State.INDEX_CFG.items||[]).map(x=>String(x.code).padStart(6,'0')));
  const seen = new Set();
  const out = [];
  (INDEX_PRESETS||[]).forEach(([c,n])=>{ if(!used.has(c)&&!seen.has(c)){ seen.add(c); out.push([c,n]); } });
  ((State.CATALOG&&State.CATALOG.index)||[]).forEach(x=>{
    const c = String(x.code||'').padStart(6,'0');
    if(c && !used.has(c) && !seen.has(c)){ seen.add(c); out.push([c, x.name||c]); }
  });
  return out.map(([c,n])=>`<option value="${c}|${n}">${c} ${n}</option>`).join('');
}
function openIndexAddModal(){
  State.INDEX_ADD_DRAFT = {code:'', name:''};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">常用</span>
      <select class="form-select" data-idx-preset style="flex:1"><option value="">— 自定义 —</option>${indexPresetOptions()}</select></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">指数代码</span><input class="prec-input" data-i-code placeholder="6 位代码，如 399330" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-i-name placeholder="如：深证100" style="flex:1"></label>
    <p class="hint" style="margin:0">支持 000 / 399 开头的 A 股指数（新浪日线），以及目录内标的（COMEX黄金 990001、美元指数 990002）；新增后到「采集控制台 · 精确采集」补历史，看板叠加下拉随数据出现。</p>
  </div>`;
  modal('新增指数标的', body, ()=>{
    const d = State.INDEX_ADD_DRAFT;
    const code = (d.code||'').trim(), name = (d.name||'').trim();
    if(!/^\d{1,6}$/.test(code)){ toast('请输入 1~6 位数字的指数代码','warn'); return; }
    const normalized = code.padStart(6,'0');
    const inCatalog = ((State.CATALOG&&State.CATALOG.index)||[]).some(
      x=>String(x.code||'').padStart(6,'0')===normalized);
    if(!inCatalog && !/^(000|399)/.test(normalized)){
      toast('仅支持 000 / 399 开头的 A 股指数，或目录内标的（COMEX黄金 990001 / 美元指数 990002）','warn'); return;
    }
    if((State.INDEX_CFG.items||[]).some(x=>x.code===normalized)){ toast(`${normalized} 已存在`,'warn'); return; }
    State.INDEX_CFG.items = State.INDEX_CFG.items||[];
    State.INDEX_CFG.items.push({code:normalized, name:name||normalized, tags:[]});
    State.INDEX_CFG.names = Object.assign({}, State.INDEX_CFG.names||{}, {[normalized]: name||''});
    // quiet=true 避免与「已新增」重复提示；失败用 onFail 单独弹后端原因，
    // 不能像以前那样静默回滚——用户只会看到列表没变，无从判断是代码不支持还是网络问题。
    saveIndexConfigUI(byId('v-idxcfg'), true, e=>toast('新增失败：'+e.message, 'err')).then(ok=>{
      if(ok){ rerenderView('idxcfg'); toast(`已新增 ${normalized} ${name||''}`,'ok'); }
      else {
        State.INDEX_CFG.items = State.INDEX_CFG.items.filter(x=>x.code!==normalized);
        delete State.INDEX_CFG.names?.[normalized];
        rerenderView('idxcfg');
      }
    });
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.INDEX_ADD_DRAFT.code = (root.querySelector('[data-i-code]')?.value||'').trim();
    State.INDEX_ADD_DRAFT.name = (root.querySelector('[data-i-name]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-idx-preset]')?.addEventListener('change', e=>{
    const [c,n] = String(e.target.value||'').split('|');
    if(c){ root.querySelector('[data-i-code]').value=c; root.querySelector('[data-i-name]').value=n||''; sync(); }
  });
  root.querySelector('[data-i-code]')?.focus();
}

/* 新增交易配置：代码 / 名称 / 接口 / 单位 / 粒度 弹窗填写，仅接受交易源目录内代码 */
function openTradeAddModal(){
  const cat = State.TRADE_CFG.catalog||[];
  const chosen = new Set(State.TRADE_CFG.sources||[]);
  const avail = cat.filter(x=>!chosen.has(x.code));
  State.TRADE_ADD_DRAFT = {code:avail[0]?.code||'', name:'', iface:'', unit:'', granularity:'交易日'};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">选择源</span>
      <select class="form-select" data-t-preset style="flex:1"><option value="">— 自定义填写 —</option>${avail.map(x=>`<option value="${esc(x.code)}">${esc(x.code)} · ${esc(x.name)}</option>`).join('')}</select></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">源代码</span><input class="prec-input" data-t-code placeholder="如：breadth" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-t-name placeholder="如：市场宽度（涨跌家数）" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">接口</span><input class="prec-input" data-t-iface placeholder="采集接口" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">单位</span><input class="prec-input" data-t-unit placeholder="如：家 / % / 亿元" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">粒度</span><input class="prec-input" data-t-gran placeholder="交易日" value="交易日" style="flex:1"></label>
    <p class="hint" style="margin:0">仅支持交易源目录内的代码（${cat.map(x=>esc(x.code)).join(' / ')}）；描述字段供核对，最终按代码保存。</p>
  </div>`;
  modal('新增交易配置', body, ()=>{
    const d = State.TRADE_ADD_DRAFT;
    const code = (d.code||'').trim();
    const item = cat.find(x=>x.code===code);
    if(!code){ toast('请填写源代码','warn'); return; }
    if(!item){ toast(`未知交易源：${code}；可选 ${cat.map(x=>x.code).join('/')}`,'warn'); return; }
    if((State.TRADE_CFG.sources||[]).includes(code)){ toast(`${code} 已配置`,'warn'); return; }
    State.TRADE_CFG.sources = [...(State.TRADE_CFG.sources||[]), code];
    rerenderView('tradecfg');
    toast(`已添加交易配置：${code} ${item.name}（点「保存配置」后生效）`,'ok');
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.TRADE_ADD_DRAFT.code = (root.querySelector('[data-t-code]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.name = (root.querySelector('[data-t-name]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.iface = (root.querySelector('[data-t-iface]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.unit = (root.querySelector('[data-t-unit]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.granularity = (root.querySelector('[data-t-gran]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-t-preset]')?.addEventListener('change', e=>{
    const it = cat.find(x=>x.code===e.target.value);
    if(it){
      root.querySelector('[data-t-code]').value = it.code;
      root.querySelector('[data-t-name]').value = it.name||'';
      root.querySelector('[data-t-iface]').value = it.iface||'';
      root.querySelector('[data-t-unit]').value = it.unit||'';
      root.querySelector('[data-t-gran]').value = it.granularity||'';
    }
    sync();
  });
  root.querySelector('[data-t-code]')?.focus();
}
;

/* ===== 04-live.js ===== */
/* ===== 04-live.js · 实时监控日志（/api/live-logs + /api/jobs） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 实时监控日志（真实 /api/live-logs + /api/jobs） ---------------- */
/* 日志时间戳统一「日期 + 时间」：新日志后端已带完整日期；旧日志只有 HH:MM:SS，按当天补齐显示。 */
function logTimeText(ts){
  const raw = String(ts||'').trim();
  if(/^\d{2}:\d{2}:\d{2}$/.test(raw)){
    const d = new Date();
    return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${raw}`;
  }
  return raw || nowStamp();
}
function logLineHtml(text, level, ts){
  return `<div class="log-line"><span class="t">${esc(logTimeText(ts))}</span> <span class="${level}">${esc(text)}</span></div>`;
}
function appendLog(text, level='INFO', logTime){
  // 优先用日志记录时间（后端落库时刻），仅本地事件无记录时间时才回退到浏览器当前时间
  const ts = logTimeText(logTime || nowStamp());
  // 先入内存缓冲（含未落盘的本地事件），视图重建后可原样回放
  State.LIVE_LOG_BUFFER.push({text, level, ts});
  if(State.LIVE_LOG_BUFFER.length > LIVE_DOM_LIMIT) State.LIVE_LOG_BUFFER.splice(0, State.LIVE_LOG_BUFFER.length - LIVE_DOM_LIMIT);
  const body = byId('logBody'); if(!body) return;
  body.insertAdjacentHTML('beforeend', logLineHtml(text, level, ts));
  const strip = byId('logMarquee'); if(strip){ strip.className = level; strip.textContent = text; }
  const wrap = byId('logBodyWrap'); if(wrap && byId('logAutoScroll')?.checked) wrap.scrollTop = wrap.scrollHeight;
}
/* renderViews() 重建 DOM 后把缓冲中的日志一次性回放，避免面板空白。 */
function replayLiveLogs(){
  const body = byId('logBody'); if(!body) return;
  body.innerHTML = State.LIVE_LOG_BUFFER.map(e=>logLineHtml(e.text, e.level, e.ts)).join('');
  const last = State.LIVE_LOG_BUFFER[State.LIVE_LOG_BUFFER.length - 1];
  const strip = byId('logMarquee'); if(strip && last){ strip.className = last.level; strip.textContent = last.text; }
  const wrap = byId('logBodyWrap'); if(wrap && byId('logAutoScroll')?.checked) wrap.scrollTop = wrap.scrollHeight;
}
/* 前端面板最多保留 10000 行，与后端文件/缓冲上限一致 */
function trimLogBody(){
  const body = byId('logBody'); if(!body) return;
  const lines = body.querySelectorAll('.log-line');
  const excess = lines.length - LIVE_DOM_LIMIT;
  for(let i=0; i<excess; i++) lines[i].remove();
}
function setBusy(busy, label){
  const badge = $('#hdStatus'); if(!badge) return;
  badge.textContent = busy ? '任务正在运行' : '系统正常';
  badge.parentElement.classList.toggle('busy', !!busy);
}
/* 轮询 live-logs 增量写入日志面板 */
async function pollLiveOnce(){
  try {
    const res = await api('/api/live-logs?after=' + State.liveLogSeq);
    const lines = res.logs || [];
    // 服务重启后可能一次取回上万行，只渲染最近 500 行，序号仍推进到最新
    const render = lines.length > 500 ? lines.slice(-500) : lines;
    render.forEach(l=>{
      const lv = String(l.level||'INFO').toUpperCase();
      appendLog(l.text || l.message || '', ['INFO','OK','WARN','ERROR'].includes(lv)?lv:'INFO', l.time);
    });
    if(lines.length) State.liveLogSeq = lines[lines.length-1].seq || State.liveLogSeq;
    trimLogBody();
  } catch {}
}
/* 任务终态：取消也必须结束轮询，否则顶部状态会一直停在「任务正在运行」。 */
const JOB_TERMINAL_STATUSES = new Set(['done','success','finished','failed','error','completed','cancelled']);
function isJobTerminal(st){ return JOB_TERMINAL_STATUSES.has(String(st||'').toLowerCase()); }
/* 提交任务并轮询 job 直到完成 */
async function submitJob(url, payload, label){
  setBusy(true, label);
  appendLog(`[${label}] 任务已提交`, 'INFO');
  try {
    const res = await postJSON(url, payload);
    // 异步数据处理任务返回 task_id，采集任务返回 job_id，两者都按任务轮询
    const jobId = res.task_id || res.job_id;
    appendLog(`[${label}] 已生成 job_id=${jobId||'—'}`, 'INFO');
    await pollLiveOnce();
    if(!jobId){ setBusy(false); toast(`${label}已提交（无任务句柄）`,'ok'); loadStatus(); return; }
    const timer = setInterval(async ()=>{
      try {
        const job = await api('/api/jobs/' + encodeURIComponent(jobId));
        await pollLiveOnce();
        const st = String(job.status||'');
        if(isJobTerminal(st)){
          clearInterval(timer); setBusy(false);
          const cancelled = /cancel/i.test(st);
          const ok = !cancelled && !/fail|error/i.test(st);
          const word = cancelled ? '已取消' : (ok ? '完成' : '失败');
          appendLog(`[${label}] 任务${word}（status=${st}）`, ok?'OK':'ERROR');
          toast(`${label}${word}`, ok?'ok':'err');
          await Promise.allSettled([loadStatus(), loadMonitor(), loadDashboard(true)]);
          // 交易计算完成后，刷新本页权益溢价百分位表与A股总市值（沪深）明细表
          if(State.curView==='tradecalc'){
            const mst = State.PREVIEW_STATE.mktcap || {};
            Promise.all([
              loadPreview('tradepct'),
              loadPreview('mktcap',{page:mst.page||1,page_size:mst.size||25,start:mst.start||'',end:mst.end||'',order:mst.order||'desc'}),
            ]).then(()=>{
              renderPreviewTable('tradepct'); renderPreviewPager('tradepct');
              renderPreviewTable('mktcap'); renderPreviewPager('mktcap');
            });
          }
        }
      } catch(e){ clearInterval(timer); setBusy(false); toast(`${label}查询失败：${e.message}`,'err'); }
    }, 1200);
  } catch(e){ setBusy(false); toast(`${label}提交失败：${e.message}`,'err'); appendLog(`[${label}] 提交失败：${e.message}`,'ERROR'); }
}
;

/* ===== 05-tasks.js ===== */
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
;

/* ===== 06-nav.js ===== */
/* ===== 06-nav.js · 导航结构 NAV =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 导航结构（覆盖原系统全部功能） ---------------- */
const NAV = {
  overview:{name:'总览',view:'ovCollect',groups:[]},
  collect:{name:'数据采集',groups:[
    {cap:'采集作业',items:[{id:'console',name:'采集控制台',icon:'player-play'}]},
    {cap:'采集配置',items:[
      {id:'maccfg',name:'宏观指标配置',icon:'adjustments'},
      {id:'idxcfg',name:'指数标的配置',icon:'chart-dots'},
      {id:'etfcfg',name:'ETF 标的配置',icon:'coins'},
      {id:'tradecfg',name:'交易参数配置',icon:'scale'},
    ]},
    {cap:'数据预览',items:[
      {id:'prev-macro',name:'宏观数据',icon:'table'},
      {id:'prev-etf',name:'ETF 日频',icon:'table'},
      {id:'prev-index',name:'指数日线',icon:'table'},
      {id:'prev-trade',name:'日交易',icon:'table'},
      {id:'prev-financing',name:'融资回报',icon:'table'},
      {id:'prev-files',name:'输出文件',icon:'file-export'},
    ]},
    {cap:'数据维护',items:[{id:'clean',name:'数据清理',icon:'eraser'}]},
  ]},
  derived:{name:'数据处理',groups:[
    {cap:'指标计算',items:[
      {id:'macrocalc',name:'宏观指标',icon:'chart-area'},
      {id:'etfcalc',name:'ETF 计算',icon:'coins'},
      {id:'tradecalc',name:'交易计算',icon:'scale'},
    ]},
  ]},
  dashboard:{name:'数据看板',groups:[
    {cap:'可视化',items:[
      {id:'dashmacro',name:'宏观维度',icon:'chart-area'},
      {id:'dashetf',name:'ETF 维度',icon:'chart-bar'},
      {id:'dashtrade',name:'日交易',icon:'chart-line'},
      {id:'dashbond',name:'债券',icon:'chart-dots'},
      {id:'dashval',name:'估值',icon:'gauge'},
      {id:'dashfinancing',name:'融资回报',icon:'chart-dots-3'},
    ]},
  ]},
  assets:{name:'数据资产',groups:[
    {cap:'资产盘点',items:[
      {id:'assets-tables',name:'数据表',icon:'database'},
      {id:'assets-metrics',name:'采集指标',icon:'list-details'},
    ]},
    {cap:'质量管理',items:[
      {id:'assets-quality',name:'数据质量',icon:'shield-check'},
    ]},
  ]},
  ops:{name:'运维监控',groups:[
    {cap:'接口监控',items:[
      {id:'mon-overview',name:'运行总览',icon:'activity'},
      {id:'mon-failures',name:'失败明细',icon:'alert-triangle',badge:String(State.S.failed_total)},
      {id:'mon-health',name:'接口健康度',icon:'heartbeat'},
      {id:'mon-detail',name:'调用明细',icon:'list'},
      {id:'mon-stats',name:'采集量统计',icon:'chart-bar'},
      {id:'mon-timing',name:'看板接口耗时',icon:'stopwatch'},
    ]},
    {cap:'任务管理',items:[{id:'tasks',name:'任务中心',icon:'list-check'}]},
    {cap:'调度管理',items:[{id:'tasksched',name:'任务调度',icon:'calendar-clock'}]},
  ]},
};
;

/* ===== 07-components.js ===== */
/* ===== 07-components.js · 通用组件：卡片 / 表格 / 分页 / 图表容器 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 通用组件 ---------------- */
const statCard = (ic,c,val,lbl,trend,tc) => `<div class="col-sm-6 col-lg-3"><div class="stat-card"><div class="ic ${c}"><i class="ti ti-${ic}"></i></div><div class="val">${val}</div><div class="lbl">${lbl}</div>${trend?`<span class="trend ${tc}">${trend}</span>`:''}</div></div>`;
const statCardWide = (ic,c,val,lbl,trend,tc) => `<div class="col-sm-6 col-lg-4"><div class="stat-card stat-card-wide"><div class="ic ${c}"><i class="ti ti-${ic}"></i></div><div class="val">${val}</div><div class="lbl">${lbl}</div>${trend?`<span class="trend ${tc}">${trend}</span>`:''}</div></div>`;
const statRow = (...c) => `<div class="row row-cards">${c.join('')}</div>`;
/* 分类汇总卡片：标题 + 宏观/指数/ETF/交易 四类小计 */
const CATS4 = [['macro','宏观','ic-blue','t-blue'],['index','指数','ic-purple','t-blue'],['etf','ETF','ic-green','t-green'],['trade','交易','ic-orange','t-orange']];
const NET_SUMMARY_SUB = '今日真实净新增（幂等去重）';
/* 交易采集数量：各交易原始表行数之和（与宏观/指数/ETF 观测表行数同口径，源表按状态接口动态汇总） */
function tradeRawTotal(){
  const r = State.S.trade_raw_rows||{};
  return Object.values(r).reduce((a,b)=>a+(Number(b)||0),0);
}
/* 把 collection_stat 的类别 key（中文或英文）归一到 macro/index/etf/trade */
function todayNewByCat(){
  const out = {macro:0, index:0, etf:0, trade:0};
  const alias = {宏观:'macro', 'macro':'macro', 指数:'index', 'index':'index',
                 ETF:'etf', etf:'etf', 交易:'trade', 'trade':'trade'};
  Object.entries(State.S.today_new||{}).forEach(([k,v])=>{
    const key = alias[k] || alias[String(k).toLowerCase()];
    if(key) out[key] += Number(v)||0;
  });
  return out;
}
const summaryCard = (ic, color, title, sub, vals) => `<div class="col-sm-12 col-lg-6"><div class="stat-card stat-card-wide summary-card">
  <div class="summary-head"><div class="ic ${color}"><i class="ti ti-${ic}"></i></div><div><div class="summary-title">${title}</div><div class="summary-sub">${sub}</div></div></div>
  <div class="summary-grid">${CATS4.map(([k,lbl,icn,tc])=>`<div class="summary-cell"><div class="summary-cell-ic ${icn}"><i class="ti ti-${ic}"></i></div><div class="summary-cell-val ${tc}" data-summary-cell="${k}">${fmt(vals?.[k]??0)}</div><div class="summary-cell-lbl">${lbl}</div></div>`).join('')}</div>
</div></div>`;
/* 两张汇总卡片统一构造，供初次渲染与定时刷新共用 */
function summaryCards(){
  return statRow(
    summaryCard('database','ic-blue','采集数量汇总','已入库数据行数 · 交易按6张原始表合计',
      {macro:State.S.macro_rows, index:State.S.index_rows, etf:State.S.etf_rows, trade:tradeRawTotal()})
    + summaryCard('calendar-plus','ic-purple','当日净新增汇总', NET_SUMMARY_SUB, todayNewByCat())
  );
}

/* ---------------- 表格外壳 / 分页计算：通用纯函数 ----------------
 * 说明：各表格的列定义、单元格渲染差异很大（状态标签、勾选框、展开行等），
 * 强行统一列逻辑风险高；这里只抽取"外壳 HTML"和"分页状态计算"这两块真正重复、
 * 且产出字节级相同结果的纯逻辑，复杂表格自行渲染单元格后仍调用同一外壳。
 */

/* 表格外壳：包一层 .table-responsive > table.table.table-hover。
 * 传入的 headHtml/bodyHtml 已由调用方渲染好，本函数不改变其内容，输出与原各处一致。
 *  - headHtml: 可传完整 `<thead>...` 片段；传空串则省略表头（用于纯数据小表）。
 *  - bodyHtml: `<tr>` 拼接串（不含 tbody 标签）。
 */
const tableShell = (headHtml, bodyHtml) =>
  `<div class="table-responsive"><table class="table table-hover">${headHtml}<tbody>${bodyHtml}</tbody></table></div>`;

/* 分页状态归一：给定行数与每页大小，纠正越界页码，返回切片与总页数。
 * 各表分页语义一致（页码从 1 开始、越界回落到末页），抽出一处避免复制粘贴。
 */
function paginate(rows, page, size){
  const total = rows.length;
  const pages = Math.max(1, Math.ceil(total / Math.max(1, size)));
  const cur = Math.min(Math.max(1, Number(page) || 1), pages);
  const start = (cur - 1) * size;
  return { total, pages, page: cur, slice: rows.slice(start, start + size) };
}

const tbl = (cols, rows, opts={}) => {
  // breakUnit：把「融资余额(亿)」拆成两行显示（名称 / 单位），
  // 与东方财富数据中心的表头一致；只在需要窄列整齐的页面开启。
  const unitRe = opts.breakUnit ? /^(.+?)\(([^()]+)\)$/ : null;
  const headLabel = (c, withIcon=false) => {
    const text = esc(c);
    const m = unitRe && text.match(unitRe);
    const body = m ? `${m[1]}<br><span class="em-unit">(${m[2]})</span>` : text;
    return withIcon ? `${body} ` : body;
  };
  // 股指期货持仓与基差预览：两行分组表头（与东财持仓结构表一致）
  const FUT_GROUPS = [
    {label:'交易日期', keys:['交易日期']},
    {label:'品种', keys:['品种']},
    {label:'品种名称', keys:['品种名称']},
    {label:'基准指数代码', keys:['基准指数代码']},
    {label:'主力合约', keys:['主力合约']},
    {label:'多头持仓(手)', children:[['多单量(手)','多单量'],['多单增减(手)','增减']]},
    {label:'空头持仓(手)', children:[['空单量(手)','空单量'],['空单增减(手)','增减']]},
    {label:'净仓位(手)', keys:['净仓位(手)']},
    {label:'基准指数与股指期货', children:[
      ['期指结算价(点)','期指结算价'],['基准指数(点)','基准指数'],
      ['指数涨跌(点)','指数涨跌'],['基差(点)','基差']]},
    {label:'数据来源', keys:['数据来源']},
    {label:'采集时间', keys:['采集时间']},
  ];
  const futKeys = FUT_GROUPS.flatMap(g=>g.children ? g.children.map(x=>x[0]) : g.keys);
  const futDeltaCols = new Set(['多单增减(手)', '空单增减(手)', '净仓位(手)']);
  const useFutGroup = !!opts.groupedFutures && cols.length===futKeys.length
    && futKeys.every((k,i)=>cols[i]===k);
  let h;
  if(useFutGroup){
    const r1 = [], r2 = [];
    FUT_GROUPS.forEach((g,gi)=>{
      if(g.children){
        r1.push(`<th colspan="${g.children.length}" class="tbl-group-head">${esc(g.label)}</th>`);
        g.children.forEach(([key,sub])=>r2.push(
          `<th class="tbl-sub-head${futDeltaCols.has(key)?' fut-delta':''}">${esc(sub)}</th>`));
      }else{
        const sortable = opts.sortFirst && gi===0;
        const inner = sortable
          ? (()=>{ const ord=opts.sortOrder||'desc'; const icon=ord==='asc'?'↑':'↓';
              const next=ord==='asc'?'降序':'升序';
              return `<button class="th-sort" data-act="sort-date" data-kind="${esc(opts.sortFirst)}" title="点击切换日期${next}">${esc(g.label)}<span class="sort-ico">${icon}</span></button>`;
            })()
          : esc(g.label);
        const deltaCls = futDeltaCols.has(g.keys[0]) ? ' fut-delta' : '';
        r1.push(`<th rowspan="2" class="${deltaCls.trim()}">${inner}</th>`);
      }
    });
    h = `<thead><tr>${r1.join('')}</tr><tr>${r2.join('')}</tr></thead>`;
  }else{
    const headCells = [...(opts.expand?['<th></th>']:[]), ...cols.map((c,ci)=>{
      if(opts.sortFirst && ci===0){
        const ord = opts.sortOrder||'desc';
        const icon = ord==='asc'?'↑':'↓';
        const next = ord==='asc'?'降序':'升序';
        return `<th><button class="th-sort" data-act="sort-date" data-kind="${esc(opts.sortFirst)}" title="点击切换日期${next}">${headLabel(c,true)}<span class="sort-ico">${icon}</span></button></th>`;
      }
      return `<th>${headLabel(c)}</th>`;
    }), ...(opts.action?['<th>操作</th>']:[])];
    h = `<thead><tr>${headCells.join('')}</tr></thead>`;
  }
  const b = rows.map((r,i)=>{
    const lead = opts.expand ? `<td><button class="btn btn-sm" data-act="row-expand" data-i="${i}">▸</button></td>` : '';
    const clipCls = opts.wrap ? 'cell-wrap' : 'cell-clip';
    const cells = r.map((v,ci)=>{
      const deltaCls = (useFutGroup && futDeltaCols.has(cols[ci])) ? ' fut-delta' : '';
      return `<td class="${deltaCls.trim()}"><div class="${clipCls}">${v}</div></td>`;
    }).join('');
    const tail = opts.action ? `<td><button class="btn btn-sm" data-act="${esc(opts.action)}" data-i="${i}">${esc(opts.actionLabel||'操作')}</button></td>` : '';
    return `<tr${opts.fail&&String(r[opts.fail]).includes('失败')?' class="row-fail"':''}>${lead}${cells}${tail}</tr>`;
  }).join('');
  return tableShell(h, b);
};
const pagerBar = (total=0, page=1, pages=1, scope='', size=25) => {
  const cur = Math.max(1, page), all = Math.max(1, pages);
  const from = Math.max(1, Math.min(cur-2, all-4));
  const nums = Array.from({length:Math.min(5,all)},(_,i)=>from+i);
  return `<div class="pager" data-pager data-scope="${esc(scope)}">共 <b>${fmt(total)}</b> 条 · `+
    `<span class="pgn" data-act="page-first">«</span><span class="pgn" data-act="page-prev">‹</span>`+
    nums.map(n=>`<span class="pg ${n===cur?'active':''}" data-act="page-go" data-p="${n}">${n}</span>`).join('')+
    `<span class="pgn" data-act="page-next">›</span><span class="pgn" data-act="page-last">»</span> 每页 `+
    `<select class="form-select" data-page-size data-scope="${esc(scope)}" style="width:82px;padding:2px 4px">`+
    [25,50,100].map(n=>`<option value="${n}" ${n===size?'selected':''}>${n} 行/页</option>`).join('')+`</select></div>`;
};
const rangeQuick = (prefix, active=12) => `<span class="seg">${[[6,'近半年'],[12,'近1年'],[36,'近3年'],[60,'近5年'],[120,'近10年']].map(([m,n])=>`<button class="seg-btn ${m===active?'active':''}" data-act="range" data-prefix="${prefix}" data-months="${m}">${n}</button>`).join('')}</span>`;
function previewCodeOptions(kind){
  if(kind==='macro'){
    // 公募基金行业：27 项 AMAC 指标合并为一个选项，选中后按 AMAC_ 前缀查全部数据。
    const items = State.CATALOG.macro||[];
    const grouped = items.filter(x=>x.category==='公募基金行业');
    const opts = items.filter(x=>x.category!=='公募基金行业')
      .map(x=>({v:x.code, l:`${x.name}（${x.code}）`}));
    if(grouped.length) opts.unshift({v:'AMAC_FUND_GROUP', l:`公募基金行业（${grouped.length} 项，合并查看）`});
    return opts;
  }
  if(kind==='etf') return (State.ETF_CFG.items||[]).map(x=>({v:x.code, l:`${x.code} ${x.name||''}`.trim()}));
  if(kind==='index') return (State.INDEX_CFG.items||[]).map(x=>({v:x.code, l:`${x.code} ${x.name||''}`.trim()}));
  if(kind==='trade') return [['exchange','交易所概况'],['margin','两融账户'],['snapshot','全A个股快照'],['breadth','涨跌家数'],['congestion','成交集中度'],['risk_premium','权益溢价（7 指标）'],['index_pe','估值（指数PE）'],['index_pb','估值（指数PB）'],['index_roe','估值（指数ROE）'],['bond_yield','国债收益率'],['index_futures','股指期货持仓与基差'],['high_low','20/60/120日新高新低'],['ma_stats','5/20/60日均线统计'],['hs300_dd','沪深300回撤超50%占比'],['fear_greed','恐贪指数']].map(([v,l])=>({v,l}));
  return [];
}
/* 精确采集代码下拉项：交易类别补充采集专用标签（预览 Tab 仍用 previewCodeOptions） */
function precCodeOptions(kind){
  if(kind==='trade'){
    return [['exchange','交易所概况'],['margin','两融账户'],['snapshot','全A个股快照'],['breadth','涨跌家数'],['congestion','成交集中度'],['risk_premium','权益溢价与指数估值（35 项可选）'],['bond_yield','国债收益率'],['index_futures','股指期货持仓与基差'],['index_roe','指数ROE_TTM（日频 11 指数）'],['high_low','20/60/120日新高新低（日频）'],['ma_stats','5/20/60日均线统计（日频）'],['hs300_dd','沪深300回撤超50%占比（日频）'],['fear_greed','恐贪指数（日频）']].map(([v,l])=>({v,l}));
  }
  if(kind==='macro'){
    // 公募基金行业在精确采集里表示「采集全部 AMAC 指标」，不沿用预览的「合并查看」文案
    return previewCodeOptions(kind).map(o=>o.v==='AMAC_FUND_GROUP'
      ? {...o, l:o.l.replace('合并查看','采集全部')} : o);
  }
  return previewCodeOptions(kind);
}
/* 精确采集代码下拉：首项“全部”，其后为具体指标/标的（value=代码） */
function precCodeOptionsHtml(kind){
  const opts = precCodeOptions(kind);
  return `<option value="">全部（该类别全部）</option>` +
    opts.map(o=>`<option value="${esc(o.v)}">${esc(o.l)}</option>`).join('');
}
/* 日交易表名标签条：显式列出「有哪些表、当前在第几张」（含指数ROE_TTM、20/60/120日新高新低、5/20/60日均线统计、沪深300回撤超50%占比；A股总市值改在数据处理-交易计算展示）。
 * 原来只有一个「选择或输入代码」输入框，不展开下拉根本看不出可选范围，
 * 也看不出当前在看哪张表。样式沿用东财数据中心的浅蓝表头配色。 */
function tradeTableTabs(current){
  const cur = String(current||'exchange').toLowerCase();
  return `<div class="em-tabs" data-trade-tabs>` + previewCodeOptions('trade').map(o=>
    `<button class="em-tab ${o.v===cur?'active':''}" data-act="trade-tab" data-table="${esc(o.v)}">${esc(o.l)}</button>`
  ).join('') + `</div>`;
}
/* 权益溢价与指数估值（35 项）精确采集选择清单：与后端 premium_series.RISK_PREMIUM_SERIES 一致。
   支持任意勾选/单项采集；派生项（csi_dividend 与 4 条 *_fed）勾选后只重算派生值，不请求外部接口。 */
const PREMIUM_PICK_SERIES = [
  {code:'hs300_fed', name:'沪深300风险溢价', group:'权益溢价', type:'采集', unit:'%', src:'韭圈儿·股债性价比(equity-bond)'},
  {code:'wind_a_fed', name:'万得全A风险溢价', group:'权益溢价', type:'采集', unit:'%', src:'韭圈儿·股债性价比(equity-bond)'},
  {code:'hs300_dividend', name:'沪深300股息溢价', group:'权益溢价', type:'采集', unit:'%', src:'韭圈儿·股债性价比(equity-bond)'},
  {code:'wind_a_dividend', name:'万得全A股息溢价', group:'权益溢价', type:'采集', unit:'%', src:'韭圈儿·股债性价比(equity-bond)'},
  {code:'csi_dividend_fed', name:'中证红利风险溢价', group:'权益溢价', type:'采集', unit:'%', src:'韭圈儿·指数估值(premium_diff)'},
  {code:'csi_dividend_yield', name:'中证红利股息率', group:'权益溢价', type:'采集', unit:'%', src:'韭圈儿·指数估值(xilv)'},
  {code:'csi_dividend', name:'中证红利股息溢价', group:'权益溢价', type:'派生', unit:'%', src:'本地派生：当日股息率 − 当日 cn_10y'},
  {code:'sh_fed', name:'上证指数风险溢价', group:'权益溢价', type:'派生', unit:'%', src:'本地派生：1/pe_sh − 当日 cn_10y（PE>0 才生成）'},
  {code:'kc50_fed', name:'科创50风险溢价', group:'权益溢价', type:'派生', unit:'%', src:'本地派生：1/pe_kc50 − 当日 cn_10y（PE>0 才生成）'},
  {code:'cyb_fed', name:'创业板指风险溢价', group:'权益溢价', type:'派生', unit:'%', src:'本地派生：1/pe_cyb − 当日 cn_10y（PE>0 才生成）'},
  {code:'csi500_fed', name:'中证500风险溢价', group:'权益溢价', type:'派生', unit:'%', src:'本地派生：1/pe_csi500 − 当日 cn_10y（PE>0 才生成）'},
  {code:'pe_kc50', name:'科创50PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000688.SH)'},
  {code:'pe_cyb', name:'创业板指PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·399006.SZ)'},
  {code:'pe_sh', name:'上证指数PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000001.SH)'},
  {code:'pe_kczz', name:'科创综指PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000680.SH)'},
  {code:'pe_csi500', name:'中证500PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000905.SH)'},
  {code:'pe_csi1000', name:'中证1000PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000852.SH)'},
  {code:'pe_csi2000', name:'中证2000PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·932000.CSI)'},
  {code:'pe_ndx', name:'纳斯达克100PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·NDX.GI)'},
  {code:'pe_spx', name:'标普500PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·SPX.GI)'},
  {code:'pe_hs300', name:'沪深300PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000300.SH)'},
  {code:'pe_zzhl', name:'中证红利PE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·000922.CSI)'},
  {code:'pe_wind_a', name:'万得全APE', group:'指数PE', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pe·881001.WI)'},
  {code:'pb_kc50', name:'科创50PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000688.SH)'},
  {code:'pb_cyb', name:'创业板指PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·399006.SZ)'},
  {code:'pb_sh', name:'上证指数PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000001.SH)'},
  {code:'pb_kczz', name:'科创综指PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000680.SH)'},
  {code:'pb_csi500', name:'中证500PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000905.SH)'},
  {code:'pb_csi1000', name:'中证1000PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000852.SH)'},
  {code:'pb_csi2000', name:'中证2000PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·932000.CSI)'},
  {code:'pb_ndx', name:'纳斯达克100PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·NDX.GI)'},
  {code:'pb_spx', name:'标普500PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·SPX.GI)'},
  {code:'pb_hs300', name:'沪深300PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000300.SH)'},
  {code:'pb_zzhl', name:'中证红利PB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·000922.CSI)'},
  {code:'pb_wind_a', name:'万得全APB', group:'指数PB', type:'采集', unit:'倍', src:'韭圈儿·指数估值(pb·881001.WI)'},
];
function precSeriesPanelHtml(){
  const item = x=>`<div class="prec-series-item">
      <label title="${esc(x.code)}｜${esc(x.src)}｜单位 ${esc(x.unit)}｜${esc(x.type)}${x.type==='派生'?'（不请求外部接口）':''}"><input type="checkbox" data-prec-series value="${esc(x.code)}" checked> <span>${esc(x.name)}</span></label>
      <button type="button" class="prec-series-one" data-act="prec-one" data-code="${esc(x.code)}" title="仅采集${esc(x.name)}">采</button>
    </div>`;
  const grp = (name, title)=>`<div class="prec-series-group"><div class="prec-series-grp-title">${esc(title)}</div>
      <div class="prec-series-items">${PREMIUM_PICK_SERIES.filter(x=>x.group===name).map(item).join('')}</div></div>`;
  return `<div class="prec-series-panel" data-prec-series-panel hidden>
    <div class="prec-series-head">
      <b>权益溢价与指数估值（35 项）</b>
      <span class="hint">可任意勾选单独采集；派生项仅本地重算，不请求外部接口</span>
      <label class="prec-series-all"><input type="checkbox" data-prec-series-all checked> 全选</label>
      <span class="hint" data-prec-series-count>已选 35 / 35 项</span>
    </div>
    <div class="prec-series-groups">
      ${grp('权益溢价','权益溢价（11 项：6 采集 + 5 派生）')}
      ${grp('指数PE','指数估值 · PE（12 项：科技 / 上证 / 中小盘 / 海外 / 沪深300 / 中证红利 / 万得全A）')}
      ${grp('指数PB','指数估值 · PB（12 项：与 PE 同一指数清单）')}
    </div>
    <details class="prec-series-note">
      <summary>采集项说明（点击展开）</summary>
      <div class="prec-note-grid">
        <div>
          <b>权益溢价（11 项，单位 %）</b>
          <p><code>hs300_fed / wind_a_fed</code> 为沪深300、万得全A 的 FED 差值风险溢价率 = 1 ÷ 指数 PE(TTM) − 10 年期国债收益率；<code>hs300_dividend / wind_a_dividend</code> 为股息溢价率 = 指数股息率 − 10 年期国债收益率，均来自韭圈儿「股债性价比」接口。</p>
          <p><code>csi_dividend_fed</code>（风险溢价率，<code>metric=premium_diff</code>）与 <code>csi_dividend_yield</code>（股息率，<code>metric=xilv</code>）来自韭圈儿「指数估值」接口，标的 000922.CSI，源历史约 2016-12-21 起。<code>csi_dividend</code>（中证红利股息溢价率）为<b>派生项</b> = 当日股息率 − 当日 cn_10y；<code>sh_fed / kc50_fed / cyb_fed / csi500_fed</code> 为决策用派生 ERP = 1/PE_TTM − cn_10y（仅 PE&gt;0 有效），勾选后仅按所选区间本地重算，不请求外部接口。</p>
        </div>
        <div>
          <b>指数估值 · PE（12 项，单位 倍）</b>
          <p>均来自韭圈儿「指数估值」接口 <code>metric=pe</code>、<code>years2=10</code>，PE(TTM) = 指数总市值 ÷ 最近四个季度归母净利润之和；落库时 <code>risk_premium</code> 存 PE 倍数、<code>close</code> 存对应指数收盘、<code>ratio</code> 留空。</p>
          <p>科技：<code>pe_kc50</code> 科创50（000688.SH，源自 2019-12-31）、<code>pe_cyb</code> 创业板指（399006.SZ）、<code>pe_kczz</code> 科创综指（000680.SH，源自 2025-01-20）；上证：<code>pe_sh</code>（000001.SH）；中小盘：<code>pe_csi500</code>（000905.SH）、<code>pe_csi1000</code>（000852.SH）、<code>pe_csi2000</code>（932000.CSI，源自 2023-08-11）；海外：<code>pe_ndx</code> 纳斯达克100（NDX.GI）、<code>pe_spx</code> 标普500（SPX.GI）；决策辅助：<code>pe_hs300</code> 沪深300（000300.SH）、<code>pe_zzhl</code> 中证红利（000922.CSI）；全A：<code>pe_wind_a</code> 万得全A（881001.WI）。</p>
        </div>
        <div>
          <b>指数估值 · PB（12 项，单位 倍）</b>
          <p>均来自韭圈儿「指数估值」接口 <code>metric=pb</code>、<code>years2=10</code>，PB = 指数总市值 ÷ 最近一期归母净资产；与 PE 同一指数清单（12 指数）；落库时 <code>risk_premium</code> 存 PB 倍数、<code>close</code> 存对应指数收盘、<code>ratio</code> 留空。历史约 2017-01-03 起（科创综指 PB 自 2019-12-31、中证2000 自 2023-08-11）。</p>
        </div>
      </div>
      <div class="prec-note-foot">操作：勾选任意项后点「采集所选」只采勾选项；行尾「采」只采该 1 项。采集完成后仅重算所选序列的 6 窗口百分位；全选/默认不传 <code>series_codes</code> 时仍采集全部采集序列（30 个）。</div>
    </details>
  </div>`;
}
function precRowPanel(row){
  const next = row?.nextElementSibling;
  return next && next.matches && next.matches('[data-prec-series-panel]') ? next : null;
}
function precSelectedCodes(panel){
  return Array.from(panel?.querySelectorAll('[data-prec-series]:checked') || []).map(x=>x.value);
}
function syncPrecSeriesPanel(row){
  if(!row) return;
  const panel = precRowPanel(row); if(!panel) return;
  const cat = row.querySelector('[data-act="prec-cat"]')?.value || '';
  const code = row.querySelector('[data-prec-code]')?.value || '';
  const show = cat==='trade' && code==='risk_premium';
  panel.hidden = !show;
  const btn = row.querySelector('[data-act="collect-prec"]');
  if(!show){ if(btn) btn.textContent = '采集所选'; return; }
  const boxes = Array.from(panel.querySelectorAll('[data-prec-series]'));
  const picked = boxes.filter(b=>b.checked);
  const all = panel.querySelector('[data-prec-series-all]');
  if(all){ all.checked = picked.length===boxes.length; all.indeterminate = picked.length>0 && picked.length<boxes.length; }
  const cnt = panel.querySelector('[data-prec-series-count]');
  if(cnt) cnt.textContent = `已选 ${picked.length} / ${boxes.length} 项`;
  if(btn) btn.textContent = `采集所选（${picked.length} 项）`;
}
const filterBar = (kind='macro') => {
  const st = State.PREVIEW_STATE[kind] || {code:'',start:'',end:'',size:25,total:0};
  const opts = previewCodeOptions(kind);
  const listId = `filterCodeOptions-${esc(kind)}`;
  // 日交易的表名已由上方标签条承担，这里不再重复放代码输入框；
  // 股指期货表额外提供品种下拉筛选（默认全部），其余表不显示。
  const futVarOpts = [['IF','IF 沪深300股指期货'],['IH','IH 上证50股指期货'],
                      ['IC','IC 中证500股指期货'],['IM','IM 中证1000股指期货']];
  const isFutures = kind==='trade' && (st.code||'exchange')==='index_futures';
  const varietyCtrl = isFutures
    ? `<select class="form-select" data-filter-variety title="按品种筛选" style="width:156px">`+
        `<option value="">品种 · 全部</option>`+
        futVarOpts.map(([v,l])=>`<option value="${v}" ${v===(st.variety||'')?'selected':''}>${esc(l)}</option>`).join('')+
      `</select>`
    : '';
  const codeCtrl = kind==='trade' ? varietyCtrl
    : `<input class="prec-input" list="${listId}" data-filter-code placeholder="选择或输入代码" style="width:150px" value="${esc(st.code)}">`+
      `<datalist id="${listId}">${opts.map(o=>`<option value="${esc(o.v)}">${esc(o.l)}</option>`).join('')}</datalist>`;
  return `<div class="ctl-params" data-preview-filter data-kind="${esc(kind)}">`+
    codeCtrl+
    `<input class="prec-input" type="date" data-filter-start style="width:130px" value="${esc(st.start||State.LAST)}">`+
    `<span class="hint">~</span>`+
    `<input class="prec-input" type="date" data-filter-end style="width:130px" value="${esc(st.end||State.LAST)}">`+
    rangeQuick('data',12)+
    `<select class="form-select" data-filter-size style="width:88px">`+
      [25,50,100].map(n=>`<option value="${n}" ${n===st.size?'selected':''}>${n} 行/页</option>`).join('')+`</select>`+
    `<button class="btn btn-primary btn-sm" data-act="filter">筛选</button>`+
    `<button class="btn btn-sm" data-act="filter-reset">默认区间</button>`+
    `<span class="hint" data-filter-count>共 ${fmt(st.total)} 条</span></div>`;
};
/* ==========================================================================
 * 视图定义（覆盖原系统全部功能）
 * ========================================================================== */
/* 融资回报页签（页签名称去序号/「市场总量_」，回购与回购用途合并为「回购及用途」；后端下发同序元数据） */
const FINANCING_TAB_FALLBACK = [
  {id:'market_total',label:'市场总量'},
  {id:'placement_detail',label:'定增明细'},
  {id:'dividend_detail',label:'分红明细'},
  {id:'buyback_detail',label:'回购及用途'},
  {id:'reduction_detail',label:'减持明细'},
];
function finYearKey(y){
  const m = String(y||'').match(/^(\d{4})(\*?)$/);
  return m ? Number(m[1]) + (m[2] ? 0.5 : 0) : 99999;
}
function finYearOptionsHtml(selected){
  const years = State.PREVIEW_STATE.financing?.years || [];
  return years.map(y=>`<option value="${esc(y)}" ${y===selected?'selected':''}>${esc(y)}</option>`).join('');
}
function financingPreviewView(){
  const st = State.PREVIEW_STATE.financing || {};
  const tabs = (st.tables && st.tables.length) ? st.tables : FINANCING_TAB_FALLBACK;
  const active = st.table || 'market_total';
  const years = st.years || [];
  const start = st.startYear || (years[0] || '');
  const end = st.endYear || (years[years.length-1] || '');
  const total = Number(st.total) || 0;
  const countText = (years.length && total !== years.length)
    ? `筛选 ${total} / 共 ${years.length} 个年度`
    : `共 ${total || years.length} 个年度`;
  return `<div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> 融资回报</h3></div>
    <div class="card-body">
      <div class="em-tabs" data-financing-tabs>${tabs.map(t=>`<button type="button" class="em-tab ${t.id===active?'active':''}" data-act="financing-tab" data-table="${esc(t.id)}">${esc(t.label)}</button>`).join('')}</div>
      <div class="fin-filter">
        <label class="prec-field">年份区间</label>
        <select class="form-select" data-financing-start aria-label="起始年份">${years.length ? finYearOptionsHtml(start) : '<option value="">—</option>'}</select>
        <span class="hint">至</span>
        <select class="form-select" data-financing-end aria-label="结束年份">${years.length ? finYearOptionsHtml(end) : '<option value="">—</option>'}</select>
        <span class="hint">最近年份在前 · 默认每页 25 行</span>
        <div class="fin-meta">
          <span class="fin-pill" data-financing-count>${esc(countText)}</span>
          <span class="fin-pill star">2026* 为初步值</span>
          <button class="btn btn-sm" data-act="financing-reset" title="恢复全部年份">重置筛选</button>
          <button class="btn btn-primary btn-sm" data-act="financing-add"><i class="ti ti-plus"></i> 新增年度</button>
        </div>
      </div>
      <div data-preview-table="financing"></div>
      <div data-preview-pager="financing"></div>
      <div class="fin-foot">
        <span class="fin-legend scale"><i></i>蓝底列为规模指标：IPO募资 / 定增募资 / 分红总额 / 回购金额 / 大股东减持规模</span>
        <span class="sep">|</span>
        <span class="fin-legend calc"><i></i>青绿列为计算列：融资规模 = IPO募资 + 定增募资；回报规模 = 分红总额 + 注销式回购；净流入 = 分红总额 + 注销式回购 - (IPO募资 + 定增募资 + 大股东减持规模 + 股权激励等回购)（只读自动更新）</span>
        <span class="sep">|</span>
        <span class="fin-legend accent"><i></i>紫底列为注销占比%</span>
        <div class="fin-foot-note">股东减持口径：重要股东（持股 5%以上股东、控股股东及一致行动人、董监高及其亲属）减持股份参考市值合计（毛额，未扣除增持）；2016—2023 年 Wind、2024—2025 年 Choice/Wind、2026H1 上证报/Wind。</div>
      </div>
    </div></div>`;
}
function previewView(kind){
  if(kind==='financing') return financingPreviewView();
  const names = {macro:'宏观数据',etf:'ETF 日频',index:'指数日线',trade:'日交易',files:'输出文件'};
  const tabs = kind==='trade' ? tradeTableTabs(State.PREVIEW_STATE.trade.code) : '';
  const note = kind==='trade' ? '<div class="fear-greed-note" data-preview-note style="display:none"></div>' : '';
  return `<div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> ${names[kind]}</h3></div>
    <div class="card-body">${tabs}${note}<div style="margin-bottom:10px">${filterBar(kind)}</div>
    <div class="${kind==='trade'?'em-table':''}" data-preview-table="${kind}"></div><div data-preview-pager="${kind}"></div></div></div>`;
}
/* 采集量统计：采集指标选项（按采集类型级联，来自真实 collection_stat 行） */
function subcodeOptionsHtml(cat, current){
  const seen = new Map();
  (State.MONITOR_RAW.stats||[]).forEach(r=>{
    if(cat && String(r['类别口径']||'')!==cat) return;
    const code = String(r['细分口径']??'').trim();
    if(!code) return;
    if(!seen.has(code)) seen.set(code, r['名称']||'');
  });
  const arr = [...seen.entries()].sort((a,b)=>String(a[0]).localeCompare(String(b[0])));
  return `<option value="">采集指标 · 全部（${arr.length}）</option>`
    + arr.map(([code,name])=>`<option value="${esc(code)}" ${code===String(current)?'selected':''}>${esc(code)}${name?' '+esc(name):''}</option>`).join('');
}
function monitorView(kind){
  const names = {overview:'运行总览',failures:'失败明细',health:'接口健康度',detail:'调用明细',stats:'采集量统计'};
  const st = State.MONITOR_STATE[kind];
  const opts = (arr,val) => arr.map(([v,l])=>`<option value="${esc(v)}" ${v===val?'selected':''}>${l}</option>`).join('');
  // 采集量统计：采集类型=宏观/指数/ETF/交易，采集指标=对应细分口径（级联）
  const cats = kind==='stats'
    ? [['','采集类型 · 全部'],['宏观','宏观指标'],['指数','指数'],['ETF','ETF'],['交易','交易']]
    : [['','全部类别'],['宏观','宏观'],['ETF','ETF'],['指数','指数'],['交易','交易']];
  const states = [['','全部状态'],['success','成功'],['failed','失败']];
  const subcodeHtml = kind==='stats' ? `<label class="prec-field">采集指标</label><select class="form-select" data-mon-subcode style="width:190px" ${st.category?'':'disabled'}>${subcodeOptionsHtml(st.category, st.subcode)}</select>` : '';
  return statRow(
      statCard('api','ic-blue',fmt(State.S.today_calls),'今日调用','全通道','')+
      statCard('circle-check','ic-green',fmt(Math.max(0,(State.S.today_calls||0)-(State.S.today_failed||0))),'今日成功',`成功率 ${State.S.today_calls?Math.round(((State.S.today_calls)-(State.S.today_failed||0))/State.S.today_calls*100):100}%`,'t-green')+
      statCard('circle-x','ic-red',fmt(State.S.today_failed||0),'今日失败',`占今日 ${State.S.today_calls?Math.round((State.S.today_failed||0)/State.S.today_calls*100):0}%`,'t-orange')+
      statCard('calendar','ic-purple',State.LAST,'最新交易日','',''))
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-activity" style="color:var(--blue)"></i> ${names[kind]}</h3>
      ${kind==='failures'?`<button class="btn btn-warn btn-sm" style="margin-left:auto" data-act="retry-all"><i class="ti ti-rotate-clockwise"></i> 批量重跑</button>`:''}
      <button class="btn btn-sm" ${kind!=='failures'?'style="margin-left:auto"':''} data-act="export" data-k="monitor"><i class="ti ti-file-export"></i> 导出监控</button>
      <button class="btn btn-danger btn-sm" data-act="monitor-clean-toggle"><i class="ti ti-eraser"></i> 清理监控</button></div>
    <div class="card-body">
      <div class="card" data-monitor-clean style="display:none;background:#132842;margin-bottom:12px"><div class="card-body">
        <div class="ctl-params" style="margin-bottom:8px"><label class="prec-field">时间范围</label><input class="prec-input" type="date" data-mc-start style="width:130px" value="${esc(State.WEEK_START)}"><span class="hint">~</span><input class="prec-input" type="date" data-mc-end style="width:130px" value="${esc(TODAY)}">
          <select class="form-select" style="width:100px"><option>全部状态</option><option>成功</option><option>失败</option></select>
          <select class="form-select" style="width:110px"><option>全部类型</option><option>全量</option><option>定时</option></select>
          <select class="form-select" style="width:90px"><option>全部类别</option><option>宏观</option><option>ETF</option></select></div>
        <div class="ctl-params" style="margin-bottom:8px"><label class="prec-field">关键词 <span class="muted-inline">接口名 / 接口键 / 失败原因</span></label><input class="prec-input" placeholder="留空不限" style="width:220px"></div>
        <div class="ctl-params"><button class="btn btn-sm" data-act="mc-preview">预览影响</button><button class="btn btn-danger btn-sm" data-act="mc-exec">执行清理</button><button class="btn btn-sm" data-act="mc-reset">重置</button></div>
        <div class="clean-result" data-mc-result>—</div></div></div>
      <div class="ctl-params" style="margin-bottom:10px" data-monitor-filter data-kind="${kind}">
        <input class="prec-input" data-mon-keyword placeholder="接口名/接口键/失败原因 关键词" style="width:200px" value="${esc(st.keyword)}">
        ${kind==='stats'?'<label class="prec-field">采集类型</label>':''}<select class="form-select" data-mon-category ${kind==='stats'?'data-stat-dim1':''} style="width:${kind==='stats'?'125':'105'}px">${opts(cats,st.category)}</select>
        ${subcodeHtml}
        <select class="form-select" data-mon-status style="width:100px">${opts(states,st.status)}</select>
        <input class="prec-input" type="date" data-mon-start style="width:125px" value="${esc(st.start)}">
        <span class="hint">~</span><input class="prec-input" type="date" data-mon-end style="width:125px" value="${esc(st.end)}">
        <select class="form-select" data-mon-size style="width:88px">${[25,50,100].map(n=>`<option value="${n}" ${n===st.size?'selected':''}>${n} 行/页</option>`).join('')}</select>
        <button class="btn btn-primary btn-sm" data-act="monitor-filter"><i class="ti ti-filter"></i> 筛选</button>
        <button class="btn btn-sm" data-act="monitor-reset">重置</button>
        <span class="hint" data-filter-count>共 ${fmt(State.MONITOR_RAW[kind].length)} 行</span>${kind==='failures'?'<span class="hint">失败明细每行可单独重跑</span>':''}</div>
      <div data-monitor-table="${kind}"></div><div data-monitor-pager="${kind}"></div></div></div>`;
}
const MONITOR_HEADERS = {
  overview:['运行ID','运行日期','运行时间','运行类型','接口调用数','成功数','失败数','成功率(%)','总耗时(秒)'],
  failures:['任务ID','失败日期','运行时间','运行ID','类别','接口名称','调用参数','尝试次数','失败原因','重跑结果','失败详情'],
  health:['接口键','接口名称','类别','累计调用','成功数','失败数','成功率(%)','最近失败日期','最近失败原因'],
  detail:['运行日期','运行时间','运行ID','运行类型','类别','接口键','接口名称','调用参数','状态','尝试次数','数据行数','失败原因','耗时(秒)'],
  stats:['运行日期','运行ID','运行类型','类别口径','细分口径','名称','采集行数','统计时间'],
};
// 采集量统计表头显示名：数据键名保持 类别口径/细分口径 不变（导出/筛选依赖），仅改界面文案
const MONITOR_HEADER_LABELS = {'类别口径':'采集类型', '细分口径':'采集指标'};
const monitorHeaderLabel = c => MONITOR_HEADER_LABELS[c] || c;
function monitorStatus(row, kind){
  if(kind==='failures') return 'failed';
  if(row['状态'] != null && row['状态'] !== '') return String(row['状态']);
  if(row['失败数'] != null) return Number(row['失败数'])>0 ? 'failed' : 'success';
  return '';
}
function monitorFilteredRows(kind){
  const st = State.MONITOR_STATE[kind];
  const kw = String(st.keyword||'').trim().toLowerCase();
  return (State.MONITOR_RAW[kind]||[]).filter(r=>{
    if(kw && !Object.values(r).some(v=>String(v ?? '').toLowerCase().includes(kw))) return false;
    if(st.category && String(r['类别']||r['类别口径']||'')!==st.category) return false;
    if(kind==='stats' && st.subcode && String(r['细分口径']||'')!==st.subcode) return false;
    if(st.status && monitorStatus(r,kind)!==st.status) return false;
    const date = String(r['运行日期']||r['失败日期']||r['最近失败日期']||r['运行时间']||'').slice(0,10);
    if(st.start && date && date<st.start) return false;
    if(st.end && date && date>st.end) return false;
    return true;
  });
}
function renderMonitorTable(kind){
  const box=document.querySelector(`[data-monitor-table="${kind}"]`); if(!box) return;
  const st=State.MONITOR_STATE[kind], rows=monitorFilteredRows(kind);
  const size=Math.min(Math.max(1,Number(st.size)||25),100);
  const pg=paginate(rows, st.page, size);
  st.page=pg.page;
  const slice=pg.slice;
  const cols=MONITOR_HEADERS[kind]||[];
  const view=box.closest('.view');
  const hint=view?.querySelector('[data-filter-count]');
  const active=['keyword','run_type','category','status','start','end'].some(k=>st[k]);
  if(hint) hint.textContent=`${active?'筛选后':'共'} ${fmt(rows.length)} 行`;
  if(!slice.length){ box.innerHTML='<p class="hint">无匹配记录，请调整筛选条件</p>'; return; }
  const headCells=(kind==='overview'?['']:[]).concat(cols,kind==='failures'?['操作']:[]);
  const body=slice.map(r=>{
    const status=monitorStatus(r,kind);
    const fail=status==='failed' || !!(r['失败原因'] && !String(r['重跑结果']||'').startsWith('已'));
    let cells=cols.map(c=>{
      const v=r[c]==null?'':String(r[c]);
      let inner=v?`<div class="cell-clip" title="${esc(v)}">${esc(v)}</div>`:'<span class="hint">—</span>';
      if(c==='状态') inner=`<span class="tag ${status==='success'?'success':'failed'}">${status==='success'?'成功':'失败'}</span>`;
      if(c==='重跑结果' && v) inner=`<span class="tag ${v.startsWith('已')?'success':'failed'}">${esc(v)}</span>`;
      if(c==='成功率(%)' && v) inner=`<span class="${Number(v)>=100?'up':'down'}">${esc(v)}%</span>`;
      return `<td>${inner}</td>`;
    }).join('');
    if(kind==='overview'){
      const runId=esc(r['运行ID']||'');
      cells=`<td><button class="btn btn-sm" data-act="monitor-expand" data-run-id="${runId}">▸</button></td>`+cells;
      return `<tr class="${fail?'row-fail':''}">${cells}</tr>`;
    }
    if(kind==='failures'){
      const done=String(r['重跑结果']||'').startsWith('已重跑成功');
      cells+=`<td><button class="btn btn-sm" data-act="retry-one" data-task-id="${esc(r['任务ID']||'')}">${done?'再次重跑':'重跑此条'}</button></td>`;
    }
    return `<tr class="${fail?'row-fail':''}">${cells}</tr>`;
  }).join('');
  box.innerHTML=tableShell(`<thead><tr>${headCells.map(c=>`<th>${esc(monitorHeaderLabel(c))}</th>`).join('')}</tr></thead>`, body);
}
function renderMonitorPager(kind){
  const box=document.querySelector(`[data-monitor-pager="${kind}"]`); if(!box) return;
  const st=State.MONITOR_STATE[kind], rows=monitorFilteredRows(kind);
  const size=Math.min(Math.max(1,Number(st.size)||25),100);
  const pages=Math.max(1,Math.ceil(rows.length/size));
  if(st.page>pages) st.page=pages;
  box.innerHTML=pagerBar(rows.length,st.page,pages,'mon:'+kind,size);
}
function monitorGo(kind,page,size){
  const st=State.MONITOR_STATE[kind]; if(!st) return;
  st.page=Math.max(1,Number(page)||1);
  if(size) st.size=Math.min(Math.max(1,Number(size)||25),100);
  renderMonitorTable(kind); renderMonitorPager(kind);
}
function finFormatValue(v, col){
  if(v===null || v===undefined || v==='') return '<span class="fin-dash">—</span>';
  const n = Number(v);
  if(!isFinite(n)) return esc(String(v));
  if(col && col.key==='net_inflow'){
    const txt = n.toLocaleString('en-US',{maximumFractionDigits:2});
    const cls = n>0 ? 'fin-inflow-pos' : (n<0 ? 'fin-inflow-neg' : '');
    return cls ? `<span class="${cls}">${txt}</span>` : txt;
  }
  if(col && col.unit==='%') return `<span class="fin-pct">${n.toFixed(1)}%</span>`;
  return n.toLocaleString('en-US',{maximumFractionDigits:2});
}
function financingTableHtml(){
  const st = State.PREVIEW_STATE.financing || {};
  const cols = st.columns || [], rows = st.rows || [];
  if(!cols.length) return '<p class="hint">加载中…</p>';
  const colCls = col => [col.kind==='calc'?'fin-calc':'', col.scale?'fin-scale':'', col.accent?'fin-accent':'']
    .filter(Boolean).join(' ');
  const head = '<tr><th>年份</th>' + cols.map(col=>{
    const cls = colCls(col);
    if(col.kind==='calc'){
      return `<th class="${cls}" title="${esc(col.tooltip||col.formula||'')}">${esc(col.label)}<em class="fin-calc-tag">计算</em></th>`;
    }
    return `<th class="${cls}">${esc(col.label)}</th>`;
  }).join('') + '<th class="fin-act-head">操作</th></tr>';
  let body;
  if(!rows.length){
    const msg = (st.years||[]).length
      ? '当前年份区间内没有数据，请调整年份区间或点击「重置筛选」'
      : '暂无融资回报数据，请前往「数据采集 → 采集控制台」导入模板';
    body = `<tr><td class="fin-empty" colspan="${cols.length+2}">${msg}</td></tr>`;
  } else {
    body = rows.map(r=>{
      const vals = r.values || {};
      const tds = cols.map(col=>{
        const cls = colCls(col);
        const tip = col.kind==='calc' ? ` title="${esc(col.tooltip||col.formula||'')}"` : '';
        return `<td class="${cls}"${tip}>${finFormatValue(vals[col.key], col)}</td>`;
      }).join('');
      const year = esc(r.year||'');
      return `<tr class="${r.preliminary?'fin-prelim':''}">
        <td>${year}${r.preliminary?'<span class="fin-star">初步</span>':''}</td>${tds}
        <td class="fin-act"><button type="button" class="fin-link" data-act="financing-edit" data-year="${year}">编辑</button><button type="button" class="fin-link del" data-act="financing-delete" data-year="${year}">删除</button></td></tr>`;
    }).join('');
  }
  return `<div class="table-responsive fin-table-wrap"><table class="table fin-table"><thead>${head}</thead><tbody>${body}</tbody></table></div>`;
}
function renderPreviewTable(kind){
  if(kind==='financing'){
    const view = byId('v-prev-financing'); if(!view) return;
    const box = view.querySelector('[data-preview-table="financing"]'); if(!box) return;
    box.innerHTML = financingTableHtml();
    const st = State.PREVIEW_STATE.financing || {};
    const titleEl = view.querySelector('[data-financing-title]');
    if(titleEl) titleEl.textContent = st.title || '';
    const countEl = view.querySelector('[data-financing-count]');
    if(countEl){
      const total = Number(st.total)||0, all = (st.years||[]).length;
      countEl.textContent = all ? (total===all ? `共 ${all} 个年度` : `筛选 ${total} / 共 ${all} 个年度`) : `共 ${total} 个年度`;
    }
    return;
  }
  const box=document.querySelector(`[data-preview-table="${kind}"]`); if(!box) return;
  if(kind==='trade'){
    // 恐贪指数页签：注释 0–100 数值范围与情绪五档含义（其余表隐藏）
    const note = document.querySelector('#v-prev-trade [data-preview-note]');
    if(note){
      const tc = State.PREVIEW_STATE.trade?.code || 'exchange';
      if(tc === 'fear_greed'){
        const moods = (typeof BREADTH_MOODS !== 'undefined') ? BREADTH_MOODS : [];
        const moodLegend = moods.map(m=>`<span class="mood-pill" `
          + `style="color:${m.color};background:${m.color}22;border:1px solid ${m.color}66">`
          + `${m.lo}–${m.hi} ${esc(m.label)}</span>`).join(' ');
        note.innerHTML = '<b>恐贪指数范围含义</b>：取值 <code>0–100</code>，数值越低越恐惧、越高越贪婪，'
          + '<code>50</code> 为多空中立；情绪五档：'
          + (moodLegend || '<code>0–10 极度恐惧</code> / <code>10–30 恐惧</code> / '
            + '<code>30–70 中立</code> / <code>70–90 贪婪</code> / <code>90–100 极度贪婪</code>')
          + '（下方表格按档位着色区分；情绪档位为展示派生，不落库）。仅采集恐贪指数本身，不含上证指数收盘与构成因子。';
        note.style.display = '';
      }else{
        note.innerHTML = '';
        note.style.display = 'none';
      }
    }
  }
  const [cols,rows]=State.DATA_TABS[kind]||[[],[]];
  const sortOpts = kind==='files' ? {} : {sortFirst:kind, sortOrder:State.PREVIEW_STATE[kind]?.order||'desc'};
  // 两融表列名都带单位（融资余额(亿) 这类），按东财页面拆成「名称 / 单位」两行
  const tradeCode = kind==='trade' ? (State.PREVIEW_STATE.trade?.code||'exchange') : '';
  const breakUnit = tradeCode==='margin';
  const groupedFutures = tradeCode==='index_futures';
  box.innerHTML=rows.length ? tbl(cols,rows,{...sortOpts, breakUnit, groupedFutures, action:kind==='files'?'download':null,actionLabel:'下载'})
    : '<p class="hint">暂无数据，请调整筛选条件</p>';
}
function renderPreviewPager(kind){
  if(kind==='financing'){
    const view = byId('v-prev-financing'); if(!view) return;
    const box = view.querySelector('[data-preview-pager="financing"]'); if(!box) return;
    const st = State.PREVIEW_STATE.financing; if(!st) return;
    box.innerHTML = pagerBar(st.total, st.page, st.pages, 'prev:financing', st.size);
    return;
  }
  const box=document.querySelector(`[data-preview-pager="${kind}"]`); if(!box) return;
  const st=State.PREVIEW_STATE[kind]; if(!st) return;
  box.innerHTML=pagerBar(st.total,st.page,st.pages,'prev:'+kind,st.size);
  // 同步当前视图顶部筛选条计数，避免快捷范围/排序后仍显示旧总数
  const filterBar = document.querySelector(`[data-preview-filter][data-kind="${kind}"]`);
  const cnt = filterBar?.querySelector('[data-filter-count]');
  if(cnt) cnt.textContent = `共 ${fmt(st.total)} 条`;
  if(kind==='mktcap'){
    const mc = document.querySelector('[data-trade-mktcap-card] [data-mktcap-count]');
    if(mc) mc.textContent = `共 ${fmt(st.total)} 条`;
  }
}
function previewGo(kind,page,size){
  const st=State.PREVIEW_STATE[kind]; if(!st) return;
  st.page=Math.max(1,Number(page)||1);
  if(size){ st.size=Math.min(Math.max(1,Number(size)||25),100); st.page=1; }
  if(kind==='financing'){
    loadPreview('financing',{table:st.table, page:st.page, page_size:st.size,
      start_year:st.startYear, end_year:st.endYear})
      .then(()=>rerenderView(State.curView));
    return;
  }
  loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety})
    .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); });
}
/* ETF 标的配置：本地多条件查询 + 分页 */
function etfCfgFilteredRows(){
  const kw = (State.ETF_CFG_STATE.keyword||'').trim().toLowerCase();
  const tag = State.ETF_CFG_STATE.tag||'';
  return (State.ETF_CFG.items||[]).filter(x=>{
    const hitKw = !kw || String(x.code).includes(kw) || String(x.name||'').toLowerCase().includes(kw);
    const hitTag = !tag || (x.tags||[]).includes(tag);
    return hitKw && hitTag;
  });
}
function renderEtfCfgTable(){
  const box = document.querySelector('[data-etfcfg-table]'); if(!box) return;
  const rows = etfCfgFilteredRows();
  const size = Math.max(1,Number(State.ETF_CFG_STATE.size)||10);
  const pg = paginate(rows, State.ETF_CFG_STATE.page, size);
  State.ETF_CFG_STATE.page = pg.page;
  State.ETF_CFG_STATE.pages = pg.pages; State.ETF_CFG_STATE.total = rows.length;
  const slice = pg.slice;
  const cols = ['代码','名称','标签','上市日期','操作'];
  const head = `<thead><tr>${cols.map((c,i)=>`<th${i===4?' style="width:150px"':''}>${esc(c)}</th>`).join('')}</tr></thead>`;
  const body = slice.map(x=>`<tr>
    <td><div class="cell-clip">${esc(x.code)}</div></td>
    <td><div class="cell-clip">${esc(x.name||'')}</div></td>
    <td><div class="cell-clip">${esc((x.tags||[]).join('、')||'—')}</div></td>
    <td><div class="cell-clip">${esc(x.listing_date||'—')}</div></td>
    <td><button class="btn btn-sm" data-act="etf-tag-edit" data-code="${esc(x.code)}"><i class="ti ti-tags"></i> 配置标签</button> <button class="btn btn-sm" data-act="etf-row-remove" data-code="${esc(x.code)}">删除</button></td>
  </tr>`).join('');
  box.innerHTML = slice.length
    ? tableShell(head, body)
    : '<p class="hint">无匹配的 ETF 标的，请调整查询条件</p>';
  const cnt = document.querySelector('[data-etfcfg-count]');
  if(cnt) cnt.textContent = `共 ${fmt(rows.length)} 条 / ${(State.ETF_CFG.items||[]).length} 只`;
  renderEtfCfgPager();
}
function renderEtfCfgPager(){
  const box = document.querySelector('[data-etfcfg-pager]'); if(!box) return;
  box.innerHTML = pagerBar(State.ETF_CFG_STATE.total||0, State.ETF_CFG_STATE.page||1, State.ETF_CFG_STATE.pages||1, 'cfg:etf', State.ETF_CFG_STATE.size||10);
}
function etfCfgGo(page, size){
  State.ETF_CFG_STATE.page = Math.max(1,Number(page)||1);
  if(size){ State.ETF_CFG_STATE.size = Math.min(Math.max(1,Number(size)||100),100); State.ETF_CFG_STATE.page = 1; }
  renderEtfCfgTable();
}
function hydrateTables(){
  Object.keys(State.MONITOR_STATE).forEach(k=>{ renderMonitorTable(k); renderMonitorPager(k); });
  Object.keys(State.PREVIEW_STATE).forEach(k=>{ renderPreviewTable(k); renderPreviewPager(k); });
  renderEtfCfgTable();
}
const DASH_TITLE = {macro:'中国宏观',macro_us:'美国宏观',fund:'基金行业',etf:'ETF 维度',trade:'市场成交与两融',glance:'市场速览',futures:'股指期货',breadth:'市场宽度与出清度',bond:'债券',valuation:'估值',financing:'融资回报'};
const DASH_SUB = {
  macro:'17 张图 · 统一日期联动 · 含图11 巴菲特指标（80% 分界线 / 100% 警戒线 + 下方合理区间）/ 图12 中美实际利率（0 分界线）/ 图13–图17 产成品存货、规上工业增加值、PMI、PMI剪刀差、工业产能利用率 · 自适应非0起点留白',
  macro_us:'4 张图 · 东方财富美国经济数据口径 · 统一日期联动',
  fund:'2 张图 · AMAC 公募基金月度统计 · 统一日期联动',
  etf:'汇金 / 黄金 / 宽基 · 顶部标签切换 · 日/周/月时间维度 · 日期联动',
  trade:'6 张图 · 图1–图6 共用所选日期区间 · 图5/图6 所选区间 10/50/90 分位线',
  futures:'4 品种 × 双口径（默认当前主力单合约 / 可切滚动主力）· 多空单量/净仓位 + 结算价/基准指数/基差 · 上下双图联动 · 横轴可滚动',
  bond:'4 张图 · 中国 / 美国国债收益率 + 中美国债利差 + 美债 10Y−2Y 利差 · 纵轴自适应 · 期限多选共用（1/2/5/10/30 年）',
  valuation:'',
};
/* 债券看板期限多选：后端一次给全 10 条序列，前端只控制显示哪几条。
   与 processors/dashboard.py 的 BOND_TERMS / DEFAULT_BOND_TERMS 保持一致。 */
// 第二列与后端 series.name 完全一致，renderDash 靠它匹配并过滤序列
const BOND_TERM_OPTIONS = [
  ['cn_1y','中国国债1年','中国',0], ['cn_2y','中国国债2年','中国',0],
  ['cn_5y','中国国债5年','中国',0], ['cn_10y','中国国债10年','中国',0],
  ['cn_30y','中国国债30年','中国',0],
  ['us_1y','美国国债1年','美国',1], ['us_2y','美国国债2年','美国',1],
  ['us_5y','美国国债5年','美国',1], ['us_10y','美国国债10年','美国',1],
  ['us_30y','美国国债30年','美国',1],
];
const BOND_DEFAULT_TERMS = ['cn_1y','cn_10y','us_1y','us_10y'];
const BOND_STATE_KEY = 'mdp_bond_terms';
/* 期限多选偏好：本地存过就沿用（剔除已下线的代码），否则用默认四项 */
function loadBondTerms(){
  try{
    const saved = JSON.parse(localStorage.getItem(BOND_STATE_KEY)||'null');
    if(Array.isArray(saved)){
      const valid = saved.filter(x=>BOND_TERM_OPTIONS.some(t=>t[0]===x));
      if(valid.length) return valid;
    }
  }catch(_){ /* 存储被禁用或内容损坏时回落到默认 */ }
  return [...BOND_DEFAULT_TERMS];
}
State.bondTerms = loadBondTerms();
function saveBondTerms(){ localStorage.setItem(BOND_STATE_KEY, JSON.stringify(State.bondTerms)); }
/* 勾选变化后同步下拉里的复选框与按钮文字（不重建整页，避免下拉被收起） */
function syncBondTermUi(){
  $$('[data-bond-term]').forEach(el=>{ el.checked = State.bondTerms.includes(el.dataset.bondTerm); });
  $$('[data-bond-term-label]').forEach(el=>{ el.textContent = bondTermLabel(); });
}
function bondTermLabel(){
  if(State.bondTerms.length === BOND_TERM_OPTIONS.length) return '全部 10 项';
  if(State.bondTerms.length === BOND_DEFAULT_TERMS.length
     && State.bondTerms.every(x=>BOND_DEFAULT_TERMS.includes(x))) return '1年 / 10年';
  return State.bondTerms.map(c=>BOND_TERM_OPTIONS.find(t=>t[0]===c)?.[1]||c).join('、');
}
function bondTermPicker(){
  const item = (code)=>{
    const t = BOND_TERM_OPTIONS.find(x=>x[0]===code);
    return `<label class="bond-term-item"><input type="checkbox" data-bond-term="${code}" ${State.bondTerms.includes(code)?'checked':''}>${esc(t[1])}</label>`;
  };
  const cn = BOND_TERM_OPTIONS.filter(t=>t[2]==='中国').map(t=>t[0]);
  const us = BOND_TERM_OPTIONS.filter(t=>t[2]==='美国').map(t=>t[0]);
  return `<div class="bond-term-picker" data-bond-picker>
    <button type="button" class="btn btn-sm bond-term-toggle" data-act="bond-term-toggle" aria-expanded="false" title="选择要展示的国债期限，可多选"><i class="ti ti-filter"></i> 期限：<b data-bond-term-label>${esc(bondTermLabel())}</b><i class="ti ti-chevron-down"></i></button>
    <div class="bond-term-menu" data-bond-menu hidden>
      <div class="bond-term-head"><b>国债期限</b><span class="hint">可多选，至少保留 1 项；利差图随已选期限联动</span></div>
      <div class="bond-term-cols">
        <div><div class="bond-term-grp">中国国债 · 中国图</div>${cn.map(item).join('')}</div>
        <div><div class="bond-term-grp">美国国债 · 美国图</div>${us.map(item).join('')}</div>
      </div>
      <div class="bond-term-foot"><button type="button" class="btn btn-sm" data-act="bond-term-reset">恢复默认（1年 / 10年）</button></div>
    </div>
  </div>`;
}
/* 基金行业图2分类多选：后端一次给全 7 类 × 净值/份额 序列，前端按 fund_type 过滤。
   选项名与后端 series.fund_type 完全一致。默认勾选股票基金 + 债券基金。 */
const FUND_TYPE_OPTIONS = ['股票基金','混合基金','债券基金','货币市场基金','QDII基金','FOF基金','其他基金'];
const FUND_DEFAULT_TYPES = ['股票基金','债券基金'];
const FUND_TYPE_STATE_KEY = 'mdp_fund_types';
/* 基金类型多选偏好：本地存过就沿用（剔除已下线的分类），否则默认股票 + 债券 */
function loadFundTypes(){
  try{
    const saved = JSON.parse(localStorage.getItem(FUND_TYPE_STATE_KEY)||'null');
    if(Array.isArray(saved)){
      const valid = saved.filter(x=>FUND_TYPE_OPTIONS.includes(x));
      if(valid.length) return valid;
    }
  }catch(_){ /* 存储被禁用或内容损坏时回落到默认 */ }
  return [...FUND_DEFAULT_TYPES];
}
State.fundTypes = loadFundTypes();
function saveFundTypes(){ localStorage.setItem(FUND_TYPE_STATE_KEY, JSON.stringify(State.fundTypes)); }
function syncFundTypeUi(){
  $$('[data-fund-type]').forEach(el=>{ el.checked = State.fundTypes.includes(el.dataset.fundType); });
  $$('[data-fund-type-label]').forEach(el=>{ el.textContent = fundTypeLabel(); });
}
function fundTypeLabel(){
  if(State.fundTypes.length === FUND_TYPE_OPTIONS.length) return '全部 7 类';
  if(State.fundTypes.length === FUND_DEFAULT_TYPES.length
     && State.fundTypes.every(x=>FUND_DEFAULT_TYPES.includes(x))) return '股票 / 债券';
  return State.fundTypes.join('、');
}
function fundTypePicker(){
  const item = (cn)=>`<label class="bond-term-item"><input type="checkbox" data-fund-type="${esc(cn)}" ${State.fundTypes.includes(cn)?'checked':''}>${esc(cn)}</label>`;
  const main = ['股票基金','混合基金','债券基金','货币市场基金'];
  const alt = ['QDII基金','FOF基金','其他基金'];
  return `<div class="bond-term-picker" data-fund-picker>
    <button type="button" class="btn btn-sm bond-term-toggle" data-act="fund-type-toggle" aria-expanded="false" title="选择要展示的基金类型，可多选"><i class="ti ti-filter"></i> 基金类型：<b data-fund-type-label>${esc(fundTypeLabel())}</b><i class="ti ti-chevron-down"></i></button>
    <div class="bond-term-menu" data-fund-menu hidden>
      <div class="bond-term-head"><b>基金类型（图2）</b><span class="hint">可多选，至少保留 1 项</span></div>
      <div class="bond-term-cols">
        <div><div class="bond-term-grp">境内基金 · 主流</div>${main.map(item).join('')}</div>
        <div><div class="bond-term-grp">其他类型</div>${alt.map(item).join('')}</div>
      </div>
      <div class="bond-term-foot"><button type="button" class="btn btn-sm" data-act="fund-type-reset">恢复默认（股票 / 债券）</button></div>
    </div>
  </div>`;
}
const ETF_DIMS = [['huijin','汇金'],['gold','黄金'],['broad','宽基']];
// ETF 看板时间维度：日=逐交易日；周/月=该周期内各交易日环比合计（读 DWS 聚合表）
const ETF_PERIODS = [['day','日'],['week','周'],['month','月']];
const MACRO_DIMS = [['macro','中国'],['macro_us','美国'],['fund','基金行业']];
// 估值顶部指数 Tab：万得全A / 沪深300 / 中证红利 / 科技 / 中小盘 / 海外（对应图表归入各自 Tab）
const VAL_DIMS = [['overview','估值总览'],['wind_a','万得全A'],['hs300','沪深300'],['sh','上证指数'],['csi_dividend','中证红利'],['tech','科技'],['mid','中小盘'],['overseas','海外']];
// 图归属 Tab：优先按后端 dim（指数 PE 分组），其次按 index_name，缺失时按图表 id 前缀兜底
function valChartDim(c){
  const dim = String(c?.dim||'');
  if(dim==='all') return 'all';
  if(dim === 'tech' || dim === 'mid' || dim === 'overseas' || dim === 'sh'
     || dim === 'hs300' || dim === 'wind_a' || dim === 'csi_dividend') return dim;
  const nm = String(c?.index_name||'');
  if(nm === '上证指数') return 'sh';
  if(nm === '沪深300') return 'hs300';
  if(nm === '万得全A') return 'wind_a';
  if(nm === '中证红利') return 'csi_dividend';
  if(['科创50','创业板指','科创综指'].includes(nm)) return 'tech';
  if(['中证500','中证1000','中证2000'].includes(nm)) return 'mid';
  if(['纳斯达克100','标普500'].includes(nm)) return 'overseas';
  const id = String(c?.id||'');
  if(id.startsWith('val_hs300')) return 'hs300';
  if(id.startsWith('val_wind')) return 'wind_a';
  if(id.startsWith('val_csi')) return 'csi_dividend';
  if(id.startsWith('val_pe_kc') || id.startsWith('val_pe_cyb')) return 'tech';
  if(id.startsWith('val_pe_csi500') || id.startsWith('val_pe_csi1000') || id.startsWith('val_pe_csi2000')) return 'mid';
  if(id.startsWith('val_pe_ndx') || id.startsWith('val_pe_spx')) return 'overseas';
  return '';
}
// 日交易维度顶部标签：市场成交与两融 / 股指期货（与宏观/ETF 顶部标签同形式）
const TRADE_DIMS = [['glance','市场速览'],['trade','市场成交与两融'],['futures','股指期货'],['breadth','市场宽度与出清度']];
// 股指期货双口径：默认当前主力单合约（无换月跳变），可切滚动主力（逐日主力拼接 + 换月标记）
const FUTURES_MODE_DIMS = [['current','当前主力单合约'],['rolling','滚动主力']];
// 同步标签高亮：renderDash 与切换时共用，确保任何时刻只有一个维度处于激活态
function syncEtfDimTabs(view){
  (view||$('.view.active'))?.querySelectorAll('.etf-dim-tab').forEach(b=>{
    b.classList.toggle('active', b.dataset.etfDim===State.etfDim);
  });
}
function syncMacroDimTabs(view){
  const grp = State.curView==='dashmacro_us' ? 'macro_us' : State.curView==='dashmacro' ? 'macro'
            : State.curView==='dashfund' ? 'fund' : '';
  (view||$('.view.active'))?.querySelectorAll('.macro-dim-tab').forEach(b=>{
    b.classList.toggle('active', b.dataset.macroDim===grp);
  });
}
function syncValDimTabs(view){
  const cur = VAL_DIMS.some(x=>x[0]===State.valDim) ? State.valDim : 'overview';
  (view||$('.view.active'))?.querySelectorAll('.val-dim-tab').forEach(b=>{
    b.classList.toggle('active', b.dataset.valDim===cur);
  });
}
function syncTradeDimTabs(view){
  const grp = State.curView==='dashglance' ? 'glance'
            : State.curView==='dashfutures' ? 'futures'
            : State.curView==='dashbreadth' ? 'breadth'
            : State.curView==='dashtrade' ? 'trade' : '';
  (view||$('.view.active'))?.querySelectorAll('.trade-dim-tab').forEach(b=>{
    b.classList.toggle('active', b.dataset.tradeDim===grp);
  });
}
function syncFuturesModeBtns(view){
  const mode = State.futuresMode==='rolling' ? 'rolling' : 'current';
  const host = view || $('.view.active');
  host?.querySelectorAll('.futures-mode-btn').forEach(b=>{
    b.classList.toggle('active', b.dataset.futuresMode===mode);
  });
  const hint = host?.querySelector('[data-futures-mode-hint]');
  if(hint) hint.textContent = mode==='rolling'
    ? '逐日主力拼接，换月处以虚线标出合约切换'
    : '默认：当前主力合约自挂牌日起完整历史（无换月跳变）';
}
// 时间维度按钮高亮：与 etfDim 标签同理，数据加载前点击也能立即生效
function syncEtfPeriodBtns(view){
  (view||$('.view.active'))?.querySelectorAll('[data-etf-period]').forEach(b=>{
    b.classList.toggle('active', b.dataset.etfPeriod===State.etfPeriod);
  });
}
function dashShell(grp){
  const overlay = grp==='etf'
    ? `<label class="prec-field">叠加指数 <select class="form-select" style="width:135px" data-act="overlay-index" title="ETF 主图上方叠加的指数日线（汇金/宽基主图）"><option value="000001">上证指数 000001</option><option value="000300">沪深300 000300</option><option value="000688">科创50 000688</option><option value="399006">创业板指 399006</option></select></label>`
    : '';
  // 顶部维度标签：ETF 为汇金/黄金/宽基；宏观为中国/美国/基金行业（形式保持一致）
  const dimTabs = grp==='etf'
    ? `<div class="etf-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${ETF_DIMS.map(([k,l])=>
        `<button type="button" class="btn btn-sm etf-dim-tab ${k===State.etfDim?'active':''}" data-etf-dim="${k}">${l}</button>`).join('')}</div>`
      + `<div class="etf-period-tabs" style="display:flex;gap:6px;align-items:center;margin-bottom:10px">
           <label class="prec-field">时间维度</label>
           <span class="seg">${ETF_PERIODS.map(([k,l])=>
             `<button type="button" class="seg-btn ${k===State.etfPeriod?'active':''}" data-etf-period="${k}">${l}</button>`).join('')}</span>
           <span class="hint">日=逐交易日；周/月=该周期内各交易日环比合计</span>
         </div>`
    : (grp==='macro'||grp==='macro_us'||grp==='fund')
      ? `<div class="macro-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${MACRO_DIMS.map(([k,l])=>
          `<button type="button" class="btn btn-sm macro-dim-tab ${k===grp?'active':''}" data-macro-dim="${k}">${l}</button>`).join('')}</div>`
      : '';
  // 估值顶部指数标签：万得全A / 沪深300 / 中证红利
  const valTabs = grp==='valuation'
    ? `<div class="val-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${VAL_DIMS.map(([k,l])=>
        `<button type="button" class="btn btn-sm val-dim-tab ${k===State.valDim?'active':''}" data-val-dim="${k}">${l}</button>`).join('')}</div>`
    : '';
  // 日交易顶部维度标签：市场速览 / 市场成交与两融 / 股指期货 / 市场宽度与出清度
  const tradeTabs = (grp==='glance'||grp==='trade'||grp==='futures'||grp==='breadth')
    ? `<div class="trade-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${TRADE_DIMS.map(([k,l])=>
        `<button type="button" class="btn btn-sm trade-dim-tab ${k===grp?'active':''}" data-trade-dim="${k}">${l}</button>`).join('')}</div>`
    : '';
  const futuresMode = State.futuresMode==='rolling' ? 'rolling' : 'current';
  const futuresModeTabs = grp==='futures'
    ? `<div class="futures-mode-tabs" style="display:flex;gap:6px;align-items:center;margin-bottom:10px">
        <span class="hint">口径</span>
        <span class="seg">${FUTURES_MODE_DIMS.map(([k,l])=>
          `<button type="button" class="seg-btn futures-mode-btn ${k===futuresMode?'active':''}" data-futures-mode="${k}">${l}</button>`).join('')}</span>
        <span class="hint" data-futures-mode-hint>${futuresMode==='rolling'?'逐日主力拼接，换月处以虚线标出合约切换':'默认：当前主力合约自挂牌日起完整历史（无换月跳变）'}</span>
      </div>`
    : '';
  // 估值页：图内 KPI 已承载最新值/均值/分位，底部保留指标含义与口径说明
  const valNotes = grp==='valuation'
    ? `<div class="card val-notes" data-val-notes style="margin-top:12px"><div class="card-header"><h3 style="font-size:12.5px"><i class="ti ti-info-circle" style="color:var(--muted)"></i> 指标含义与口径说明</h3></div><div class="card-body val-notes-body">
      <div><b>风险溢价率（FED 差值）</b>：<code>1 / 指数 PE_TTM − 10年期国债收益率</code>。衡量股票相对债券的性价比，数值越高代表股票越便宜、性价比越高。沪深300 用沪深300 PE，万得全A 用万得全A PE，中证红利用中证红利 PE。</div>
      <div><b>股息率</b>：中证红利指数成分股股息率（%），来自韭圈儿指数估值接口；数值越高代表分红回报越高。现有沪深300/万得全A 不单独展示股息率，展示其减去 10 年期国债后的股息溢价率。</div>
      <div><b>股息溢价率</b>：<code>指数股息率 − 10年期国债收益率</code>。衡量股票分红回报相对债券的吸引力，数值越高代表分红回报相对债券越有吸引力。中证红利股息溢价率由数据处理阶段按当日股息率减去当日中债10年期国债收益率派生，缺任一值则留空。</div>
      <div><b>历史均值</b>：当前所选时间区间内全部有效交易日样本的算术平均，画为水平参考线。</div>
      <div><b>10 / 20 / 50 / 80 / 90 分位值</b>：把所选时间区间内的样本从小到大排序后，处于 10% / 20% / 50%（中位）/ 80% / 90% 位置的数值（线性插值，与 numpy.percentile 默认一致）；10 / 90 分位刻画区间两端极端水平。</div>
      <div><b>百分位含义</b>：对风险溢价率与股息溢价率而言，数值越高代表股票相对债券越便宜，当前值高于 80（或 90）分位即处于区间偏高（性价比优于区间内多数时间）位置，低于 20（或 10）分位则处于区间偏低位置；当前百分位按中位秩口径自算。</div>
      <div><b>指数 PE（TTM，倍）</b>：指数整体滚动市盈率 = 指数总市值 ÷ 最近四个季度归母净利润之和（韭圈儿指数估值接口 <code>metric=pe</code>），数值越高估值越贵。「上证指数」Tab 含上证指数，「中小盘」Tab 含中证500 / 中证1000 / 中证2000，「科技」Tab 含科创50 / 创业板指 / 科创综指，「海外」Tab 含纳斯达克100 / 标普500；当前百分位越高代表 PE 处于历史偏贵位置，越低代表相对历史越便宜。</div>
      <div><b>指数 PB（倍）</b>：指数整体市净率 = 指数总市值 ÷ 最近一期归母净资产（韭圈儿指数估值接口 <code>metric=pb</code>），与 PE 同一指数清单（12 指数，含万得全A）；当前百分位越高代表 PB 处于历史偏贵位置，越低代表相对历史越便宜。</div>
      <div><b>指数 ROE（TTM，%）</b>：指数整体净资产收益率（韭圈儿指数估值接口 <code>metric=roe</code>），11 指数（万得全A 不采）；ROE 图仅展示指标曲线与历史均值/分位参考线，无百分位颜色含义。</div>
      <div><b>指数收盘线（黄线，右轴）</b>：各图为对应指数收盘点位，用于与指标走势对照（各 Tab 内图号按该 Tab 顺序重编）。数据来源韭圈儿股债性价比与指数估值；PE/PB 历史约 2017-01-03 起（科创50 自 2019-12-31、中证2000 自 2023-08-11、科创综指 PE/ROE 自 2025-01-20），ROE 与同指数 PE 同起点；窗口历史不足按已有样本计算，均值与分位按所选时间区间重算，切换区间即刷新。</div>
    </div></div>` : '';
  // ETF 维度：四窗口资金流卡片（汇金/黄金/宽基各自取数，数据到达后由 renderDash 填充）
  const flowCards = grp==='etf' ? `<div class="etf-flow-cards" data-etf-flow-cards hidden></div>` : '';
  const hintText = grp==='financing' ? ''
    : grp==='macro' ? '数据来源：宏观指标 / 宏观观测 / 上交所日线'
    : grp==='macro_us' ? '数据来源：东方财富 RPT_ECONOMICVALUE_USA（美国经济数据）'
    : grp==='fund' ? '数据来源：中国证券投资基金业协会（AMAC）月度统计，2018 年起，缺月留空不插值'
    : grp==='futures' ? '数据来源：中金所会员持仓排名（前20合计）+ 期指日行情 + 新浪基准指数（akshare）· IF 沪深300 / IH 上证50 / IC 中证500 / IM 中证1000 · 主力合约（东财主力连续规则）；当前主力单合约取全合约表该合约完整历史，滚动主力取主力表逐日拼接'
    : grp==='bond' ? '中国 / 美国国债收益率各一图 + 中美国债利差（美 − 中）+ 美债 10Y−2Y 利差 · 1/2/5/10/30 年 · 单位 % · 期限多选共用 · 刻度步长自适应纵轴'
    : grp==='valuation' ? ''
    : grp==='trade' ? '图1–图6 共用所选日期区间 · 图5/图6 按所选区间全部样本计算 10/50/90 分位与当前百分位（融资不跨 2023-08-28 断点）'
    : '';
  const macroSnapBox = (grp==='macro'||grp==='macro_us'||grp==='fund')
    ? '<div data-macro-snap style="margin-bottom:12px"></div>' : '';
  const ctl = (grp==='financing'||grp==='glance')
    ? ''  // 融资回报为年度序列；市场速览为固定最新快照，均不随日期区间/时间窗口筛选
    : `${overlay}${grp==='bond'?bondTermPicker():''}${grp==='fund'?fundTypePicker():''}
       <label class="prec-field">开始 <input class="prec-input" type="date" data-range-start value="" style="width:125px"></label>
       <label class="prec-field">结束 <input class="prec-input" type="date" data-range-end value="${State.LAST}" style="width:125px"></label>
       ${rangeQuick('dash-'+grp, (grp==='valuation'||grp==='macro'||grp==='macro_us'||grp==='fund'||grp==='breadth')?36:12)}${hintText?`<span class="hint">${hintText}</span>`:(grp==='valuation'?'<span class="hint" data-range-hint></span>':'')}`;
  const title=DASH_TITLE[grp]||'数据看板';
  return `<div class="card"><div class="card-header"><h3><i class="ti ti-chart-line" style="color:var(--blue)"></i> ${title}</h3>
      <div style="flex:1"></div><button class="btn btn-sm" data-act="dash-refresh"><i class="ti ti-refresh"></i> 刷新图表</button><span class="hint" data-dash-meta></span></div>
    <div class="card-body">${dimTabs}${valTabs}${tradeTabs}${futuresModeTabs}${flowCards}${ctl?`<div class="ctl-params" style="margin-bottom:12px">${ctl}</div>`:''}
      ${macroSnapBox}<div class="${grp==='glance'?'glance-root':'grid-2 '+((grp==='trade'||grp==='futures'||grp==='breadth')?'one-col':'')}" data-dash-charts></div>${valNotes}</div></div>`;
}
;

/* ===== 08-sched.js ===== */
/* ===== 08-sched.js · 定时任务清单（增删改查） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 定时任务清单（可增删改查） ---------------- */
/* 全部定时任务 = 主调度（整条流水线）+ 独立定时任务，统一按触发时刻排成一张表。
   主调度仍由上方卡片维护（它比独立任务多了编排/范围/回溯月数），这里只做入口，
   避免「同一条流水线在两处各配一遍」的口径分裂。 */
function mainSchedRow(){
  const S = State.S.scheduler||{};
  if(!S.time) return null;
  const preset = (S.presets||[]).find(p=>p.key===S.pipeline);
  const pipe = preset ? preset.label : (S.pipeline || 'collect_process');
  const scope = {full:'全量 full', macro:'仅宏观 macro', etf:'仅 ETF etf', index:'仅指数 index', trade:'仅交易 trade'}[S.run_type] || S.run_type || '—';
  const params = [pipe, scope].join(' · ');
  const lastRun = ((S.history||[])[0]||{}).run_time || '';
  return [
    `<b>整条流水线（主调度）</b><br><span class="hint" style="font-size:11px">采集 → 宏观指标 → 交易指标 → 数仓</span>`,
    '主调度（内置）', esc(S.time),
    `<span class="tag ${S.enabled?'success':'failed'}">${S.enabled?'启用':'停用'}</span>`,
    '<span class="tag">按数据类别</span>',
    esc(params), esc(S.next_run||'—'), esc(lastRun.slice(5) || '—'),
    `<button class="btn btn-sm" data-act="sched-main-focus">在上方配置</button>`,
  ];
}
function scheduledTaskTable(){
  const tasks = State.SCHED_TASKS.tasks||[];
  const kindName = k => (State.SCHED_TASKS.kinds||[]).find(x=>x.key===k)?.name || k;
  const main = mainSchedRow();
  const rows = tasks.map(t=>{
    const params = Object.keys(t.params||{}).length ? JSON.stringify(t.params) : '—';
    return { time: t.time, row: [
      esc(t.name), esc(kindName(t.kind)), esc(t.time),
      `<span class="tag ${t.enabled?'success':'failed'}">${t.enabled?'启用':'停用'}</span>`,
      `<span class="tag">${esc(t.window_desc||'默认 T-1')}</span>`,
      esc(params), esc(t.next_run||'—'), esc((t.last_trigger||'').slice(5) || '—'),
      `<button class="btn btn-sm" data-act="schedtask-edit" data-id="${esc(t.id)}">编辑</button>
       <button class="btn btn-sm" data-act="schedtask-toggle" data-id="${esc(t.id)}">${t.enabled?'停用':'启用'}</button>
       <button class="btn btn-sm" data-act="schedtask-run" data-id="${esc(t.id)}"><i class="ti ti-player-play"></i> 运行</button>
       <button class="btn btn-sm btn-danger" data-act="schedtask-del" data-id="${esc(t.id)}">删除</button>`,
    ]};
  });
  if(main) rows.push({ time: State.S.scheduler?.time || '00:00', row: main });
  rows.sort((a,b)=>String(a.time).localeCompare(String(b.time)));

  const total = rows.length;
  const note = `<div class="hint" style="margin-bottom:8px">共 <b>${total}</b> 个定时任务（主调度 1 个 + 独立任务 ${tasks.length} 个），已按触发时刻排序。`
    + `主调度一次跑完整条流水线，独立任务各自按自己的时刻/参数触发，两者并行；重复间隔 0=每天仅一次，补跑窗口内可触发。改动即时生效。</div>`;
  if(!total) return `<div class="hint">暂无定时任务。点击右上角「新建任务」添加，例如单独排程两融账户采集。</div>`;
  return note + tbl(['任务名称','类型','触发时刻','状态','采集窗口','参数','下次运行','最近触发','操作'], rows.map(r=>r.row));
}
function openSchedTaskModal(task){
  const isEdit = !!task;
  const kinds = State.SCHED_TASKS.kinds||[];
  const curKind = task?.kind || kinds[0]?.key || 'collect_trade';
  const hint = kinds.find(k=>k.key===curKind)?.params_hint || 'JSON 对象，如 {"sources":["margin"]}';
  // modal-ok 会先清空 DOM 再调回调，所以表单值必须实时同步到草稿对象
  const p0 = task?.params||{};
  const winMode = p0.window||'default';
  const draft = {name:task?.name||'', kind:curKind, time:task?.time||'09:00',
    params:JSON.stringify(task?.params||{},null,2),
    winMode, winStart:p0.start||'', winEnd:p0.end||'',
    catch_up_minutes:Number(task?.catch_up_minutes??30),
    repeat_minutes:Number(task?.repeat_minutes??0), enabled:task?.enabled!==false};
  const body = `
    <label class="prec-field">任务名称</label>
    <input class="prec-input" id="stName" style="width:100%" value="${esc(draft.name)}" placeholder="如：两融账户采集">
    <label class="prec-field" style="margin-top:8px">任务类型</label>
    <select class="form-select" id="stKind" style="width:100%" data-act="schedtask-kind">${kinds.map(k=>
      `<option value="${esc(k.key)}" ${k.key===curKind?'selected':''}>${esc(k.name)}（${esc(k.key)}）</option>`).join('')}</select>
    <label class="prec-field" style="margin-top:8px">触发时刻</label>
    <input class="prec-input" type="time" id="stTime" value="${esc(draft.time)}" style="width:120px">
    <label class="prec-field" style="margin-top:8px">采集窗口</label>
    <select class="form-select" id="stWindow" style="width:200px">
      ${[['default','默认（T-1 最近交易日）'],['today','当天（快照专用）'],['t1','T-1 最近一个交易日'],['t2','T-2 最近第二个交易日'],['t3','T-3 最近第三个交易日'],['custom','自定义日期区间']]
        .map(([v,l])=>`<option value="${v}" ${v===winMode?'selected':''}>${l}</option>`).join('')}
    </select>
    <span id="stCustomWin" style="display:${winMode==='custom'?'inline':'none'}">
      <input class="prec-input" type="date" id="stWinStart" value="${esc(draft.winStart)}" style="width:135px">
      <span class="hint">~</span>
      <input class="prec-input" type="date" id="stWinEnd" value="${esc(draft.winEnd)}" style="width:135px">
    </span>
    <div class="hint">采集类任务生效；T-2 = 最近第 2 个已结束交易日（两融默认）。自定义需填完整起止日期。</div>
    <label class="prec-field" style="margin-top:8px">参数（JSON）</label>
    <textarea class="prec-input" id="stParams" rows="3" style="width:100%;font-family:monospace">${esc(draft.params)}</textarea>
    <div class="hint" id="stHint">${esc(hint)}</div>
    <div class="tc-row" style="margin-top:8px"><label class="prec-field">补跑窗口</label>
      <input class="prec-input" type="number" id="stCatchUp" min="0" max="720" value="${draft.catch_up_minutes}" style="width:70px"><span class="hint">分钟</span>
      <label class="prec-field" style="margin-left:12px">重复间隔</label>
      <input class="prec-input" type="number" id="stRepeat" min="0" max="720" value="${draft.repeat_minutes}" style="width:70px"><span class="hint">分钟（0=每日一次）</span>
      <label class="switch-row" style="margin-left:12px"><input type="checkbox" id="stEnabled" ${draft.enabled?'checked':''}> 启用</label></div>`;
  const sync = ()=>{
    draft.name = byId('stName')?.value||'';
    draft.time = byId('stTime')?.value||'';
    draft.params = byId('stParams')?.value||'{}';
    draft.catch_up_minutes = Number(byId('stCatchUp')?.value||0);
    draft.repeat_minutes = Number(byId('stRepeat')?.value||0);
    draft.enabled = byId('stEnabled')?.checked ?? true;
  };
  // 窗口控件变化时把口径写回 params（textarea 手动编辑时不反向覆盖，避免光标跳动）
  const syncWindow = ()=>{
    sync();
    const mode = byId('stWindow')?.value||'default';
    draft.winMode = mode;
    draft.winStart = byId('stWinStart')?.value||'';
    draft.winEnd = byId('stWinEnd')?.value||'';
    const custom = byId('stCustomWin');
    if(custom) custom.style.display = mode==='custom'?'inline':'none';
    let obj = {};
    try { obj = JSON.parse(draft.params||'{}')||{}; } catch(e){ obj = {}; }
    if(typeof obj!=='object' || Array.isArray(obj)) obj = {};
    if(mode==='custom'){ obj.window='custom'; obj.start=draft.winStart; obj.end=draft.winEnd; }
    else if(mode==='default'){ delete obj.window; }
    else { obj.window=mode; delete obj.start; delete obj.end; }
    draft.params = JSON.stringify(obj,null,2);
    const ta = byId('stParams'); if(ta) ta.value = draft.params;
  };
  modal(isEdit?'编辑定时任务':'新建定时任务', body, ()=>{
    if(!draft.name.trim()){ toast('请填写任务名称','err'); return; }
    let params;
    try { params = JSON.parse(draft.params||'{}'); }
    catch(e){ toast('参数不是合法 JSON','err'); return; }
    if(!params || typeof params!=='object' || Array.isArray(params)){ toast('参数应为 JSON 对象','err'); return; }
    const payload = {name:draft.name.trim(), kind:draft.kind, time:draft.time, params,
      catch_up_minutes:draft.catch_up_minutes, repeat_minutes:draft.repeat_minutes,
      enabled:draft.enabled};
    const url = isEdit ? '/api/scheduled-tasks/'+encodeURIComponent(task.id) : '/api/scheduled-tasks';
    const req = isEdit ? api(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
                       : postJSON(url,payload);
    req.then(()=>{ toast(isEdit?'任务已更新':'任务已创建','ok');
      loadScheduledTasks().then(()=>rerenderView('tasksched')); })
      .catch(e=>toast('保存失败：'+e.message,'err'));
  }, isEdit?'保存':'创建');
  ['stName','stTime','stParams','stCatchUp','stRepeat','stEnabled'].forEach(id=>{
    const el=byId(id); if(el){ el.addEventListener('input',sync); el.addEventListener('change',sync); }
  });
  ['stWindow','stWinStart','stWinEnd'].forEach(id=>{
    const el=byId(id); if(el){ el.addEventListener('input',syncWindow); el.addEventListener('change',syncWindow); }
  });
  // 类型切换时同步草稿并更新参数提示
  const kindSel = byId('stKind');
  if(kindSel) kindSel.addEventListener('change', ()=>{
    draft.kind = kindSel.value;
    const hint = (State.SCHED_TASKS.kinds||[]).find(k=>k.key===draft.kind)?.params_hint || '';
    const h = byId('stHint'); if(h) h.textContent = hint;
  });
}

/* 清单里的「主调度」行是入口：滚到上方配置卡并高亮，配置仍只有一处 */
document.addEventListener('click', e=>{
  if(!e.target.closest('[data-act="sched-main-focus"]')) return;
  const card = document.querySelector('#v-tasksched .trigger-card') || document.querySelector('.trigger-card');
  if(!card) return;
  card.scrollIntoView({behavior:'smooth', block:'center'});
  card.classList.add('sched-hl');
  setTimeout(()=>card.classList.remove('sched-hl'), 1800);
});
;

/* ===== 09-views.js ===== */
/* ===== 09-views.js · VIEWS 视图定义（15 个页面骨架） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
const VIEWS = {
  /* ---------------- 总览 ---------------- */
  ovCollect:()=>`<div class="grid-2 ov-flow-grid">
      <div class="card" data-ov-flow-card>
        <div class="card-header"><h3><i class="ti ti-chart-bar" style="color:var(--blue)"></i> 近一周 · 每日申赎净流入</h3><span class="sub" data-ov-flow-sub>加载中…</span></div>
        <div class="card-body">
          <div class="ov-kpi-row" data-ov-flow-stats>${ovFlowSkeleton()}</div>
          <div class="ov-chart" id="ovFlowChart" data-ov-flow-chart></div>
        </div>
      </div>
      <div class="card" data-ov-margin-card>
        <div class="card-header"><h3><i class="ti ti-chart-line" style="color:var(--ok)"></i> 近一周 · 每日市场成交与两融净增</h3><span class="sub" data-ov-margin-sub>加载中…</span></div>
        <div class="card-body">
          <div class="ov-kpi-row" data-ov-margin-stats>${ovMarginSkeleton()}</div>
          <div class="ov-chart" id="ovMarginChart" data-ov-margin-chart></div>
        </div>
      </div>
    </div>
    <div class="grid-2 ov-market-grid">
      <div class="card" data-ov-fut-card>
        <div class="card-header"><h3><i class="ti ti-chart-line" style="color:var(--purple)"></i> 近一周 · 股指期货净持仓走势</h3><span class="sub" data-ov-fut-sub>加载中…</span></div>
        <div class="card-body">
          <div class="ov-kpi-row ov-kpi-row-4" data-ov-fut-stats>${ovFutSkeleton()}</div>
          <div class="ov-chart" id="ovFutChart" data-ov-fut-chart></div>
          <div class="ov-foot-note">折线：净持仓 = 前 20 名会员多单 − 空单（万手，左轴）；柱状：基差 = 基准指数收盘 − 期货结算价（点，右轴，正值为贴水）。口径固定为最新交易日主力合约逐日，避免交割换月跳变。</div>
        </div>
      </div>
      <div class="card" data-ov-val-card>
        <div class="card-header"><h3><i class="ti ti-table" style="color:var(--warn)"></i> 主要指数估值</h3><span class="sub" data-ov-val-sub>加载中…</span></div>
        <div class="card-body">
          <div class="ov-val-table" data-ov-val-table><div class="hint" style="padding:28px 0;text-align:center">加载中…</div></div>
          <div class="ov-foot-note">每行一个指数，展示 PE(TTM) / PB（倍）/ ROE(TTM，%) 及全A / 沪深300 / 中证红利 的风险溢价率（%）；未采集的指标显示「—」。百分位默认近 5 年（首个指标），悬浮行可看近 10 年 / 近 3 年 / 近 1 年；PE/PB 百分位越低越便宜（蓝），风险溢价率越高越便宜（金）。</div>
        </div>
      </div>
    </div>
    <div class="ov-bond-row">
      <div class="card" data-ov-bond-card>
        <div class="card-header"><h3><i class="ti ti-chart-line" style="color:var(--blue)"></i> 近一周 · 10年期中美国债收益率</h3><span class="sub" data-ov-bond-sub>加载中…</span></div>
        <div class="card-body">
          <div class="ov-kpi-row ov-kpi-row-3" data-ov-bond-stats>${ovBondSkeleton()}</div>
          <div class="ov-chart" id="ovBondChart" data-ov-bond-chart></div>
          <div class="ov-foot-note">数据：<code>trade_bond_yield_raw.cn_10y</code> / <code>us_10y</code>（中债 / 中美国债收益率，单位 %）；左轴=中债、右轴=美债，各自独立刻度，图形仅展示两条收益率曲线；卡片展示最新中美利差（美 − 中）及周变动。周变动单位 bp（1bp = 0.01 个百分点），红升绿降，颜色仅表示变动方向。</div>
        </div>
      </div>
    </div>`
    +statRow(
    statCard('database','ic-blue',fmt(State.S.macro_rows),'宏观观测',fmt(State.S.macro_indicators)+' 指标','t-blue')+
    statCard('coins','ic-green',fmt(State.S.etf_rows),'ETF 日频',fmt(State.S.etf_codes)+' 标的','t-blue')+
    statCard('chart-line','ic-purple',fmt(State.S.index_rows),'指数日线',fmt(State.S.index_codes)+' 指数','t-blue')+
    statCard('scale','ic-orange',fmt(State.S.trade_rows),'交易观测','含 9 类交易原始表','t-green'))
    +`<div class="card"><div class="card-header"><h3><i class="ti ti-target" style="color:var(--blue)"></i> 当日采集完成度</h3><span class="sub">基准日 ${esc(State.OV_SUMMARY?.as_of||State.LAST||'—')} · 实际/预期按去重标的数统计</span></div><div class="card-body" data-ov-today>${ovTodayCards()}</div></div>
    <div class="grid-2"><div class="card"><div class="card-header"><h3><i class="ti ti-chart-area" style="color:var(--blue)"></i> 数据资产分布 · 细分口径</h3><span class="sub">按观测表存量行数</span></div><div class="card-body"><div id="ovAssetChart" style="height:430px"></div></div></div>
      <div class="card"><div class="card-header"><h3><i class="ti ti-clock" style="color:var(--ok)"></i> 最近运行</h3><span class="sub">任务中心最近 8 条</span></div><div class="card-body" data-recent-runs>${recentRunsTable()}</div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> 每日采集情况</h3><span class="sub" style="margin-left:auto"><label class="prec-field">天数 <select class="form-select" style="width:70px" data-ov-days>${[7,14,30,60].map(n=>`<option value="${n}" ${n===(State.OV_SUMMARY?.days||14)?'selected':''}>${n}</option>`).join('')}</select></label></span></div><div class="card-body" data-ov-daily>${ovDailyTable()}</div></div>`,

  /* ---------------- 数据采集：控制台 ---------------- */
  console:()=>`<div id="summaryCardsWrap">${summaryCards()}</div>`
    +`<div class="card card-console-method"><div class="card-header"><h3><i class="ti ti-player-play" style="color:var(--blue)"></i> 采样方式</h3><span class="sub">整体 / 部分 · 参数行内可调 · 提交任务后查看实时日志</span></div>
      <div class="card-body"><div style="display:grid;grid-template-columns:150px 70px 1fr 70px 90px;gap:8px;font-size:10px;color:#8fa6c4;padding:0 0 6px"><span>采样方式</span><span>范围</span><span>参数（行内可调）</span><span>启用</span><span>操作</span></div>
      <div class="method-list">
      <div class="ctl-row" style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#3b5bdb"><i class="ti ti-refresh"></i></div><div><b>全量采集</b><small>宏观 + ETF + 指数（交易见精确采集）</small></div></div><span class="scope-pill scope-whole">整体</span>
        <div class="ctl-params"><input class="prec-input" type="date" value="${State.LAST}" style="width:120px"><span class="hint">~</span><input class="prec-input" type="date" value="${State.LAST}" style="width:120px"><button class="btn btn-sm" data-act="date-default">默认</button></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><button class="btn btn-primary btn-sm" data-act="collect-full">立即采集</button></div></div>
      <div class="ctl-row" data-prec-row style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#16855b"><i class="ti ti-target"></i></div><div><b>精确采集</b><small>类别 → 具体口径 + 时间区间</small></div></div><span class="scope-pill scope-part">部分</span>
        <div class="ctl-params"><select class="form-select" style="width:100px" data-act="prec-cat"><option value="macro">宏观指标</option><option value="etf">ETF 基金</option><option value="index">指数</option><option value="trade">交易（原始）</option></select><span class="hint">→</span><select class="form-select" style="width:150px" data-prec-code>${precCodeOptionsHtml('macro')}</select><input class="prec-input" type="date" value="${State.LAST}" style="width:118px" data-prec-start><span class="hint">~</span><input class="prec-input" type="date" value="${State.LAST}" style="width:118px" data-prec-end></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><button class="btn btn-primary btn-sm" data-act="collect-prec">采集所选</button></div></div>
      ${precSeriesPanelHtml()}
      <div class="ctl-row" style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#c2410c"><i class="ti ti-file-import"></i></div><div><b>文件导入</b><small>份额与规模_代码.xlsx</small></div></div><span class="scope-pill scope-ops">ETF数据</span>
        <div class="ctl-params"><input class="prec-input" type="file" multiple accept=".xlsx,.xlsm" style="width:220px;font-size:10px" data-import-file><button class="btn btn-sm" data-act="import">导入数据</button></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><span class="hint" style="font-size:10px">≤10 文件</span></div></div>
      <div class="ctl-row" style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#0f766e"><i class="ti ti-file-import"></i></div><div><b>融资回报导入</b><small>人工模板 · 融资回报.xlsx（00_数据导入模板）</small></div></div><span class="scope-pill scope-ops">人工导入</span>
        <div class="ctl-params"><a class="btn btn-sm" href="/static/templates/financing-return-template.xlsx" download="融资回报导入模板.xlsx" data-financing-template><i class="ti ti-download"></i> 下载导入模板</a><input class="prec-input" type="file" accept=".xlsx,.xlsm" style="width:220px;font-size:10px" data-financing-file><button class="btn btn-primary btn-sm" data-act="financing-import"><i class="ti ti-file-import"></i> 导入融资回报</button></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><span class="hint" style="font-size:10px">单文件 ≤10MB</span></div></div>
      </div>
      <div class="log-panel" style="margin-top:12px;display:block"><div class="log-head"><span>实时监控 · 实时日志</span><span class="log-scope">全部线程 · 最近10000行 · 落盘15M滚动</span><div class="log-tools"><label><input type="checkbox" id="logAutoScroll" checked> 自动滚动</label><button class="log-tool" data-act="log-bottom" title="回到底部">↓</button><button class="log-tool" data-act="log-toggle">展开</button><span class="log-dot"></span></div></div>
        <div class="log-strip" data-act="log-toggle"><span class="log-strip-label">最新</span><span id="logMarquee" class="INFO">正在加载实时日志…</span></div>
        <div class="log-body-wrap" id="logBodyWrap"><div id="logBody"></div></div></div></div></div>`,

  /* ---------------- 数据采集：配置 ---------------- */
  maccfg:()=>`<div class="card"><div class="card-header"><h3><i class="ti ti-adjustments" style="color:var(--ok)"></i> 宏观指标配置</h3><span class="sub">17 原指标 + GDP + 海外 · 可增删 / 启停</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:12px"><button class="btn btn-primary btn-sm" data-act="macro-add"><i class="ti ti-plus"></i> 新增指标</button><span class="hint" style="margin-left:8px">代码 / 名称 / 类别 / 数据源 / 频率 在弹窗中填写</span></div>
    <div class="ctl-params" style="margin-bottom:12px"><label class="prec-field">默认区间 <input class="prec-input" type="date" value="${esc(State.MACRO_CFG.start_date||State.LAST)}" style="width:125px" data-macro-start></label><span class="hint">~</span><input class="prec-input" type="date" value="${esc(State.MACRO_CFG.end_date||State.LAST)}" style="width:125px" data-macro-end><button class="btn btn-primary btn-sm" data-act="save-config">保存配置</button><span class="hint" data-config-hint>默认最近一个交易日；留空 = 动态取最近一期</span></div>
    <div class="table-responsive" data-macro-table>${tbl(['启用','指标代码','名称','类别','数据源','频率'],State.MACRO_INDS.map(r=>[
      `<label class="switch-row"><input type="checkbox" checked data-macro-enable></label>`,...r]),{action:'macro-remove',actionLabel:'删除'})}</div></div></div>`,

  idxcfg:()=>`<div class="card"><div class="card-header"><h3><i class="ti ti-chart-dots" style="color:var(--blue)"></i> 指数标的配置</h3><span class="sub">灵活增删 · 自定义区间</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:12px"><button class="btn btn-sm" data-act="idx-add"><i class="ti ti-plus"></i> 新增指数</button><span class="hint" style="margin-left:8px">代码 / 名称在弹窗中填写，可下拉选常用指数</span></div>
    <div class="ctl-params"><label class="prec-field">采集区间 <input class="prec-input" type="date" value="${esc(State.INDEX_CFG.start_date||State.LAST)}" style="width:125px" data-idx-start></label><span class="hint">~</span><input class="prec-input" type="date" value="${esc(State.INDEX_CFG.end_date||State.LAST)}" style="width:125px" data-idx-end><label class="prec-field">回看 <input class="prec-input" type="number" value="${Number(State.INDEX_CFG.lookback_days||1)}" style="width:60px" data-idx-lookback></label><button class="btn btn-primary btn-sm" data-act="save-config">保存配置</button><span class="hint">默认最近一个交易日</span></div>
    <div class="table-responsive" style="margin-top:12px">${tbl(['代码','名称'],(State.INDEX_CFG.items||[]).map(x=>[x.code, x.name||'']),{action:'idx-row-remove',actionLabel:'删除'})}</div></div></div>`,

  etfcfg:()=>`<div class="card"><div class="card-header"><h3><i class="ti ti-coins" style="color:var(--ok)"></i> ETF 标的配置</h3><span class="sub">分页展示 · 多条件查询 · 分组标签可多选</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:10px"><button class="btn btn-sm" data-act="etf-add"><i class="ti ti-plus"></i> 新增 ETF</button><span class="hint" style="margin-left:8px">代码 / 名称 / 标签 / 上市日期一次填齐，存入 SQLite</span></div>
    <div class="ctl-params" style="margin-bottom:12px;padding:9px 10px;background:#132842;border:1px solid var(--line);border-radius:7px">
      <label class="prec-field">查询</label>
      <input class="prec-input" placeholder="代码 / 名称 关键字" style="width:180px" data-etfcfg-kw value="${esc(State.ETF_CFG_STATE.keyword)}">
      <label class="prec-field">标签</label>
      <select class="form-select" style="width:150px" data-etfcfg-tag><option value="">全部标签</option>${(State.ETF_CFG.tag_options||ETF_TAG_OPTIONS).map(t=>`<option value="${esc(t)}" ${State.ETF_CFG_STATE.tag===t?'selected':''}>${esc(t)}</option>`).join('')}</select>
      <button class="btn btn-primary btn-sm" data-act="etfcfg-filter"><i class="ti ti-search"></i> 查询</button>
      <button class="btn btn-sm" data-act="etfcfg-reset">重置</button>
      <span class="hint" style="margin-left:6px" data-etfcfg-count></span></div>
    <div class="ctl-params"><label class="prec-field">采集区间</label><strong class="hint" data-etf-window>${esc(State.SCHED_WINDOWS.etf?.start||State.LAST)} ~ ${esc(State.SCHED_WINDOWS.etf?.end||State.LAST)}</strong><label class="prec-field" style="margin-left:12px">默认最近交易日数 <input class="prec-input" type="number" min="1" max="500" value="${Number(State.ETF_CFG.default_trade_days||1)}" style="width:70px" data-etf-days></label><button class="btn btn-primary btn-sm" data-act="save-config">保存配置</button><span class="hint">采集区间动态锚定最近已结束交易日；不读取配置里的 start_date/end_date，精确采集请在采集控制台临时填日期</span></div>
    <div data-etfcfg-table style="margin-top:12px"></div>
    <div data-etfcfg-pager></div></div></div>`,

  /* ---------------- 数据采集：交易参数配置 ---------------- */
  tradecfg:()=>{
    const cat = State.TRADE_CFG.catalog||[];
    const sel = State.TRADE_CFG.sources||[];
    const byCode = Object.fromEntries(cat.map(x=>[x.code,x]));
    return `<div class="card"><div class="card-header"><h3><i class="ti ti-scale" style="color:var(--orange)"></i> 已配置采集源</h3><span class="sub">${sel.length} / ${cat.length} 类 · 全量/精确采集按此范围执行</span></div><div class="card-body">
        <div class="ctl-params" style="margin-bottom:12px"><button class="btn btn-sm" data-act="trade-add"><i class="ti ti-plus"></i> 新增交易配置</button>
          <span class="hint" style="margin-left:8px">代码 / 名称 / 接口 / 单位 / 粒度在弹窗中填写 · 保存后生效</span></div>
        <div data-trade-src-table>${tbl(['源代码','数据源名称','接口','单位','粒度','操作'],
          sel.length ? sel.map(c=>{const x=byCode[c]||{};return [c, esc(x.name||c), esc(x.iface||'—'), esc(x.unit||'—'), esc(x.granularity||'—'), `<button class="btn btn-sm" data-act="trade-src-remove" data-code="${esc(c)}">删除</button>`];})
            : [['—','尚未配置交易源，请从上方下拉添加','—','—','—','—']])}</div>
        <div class="ctl-params" style="margin-top:12px"><label class="prec-field">采集区间</label><strong class="hint" data-trade-window>${esc(State.SCHED_WINDOWS.trade?.start||State.LAST)} ~ ${esc(State.SCHED_WINDOWS.trade?.end||State.LAST)}</strong><button class="btn btn-primary btn-sm" data-act="save-trade-config">保存配置</button><span class="hint">动态锚定最近已结束交易日；不读取配置里的 start_date/end_date，精确采集请在采集控制台临时填日期</span></div>
      </div></div>`
      + `<div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 交易源目录（参考）</h3><span class="sub">采集层原始数据源 · 计算层据此派生 11 项交易指标</span></div><div class="card-body">
        <div class="table-responsive">${tbl(['代码','数据源名称','接口','单位','粒度','字段说明','来源'],
          cat.map(x=>[esc(x.code), esc(x.name), esc(x.iface), esc(x.unit), esc(x.granularity), esc(x.fields||'—'), esc(x.source||'—')]))}</div>
        <div class="formula-note" style="margin-top:10px">交易原始表（exchange / margin / snapshot / breadth / congestion / risk_premium / bond_yield / index_futures / index_roe / high_low / ma_stats / hs300_dd / fear_greed；A股总市值 a_share_mc 由交易计算从交易所概况生成）为权威数据，**永不清理**；宏观指标由计算层从原始表重算。A股总市值（A_SHARE_MC）由月度宏观采集改为交易计算生成，月末值供 A股总市值/M2 与巴菲特指标派生。</div>
      </div></div>`;
  },

  /* ---------------- 数据采集：预览 ---------------- */
  'prev-macro':()=>previewView('macro'), 'prev-etf':()=>previewView('etf'),
  'prev-index':()=>previewView('index'), 'prev-trade':()=>previewView('trade'),
  'prev-financing':()=>previewView('financing'),
  'prev-files':()=>previewView('files'),

  /* ---------------- 数据采集：清理 ---------------- */
  clean:()=>`<div class="card"><div class="card-header"><h3><i class="ti ti-eraser" style="color:var(--err)"></i> 清理预览</h3><span class="sub">不可撤销 · 不影响配置 / 监控 / 导出</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:10px"><label class="prec-field">数据类别</label><span class="seg" data-clean-cat><button class="seg-btn active" data-act="clean-cat" data-cat="macro">宏观指标</button><button class="seg-btn" data-act="clean-cat" data-cat="etf">ETF 基金</button><button class="seg-btn" data-act="clean-cat" data-cat="index">指数</button></span></div>
    <div class="ctl-params" style="margin-bottom:10px"><label class="prec-field">细分口径 <span class="muted-inline">(全部)</span></label><select class="form-select" style="width:200px" data-clean-code><option>全部（该类别整体）</option><option>M1 同比</option><option>M2 同比</option></select></div>
    <div class="ctl-params" style="margin-bottom:12px"><label class="prec-field">时间范围 <span class="muted-inline">留空 = 全部</span></label><input class="prec-input" type="date" style="width:130px"><span class="hint">~</span><input class="prec-input" type="date" style="width:130px"></div>
    <div class="ctl-params"><button class="btn btn-sm" data-act="clean-preview"><i class="ti ti-eye"></i> 预览影响</button><button class="btn btn-danger btn-sm" data-act="clean-exec"><i class="ti ti-trash"></i> 执行清理</button><button class="btn btn-sm" data-act="clean-reset">重置</button></div>
    <div class="clean-result" data-clean-result>预览结果：<span class="hint">将删除 0 行（请先预览影响）。宏观指标计算表不在清理范围内。</span></div></div></div>`,

  /* ---------------- 数据处理 ---------------- */
  macrocalc:()=>`<div class="trigger-grid" style="grid-template-columns:1fr">
    <div class="trigger-card"><div class="tc-head"><h3>🔁 手动重算 <small>兜底</small></h3><span class="badge bg-blue-lt">已就绪</span></div><div class="tc-body">
      <div class="tc-row"><button class="btn btn-primary btn-sm" data-act="recalc-all">重新计算全部</button><button class="btn btn-sm" data-act="export" data-k="derived">导出 CSV</button></div>
      <div class="tc-row"><label class="prec-field">按月 <input class="prec-input" type="month" value="${esc(State.DERIVED_MONTH||PREV_MONTH)}" style="width:110px" data-derived-recalc-month></label><button class="btn btn-sm" data-act="recalc-month">重算该月</button></div>
      <div class="tc-row"><label class="prec-field">按指标 <select class="form-select" style="width:150px"><option>M1 同比</option><option>社融增量</option><option>CPI-PPI 剪刀差</option></select></label><button class="btn btn-sm" data-act="recalc-code">重算该指标</button></div>
      <div class="tc-note">默认月份为上一个月（宏观数据次月发布）；局部重算按业务键幂等覆盖，全量重算才整表替换清理陈旧口径行</div></div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 宏观指标卡片</h3>
      <div class="month-switch" style="margin-left:auto">
        <button class="btn btn-sm" data-act="derived-month-step" data-step="-1" title="上个月"><i class="ti ti-chevron-left"></i></button>
        <input class="prec-input" type="month" value="${esc(State.DERIVED_MONTH||PREV_MONTH)}" style="width:120px;text-align:center" data-derived-view-month>
        <button class="btn btn-sm" data-act="derived-month-step" data-step="1" title="下个月"><i class="ti ti-chevron-right"></i></button>
        <button class="btn btn-sm" data-act="derived-month-now" title="回到当前月">本月</button>
      </div>
    </div><div class="card-body" data-derived-body></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-info-circle" style="color:var(--muted)"></i> 指标口径说明</h3><span class="sub">随当前月份指标自动更新 · 美国宏观观测见上方卡片</span></div><div class="card-body" data-derived-formulas><p class="hint">加载中…</p></div></div>`,

  etfcalc:()=>`<div class="card"><div class="card-header"><h3><i class="ti ti-calculator" style="color:var(--blue)"></i> ETF 计算</h3><span class="sub">数据来自 etf_observation 全量历史 · 日期区间与 ETF 看板一致</span></div><div class="card-body">
    <div class="etf-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${ETF_CALC_DIMS.map(([k,l])=>`<button type="button" class="btn btn-sm etf-dim-tab ${k===State.etfCalcDim?'active':''}" data-calc-dim="${k}">${l}</button>`).join('')}</div>
    <div class="formula-note"><div><b>流通份额变化</b> = 当日份额 − 上一交易日份额（亿份）</div><div><b>申赎净流入</b> = 份额变化 × 当日单位净值（亿元），剔除价格涨跌的市值波动；净值单日涨跌超 ±20% 视为份额折算，净流入置空</div><div><b>累计份额变化 / 累计申赎净流入 / 累计规模变化</b> = 从所选区间起始交易日逐日累加，末值即区间净变化 / 净流入 / 规模变化</div></div>
    <div class="ctl-params" style="margin-bottom:12px"><label class="prec-field">开始 <input class="prec-input" type="date" style="width:125px" data-range-start></label><span class="hint">~</span><label class="prec-field">结束 <input class="prec-input" type="date" style="width:125px" data-range-end></label>${rangeQuick('etfcalc',12)}<button class="btn btn-sm" data-act="etfcalc-refresh"><i class="ti ti-refresh"></i> 刷新</button><button class="btn btn-sm" data-act="etfcalc-export"><i class="ti ti-file-export"></i> 导出 CSV（按区间）</button><span class="hint" data-range-hint></span><span class="hint" data-etfcalc-count>加载中…</span></div>
    <div data-calc-pane="huijin" ${State.etfCalcDim==='huijin'?'':'hidden'}>
      <div class="mini_tag" style="display:inline-block;margin-bottom:8px" data-etfcalc-summary>汇金合计统计中…</div>
      <div data-etfcalc-huijin-body><div class="hint">加载中…</div></div><div data-etfcalc-pager="huijin"></div>
    </div>
    <div data-calc-pane="broad" ${State.etfCalcDim==='broad'?'':'hidden'}>
      <div class="ctl-params" style="margin-bottom:10px">
        <label class="prec-field">指数类型 <select class="form-select" style="width:132px" data-calc-index-type title="按 ETF 标签筛选宽基计算范围">
          ${ETF_CALC_INDEX_TYPES.map(([k,l])=>`<option value="${esc(k)}" ${k===(State.etfCalcIndexType||'all')?'selected':''}>${esc(l)}</option>`).join('')}
        </select></label>
        <span class="hint">默认「全部」保持现有口径；切换后合计、表格、当日明细与导出同步按筛选结果重算</span>
      </div>
      <div class="mini_tag" style="display:inline-block;margin-bottom:8px" data-etfcalc-broad-summary>宽基合计统计中…</div>
      <div data-etfcalc-broad-body><div class="hint">加载中…</div></div><div data-etfcalc-pager="broad"></div>
    </div></div></div>`,

  tradecalc:()=>`<div class="trigger-grid">
    <div class="trigger-card"><div class="tc-head"><h3>🔁 手动重算 <small>兜底</small></h3><span class="badge bg-blue-lt">已就绪</span></div><div class="tc-body">
      <div class="tc-row"><button class="btn btn-primary btn-sm" data-act="trade-recalc-all">重新计算全部</button><label class="prec-field">按交易日 <input class="prec-input" type="date" value="${State.LAST}" style="width:130px" data-trade-recalc-date></label><button class="btn btn-sm" data-act="trade-recalc-date">重算该日</button></div>
      <div class="tc-note"><b>计算范围</b>：读取交易原始表（exchange / margin / snapshot / breadth / congestion / risk_premium / bond_yield / index_futures / index_roe / high_low / ma_stats / hs300_dd / fear_greed），重算 11 项交易指标写入 trade_observation，并派生中证红利股息溢价率、计算权益溢价与指数估值 35 指标 × 6 窗口百分位写入 trade_risk_premium_percentile；同时由交易所概况原始值生成/刷新「A股总市值（沪深）」表（a_share_mc）。<br>「重新计算全部」：覆盖全部有原始数据的交易日，整表替换；「重算该日」：仅覆盖所选交易日。「交易指标最新值」「A股总市值（沪深）」与「权益溢价百分位」即上述计算结果；原始表只读不改、永不清理，差分/占比分母始终基于原始值计算。</div></div></div>
    <div class="trigger-card"><div class="tc-head"><h3>📊 原始数据覆盖</h3></div><div class="tc-body">
      <div class="tc-row"><span class="hint">交易所概况 / 两融账户 / 全A个股快照 · 共 ${fmt(State.S.trade_rows)} 交易日</span></div>
      <div class="tc-note">全A个股快照与股指期货持仓与基差由独立定时任务每日采集当天（快照 18:00 实时、股指期货 17:00 中金所收盘后发布），不纳入主调度；快照历史交易日可用「精确采集」指定日期走历史行情补数（新浪历史行情主源 + 东财兜底，逐股补数，需库内已有快照代码清单）；集中度与涨跌家数自采集日起累计。交易原始表：exchange / margin / snapshot / breadth / congestion / risk_premium / bond_yield / index_futures（股指期货持仓与基差，IF/IH/IC/IM，2024-01-01 起）/ index_roe / high_low / ma_stats / hs300_dd / fear_greed（恐贪指数，日频 0~100，仅采恐贪指数本身）；A股总市值（沪深）不再单独采集，由交易计算从交易所概况生成并写入 a_share_mc 原始表；其中 risk_premium 长表同时存放权益溢价 11 项（含 4 条派生 ERP）、指数 PE 12 项（含 pe_sh / pe_hs300 / pe_zzhl / pe_wind_a）与指数 PB 12 项（pb_*，与 PE 同一指数清单）；index_roe 为 11 指数 ROE_TTM（万得全A 不采）。</div></div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 交易指标最新值</h3><span class="sub">${State.LAST}</span></div><div class="card-body">${tbl(['指标代码','指标名称','最新值','单位','数据来源'],State.TRADE_LATEST)}</div></div>
    <div class="card" data-trade-mktcap-card><div class="card-header"><h3><i class="ti ti-database" style="color:var(--blue)"></i> A股总市值（沪深）</h3><span class="sub">由交易计算从交易所概况生成 · 单位：万亿元 · 按日期明细</span></div><div class="card-body">
      <div class="ctl-params" style="margin-bottom:10px">
        <label class="prec-field">开始 <input class="prec-input" type="date" style="width:130px" data-mktcap-start value="${esc(State.PREVIEW_STATE.mktcap?.start||'')}"></label>
        <span class="hint">~</span>
        <label class="prec-field">结束 <input class="prec-input" type="date" style="width:130px" data-mktcap-end value="${esc(State.PREVIEW_STATE.mktcap?.end||'')}"></label>
        <select class="form-select" data-mktcap-size style="width:88px">${[25,50,100].map(n=>`<option value="${n}" ${n===(State.PREVIEW_STATE.mktcap?.size||25)?'selected':''}>${n} 行/页</option>`).join('')}</select>
        <button class="btn btn-primary btn-sm" data-act="mktcap-filter"><i class="ti ti-filter"></i> 筛选</button>
        <button class="btn btn-sm" data-act="mktcap-reset">重置</button>
        <span class="hint" data-mktcap-count>共 ${fmt(State.PREVIEW_STATE.mktcap?.total||0)} 条</span>
      </div>
      <div data-preview-table="mktcap"></div><div data-preview-pager="mktcap"></div>
    </div></div>
      <div class="card" data-trade-pct-card><div class="card-header"><h3><i class="ti ti-chart-line" style="color:var(--green)"></i> 权益溢价百分位</h3><span class="sub">35 指标 × 6 窗口 · 逐日历史 · 悬浮查看样本天数</span></div><div class="card-body">
      <div class="ctl-params" data-preview-filter data-kind="tradepct" style="margin-bottom:10px">
        <select class="form-select" data-filter-variety title="按指标筛选" style="width:170px">
          <option value="">指标 · 全部</option>
          ${PREMIUM_PICK_SERIES.map(x=>`<option value="${x.code}" ${x.code===(State.PREVIEW_STATE.tradepct?.variety||'')?'selected':''}>${x.group==='指数PE'?'指数估值 · PE · ':x.group==='指数PB'?'指数估值 · PB · ':''}${x.name}（${x.unit}）</option>`).join('')}
        </select>
        <label class="prec-field">开始 <input class="prec-input" type="date" style="width:130px" data-filter-start value="${esc(State.PREVIEW_STATE.tradepct?.start||'')}"></label>
        <span class="hint">~</span>
        <label class="prec-field">结束 <input class="prec-input" type="date" style="width:130px" data-filter-end value="${esc(State.PREVIEW_STATE.tradepct?.end||'')}"></label>
        ${rangeQuick('tradepct',0)}
        <select class="form-select" data-filter-size style="width:88px">${[25,50,100].map(n=>`<option value="${n}" ${n===(State.PREVIEW_STATE.tradepct?.size||25)?'selected':''}>${n} 行/页</option>`).join('')}</select>
        <button class="btn btn-primary btn-sm" data-act="filter"><i class="ti ti-filter"></i> 筛选</button>
        <button class="btn btn-sm" data-act="filter-reset">默认区间</button>
        <span class="hint" data-filter-count>共 ${fmt(State.PREVIEW_STATE.tradepct?.total||0)} 条</span>
      </div>
      <div data-preview-table="tradepct"></div><div data-preview-pager="tradepct"></div>
    </div></div>
    <div class="formula-note"><div><b>全A成交额</b> = 沪成交金额(亿元) + 深成交金额(元)÷1e8</div><div><b>成交额20日均线</b> = 全A成交额近20个交易日滚动均值（基于完整历史计算、不随展示窗口截断失真，上图金色基准线）</div><div><b>成交集中度(前5%)</b> = 个股成交额降序前 5% 之和 ÷ 全A成交额 ×100% · <b>两融余额</b> = 融资余额 + 融券余额</div><div><b>融资余额占流通市值比</b> = 融资余额 ÷（沪流通市值 + 深流通市值÷1e8）×100% · <b>融资买入额占比</b> = 融资买入额 ÷ 全A成交额 ×100%</div><div><b>融资保证金比例</b> 为政策阶梯常量（2026-11-30 起 80%、当前 80%），按交易日匹配生效值 · <b>涨跌家数</b> 由快照涨跌幅统计</div><div><b>沪深300/万得全A 风险溢价率</b> = 韭圈儿/股债性价比 FED 差值直采（1/指数 PE_TTM − 10年期国债收益率），单位 %，数值越高代表股票性价比越高；<b>股息溢价率</b> = 指数股息率 − 10年期国债收益率</div><div><b>中证红利风险溢价率</b> = 韭圈儿指数估值 metric=premium_diff 直采；<b>中证红利股息率</b> = metric=xilv 直采；<b>中证红利股息溢价率</b> = 当日股息率 − 当日中债10年期国债收益率（数据处理阶段派生，历史自 2016-12-21 起）</div><div><b>指数 PE（TTM，倍）</b> = 指数总市值 ÷ 最近四个季度归母净利润之和（metric=pe；科创50 / 创业板指 / 上证指数 / 科创综指 / 中证500 / 中证1000 / 中证2000 / 纳斯达克100 / 标普500），数值越高估值越贵；<b>当日值</b>按指标单位显示（权益溢价为 %、指数 PE 为 倍）</div><div><b>权益溢价百分位</b> =（窗口内指标值低于当日值天数 + 0.5×等于当日值天数）÷ 窗口有效样本天数 ×100%；6 窗口：近半年（自然月回推）/近1年/近3年/近5年/近10年/全部；只使用截至当日历史，历史不足按已有样本；在数据处理阶段自行计算，不采集源接口百分位；指数 PE 百分位越高代表估值越贵</div></div>`,

  /* ---------------- 数据看板 ---------------- */
  dashmacro:()=>dashShell('macro'), dashmacro_us:()=>dashShell('macro_us'), dashfund:()=>dashShell('fund'),
  dashetf:()=>dashShell('etf'), dashtrade:()=>dashShell('trade'), dashglance:()=>dashShell('glance'), dashfutures:()=>dashShell('futures'), dashbreadth:()=>dashShell('breadth'), dashbond:()=>dashShell('bond'),
  dashval:()=>dashShell('valuation'), dashfinancing:()=>dashShell('financing'),

  /* ---------------- 运维监控 ---------------- */
  'mon-overview':()=>monitorView('overview'), 'mon-failures':()=>monitorView('failures'),
  'mon-health':()=>monitorView('health'), 'mon-detail':()=>monitorView('detail'),
  'mon-stats':()=>monitorView('stats'), 'mon-timing':()=>timingView(),

  /* ---------------- 运维监控：任务中心 ---------------- */
  tasks:()=>{
    const T = State.TASK_STATE;
    const stTag = (st)=>{
      const map = {queued:['排队中','bg-secondary'],running:['运行中','bg-blue'],
                   success:['成功','bg-green'],failed:['失败','bg-red'],cancelled:['已取消','bg-secondary']};
      const [txt,cls] = map[st] || [st||'—','bg-secondary'];
      return `<span class="tag ${cls}">${esc(txt)}</span>`;
    };
    const catName = c => c==='process' ? '数据处理' : (c==='flow' ? '编排' : '采集');
    const dur = ms => ms==null ? '—' : (ms<1000 ? ms+' ms' : (ms/1000).toFixed(1)+' s');
    // 编排任务用「成功步数/总步数」直观表示卡在第几步
    const stepCell = t => {
      const steps = t.steps||[];
      if(!steps.length) return '—';
      const ok = steps.filter(s=>s.status==='success').length;
      const bad = steps.some(s=>s.status==='failed');
      return `<span class="tag ${bad?'bg-red':(ok===steps.length?'bg-green':'bg-blue')}">${ok}/${steps.length} 步</span>`;
    };
    // 只有「编排任务 + 有失败步骤」才谈得上续跑；采集/重算没有步骤概念
    const canResume = t => t.kind==='orchestration'
      && (t.steps||[]).some(s=>s.status==='failed');
    const rows = (T.tasks||[]).map(t=>[
      `<code>${esc(t.id)}</code>`,
      esc(catName(t.category)),
      esc(t.name||t.kind),
      esc(t.trigger||'—'),
      stTag(t.status),
      esc(t.start_at||t.queued_at||'—'),
      dur(t.duration_ms),
      stepCell(t),
      `<button class="btn btn-sm" data-act="task-detail" data-id="${esc(t.id)}">详情</button> `
      + (['queued','running'].includes(t.status)
          ? `<button class="btn btn-sm" data-act="task-cancel" data-id="${esc(t.id)}">取消</button> `
            + taskForceStopBtn(t)
          // 编排任务如果卡在某一具体步骤，可以只续跑失败那一节点；其余任务只能重头重跑
          : `<button class="btn btn-sm" data-act="task-retry" data-mode="restart" data-id="${esc(t.id)}">重跑</button> `
            + (canResume(t)
                ? `<button class="btn btn-sm" data-act="task-retry" data-mode="resume" data-id="${esc(t.id)}" `
                  + `title="从失败步骤继续，已完成的步骤不重跑">续跑</button> `
                : '')
            + taskDeleteBtn(t)),
    ]);
    const f = T.filter||'all';
    const fbtn = (v,label)=>`<button class="btn btn-sm ${f===v?'btn-primary':''}" data-act="task-filter" data-filter="${v}">${label}</button>`;
    const page = T.page||1, pages = T.pages||1, total = T.total||0;
    const sizeSel = `<select class="form-select" data-act="task-pagesize" style="width:auto">
        ${[20,50,100].map(n=>`<option value="${n}" ${T.pageSize===n?'selected':''}>${n} 条/页</option>`).join('')}
      </select>`;
    const pager = `<div class="ctl-params" style="margin-top:12px;align-items:center">
        <span class="hint">共 ${fmt(total)} 条 · 第 ${page}/${pages} 页 · 按入队时间倒序</span>
        <span style="flex:1"></span>
        ${sizeSel}
        <button class="btn btn-sm" data-act="task-page" data-page="${page-1}" ${page<=1?'disabled':''}>上一页</button>
        <button class="btn btn-sm" data-act="task-page" data-page="${page+1}" ${page>=pages?'disabled':''}>下一页</button>
      </div>`;
    return `<div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 任务队列</h3>
          <span class="sub">单 worker 串行执行 · ${T.running?'有任务运行中':'空闲'}</span></div><div class="card-body">
        ${exchangeCooldownBar()}
        <div class="ctl-params" style="margin-bottom:12px">
          ${fbtn('all','全部')}${fbtn('collect','采集任务')}${fbtn('process','数据处理')}${fbtn('flow','编排任务')}${fbtn('running','进行中')}${fbtn('failed','失败')}
          <span style="flex:1"></span>
          <button class="btn btn-sm" data-act="task-refresh"><i class="ti ti-refresh"></i> 刷新</button>
        </div>
        <div class="table-responsive">${rows.length
          ? tbl(['任务ID','类别','任务','触发','状态','开始时间','耗时','编排进度','操作'], rows)
          : '<div class="hint">暂无任务记录。可在「采集控制台」提交采集，或在「数据处理」模块发起重算。</div>'}</div>
        ${pages>1 || total>0 ? pager : ''}
      </div></div>`;
  },

  tasksched:()=>{
    const W = State.SCHED_WINDOWS || {};
    const curPl = schedUiPipeline();
    const curStages = schedUiStages();
    const mw = (W.macro&&W.macro.start) ? W.macro : macroSchedWindow();
    const lb = Number(W.macro?.months ? W.macro.months-1 : (State.S.scheduler?.macro_lookback_months ?? 2));
    const rp = Number(State.S.scheduler?.repeat_minutes ?? 0);
    const win = (a,b)=> (a||'—') + ' ~ ' + (b||'—');
    // 各指标/类别采集时间窗口：来自后端 /api/schedule-windows（按真实配置计算，前端不硬编码）
    const mainTime = esc(State.S.scheduler?.time || '—');
    const tradeTask = src => (State.SCHED_TASKS.tasks||[]).find(
      t => t.kind==='collect_trade' && t.enabled && (t.params?.sources||[]).includes(src));
    const fmtTask = t => t ? `${esc(t.time)}（${esc(t.window_desc||'默认')}）` : '未启用';
    const timeRows = [
      ['宏观指标（全部）', `月度 · 次月发布`, win(mw.start,mw.end), `主调度 ${mainTime} 按滚动窗口采当前月往前 ${lb} 个月（共 ${lb+1} 期），幂等 upsert；覆盖刚发布的上月数据`],
      ['ETF 基金（全部）', `日频 · 每交易日`, win(W.etf?.start,W.etf?.end), `主调度 ${mainTime}，按 etf.default_trade_days=${W.etf?.days??'—'} 采最近已结束交易日`],
      ['指数日线（全部）', `日频 · 每交易日`, win(W.index?.start,W.index?.end), `最近一个已结束交易日（start=end）`],
      ['交易原始数据（9 类）', `日频 · 每交易日`, win(W.trade?.start,W.trade?.end), `主调度 ${mainTime} 默认采 T-1（${W.trade?.start||'—'}）的 6 类：交易所概况 / 两融 / 涨跌家数 / 集中度 / 权益溢价与指数估值 / 国债收益率；股指期货与快照由下方独立任务采当天`],
      ['　└ 交易所概况 / 涨跌家数 / 集中度 / 权益溢价与指数估值 / 国债收益率', `日频 · T-1`, win(W.trade?.start,W.trade?.end), `随主调度 ${mainTime} 按最近已结束交易日采集（T-1，收盘后发布）；A股总市值由交易计算从交易所概况汇总（沪深市价总值），替代原宏观月度 A_SHARE_MC`],
      ['　└ 股指期货持仓与基差（IF/IH/IC/IM）', `日频 · 当天`, `当天`, `独立定时任务「股指期货持仓与基差采集」${fmtTask(tradeTask('index_futures'))}（中金所当日收盘后发布，采当天单日，不再随主调度）`],
      ['　└ 两融账户', `日频 · T-1 发布偏晚`, win(W.trade?.start,W.trade?.end), `独立定时任务「两融账户采集」${fmtTask(tradeTask('margin'))}（发布偏晚，独立于主调度）`],
      ['　└ 全A个股快照', `日频 · 每交易日`, `当日 / 历史可补采`, `独立定时任务「交易数据-个股快照」${fmtTask(tradeTask('snapshot'))}采当日实时（收盘后落库）；历史日期可用「精确采集」指定 start / end 走历史行情补数（新浪主源 + 东财兜底，逐股补数，需库内已有快照代码清单），派生集中度与涨跌家数兜底`],
    ];
    (State.CATALOG.macro||[]).slice(0,12).forEach(x=>timeRows.push([
      `　└ ${esc(x.name)}`, `${esc(x.code)} · ${esc(x.granularity||'月度')}`, win(mw.start,mw.end),
      `月度 · 次月发布，随主调度 ${mainTime} 幂等 upsert`,
    ]));
    // 下拉框枚举含义：采集范围 + 任务编排预设，均用后端真实数据生成说明
    const rangeNotes = [
      '<b>全量 full</b>：宏观 + ETF + 指数 + 交易（四类全采）',
      '<b>仅交易 trade</b>：只采交易，跳过宏观/ETF/指数',
      '<b>仅宏观 / 仅 ETF / 仅指数</b>：只采对应一类，不采交易',
    ].join('；');
    const stageNames = Object.fromEntries((State.S.scheduler?.stages||[]).map(s=>[s.stage,s.name]));
    const presetNotes = (State.S.scheduler?.presets||[]).filter(p=>p.key!=='custom').map(p=>
      `<b>${esc(p.label)}</b>（${esc(p.key)}）= ${(p.stages||[]).map(s=>esc(stageNames[s]||s)).join(' → ') || '手动勾选'}`
    ).join('；');
    const schedHistory = (State.S.scheduler?.history||[]).map(h=>[
      esc(h.run_time||'—'), esc(h.run_id||'—'), '全量',
      `<span class="tag ${h.status==='failed'?'failed':'success'}">${h.status==='failed'?'失败':'成功'}</span>`,
      String(h.calls ?? '—'), `${h.duration_sec ?? '—'}s`,
    ]);
    return `<div class="trigger-grid" style="grid-template-columns:1fr">
    <div class="trigger-card"><div class="tc-head"><h3>⏰ 定时调度 <small>主触发</small></h3><label class="switch-row"><input type="checkbox" id="dpSchedEnabled" ${State.S.scheduler?.enabled?'checked':''}> 启用</label></div><div class="tc-body">
      <div class="tc-row"><label>触发时刻</label><input class="prec-input" type="time" id="dpSchedTime" value="${esc(State.S.scheduler?.time||'')}" style="width:100px"><label>采集范围</label><select class="form-select" id="dpSchedRunType" style="width:160px">${[['full','全量 full'],['macro','仅宏观 macro'],['etf','仅 ETF etf'],['index','仅指数 index'],['trade','仅交易 trade']].map(([v,l])=>`<option value="${v}" ${State.S.scheduler?.run_type===v?'selected':''}>${l}</option>`).join('')}</select><label>任务编排</label><select class="form-select" id="dpSchedPipeline" style="width:190px" data-act="sched-pipeline">${(State.S.scheduler?.presets||[{key:'collect_process',label:'采集 + 处理（推荐）'}]).map(p=>`<option value="${p.key}" ${curPl===p.key?'selected':''}>${p.label}</option>`).join('')}</select><label>补跑窗口</label><input class="prec-input" type="number" id="dpSchedCatchUp" min="0" max="720" value="${State.S.scheduler?.catch_up_minutes ?? 30}" style="width:64px" title="服务在触发时刻没运行时，启动后多少分钟内仍补跑一次"><span class="hint">分钟</span><label>失败重试间隔</label><input class="prec-input" type="number" id="dpSchedRepeat" min="0" max="720" value="${rp}" style="width:64px" title="0=每天只跑一次（失败也不重试）；大于0=窗口内上一次编排失败后，间隔该分钟数再自动重试。当天已成功则不再触发；编排仍在运行时不排队"><span class="hint">分钟（0=每日一次）</span><label>宏观回溯月数</label><input class="prec-input" type="number" id="dpSchedLookback" min="0" max="12" value="${lb}" style="width:64px"><label>下次运行</label><span class="hint" id="dpSchedNext">${State.S.scheduler.next_run}</span></div>
      <div class="tc-row" id="dpSchedFlowRow" style="display:${curPl==='custom'?'flex':'none'};flex-wrap:wrap;gap:8px">
        <label>编排步骤</label>
        ${(State.S.scheduler?.stages||[]).map((s,i)=>{
          const on = curStages.includes(s.stage);
          return `<label class="switch-row" title="${esc(s.desc||'')}" style="margin-right:12px">
            <input type="checkbox" data-sched-stage="${s.stage}" ${on?'checked':''}> ${i+1}. ${esc(s.name)}</label>`;
        }).join('')}
        <span class="hint">按「数据采集（含交易） → 宏观指标重算 → 交易指标重算 → 数仓分层重建」固定顺序执行，勾选即参与；未勾选的步骤跳过</span>
      </div>
      <div class="tc-row" style="margin-top:6px"><span class="hint">当前编排：<b>${esc(State.S.scheduler?.flow_summary||'—')}</b></span></div>
      <div class="tc-row tc-row-foot"><button class="btn btn-primary btn-sm" data-act="save-sched">保存调度配置</button><button class="btn btn-sm" data-act="sched-run-now"><i class="ti ti-player-play"></i> 立即触发一次</button></div>
      <div class="tc-note">宏观采集窗口：${mw.start} ~ ${mw.end}（当前月 + 前 ${lb} 月）· 采集完成后自动增量重算 · 重复间隔 ${rp} 分钟（0=每日一次）· 忙时排队等待</div></div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 定时任务清单 <small>全部定时任务 · 按触发时刻排序</small></h3><span class="sub"><button class="btn btn-primary btn-sm" data-act="schedtask-add"><i class="ti ti-plus"></i> 新建任务</button></span></div><div class="card-body">${scheduledTaskTable()}</div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-history" style="color:var(--blue)"></i> 最近调度记录</h3><span class="sub">来自实时监控记录</span></div><div class="card-body">${schedHistory.length ? tbl(['触发时间','运行ID','范围','状态','调用数','耗时'], schedHistory) : '<div class="hint">暂无定时调度记录，到点触发后将在此显示。</div>'}</div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-info-circle" style="color:var(--muted)"></i> 触发逻辑说明</h3></div><div class="card-body"><ol class="steps">
      <li><b>触发条件</b>：进入触发时刻后 <b>补跑窗口</b>（默认 30 分钟）内，按<b>重复间隔</b>（冷却分钟数）触发；间隔为 0 时保持每天仅一次，大于 0 时冷却结束即可再次触发（本次配置 ${rp} 分钟）。判定顺序：未启用 → 未到点 → 超过补跑窗口（放弃本轮）→ 冷却未结束（内存时刻 + 当天调度留痕，重启也不会立刻重复）→ 已有任务运行中则<b>排队等待</b>而不是丢弃。每一步的取舍都会写进实时日志。</li>
      <li><b>任务编排</b>：一次触发提交<b>一个编排任务</b>，按所选模板的步骤顺序串行执行，每个步骤的开始/结束时间、耗时、结果单独落库，任务详情里能直接看出卡在哪一步。下拉框各预设含义：${presetNotes || '采集 + 处理（collect_process）= 数据采集 → 宏观指标重算 → 交易指标重算 → 数仓重建；仅采集（collect_only）= 数据采集；仅数据处理（process_only）= 宏观指标重算 → 交易指标重算 → 数仓重建'}。选「自定义编排」（custom）可自行勾选参与步骤。</li>
      <li><b>采集范围</b>：${rangeNotes}。<b>全量 full</b> 是默认的完整范围，含交易采集；仅交易以外的单项范围不采交易。交易原始采集已包含在「数据采集」步骤内：范围为 full/trade 时该步骤一并采集交易，其余范围只采对应类别；交易指标重算（trade 步骤）始终基于已落库交易数据执行。</li>
      <li><b>失败策略</b>：默认「前序失败即中止」，后续步骤标记为「已跳过」；也可让某一步失败后继续跑后面的步骤（例如采集部分接口失败，仍先把已有数据的宏观指标算出来）。</li>
      <li><b>宏观指标增量重算</b>：读取写入 <code>macro_observation</code> 的原始 <code>(指标, 月份)</code>，经依赖映射推导受影响的派生行，<b>只重算这些目标行</b>并按 <code>biz_key</code> 幂等 upsert。</li>
      <li><b>手动重算（兜底）</b>：「全部」全量重算并整表替换；「按月」「按指标」按业务键幂等覆盖只影响目标子集，在「数据处理」模块操作。</li>
      <li><b>宏观滚动窗口</b>：定时调度宏观采集 <code>${mw.start} ~ ${mw.end}</code>（当前月 + 前 ${lb} 月，可通过上方「宏观回溯月数」调整）。宏观月度数据多在次月发布，只采当月会漏掉刚发布的上月数据；窗口内按业务键幂等 upsert，重复采集不产生冗余。</li>
      <li><b>看板联动</b>：数据看板各图直接读取派生表，重算完成后自动生效。</li>
    </ol></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-clock" style="color:var(--blue)"></i> 各指标默认采集时间</h3><span class="sub">定时调度下每类数据的采集口径、窗口与发布时点</span></div><div class="card-body">${tbl(['数据类别 / 指标','代码 / 频率','默认采集窗口','说明'], timeRows, {wrap:true})}<div class="tc-note">默认口径为 <b>T-1（最近一个已结束交易日，${W.last_trade_date||'—'}）</b>：主调度在 ${mainTime} 触发，此时当日交易尚未收盘或两融当日数据尚未发布，故交易原始数据按 T-1 采。股指期货持仓与基差由独立定时任务 ${fmtTask(tradeTask('index_futures'))} 采当天（中金所收盘后发布）；快照当日实时数据由独立定时任务 ${fmtTask(tradeTask('snapshot'))} 采集（收盘后落库），指定历史日期时自动改走历史行情补数（新浪主源 + 东财兜底）。手动精确采集可覆盖任意日期区间。</div></div></div>`;
  },
};

/* ==========================================================================
 * 渲染 / 导航
 * ========================================================================== */
const SIDEBAR_STATE_KEY = 'mdc_sidebar_collapsed';
/* 折叠偏好持久化在本地，刷新后保持上次状态 */
State.sidebarCollapsed = localStorage.getItem(SIDEBAR_STATE_KEY) === '1';
function applySidebarCollapsed(){
  const layout = document.querySelector('.layout');
  if(layout) layout.classList.toggle('sidebar-collapsed', State.sidebarCollapsed);
  const btn = document.querySelector('#sidebar [data-act="sidebar-toggle"]');
  if(btn){
    const title = State.sidebarCollapsed ? '展开导航' : '收起导航';
    btn.title = title;
    btn.setAttribute('aria-label', title);
    btn.innerHTML = `<i class="ti ti-${State.sidebarCollapsed?'chevron-right':'chevron-left'}"></i>`;
  }
}
function toggleSidebarCollapsed(){
  State.sidebarCollapsed = !State.sidebarCollapsed;
  localStorage.setItem(SIDEBAR_STATE_KEY, State.sidebarCollapsed ? '1' : '0');
  applySidebarCollapsed();
  // 侧栏宽度变化后同步重排已渲染的 ECharts，避免图表仍按旧宽度绘制
  setTimeout(()=>{ $$('.chart-box').forEach(dom=>window.echarts?.getInstanceByDom(dom)?.resize()); }, 200);
}
;

/* ===== 10-users.js ===== */
/* ===== 10-users.js · 权限管理（用户 / 角色 / 重置） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 权限管理（管理员） ---------------- */
function userTableHtml(){
  const rows = (State.AUTH_USERS||[]).map(u=>[
    esc(u.username), esc(u.display_name), esc(u.role_name||u.role),
    u.disabled ? '<span class="badge bg-red">已禁用</span>' : '<span class="badge bg-green">正常</span>',
    esc(u.created_at||''),
    `<button class="btn btn-sm" data-act="user-edit" data-id="${u.id}">编辑</button> `
    + `<button class="btn btn-sm" data-act="user-reset" data-id="${u.id}">重置密码</button> `
    + `<button class="btn btn-sm" data-act="user-delete" data-id="${u.id}">删除</button>`
  ]);
  return rows.length
    ? tbl(['用户名','显示名','角色','状态','创建时间','操作'], rows)
    : '<div class="hint">暂无用户记录。</div>';
}
VIEWS.users = () => `<div class="card"><div class="card-header"><h3><i class="ti ti-users" style="color:var(--blue)"></i> 用户管理</h3>
  <button class="btn btn-primary btn-sm" data-act="user-add"><i class="ti ti-plus"></i> 新增用户</button></div>
  <div class="card-body" data-users-body>${userTableHtml()}</div></div>
  <div class="card"><div class="card-header"><h3><i class="ti ti-info-circle" style="color:var(--muted)"></i> 角色说明</h3></div><div class="card-body">
  <table class="table"><thead><tr><th>角色</th><th>可用模块</th></tr></thead><tbody>
  <tr><td>管理员</td><td>总览、数据采集、数据处理、数据看板、数据资产、运维监控、用户管理</td></tr>
  <tr><td>普通用户</td><td>总览、数据采集、数据处理、数据看板、数据资产</td></tr>
  <tr><td>运维用户</td><td>总览、数据看板、数据资产、运维监控</td></tr>
  <tr><td>预览用户</td><td>仅数据看板（免登录，未登录访问自动进入）</td></tr>
  </tbody></table></div></div>`;
async function loadUsers(){
  try { const r = await api('/api/users'); State.AUTH_USERS = r.users||[]; }
  catch(e){ toast('加载用户失败：'+e.message,'err'); }
  const body = document.querySelector('[data-users-body]');
  if(body) body.innerHTML = userTableHtml();
}
function showLoginModal(){
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box">
    <div class="modal-head"><i class="ti ti-login" style="color:var(--blue)"></i> 系统登录</div>
    <div class="modal-body">
      <div style="margin-bottom:10px"><label>用户名</label><input id="authUser" class="form-control" value="admin" autocomplete="username"></div>
      <div><label>密码</label><input id="authPass" type="password" class="form-control" autocomplete="current-password"></div>
      <div class="hint" style="margin-top:8px">未登录时自动进入预览模式，仅可查看数据看板。</div>
    </div>
    <div class="modal-foot"><button class="btn btn-sm" data-act="modal-cancel">取消</button><button class="btn btn-primary btn-sm" data-act="auth-login-submit">登录</button></div>
  </div></div>`;
  setTimeout(()=>byId('authPass')?.focus(), 50);
}
function showChangePasswordModal(){
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box">
    <div class="modal-head"><i class="ti ti-key" style="color:var(--blue)"></i> 修改密码</div>
    <div class="modal-body">
      <div style="margin-bottom:10px"><label>原密码</label><input id="cpOld" type="password" class="form-control" autocomplete="current-password"></div>
      <div style="margin-bottom:10px"><label>新密码 <span class="muted-inline">至少 8 位</span></label><input id="cpNew" type="password" class="form-control" autocomplete="new-password"></div>
      <div><label>确认新密码</label><input id="cpNew2" type="password" class="form-control" autocomplete="new-password"></div>
      <div class="hint" style="margin-top:8px">修改成功后当前会话将退出，需要用新密码重新登录。</div>
    </div>
    <div class="modal-foot"><button class="btn btn-sm" data-act="modal-cancel">取消</button><button class="btn btn-primary btn-sm" data-act="auth-change-password-submit">确认修改</button></div>
  </div></div>`;
  setTimeout(()=>byId('cpOld')?.focus(), 50);
}
async function submitChangePassword(){
  const oldPwd = byId('cpOld')?.value||'', newPwd = byId('cpNew')?.value||'', again = byId('cpNew2')?.value||'';
  if(newPwd !== again) return toast('两次输入的新密码不一致','err');
  try{
    await api('/api/auth/change-password',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({old_password:oldPwd, new_password:newPwd})});
    closeModal();
    toast('密码已修改，请重新登录','ok');
    setTimeout(()=>location.reload(), 1200);
  }catch(e){ toast('修改失败：'+e.message,'err'); }
}
async function submitLogin(){
  try{
    await api('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:byId('authUser')?.value||'', password:byId('authPass')?.value||''})});
    toast('登录成功，正在加载…','ok');
    closeModal();
    // 默认密码仍在用时，登录后立即提醒改密（安全基线）
    api('/api/security/status').then(s=>{
      if(s && s.default_admin_password) setTimeout(()=>toast('安全提醒：管理员仍在使用默认密码，请立即修改','warn'), 900);
    }).catch(()=>{});
    setTimeout(()=>location.reload(), 300);
  }catch(e){ toast('登录失败：'+e.message,'err'); }
}
function showUserModal(user){
  const u = user||{}, isNew = !u.id;
  const roles = [['admin','管理员'],['normal','普通用户'],['ops','运维用户']];
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box">
    <div class="modal-head">${isNew?'新增用户':'编辑用户'}</div>
    <div class="modal-body">
      ${isNew?`<div style="margin-bottom:8px"><label>用户名</label><input id="uName" class="form-control"></div>
      <div style="margin-bottom:8px"><label>初始密码（至少 6 位）</label><input id="uPass" type="password" class="form-control"></div>`:''}
      <div style="margin-bottom:8px"><label>显示名</label><input id="uDisp" class="form-control" value="${esc(u.display_name||'')}"></div>
      <div style="margin-bottom:8px"><label>角色</label><select id="uRole" class="form-select">
        ${roles.map(([v,l])=>`<option value="${v}" ${u.role===v?'selected':''}>${l}</option>`).join('')}
      </select></div>
      ${isNew?'':`<label><input id="uDisabled" type="checkbox" ${u.disabled?'checked':''}> 禁用该账号</label>`}
    </div>
    <div class="modal-foot"><button class="btn btn-sm" data-act="modal-cancel">取消</button><button class="btn btn-primary btn-sm" data-act="user-save" data-id="${u.id||''}">保存</button></div>
  </div></div>`;
}
async function saveUser(btn){
  const uid = btn.dataset.id;
  try{
    if(uid){
      await api('/api/users/'+uid,{method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({role:byId('uRole')?.value, display_name:byId('uDisp')?.value||'', disabled:!!byId('uDisabled')?.checked})});
    }else{
      await api('/api/users',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({username:byId('uName')?.value,password:byId('uPass')?.value,role:byId('uRole')?.value,display_name:byId('uDisp')?.value||''})});
    }
    closeModal(); toast('已保存','ok'); loadUsers();
  }catch(e){ toast('保存失败：'+e.message,'err'); }
}
function showResetModal(id){
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box">
    <div class="modal-head">重置密码</div>
    <div class="modal-body"><div style="margin-bottom:8px"><label>新密码（至少 6 位）</label><input id="uNewPass" type="password" class="form-control"></div>
    <div class="hint">重置后该用户所有登录会话立即失效。</div></div>
    <div class="modal-foot"><button class="btn btn-sm" data-act="modal-cancel">取消</button><button class="btn btn-primary btn-sm" data-act="user-reset-save" data-id="${esc(id)}">重置</button></div>
  </div></div>`;
}
async function resetUserPassword(btn){
  try{
    await api('/api/users/'+btn.dataset.id+'/reset-password',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({password:byId('uNewPass')?.value||''})});
    closeModal(); toast('密码已重置','ok');
  }catch(e){ toast('重置失败：'+e.message,'err'); }
}

function buildSidebar(){
  let h = `<button type="button" class="sidebar-toggle" data-act="sidebar-toggle" title="${State.sidebarCollapsed?'展开导航':'收起导航'}"><i class="ti ti-${State.sidebarCollapsed?'chevron-right':'chevron-left'}"></i></button>`;
  NAV[State.curMod].groups.forEach(g=>{
    h += `<div class="cap" title="${esc(g.cap)}">${g.cap}</div>`;
    g.items.forEach(it=>{
      h += `<div class="fn ${it.id===State.curView?'active':''}" data-view="${it.id}" title="${esc(it.name)}"><i class="ti ti-${it.icon}"></i><span>${it.name}</span>${it.badge?`<span class="badge badge-sm ${it.badge==='TODO'?'bg-secondary':'bg-red'}">${it.badge}</span>`:''}</div>`;
    });
  });
  h += `<div class="sidebar-foot">投研大盘数据平台 · 生产系统<br>© 2026 投研数据团队</div>`;
  $('#sidebar').innerHTML = h;
  applySidebarCollapsed();
}
function renderViews(){
  // 原地重渲染会重建视图 DOM：先记住各看板已选/默认日期区间，重建后恢复，
  // 避免 fillDeferredData() 把「近一年」默认起始日重置为空而退化成按后端默认全量取数。
  const ranges = {};
  $$('#views .view').forEach(v=>{
    const s = v.querySelector('[data-range-start]')?.value || '';
    const e = v.querySelector('[data-range-end]')?.value || '';
    if(s || e) ranges[v.id] = {s, e};
  });
  $('#views').innerHTML = Object.entries(VIEWS).map(([k,v])=>`<section class="view ${k===State.curView?'active':''}" id="v-${k}">${v()}</section>`).join('');
  Object.entries(ranges).forEach(([id, r])=>{
    const v = byId(id); if(!v) return;
    const s = v.querySelector('[data-range-start]'), e = v.querySelector('[data-range-end]');
    if(s && r.s) s.value = r.s;
    if(e && r.e) e.value = r.e;
  });
  applyDefaultRanges();
  hydrateTables();
  // 交易计算页的百分位与A股总市值表由独立接口填充，DOM 重建后按内存数据补渲染
  if(State.curView==='tradecalc'){
    renderPreviewTable('tradepct'); renderPreviewPager('tradepct');
    renderPreviewTable('mktcap'); renderPreviewPager('mktcap');
  }
  // 视图 DOM 重建会清空 #logBody / 汇总卡片：从内存缓冲回放日志，并立即补一次最新状态。
  // 否则首屏 poll 已推进 seq 后日志永久空白，卡片要等下一个 15s 周期才刷新。
  replayLiveLogs();
  applyStatusToSummaryCards(State.S);
}
function switchView(id, forceDash=false){
  if(!VIEWS[id]) return;
  // 预览身份只允许看板视图；导航隐藏之外的兜底，后端接口仍会独立鉴权。
  if(isPreview() && !id.startsWith('dash')) return;
  State.curView = id;
  $$('.view').forEach(x=>x.classList.remove('active'));
  const el = byId('v-'+id); if(el) el.classList.add('active');
  // 宏观顶部中国/美国/基金行业标签切换视图时，左侧导航仍统一高亮「宏观指标」
  const navId = (id==='dashmacro_us'||id==='dashfund') ? 'dashmacro' : (id==='dashglance'||id==='dashfutures'||id==='dashbreadth') ? 'dashtrade' : id;
  $$('.fn').forEach(x=>x.classList.toggle('active',x.dataset.view===navId));
  if(id==='dashmacro'||id==='dashmacro_us'||id==='dashfund') syncMacroDimTabs(byId('v-'+id));
  if(id==='dashglance'||id==='dashtrade'||id==='dashfutures'||id==='dashbreadth') syncTradeDimTabs(byId('v-'+id));
  if(id.startsWith('dash')) setTimeout(()=>{ loadDashboard(forceDash); }, 30);
  if(id==='ovCollect') setTimeout(()=>{ renderOverview(); loadOverviewFlow(); loadOverviewMarketWatch(); }, 60);
  // 进入采集控制台立即补最新状态并回放日志，不等 15s 定时周期
  if(id==='console'){ refreshSummaryCards(); replayLiveLogs(); }
  // 默认月份（上月）交给后端回落：上月无派生数据时回落到最近有数据的月份；用户已切到其它月份则保留
  if(id==='macrocalc') setTimeout(()=>loadDerived(State.DERIVED_MONTH && State.DERIVED_MONTH!==PREV_MONTH ? State.DERIVED_MONTH : ''), 30);
  if(id==='etfcalc'){ syncEtfCalcDimTabs(byId('v-etfcalc')); setTimeout(()=>loadEtfCalc(), 30); }
  // 交易计算页：权益溢价百分位 + A股总市值（沪深）走独立分页接口，渲染到本页自己的表格/分页容器
  if(id==='tradecalc') setTimeout(()=>{
    const mst = State.PREVIEW_STATE.mktcap || {};
    Promise.all([
      loadPreview('tradepct'),
      loadPreview('mktcap',{page:mst.page||1,page_size:mst.size||25,start:mst.start||'',end:mst.end||'',order:mst.order||'desc'}),
    ]).then(()=>{
      renderPreviewTable('tradepct'); renderPreviewPager('tradepct');
      renderPreviewTable('mktcap'); renderPreviewPager('mktcap');
    });
  }, 30);
  if(id.startsWith('prev-')) setTimeout(()=>loadPreview(id.replace('prev-','')).then(()=>rerenderView(id)), 30);
  if(id==='mon-timing') setTimeout(()=>loadApiTiming().then(()=>{ rerenderView(id); renderTimingTable(); }), 30);
  else if(id.startsWith('mon-')){
    // 按当前 Tab 只拉对应分片：调用明细/采集量统计近 1MB，不再整包拉取
    const sec = id.replace('mon-','');
    setTimeout(()=>loadMonitor([sec]).then(()=>rerenderView(id)), 30);
  }
  if(id==='tasks') setTimeout(()=>{ loadTasks(); startTaskTimer(); }, 30);
  if(id!=='tasks') stopTaskTimer();
  if(id==='tasksched') setTimeout(()=>Promise.all([loadScheduleWindows(),loadScheduledTasks()]).then(()=>rerenderView('tasksched')), 30);
  if(id==='etfcfg'||id==='tradecfg') setTimeout(()=>loadScheduleWindows().then(()=>rerenderView(id)), 30);
  if(id.startsWith('assets-')) setTimeout(()=>loadAssetView(id), 30);
  if(id==='users') setTimeout(()=>loadUsers(), 30);
  window.scrollTo({top:0,behavior:'smooth'});
}
/* 数据到达后重渲染当前视图内容（保留激活态） */
function rerenderView(id){
  if(State.curView!==id) return;
  const el = byId('v-'+id); if(!el || !VIEWS[id]) return;
  el.innerHTML = VIEWS[id]();
  hydrateTables();
  if(id==='tradecalc'){
    renderPreviewTable('tradepct'); renderPreviewPager('tradepct');
    renderPreviewTable('mktcap'); renderPreviewPager('mktcap');
  }
  if(id.startsWith('dash')) renderDash();
}
async function refreshViewData(id){
  await loadAllBase();
  renderViews();
  // 切到目标视图后再强制取当前分组，避免拆分接口按旧 curView 取错组
  switchView(id, true);
}
function switchMod(mod){
  if(!NAV[mod] || !canMod(mod)) return;
  State.curMod = mod;
  $$('.mod').forEach(x=>x.classList.toggle('active',x.dataset.mod===mod));
  State.curView = NAV[mod].view || NAV[mod].groups[0].items[0].id;
  buildSidebar(); switchView(State.curView);
}

/* ==========================================================================
 * 图表（ECharts）
 * ========================================================================== */
/* X 轴必须取所有 series 的日期并集：消抹不同频率/缺失月份导致的尾部丢点
   （例如季度 GDP 与月度序列混排时，不能只取第一条 series 的日期作为 categories）。 */
function chartCategories(chart){
  const cats = new Set();
  (chart?.series||[]).forEach(s=>(s?.data||[]).forEach(p=>{
    if(Array.isArray(p) && p[0]!=null && p[0]!=='') cats.add(String(p[0]));
  }));
  (chart?.index_data||[]).forEach(p=>{
    if(Array.isArray(p) && p[0]!=null && p[0]!=='') cats.add(String(p[0]));
  });
  (chart?.overlays||[]).forEach(ov=>(ov?.data||[]).forEach(p=>{
    if(Array.isArray(p) && p[0]!=null && p[0]!=='') cats.add(String(p[0]));
  }));
  return [...cats].sort();
}
function filteredData(chart, months){
  const categories = chartCategories(chart);
  if(!months || months>=999) return categories;
  // 有些图（如 ETF 净流入细分）x 轴是名称而非日期，按时间过滤时原样保留
  const end = new Date(categories[categories.length-1]||State.LAST);
  if(isNaN(end.getTime())) return categories;
  const start = new Date(end); start.setMonth(start.getMonth()-months);
  if(isNaN(start.getTime())) return categories;
  const lo = start.toISOString().slice(0,10);
  return categories.filter(c=>{
    const d = new Date(c);
    return isNaN(d.getTime()) || c >= lo;
  });
}
/* 从当前看板视图读取绝对日期区间（日期框优先；快捷范围会写入日期框，天然覆盖） */
function chartRange(view){
  const s = view?.querySelector('[data-range-start]')?.value || '';
  const e = view?.querySelector('[data-range-end]')?.value || '';
  return { start:s, end:e };
}
/* 判断某个数据点日期是否落在区间内（兼容 YYYY-MM 与 YYYY-MM-DD） */
/* 从已加载的图数据取实际首末日期：日期框与快捷区间必须以数据的真实区间为准，
 * 不能只看系统交易日历的 State.LAST（数据未采到最新交易日时会与图形不一致）。
 * fullDateOnly=true 时只认 YYYY-MM-DD（日频图），否则兼容月频的 YYYY-MM。 */
function dataSpanFromCharts(charts, fullDateOnly){
  let lo = '', hi = '';
  const re = fullDateOnly ? /^\d{4}-\d{2}-\d{2}$/ : /^\d{4}-\d{2}(?:-\d{2})?$/;
  for(const c of charts || []){
    for(const s of c?.series || []){
      for(const p of s?.data || []){
        const d = String(p?.[0] || '');
        if(!re.test(d)) continue;
        if(!lo || d < lo) lo = d;
        if(!hi || d > hi) hi = d;
      }
    }
  }
  return lo ? {start:lo, end:hi} : null;
}
function valuationDataSpan(charts){
  return dataSpanFromCharts(charts, true);
}
/* 估值页自定义区间前端校验：返回错误文案，空串表示合法。
 * 规则与后端 /api/dashboard/valuation 400 兜底一致：两端齐全、YYYY-MM-DD、开始≤结束、
 * 结束不得晚于数据最新日（available.end，缺失时回落系统最新交易日）。
 * 开始早于数据最早日允许（由后端切片自然截取/空区间提示），避免顺序改两个日期时被误拦截。 */
function validateValuationRange(start, end, available){
  const okDate = v => /^\d{4}-\d{2}-\d{2}$/.test(v) && !isNaN(new Date(v+'T00:00:00').getTime());
  const s = String(start||'').trim(), e = String(end||'').trim();
  if(!s || !e) return '请选择完整的开始和结束日期';
  if(!okDate(s) || !okDate(e)) return '日期格式应为 YYYY-MM-DD';
  if(s > e) return '开始日期不能晚于结束日期';
  const hi = available && available.end ? available.end : (State.LAST||'');
  if(hi && e > hi) return `结束日期不能晚于最新数据日 ${hi}`;
  return '';
}
/* 日期/月份按自然月平移（月末对齐：2026-08-31 减 6 月 → 2026-02-28）。
 * 与后端 premium_series.shift_months 同口径，快捷区间「近 N 个月」即往前提 N 个月（含端点）。 */
function shiftMonthDate(s, months){
  const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(String(s||''));
  if(!m) return '';
  const total = Number(m[1])*12 + (Number(m[2])-1) + Number(months||0);
  const ny = Math.floor(total/12), nm = total - ny*12 + 1;
  const ymd = `${String(ny).padStart(4,'0')}-${String(nm).padStart(2,'0')}`;
  if(!m[3]) return ymd;
  const last = new Date(Date.UTC(ny, nm, 0)).getUTCDate();
  const nd = Math.min(Number(m[3]), last);
  return `${ymd}-${String(nd).padStart(2,'0')}`;
}
function inChartRange(date, range){
  if(!range || (!range.start && !range.end)) return true;
  const raw = String(date||'');
  if(!raw) return false;
  // 宏观日期为 YYYY-MM，ETF/交易为 YYYY-MM-DD；统一按日粒度比较，避免月份边界被误剔除
  const d = raw.length===7 ? raw+'-01' : raw;
  const lo = range.start ? (range.start.length===7 ? range.start+'-01' : range.start) : '';
  const hi = range.end ? (range.end.length===7 ? range.end+'-31' : range.end) : '';
  if(lo && d < lo) return false;
  if(hi && d > hi) return false;
  return true;
}
/* 按日期区间生成过滤后的图表副本，供各渲染函数直接使用，避免漏过滤。
   ETF 净流入排名（etf_rank）x 轴是 ETF 名称，series 不过滤，但更新明细区间。 */
function rangeChart(chart, range, months){
  if(!chart) return chart;
  const copy = {...chart};
  const isNameAxis = chart.layout==='etf_rank';
  if(!isNameAxis && Array.isArray(chart.series)){
    copy.series = chart.series.map(s=>({...s, data:(s.data||[]).filter(p=>inChartRange(p?.[0], range))}));
  }
  if(Array.isArray(chart.index_data)){
    copy.index_data = chart.index_data.filter(p=>inChartRange(p?.[0], range));
  }
  // 多条叠加（如黄金主图同时叠 COMEX 黄金 + 美元指数）逐条按同一区间裁剪
  if(Array.isArray(chart.overlays)){
    copy.overlays = chart.overlays.map(ov=>({...ov,
      data:(ov?.data||[]).filter(p=>inChartRange(p?.[0], range))}));
  }
  if(isNameAxis && range){
    if(range.start) copy.detail_start = range.start;
    if(range.end) copy.detail_end = range.end;
  }
  return copy;
}
function axisOpt(ax,i){
  return {type:'value',name:ax?.name||'',position:ax?.position||'left',offset:ax?.offset||0,
    nameTextStyle:{fontSize:9,color:'#8a97ac'},axisLabel:{fontSize:9,color:'#8a97ac'},
    splitLine:{show:i===0,lineStyle:{color:'#edf1f7'}},axisLine:{show:i===0}};
}
/* ===== 宏观图表数值展示：统一保留两位小数 =====
 * 后端保留原始精度（便于核对与重算），展示层四舍五入，避免 tooltip / 刻度出现
 * 359.62897000000004 这类浮点噪声，也让 5.0 与 4.55 不再混排成两种位数。 */
const MACRO_CHART_IDS = new Set([
  'gdp_trade','import_export','fai_investment','price','credit','money_gap','loan_new_chart','hh_deposit','gold','m2_market',  // 中国宏观 10 图
  'buffett', 'trade_real_rate',  // 中国宏观图11 巴菲特指标 + 图12 中美实际利率（统一两位小数 %）
  'finished_inventory','industrial_value','pmi','pmi_scissors','capacity_utilization',  // 中国宏观图13–图17 景气与库存
  'us_gdp','us_prices','us_employment','us_rates',                                                           // 美国宏观 4 图
]);
// 轴名里的单位：优先取括号内（「同比 (%)」→ %、「非农就业人数 (千人)」→ 千人）；
// 无括号时仅当轴名本身是纯单位（如「万亿元」）才当作单位，避免把「% / 百分点」当单位拼接。
const MACRO_PURE_UNITS = ['万亿元','万亿份','亿元','亿份','万吨','千只','万人','吨','点','元','%'];
function macroAxisUnit(name){
  const s = String(name||'').trim();
  if(!s) return '';
  const m = s.match(/[（(]([^）)]+)[）)]/);
  if(m) return m[1].trim();
  return MACRO_PURE_UNITS.includes(s) ? s : '';
}
// 单个数值 → 两位小数（千分位 + 固定两位），无值给占位符
function macroNumText(raw, unit){
  if(raw==null || raw==='') return '—';
  const n = Number(raw);
  if(!Number.isFinite(n)) return esc(raw);
  return n.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
    + (unit ? ' '+unit : '');
}
// 刻度文字：最多两位小数，去掉无意义的尾零（50000.00→50000、356.80→356.8），
// 避免亿元级轴上全是「50000.00」这种噪声，同时保留 356.81 这类真实两位精度。
function macroAxisText(v, unit){
  if(v==null || v==='') return '';
  const n = Number(v);
  if(!Number.isFinite(n)) return String(v);
  return String(Number(n.toFixed(2))) + (unit==='%' ? '%' : '');
}
// 宏观 tooltip：每个系列按自己所属 Y 轴的单位补后缀（CPI 用 %、非农用千人、M2 用万亿元）
function macroTooltipFormatter(chart){
  const series = chart.series||[], axes = chart.y_axes||[];
  const unitOf = p=>{
    const s = Number.isInteger(p.seriesIndex) ? series[p.seriesIndex] : series.find(x=>x.name===p.seriesName);
    const axisName = (axes[(s && s.y_axis_index)||0] || {}).name || '';
    const unit = macroAxisUnit(axisName);
    if(unit) return unit;
    // 「% / 百分点」这类混合口径轴拿不到单一单位：剪刀差按百分点、其余按 %
    if(String(p.seriesName||'').includes('剪刀差')) return '百分点';
    return String(axisName).includes('%') ? '%' : '';
  };
  return params => {
    const rows = Array.isArray(params) ? params : (params ? [params] : []);
    if(!rows.length) return '';
    const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
    const body = rows.map(p=>{
      const raw = (p.value && typeof p.value==='object' && 'value' in p.value) ? p.value.value : p.value;
      const val = macroNumText(raw, unitOf(p));
      return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
        + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
        + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
    }).join('');
    return `<div style="min-width:190px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
  };
}
/* 宏观图参考线：后端在 chart.mark_lines 给出 {y,label,color,text_color}；
   水平 markLine 用 yAxis 指定轴上的值，只挂在首条序列上，避免多线重复绘制。 */
function macroMarkLine(lines){
  return {
    silent:true, symbol:'none', animation:false,
    data:(lines||[]).filter(l=>l && Number.isFinite(Number(l.y))).map(l=>({
      yAxis:Number(l.y), name:String(l.label||''),
      lineStyle:{color:l.color||'#e0a100', type:'dashed', width:1.5},
      label:{show:true, formatter:String(l.label||''), position:'insideEndTop',
             color:l.text_color||'#a87900', fontSize:10},
    })),
  };
}
/* 区间色带 markArea：后端 chart.mark_areas 给出 {axis,y0,y1,label,color,text_color,position}，
   y0/y1 为 null 时分别取该轴自适应下/上限（lo/hi），用于「80% 线下方合理区间」这类区间底色。 */
function macroMarkArea(areas, lo, hi){
  return {
    silent:true, animation:false,
    data:(areas||[]).map(a=>{
      const y0 = (a.y0==null) ? Number(lo) : Number(a.y0);
      const y1 = (a.y1==null) ? Number(hi) : Number(a.y1);
      return [
        {yAxis:Math.max(y0,y1), name:String(a.label||''),
         itemStyle:{color:a.color||'rgba(22,163,74,0.10)'},
         label:{show:!!a.label, formatter:String(a.label||''), position:a.position||'insideTopLeft',
                color:a.text_color||'#15803d', fontSize:10}},
        {yAxis:Math.min(y0,y1)},
      ];
    }),
  };
}
/* 区间极值标注统一实现（国债 / 利差 / ETF 叠加指数 / 交易各图共用）：
   - seriesExtremaMarkPoint：返回挂到 series 上的 markPoint 配置（保持配置兼容，便于断言）
   - drawSeriesExtremaGraphic：当前 ECharts 精简构建不渲染 markPoint，统一用 graphic 叠加
     圆点 + 标签；支持多 grid / 多 Y 轴，标签碰撞时上下错位，dataZoom / resize 后重算像素坐标
   - bindSeriesExtrema：setOption 后调用，缓存 specs 并绑定 resize / dataZoom 重算 */
function seriesExtremaMarkPoint(values, categories, color, fmt){
  let hi = -Infinity, lo = Infinity, hiIdx = -1, loIdx = -1;
  (values||[]).forEach((raw, i)=>{
    const v = (raw && typeof raw==='object' && 'value' in raw) ? raw.value : raw;
    if(v==null || v==='') return;
    const n = Number(v);
    if(!Number.isFinite(n)) return;
    if(n > hi){ hi = n; hiIdx = i; }
    if(n < lo){ lo = n; loIdx = i; }
  });
  if(hiIdx < 0 || loIdx < 0) return null;
  const f = fmt || (v=>`${String(Number(Number(v).toFixed(3)))}%`);
  const mark = (idx, val, tag, position)=> ({
    name: tag,
    coord: [categories[idx], val],
    value: val,
    label: {
      show: true, position, distance: 4, fontSize: 9, fontWeight: 600,
      color: '#1f2937', backgroundColor: 'rgba(255,255,255,.92)',
      borderColor: color, borderWidth: 1, borderRadius: 3, padding: [2, 4],
      formatter: `${tag} ${f(val)}`,
    },
  });
  return {
    symbol: 'circle', symbolSize: 7, animation: false,
    itemStyle: {color, borderColor: '#fff', borderWidth: 1.5},
    data: [
      mark(hiIdx, hi, '最高', 'top'),
      mark(loIdx, lo, '最低', 'bottom'),
    ],
  };
}
function drawSeriesExtremaGraphic(inst, specs){
  if(!inst || !specs || !specs.length) return;
  const w = inst.getWidth(), h = inst.getHeight();
  if(!(w > 0) || !(h > 0)) return;
  const items = [];
  specs.forEach(sp=>{
    const vals = sp.values || [], cats = sp.categories || [];
    let hi = -Infinity, lo = Infinity, hiIdx = -1, loIdx = -1;
    vals.forEach((raw, i)=>{
      const v = (raw && typeof raw==='object' && 'value' in raw) ? raw.value : raw;
      if(v==null || v==='') return;
      const n = Number(v);
      if(!Number.isFinite(n)) return;
      if(n > hi){ hi = n; hiIdx = i; }
      if(n < lo){ lo = n; loIdx = i; }
    });
    if(hiIdx < 0 || loIdx < 0) return;
    const fmt = sp.fmt || (v=>String(Number(Number(v).toFixed(3))));
    const color = sp.color || '#5b9bff';
    const xAxisIndex = sp.xAxisIndex || 0, yAxisIndex = sp.yAxisIndex || 0;
    items.push({kind:'最高', date:cats[hiIdx], value:hi, color, text:`最高 ${fmt(hi)}`, xAxisIndex, yAxisIndex});
    items.push({kind:'最低', date:cats[loIdx], value:lo, color, text:`最低 ${fmt(lo)}`, xAxisIndex, yAxisIndex});
  });
  if(!items.length){ inst.setOption({graphic:[]}); return; }
  const placed = [];
  const graphics = [];
  items.forEach(it=>{
    const p = inst.convertToPixel(
      {xAxisIndex:it.xAxisIndex, yAxisIndex:it.yAxisIndex}, [it.date, it.value]);
    if(!Array.isArray(p) || !p.every(Number.isFinite)) return;
    const px = p[0], py = p[1];
    // 缩放后落在可视网格之外的极值不画，避免贴边 / 出界
    if(px < 44 || px > w - 30 || py < 28 || py > h - 66) return;
    const tw = it.text.length * 6.8 + 10, th = 16;
    let x = Math.min(Math.max(px - tw/2, 6), w - tw - 6);
    let y = it.kind==='最高' ? py - th - 8 : py + 8;
    for(let k=0; k<10; k++){
      const hit = placed.some(r=>!(x + tw + 3 < r.x || r.x + r.tw + 3 < x
        || y + th + 2 < r.y || r.y + r.th + 2 < y));
      if(!hit) break;
      const dir = it.kind==='最高' ? -1 : 1;
      y += dir * 18;
      if(y < 34 || y > h - 70 - th){
        y = py + (it.kind==='最高' ? 8 : -th - 8) + ((k % 2===0) ? 12 : -12);
      }
    }
    y = Math.min(Math.max(y, 34), h - 70 - th);
    placed.push({x, y, tw, th});
    graphics.push(
      {type:'circle', shape:{cx:px, cy:py, r:4},
       style:{fill:it.color, stroke:'#fff', lineWidth:1.5}, silent:true, z:100},
      {type:'text', style:{text:it.text, x, y, fill:'#e8f0fb', fontSize:9.5,
        fontWeight:600, backgroundColor:'rgba(7,22,40,.92)', borderColor:it.color,
        borderWidth:1, padding:[2,4], borderRadius:3}, silent:true, z:101}
    );
  });
  inst.setOption({graphic: graphics});
}
function bindSeriesExtrema(inst, specs){
  if(!inst) return;
  const had = !!(inst.__extrema && inst.__extrema.specs && inst.__extrema.specs.length);
  inst.__extrema = (specs && specs.length) ? {specs} : null;
  if(!inst.__extrema){
    if(had) inst.setOption({graphic:[]});
    return;
  }
  if(!inst.__extremaBound){
    inst.__extremaBound = true;
    const rawResize = inst.resize.bind(inst);
    inst.resize = (...args)=>{
      rawResize(...args);
      const st = inst.__extrema;
      if(st) drawSeriesExtremaGraphic(inst, st.specs);
    };
    inst.on('dataZoom', ()=>{
      const st = inst.__extrema;
      if(st) drawSeriesExtremaGraphic(inst, st.specs);
    });
  }
  drawSeriesExtremaGraphic(inst, inst.__extrema.specs);
}
const exFmtPct = v=>`${Number(Number(v).toFixed(2))}%`;
const exFmtYi = v=>`${Number(Number(v).toFixed(2))}亿`;
const exFmtWanYi = v=>`${Number(Number(v).toFixed(2))}万亿`;
const exFmtPoint = v=>Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
/* 非国债图的极值规则：按图 ID 指定要标注的系列与标签格式（区间内首次极值点）。 */
const CHART_EXTREMA_RULES = {
  trade_margin_flow: [{series:'融资买入额', fmt:exFmtYi}],
  trade_margin_aux: [{series:'融资余额占流通市值比', fmt:exFmtPct}],
};
/* 利差图顶部「最新利差」条：按前端已筛选的期限序列取区间最后一个有效点，
   与图内曲线同源（随期限多选 / 日期区间重绘自动更新）。 */
const BOND_SPREAD_LABELS = {'1y':'1年','2y':'2年','5y':'5年','10y':'10年','30y':'30年'};
const BOND_SPREAD_COLORS = {'1y':'#2563eb','2y':'#c026d3','5y':'#16a36a','10y':'#ea8c28','30y':'#8056d8'};
function bondSpreadLatestHtml(series){
  const list = series || [];
  const chips = list.map(s=>{
    const color = s.color || BOND_SPREAD_COLORS[s.term] || '#5b9bff';
    const label = BOND_SPREAD_LABELS[s.term] || String(s.name||'').replace(/^中美利差/,'');
    let last = null;
    const data = s.data || [];
    for(let i=data.length-1; i>=0; i--){
      const p = data[i];
      if(p && p[1]!=null && p[1]!=='' && Number.isFinite(Number(p[1]))){ last = p; break; }
    }
    const val = last ? `${String(Number(Number(last[1]).toFixed(3)))}%` : '—';
    const day = last ? String(last[0]).slice(5) : '';
    return `<span class="bond-spread-chip"><span class="k">${esc(label)}</span>`
      + `<span class="v" style="color:${color}">${val}</span>`
      + `<span class="k">${esc(day)}</span></span>`;
  }).join('');
  return `<span class="bond-spread-latest-title">最新利差（美 − 中，按已选期限）</span>`
    + (chips || '<span class="bond-spread-empty">所选区间暂无期限数据</span>');
}
function paintBondSpreadLatest(card, chart){
  const box = card?.querySelector('[data-bond-spread-latest]'); if(!box) return;
  box.innerHTML = bondSpreadLatestHtml(chart?.series || []);
}
function renderChartNode(node, chart, months, opts){
  if(!node) return;
  const fullRange = !!(opts && opts.fullRange);
  // 宏观维度（中国 / 美国）：数值一律两位小数。group 由 renderDash 透传；
  // 未传 group 的复用场景（单测）按图表 id 兜底，保证同一套格式化生效。
  const isMacroDim = !!(opts && (opts.group==='macro' || opts.group==='macro_us'))
    || MACRO_CHART_IDS.has(chart.id);
  // 国债收益率图（中国 / 美国各一张 + 利差图）：% 轴、刻度步长随数据范围自适应、非 0 起点、横轴缩放
  const isBond = chart.layout==='trade_bond_yield'
    || chart.id==='trade_bond' || chart.id==='trade_bond_cn' || chart.id==='trade_bond_us'
    || chart.id==='trade_bond_spread';
  const isBondSpread = isBond && (chart.id==='trade_bond_spread' || chart.layout==='trade_bond_spread');
  // 图4 美债 10Y−2Y 期限利差：也是利差图（有 parts 分项 / 负值倒挂），但与中美利差用不同分项文案
  const isUsSpread = isBond && chart.id==='trade_bond_us_spread';
  const isSpreadChart = isBondSpread || isUsSpread;
  // 利差图 tooltip 分项：后端 series.parts = [日期, 一边收益率, 另一边收益率]（中美=[美,中]、10Y−2Y=[10Y,2Y]），按 序列名|日期 建索引
  const bondSpreadParts = new Map();
  if(isSpreadChart){
    (chart.series||[]).forEach(s=>(s.parts||[]).forEach(pt=>{
      if(Array.isArray(pt) && pt.length>=3) bondSpreadParts.set(`${s.name}|${pt[0]}`, pt);
    }));
  }
  const ins = initChart(node);
  // 融资回报为年度序列（含 2026* 这类非常规日期标签），不走日期窗口过滤；
  // 月度图（宏观图6 / 基金行业图1、图2）只借用自适应轴，仍按时间窗口过滤。
  const categories = chart.annual_axis ? chartCategories(chart) : filteredData(chart, months);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const extremaSpecs = [];
  const rules = isBond ? [] : (CHART_EXTREMA_RULES[chart.id] || []);
  const mlAxesDone = new Set();
  // 区间色带轴的固定上下限：与自适应规则同口径，且纳入参考线 y 值（保证 80% 线与色带完整可见）
  const bandBounds = {};
  (chart.mark_areas||[]).forEach(a=>{
    const ax = Number(a?.axis ?? 0);
    if(bandBounds[ax]) return;
    const vals = [];
    (chart.series||[]).forEach(s=>{
      if(Number(s.y_axis_index||0)!==ax) return;
      dataOf(s).forEach(v=>{ const n=Number(v); if(v!=null && Number.isFinite(n)) vals.push(n); });
    });
    (chart.mark_lines||[]).forEach(l=>{
      if(!l || (l.axis!=null && Number(l.axis)!==ax)) return;
      const n = Number(l.y); if(Number.isFinite(n)) vals.push(n);
    });
    if(!vals.length) return;
    const lo0 = Math.min(...vals), hi0 = Math.max(...vals);
    const span = Math.max(hi0-lo0, Math.abs(hi0)*0.05, 1e-6);
    let lo = lo0 - span*0.12; if(lo0>=0) lo = Math.max(0, lo);
    const hi = hi0 + span*0.12;
    bandBounds[ax] = {lo:Number(lo.toFixed(2)), hi:Number(hi.toFixed(2))};
  });
  const bandAxesDone = new Set();
  const series = (chart.series||[]).map((s,i)=>{
    const values = dataOf(s);
    // 序列色优先级：后端指定 > 调色板轮转；增量柱的图例固定用「涨」色（红），
    // 柱体本身按每根的正负红绿着色，图例只表达「这是净增/净减」这一类。
    const base = s.color || (s.color_by_sign ? SIGN_UP : CLR[i%CLR.length]);
    const data = s.color_by_sign
      ? values.map(v=>v==null ? null : ({value:v, itemStyle:{color:Number(v)>=0?SIGN_UP:SIGN_DOWN}}))
      : values;
    // 国债图每条曲线 / 规则图指定系列：标注所选区间内最高最低点
    const rule = rules.find(r=>r.series===s.name) || null;
    const fmt = isBond ? null : (rule ? rule.fmt : null);
    const markPoint = (isBond || rule)
      ? seriesExtremaMarkPoint(values, categories, base, fmt || undefined) : null;
    if(markPoint) extremaSpecs.push({
      values, categories, xAxisIndex:0, yAxisIndex:s.y_axis_index||0, color:base,
      fmt: fmt || (v=>`${String(Number(Number(v).toFixed(3)))}%`),
    });
    // 参考线：默认挂首条序列；带 axis 指定的（如图5/图6 所选区间 10/50/90 分位线）挂到该轴首条序列
    const mlDefs = chart.mark_lines || [];
    let markLine = null;
    if(mlDefs.length){
      const axisLines = mlDefs.filter(l=>l && l.axis!=null);
      const generic = mlDefs.filter(l=>l && l.axis==null);
      if(generic.length && i===0) markLine = macroMarkLine(generic);
      else if(axisLines.length){
        const yi = Number(s.y_axis_index||0);
        const mine = axisLines.filter(l=>Number(l.axis)===yi);
        if(mine.length && !mlAxesDone.has(yi)){ mlAxesDone.add(yi); markLine = macroMarkLine(mine); }
      }
    }
    // 区间色带：挂到该轴首条序列，避免多线重复绘制
    let markArea = null;
    if(bandBounds[Number(s.y_axis_index||0)]){
      const ax = Number(s.y_axis_index||0);
      const mine = (chart.mark_areas||[]).filter(a=>Number(a?.axis ?? 0)===ax);
      if(mine.length && !bandAxesDone.has(ax)){
        bandAxesDone.add(ax);
        markArea = macroMarkArea(mine, bandBounds[ax].lo, bandBounds[ax].hi);
      }
    }
    return {
      name:s.name, type:s.type||'line', data, yAxisIndex:s.y_axis_index||0,
      smooth:true, showSymbol:!!s.markers, ...(s.markers?{symbol:'circle',symbolSize:6}:{}),
      connectNulls:true,
      lineStyle:{width:2,color:base,...(s.dash?{type:'dashed'}:{})},
      itemStyle:{color:base},
      // 增量柱日频一年 300 根：按类目宽度取 55%，避免柱子挤成色块盖住折线；
      // 用百分比而非固定像素，放大（dataZoom）后柱子会随类目自动变宽。
      ...(s.color_by_sign ? {barWidth:'55%'} : {}),
      ...(markPoint ? {markPoint} : {}),
      ...(markLine ? {markLine} : {}),
      ...(markArea ? {markArea} : {}),
    };
  });
  // 利差图：所选期限出现负值（中美利差 / 美债 10Y−2Y 倒挂）时，在首条序列画 0 分界虚线；
  // 美债 10Y−2Y 另画 0 以下倒挂浅红区域（从 0 到区间最低值）
  if(isSpreadChart && series.length){
    const allVals = [];
    series.forEach(s=>(s.data||[]).forEach(v=>{
      if(v==null || v==='') return;
      const n = Number(v);
      if(Number.isFinite(n)) allVals.push(n);
    }));
    const minVal = allVals.length ? Math.min(...allVals) : 0;
    if(allVals.length && minVal < 0){
      series[0].markLine = {silent:true, symbol:['none','none'], animation:false,
        lineStyle:{color:'rgba(245,184,92,.7)', type:'dashed', width:1},
        label:{show:true, formatter:'0 分界线', position:'insideEndTop', color:'#f5b85c', fontSize:9},
        data:[{yAxis:0}]};
      if(isUsSpread){
        series[0].markArea = {silent:true, animation:false,
          data:[[{yAxis:0, name:'倒挂区（利差 < 0）',
                 itemStyle:{color:'rgba(229,72,77,0.08)'},
                 label:{show:true, formatter:'倒挂区（利差 < 0）', position:'insideBottomLeft',
                        color:'#c5282d', fontSize:9}},
                {yAxis:minVal}]]};
      }
    }
  }
  const maxIdx = Math.max(0,...series.map(s=>s.yAxisIndex));
  const ax = (chart.y_axes||[]).slice();
  while(ax.length<=maxIdx) ax.push({name:'占比 (%)',position:ax.length%2?'right':'left'});
  // 图3 两融资金流：双轴 0 刻度对齐 + 数值保留两位小数。
  // 做法：每轴取对称范围 [-M, M]（M 为该轴数据绝对最大值的 nice 上取整），
  // 这样 0 恒在两轴正中、像素高度一致；固定 interval/splitNumber 使正中恰有 0 刻度线。
  const isMarginFlow = chart.id==='trade_margin_flow';
  // 图4 两融杠杆指标（独立双轴）：融资保证金比例 / 融资余额占流通市值比，
  // 左轴从 0 起（min=0、关闭 scale），右轴按可见区间自适应、不从 0 起。
  const isMarginAux = chart.id==='trade_margin_aux';
  // 图5/图6：单轴换手率/融资买入占比（% 自适应）+ 所选区间 10/50/90 分位水平线
  const isTradePct = chart.id==='trade_turnover' || chart.id==='trade_financing_pct';
  // 向上取到「半档」整齐数：2736→3000、480→500，既留出余量又不把内容压成一小条。
  const niceCeil = v=>{
    if(!(v>0)) return 1;
    const step = Math.pow(10,Math.floor(Math.log10(v)))/2;
    return Math.ceil(v/step)*step;
  };
  const marginM = ax.map((_,i)=>{
    let m=0;
    series.forEach(s=>{
      if((s.yAxisIndex||0)!==i) return;
      (s.data||[]).forEach(d=>{
        const raw=(d && typeof d==='object' && 'value' in d) ? d.value : d;
        if(raw==null||raw==='') return;
        const n=Number(raw);
        if(Number.isFinite(n)) m=Math.max(m,Math.abs(n));
      });
    });
    return niceCeil(m);
  });
  // tooltip 立即隐藏（无淡出残影）+ 不透明背景 + 清晰文字，避免遮住图表文字/曲线
  const tooltip = {trigger:'axis',axisPointer:{type:'cross'},confine:true,
    transitionDuration:0,backgroundColor:'rgba(14,22,38,.97)',borderColor:'#2b3a52',borderWidth:1,
    textStyle:{color:'#e9eef7',fontSize:11},
    extraCssText:'box-shadow:0 8px 24px rgba(0,0,0,.45);border-radius:6px;'};
  // 宏观图（中国 9 图 / 美国 4 图）的 tooltip 在下方统一挂载：两位小数 + 各轴单位。
  // 图3 两融资金流：两条序列单位都是亿元，tooltip 固定两位小数（后端已 round(2)，
  // 这里统一补零，避免 1750.7 与 1750.70 混排）；color_by_sign 的柱值在 p.value.value。
  if(isMarginFlow){
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
      const body = rows.map(p=>{
        const raw = (p.value && typeof p.value==='object' && 'value' in p.value) ? p.value.value : p.value;
        const val = (raw==null||raw==='') ? '—'
          : Number(raw).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}) + ' 亿元';
        return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
      }).join('');
      return `<div style="min-width:200px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
    };
  }
  // 图4 两融杠杆指标：两条序列均以 % 为单位，tooltip 统一两位小数 + %
  if(isMarginAux){
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
      const body = rows.map(p=>{
        const raw = (p.value && typeof p.value==='object' && 'value' in p.value) ? p.value.value : p.value;
        const val = (raw==null||raw==='') ? '—'
          : Number(raw).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}) + ' %';
        return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
      }).join('');
      return `<div style="min-width:210px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
    };
  }
  // 图5/图6：单轴换手率/融资占比（%），tooltip 统一两位小数，并附注所选区间 10/50/90 分位值
  if(isTradePct){
    const st = chart.stats || {};
    const f = v => (v==null||!Number.isFinite(Number(v))) ? '—'
      : Number(v).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}) + ' %';
    const qRow = (label,color,v)=>`<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:2px;font-size:10px">`
      + `<span style="display:inline-flex;align-items:center;gap:5px;color:${color}">${label}</span>`
      + `<b style="color:#fff;margin-left:auto">${f(v)}</b></div>`;
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
      const body = rows.map(p=>{
        const raw = (p.value && typeof p.value==='object' && 'value' in p.value) ? p.value.value : p.value;
        const val = f(raw);
        return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
      }).join('');
      const quant = (st.p10!=null||st.p50!=null||st.p90!=null)
        ? `<div style="margin-top:5px;padding-top:4px;border-top:1px solid rgba(255,255,255,.14)">`
          + qRow('90 分位','#f47b7f',st.p90) + qRow('50 分位','#b794f4',st.p50) + qRow('10 分位','#4ade9f',st.p10)
          + `</div>` : '';
      return `<div style="min-width:205px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}${quant}</div>`;
    };
  }
  // 国债收益率：所有序列均为百分比，tooltip 统一带 %；
  // 利差图额外展示「美 X% − 中 Y%」分项，日期用完整 YYYY-MM-DD。
  if(isBond){
    const pct3 = v => `${String(Number(Number(v).toFixed(3)))}%`;
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(isSpreadChart
        ? (categories[rows[0]?.dataIndex] ?? rows[0]?.axisValue ?? rows[0]?.axisValueLabel ?? '')
        : (rows[0]?.axisValueLabel ?? rows[0]?.name ?? ''));
      const body = rows.map(p=>{
        const raw = p.value;
        const val = (raw==null||raw==='') ? '—'
          : Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:3}) + ' %';
        let sub = '';
        if(isSpreadChart){
          const date = categories[p.dataIndex] ?? title;
          const pt = bondSpreadParts.get(`${p.seriesName}|${date}`);
          if(pt){
            sub = `<div style="font-size:10px;color:#9bb0cc;margin-left:13px;margin-top:1px">`
              + (isUsSpread
                ? `10 年期美债 ${pct3(pt[1])} − 2 年期美债 ${pct3(pt[2])}`
                : `美 ${pct3(pt[1])} − 中 ${pct3(pt[2])}`)
              + `</div>`;
          }
        }
        return `<div style="margin-top:3px"><div style="display:flex;justify-content:space-between;gap:18px;align-items:center">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>${sub}</div>`;
      }).join('');
      return `<div style="min-width:190px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
    };
  }
  // 国债收益率曲线横轴支持滚动/滑动：inside 滚轮缩放 + slider 底部滑块。
  // 用户显式选定时间区间时（快捷范围/日期框），横轴默认铺满整个区间；未选区间时保留近 1 年（约 250 交易日）窗口，避免全历史过密。
  // 基金行业两图：横轴可滑动 + 更大留白 + 两位小数，避免轴名/图例遮挡文字
  const isFund = chart.id==='amac_fund_scale' || chart.id==='amac_fund_class';
  if(isFund){
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
      const body = rows.map(p=>{
        const raw = p.value;
        const val = (raw==null||raw==='') ? '—'
          : Number(raw).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
        return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
      }).join('');
      return `<div style="min-width:190px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
    };
  }
  // 宏观维度：所有系列统一两位小数，单位按系列所属 Y 轴名解析（% / 亿元 / 万亿元 / 千人 / 吨…）
  if(isMacroDim) tooltip.formatter = macroTooltipFormatter(chart);
  // 融资回报 5 图：tooltip 按系列所属 Y 轴名解析单位（规模亿元 / 覆盖率% / 家数）
  if(chart.annual_axis){
    const unitOf = name=>{
      const m = String(name||'').match(/[（(]([^）)]+)[）)]/);
      const u = m ? m[1].trim() : '';
      return u.includes('/') ? '' : u;
    };
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
      const body = rows.map(p=>{
        const raw = (p.value && typeof p.value==='object' && 'value' in p.value) ? p.value.value : p.value;
        const def = (chart.series||[])[p.seriesIndex]
          || (chart.series||[]).find(s=>s.name===p.seriesName) || {};
        const axis = (chart.y_axes||[])[def.y_axis_index||0] || {};
        const unit = unitOf(axis.name);
        const suffix = unit==='%' ? '%' : (unit ? ' '+unit : '');
        const val = (raw==null||raw==='') ? '—'
          : Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:2}) + suffix;
        return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
      }).join('');
      return `<div style="min-width:200px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
    };
  }
  const zoomStart = categories.length>250 ? Math.round((1-250/categories.length)*100) : 0;
  // fullRange=true：显式区间场景，横轴覆盖区间全量（isFund 一直以来就是全量展示）
  const bondStart = fullRange ? 0 : zoomStart;
  // 日频长窗口单图（两融资金流）也走缩放条：与债券图同一套交互，默认近 250 个交易日
  const zoomed = isBond || isFund || !!chart.zoom;
  const zoomOpt = zoomed ? {dataZoom:[
    {type:'inside',start:isFund?0:bondStart,end:100},
    {type:'slider',height:16,bottom:8,brushSelect:false,showDetail:true,start:isFund?0:bondStart,end:100},
  ]} : {};
  const gridBottom = isBond ? 76 : isFund ? 66 : chart.zoom ? 72 : 52;
  const xLabel = {fontSize:9, hideOverlap:true, rotate:categories.length>18?30:0, margin:8};
  if(isBond || chart.zoom){
    // 长窗口横轴改水平短日期并自动抽稀，避免斜排标签挤成一团；
    // 放大（dataZoom）后 ECharts 会自动加密标签。
    const shortSpan = categories.length<=180;
    Object.assign(xLabel, {rotate:0, interval:'auto', margin:10,
      formatter: v=>{
        const s = String(v==null?'':v);
        if(!/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
        return shortSpan ? s.slice(5) : s.slice(0,7);
      }});
  }
  ins.setOption({animation:false,color:CLR,
    tooltip,
    legend:{top:2,type:'scroll',textStyle:{fontSize:10}},
    grid:{left:isFund?58:58,right:ax.length>1?40+(ax.length-1)*52:40,
          top:isBond||isFund?38:42,bottom:gridBottom},
    xAxis:{type:'category',data:categories,axisLabel:xLabel,axisLine:{lineStyle:{color:'#e3e9f2'}}},
    yAxis:ax.map((a,i)=>{
      const opt = axisOpt(a,i);
      if(isFund) opt.nameTextStyle = {fontSize:9,color:'#8a97ac',padding:[0,0,3,0]};
      // 宏观（中国/美国）：刻度最多两位小数，百分比轴补 %，与 tooltip 口径一致
      if(isMacroDim){
        const unit = macroAxisUnit(a.name);
        opt.axisLabel.formatter = v => macroAxisText(v, unit);
      }
      // 国债收益率轴（中美分图）：刻度步长随可见数据范围自适应（不固定 10BP）、不从 0 起；
      // 刻度最多两位小数并去掉无意义尾零，统一带百分号（0.05 步长显示两位、0.1 步长显示一位）。
      if(isBond){
        opt.scale = true;
        opt.axisLabel.formatter = v => (v==null||v==='')
          ? '' : `${Number(Number(v).toFixed(2))}%`;
      }
      // 基金图刻度保留两位小数，名称与刻度不重叠
      if(isFund) opt.axisLabel.formatter = v => (v==null||v==='')?'':Number(v).toFixed(2);
      // 图3 两轴取对称范围 [-M, M]，0 落在正中同一水平线；刻度两位小数并补零。
      // interval 固定为 M/2（即 5 段），保证两轴分段数一致、0 刻度线重合。
      if(isMarginFlow){
        const M = marginM[i] || 1;
        opt.min = -M; opt.max = M; opt.interval = M/2; opt.splitNumber = 5;
        opt.axisLabel.formatter = v => (v==null||v==='')?'':Number(v).toFixed(2);
      }
      // 图4 两融杠杆指标：左轴从 0 起（min=0、scale=false），右轴自适应非 0 起点（scale=true）；
      // 刻度带 %（最多两位小数）
      if(isMarginAux){
        if(i===0){
          opt.scale = false;
          opt.min = 0;
        }else{
          opt.scale = true;
        }
        opt.axisLabel.formatter = v => (v==null||v==='')
          ? '' : `${Number(Number(v).toFixed(2))}%`;
      }
      // 图5/图6：单轴自适应留白（%），10/50/90 分位线与 10~90 带同量纲同轴
      if(isTradePct){
        opt.scale = true;
        opt.axisLabel.formatter = v => (v==null||v==='')
          ? '' : `${Number(v).toFixed(2)}%`;
      }
      // 自适应纵轴（融资回报 5 图 + 宏观图1/3/5/6/7/8/10 + 基金行业图1/图2）：
      // adaptive_axis=true 表示全部轴；数组表示仅指定轴索引自适应（如 [0] 只左轴、[1] 只右轴）。
      // 每轴 scale 自适应，并在最小值下方留 12% 区间高度，避免曲线贴底；非负数据下限不低于 0。
      const adaptiveOn = chart.adaptive_axis === true
        || (Array.isArray(chart.adaptive_axis) && chart.adaptive_axis.includes(i));
      if(adaptiveOn){
        opt.scale = true;
        opt.min = v => {
          const lo = Number(v.min ?? 0), hi = Number(v.max ?? 0);
          const span = Math.max(hi - lo, Math.abs(hi) * 0.05, 1e-6);
          let next = lo - span * 0.12;
          if(lo >= 0) next = Math.max(0, next);
          return Number(next.toFixed(2));
        };
        // 配置了 0 警戒线的轴：全负区间把上限抬到 0，保证 0 线可见（下限仍非 0 起点 + 留白）；
        // 含正值的区间 max 仍取数据最大值，不受影响。
        if((chart.mark_lines||[]).some(l=>l && Number(l.y)===0)){
          opt.max = v => Math.max(Number(v.max ?? 0), 0);
        }
        // 配置区间色带的图（如图11 巴菲特指标 80% 线）：固定上下限，保证分界线与色带完整可见
        if(bandBounds[i]){
          opt.min = bandBounds[i].lo;
          opt.max = bandBounds[i].hi;
        }
        // 仅融资回报（年度序列）沿用统一刻度格式；宏观/基金保留各自既有刻度格式（两位小数/单位）
        if(chart.annual_axis){
          const pctAxis = /%/.test(String(a?.name||''));
          opt.axisLabel = {...opt.axisLabel, formatter:v=>(v==null||v==='')
            ? '' : Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2}) + (pctAxis ? '%' : '')};
        }
      }
      return opt;
    }), series, ...zoomOpt,
  },{notMerge:true});
  // 最高最低点用 graphic 叠加（精简 ECharts 不渲染 markPoint），随 dataZoom / resize 重算
  bindSeriesExtrema(ins, extremaSpecs);
  return ins;
}
/* 两融图 1:1 复刻生产 trade_margin_split：2 grid / 4 Y轴 / 2 X轴 / 2 dataZoom / 联动 */
function renderMarginSplitNode(node, chart, months){
  if(!node) return;
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const upper = chart.series.filter(s=>s.y_axis_index!==1 && s.y_axis_index!==3);
  const lower = chart.series.filter(s=>s.y_axis_index===1);
  const lowerRight = chart.series.filter(s=>s.y_axis_index===3);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const extremaSpecs = [];
  const MARGIN_EXTREMA = {
    '两融余额': {fmt:exFmtYi},
    '融资买入额占比': {fmt:exFmtPct},
  };
  const line = (s,i,gi,yi)=>{
    const values = dataOf(s), color = CLR[i%CLR.length];
    const out = {name:s.name,type:'line',xAxisIndex:gi,yAxisIndex:yi,data:values,
      smooth:true,showSymbol:false,symbolSize:5,connectNulls:true,
      lineStyle:{width:2,color},itemStyle:{color}};
    // 区间极值：两融余额、融资买入额占比各自标注最高/最低点
    const rule = MARGIN_EXTREMA[s.name];
    if(rule){
      const mp = seriesExtremaMarkPoint(values, categories, color, rule.fmt);
      if(mp){
        out.markPoint = mp;
        extremaSpecs.push({values, categories, xAxisIndex:gi, yAxisIndex:yi, color, fmt:rule.fmt});
      }
    }
    // 参考线由后端 chart.mark_lines 驱动（如平均维持担保比例 240% 警戒线），按 series 只挂对应序列
    const lines = (chart.mark_lines||[]).filter(l=>l && (!l.series || l.series===s.name));
    if(lines.length) out.markLine = macroMarkLine(lines);
    return out;
  };
  ins.setOption({animation:false,color:CLR,
    grid:[{left:62,right:158,top:54,height:'27%'},{left:62,right:158,top:'50%',bottom:96}],
    axisPointer:{link:[{xAxisIndex:'all'}]},
    legend:{top:4,type:'scroll',textStyle:{fontSize:10}},
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true},
    xAxis:[
      {type:'category',gridIndex:0,data:categories,axisLabel:{show:false},axisTick:{show:false},splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
      {type:'category',gridIndex:1,data:categories,splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}},axisLabel:{fontSize:10,hideOverlap:true,rotate:categories.length>18?30:0,margin:14}},
    ],
    yAxis:[
      // 两融余额是存量指标（长期在万亿级窄幅波动），从 0 起会把曲线压成一条平线；
      // 这里按当前可见区间的数据范围自适应取轴，0 点不必落在图上。
      {type:'value',name:'两融余额 (亿元)',position:'left',gridIndex:0,scale:true,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      {type:'value',name:'参与交易投资者数 (万名)',position:'right',gridIndex:0,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
      // 下图两轴（维持担保比例 / 融资买入额占比）按当前可见区间自适应、不从 0 起，趋势变化更明显
      {type:'value',name:'维持担保比例 (%)',position:'left',gridIndex:1,scale:true,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      {type:'value',name:'融资买入额占比 (%)',position:'right',gridIndex:1,scale:true,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
    ],
    dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
    series:[
      ...upper.map((s,i)=>line(s,i,0,s.y_axis_index===2?1:0)),
      ...lower.map((s,i)=>line(s,i+upper.length,1,2)),
      ...lowerRight.map((s,i)=>line(s,i+upper.length+lower.length,1,3)),
    ],
  },{notMerge:true});
  bindSeriesExtrema(ins, extremaSpecs);
  return ins;
}
/* 市场成交与集中度：2 grid / 3 Y轴 / 2 X轴 / 2 dataZoom / 联动滚动。
   上图=全A成交额(万亿元)+集中度(%)，下图=涨跌家数(家)。 */
function renderTradeMarketSplitNode(node, chart, months){
  if(!node) return;
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const upper = (chart.series||[]).filter(s=>s.y_axis_index===0 || s.y_axis_index===1);
  const lower = (chart.series||[]).filter(s=>s.y_axis_index===2);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const extremaSpecs = [];
  const item = (s,i,gi,yi)=>{
    const values = dataOf(s), color = CLR[i%CLR.length];
    const o = {
      name:s.name, type:s.type||'line', xAxisIndex:gi, yAxisIndex:yi, data:values,
      smooth:s.type!=='bar', showSymbol:false, symbolSize:5, connectNulls:true,
      barMaxWidth:22, barGap:'20%',
      lineStyle:{width:2,color}, itemStyle:{color},
    };
    // 区间极值：全A成交额标注最高/最低点（万亿元口径）
    if(s.name==='全A成交额'){
      const mp = seriesExtremaMarkPoint(values, categories, color, exFmtWanYi);
      if(mp){
        o.markPoint = mp;
        extremaSpecs.push({values, categories, xAxisIndex:gi, yAxisIndex:yi, color, fmt:exFmtWanYi});
      }
    }
    // 集中度(前5%)在上图右轴(百分比)：标注 40% 分界 / 50% 红色警戒线。
    if(/集中度/.test(s.name||'')){
      o.markLine = {silent:true, symbol:'none', animation:false, data:[
        {yAxis:40, lineStyle:{color:'#e0a100',type:'dashed',width:1.5}, label:{formatter:'40% 分界线',position:'insideEndTop',color:'#a87900',fontSize:10}},
        {yAxis:50, lineStyle:{color:'#e5484d',type:'dashed',width:2}, label:{formatter:'50% 警戒线',position:'insideEndTop',color:'#c5282d',fontSize:10}},
      ]};
    }
    // 成交额20日均线：金色实线压在柱状图之上，作为滚动基准线，避免与蓝柱混淆。
    if(/20日均线/.test(s.name||'')){
      o.smooth=true;
      o.lineStyle={width:2.2,color:'#f0a500'};
      o.itemStyle={color:'#f0a500'};
      o.z=5;
      o.symbol='none';
    }
    return o;
  };
  ins.setOption({animation:false,color:CLR,
    grid:[{left:62,right:158,top:54,height:'31%'},{left:62,right:158,top:'54%',bottom:96}],
    axisPointer:{link:[{xAxisIndex:'all'}]},
    legend:{top:4,type:'scroll',textStyle:{fontSize:10}},
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true},
    xAxis:[
      {type:'category',gridIndex:0,data:categories,axisLabel:{show:false},axisTick:{show:false},splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
      {type:'category',gridIndex:1,data:categories,splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}},axisLabel:{fontSize:10,hideOverlap:true,rotate:categories.length>18?30:0,margin:14}},
    ],
    yAxis:[
      {type:'value',name:'成交额 (万亿元)',position:'left',gridIndex:0,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9,formatter:v=>Number(v).toFixed(2)},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      // 集中度右轴：非 0 起点自适应，且在当前区间最小值下方预留 12% 区间高度，避免曲线贴住横轴；
      // 成交额左轴（yAxis[0]）保持不变。
      {type:'value',name:'集中度 (%)',position:'right',gridIndex:0,scale:true,
       min:v=>{ const span=Math.max(v.max-v.min,1); return +(v.min-span*0.12).toFixed(2); },
       nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
      {type:'value',name:'涨跌家数 (家)',position:'left',gridIndex:1,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
    ],
    dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
    series:[
      ...upper.map((s,i)=>item(s,i,0,s.y_axis_index)),
      ...lower.map((s,i)=>item(s,i+upper.length,1,2)),
    ],
  },{notMerge:true});
  bindSeriesExtrema(ins, extremaSpecs);
  return ins;
}
/* 股指期货持仓与基差：2 grid / 4 Y轴 / 2 X轴 / 2 dataZoom / 联动滚动。
   上图=多单量/空单量(手) 左轴 + 净仓位(手) 右轴；下图=期指结算价/基准指数(点) 左轴 + 基差(点) 右轴。
   横轴支持滚轮缩放 + 底部滑块拖动；日期筛选后默认完整展示所选区间（不再自动聚焦最近 250 日）。 */
function renderTradeFuturesSplitNode(node, chart, months){
  if(!node) return;
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  // 滚动主力换月标记：只在当前横轴可见日期上画竖虚线，默认视图（当前主力单合约）无 roll_dates
  const rollDates = (Array.isArray(chart.roll_dates)?chart.roll_dates:[])
    .filter(r=>r && r.date && categories.includes(String(r.date)));
  const marked = {top:false, bottom:false};
  const line = (s,i)=>{
    const ax = Number(s.y_axis_index)||0;
    const lower = ax>=2;
    const isBasis = s.name==='基差';
    const color = CLR[i%CLR.length];
    const out = {
      name:s.name, type:isBasis ? 'bar' : (s.type||'line'), xAxisIndex:lower?1:0, yAxisIndex:ax,
      data:dataOf(s), smooth:!isBasis, showSymbol:false, symbolSize:5, connectNulls:true,
      lineStyle:{width:2,color}, itemStyle:{color},
      ...(isBasis ? {barMaxWidth:12, barGap:'20%', z:1} : {}),
    };
    const key = lower ? 'bottom' : 'top';
    const mlBase = {silent:true, symbol:'none', animation:false};
    const mlData = [];
    if(rollDates.length && !marked[key]){
      marked[key]=true;
      mlBase.lineStyle = {color:'#e6a23c', type:'dashed', width:1};
      mlBase.label = {show:!lower, position:'insideEndTop', fontSize:9, color:'#d48806'};
      mlData.push(...rollDates.map(r=>({xAxis:r.date, label:{formatter:`${r.from}→${r.to}`}})));
    }
    // 下图基差参考线（0 分界线）：后端 chart.mark_lines 驱动，只挂基差序列（右轴）
    if(lower && s.name==='基差' && (chart.mark_lines||[]).length){
      const ml = macroMarkLine(chart.mark_lines);
      if(ml && ml.data) mlData.push(...ml.data);
    }
    if(mlData.length) out.markLine = {...mlBase, data:mlData};
    return out;
  };
  // 每根日期对应合约（当前视图固定 chart.contract；滚动视图查 contract_segments）
  const segs = Array.isArray(chart.contract_segments) ? chart.contract_segments : [];
  const contractOf = day=>{
    const d = String(day||'').slice(0,10);
    if(segs.length){
      const hit = segs.find(x=>String(x.start||'')<=d && d<=String(x.end||''));
      if(hit) return hit.contract || '';
    }
    return chart.contract || '';
  };
  // 显式日期区间（renderDash 已按 rangeChart 过滤）默认全量铺满，保留缩放/滑块交互。
  const tipFmt = params => {
    const rows = Array.isArray(params) ? params : (params ? [params] : []);
    if(!rows.length) return '';
    const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
    const day = rows[0]?.axisValue ?? rows[0]?.axisValueLabel ?? rows[0]?.name ?? '';
    const ct = contractOf(day);
    const body = rows.map(p=>{
      const raw = (p.value && typeof p.value==='object' && 'value' in p.value) ? p.value.value : p.value;
      const name = String(p.seriesName||'');
      const isCount = /单量|仓位|持仓/.test(name);
      const unit = isCount ? ' 手' : (/年化|率/.test(name) ? ' %' : ' 点');
      const val = (raw==null||raw==='') ? '—'
        : (isCount
            ? Math.round(Number(raw)).toLocaleString('zh-CN')
            : Number(raw).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}))
          + unit;
      return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
        + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(name)}</span>`
        + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
    }).join('');
    const ctHtml = ct
      ? `<span style="font-size:9px;color:#8fb8ff;background:rgba(59,130,246,.15);border:1px solid rgba(59,130,246,.3);border-radius:3px;padding:0 4px;margin-left:6px">${esc(ct)}</span>`
      : '';
    return `<div style="min-width:200px"><div style="font-weight:600;margin-bottom:4px">${title}${ctHtml}</div>${body}</div>`;
  };
  const axisName = {fontSize:9,color:'#8a97ac'};
  const axisLabel = {fontSize:9,color:'#8a97ac'};
  ins.setOption({animation:false,color:CLR,
    grid:[{left:62,right:64,top:48,height:'29%'},{left:62,right:64,top:'47%',bottom:92}],
    axisPointer:{link:[{xAxisIndex:'all'}]},
    legend:{top:4,type:'scroll',textStyle:{fontSize:10}},
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true,transitionDuration:0,
      backgroundColor:'rgba(14,22,38,.97)',borderColor:'#2b3a52',borderWidth:1,
      textStyle:{color:'#e9eef7',fontSize:11},
      extraCssText:'box-shadow:0 8px 24px rgba(0,0,0,.45);border-radius:6px;',
      formatter:tipFmt},
    xAxis:[
      {type:'category',gridIndex:0,data:categories,axisLabel:{show:false},axisTick:{show:false},
       splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
      {type:'category',gridIndex:1,data:categories,
       axisLabel:{fontSize:10,hideOverlap:true,rotate:0,interval:'auto',margin:12,
         formatter:v=>{ const s=String(v==null?'':v); return /^\d{4}-\d{2}-\d{2}$/.test(s)?s.slice(5):s; }},
       splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
    ],
    yAxis:[
      {type:'value',gridIndex:0,position:'left',name:'多 / 空单量 (手)',scale:true,
       nameTextStyle:axisName,
       axisLabel:{...axisLabel,formatter:v=>v==null?'':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:0})},
       splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      {type:'value',gridIndex:0,position:'right',name:'净仓位 (手)',scale:true,
       nameTextStyle:axisName,
       axisLabel:{...axisLabel,formatter:v=>v==null?'':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:0})},
       splitLine:{show:false}},
      {type:'value',gridIndex:1,position:'left',name:'期指结算价 / 基准指数 (点)',scale:true,
       nameTextStyle:axisName,axisLabel:{...axisLabel,formatter:v=>v==null?'':Number(v).toFixed(2)},
       splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      // 基差坐标轴：非 0 起点自适应，最小值下方预留 12% 区间高度留白（可正可负，不强制回 0）
      {type:'value',gridIndex:1,position:'right',name:'基差 (点)',scale:true,
       min:v=>{ const lo=Number(v.min??0), hi=Number(v.max??0);
         const span=Math.max(hi-lo, Math.abs(hi)*0.05, 1e-6);
         return Number((lo-span*0.12).toFixed(2)); },
       nameTextStyle:axisName,axisLabel:{...axisLabel,formatter:v=>v==null?'':Number(v).toFixed(2)},
       splitLine:{show:false}},
    ],
    dataZoom:[
      {type:'inside',xAxisIndex:[0,1],start:0,end:100},
      {type:'slider',xAxisIndex:[0,1],start:0,end:100,height:18,bottom:8,
       brushSelect:false,showDetail:true,handleSize:'110%',
       dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}},
    ],
    series:(chart.series||[]).map(line),
  },{notMerge:true});
  return ins;
}
/* ==========================================================================
 * 估值页图表：七指标（沪深300/万得全A × 风险溢价率/股息溢价率；中证红利 × 风险溢价率/股息率/股息溢价率）
 *  - valuation_stats：指标曲线 + 历史均值 / 20-50-80 分位参考线 + 右轴指数收盘（黄线）
 *  - 均值与分位由后端按所选时间区间内有效样本计算（linear 分位、中位秩当前百分位），随区间重算
 * ========================================================================== */
const VAL_CLR = {
  metric:'#5b9bff', mean:'#f5b85c', p10:'#22d3ee', p20:'#35c98b',
  p50:'#c084fc', p80:'#ff5b52', p90:'#f472b6', idx:'#ffe066',
};
/* 中国宏观看板 17 图标题栏「最新」徽标（对齐样例口径）：
 * 取当前所选时间区间内各序列最后一个有效值；% 紧跟数值，其它单位前留空格；
 * 百分比 / 指数 / 金额统一 1 位小数；缺值显示 —，不插值。 */
const MACRO_KPI_RULES = {
  gdp_trade: {items:[
    {name:'GDP', label:'GDP', unit:'万亿元'},
    {name:'GDP同比', label:'同比', unit:'%'},
  ]},
  import_export: {items:[
    {name:'进口额', label:'进口', unit:'亿美元'},
    {name:'出口额', label:'出口', unit:'亿美元'},
    {name:'进出口同比', label:'同比', unit:'%'},
  ]},
  fai_investment: {items:[
    {name:'固定资产投资额累计增长', label:'', unit:'%'},
  ]},
  price: {items:[
    {name:'社零同比', label:'社零', unit:'%'},
    {name:'CPI同比', label:'CPI', unit:'%'},
    {name:'PPI同比', label:'PPI', unit:'%'},
    {name:'CPI-PPI剪刀差', label:'剪刀差', unit:'百分点'},
  ]},
  credit: {items:[
    {name:'社融存量同比', label:'社融', unit:'%'},
    {name:'人民币贷款当月新增同比', label:'贷款同比', unit:'%'},
    {name:'人民币贷款当月新增', label:'新增', unit:'亿元'},
  ]},
  money_gap: {items:[
    {name:'M1同比增速', label:'M1', unit:'%'},
    {name:'M2同比增速', label:'M2', unit:'%'},
    {name:'M1-M2剪刀差', label:'剪刀差', unit:'百分点'},
  ]},
  loan_new_chart: {items:[
    {name:'人民币存款当月新增', label:'存款新增', unit:'亿元'},
    {name:'人民币存款当月新增同比', label:'同比', unit:'%'},
  ]},
  hh_deposit: {items:[
    {name:'居民存款同比多增', label:'同比多增', unit:'亿元'},
    {name:'居民存款余额', label:'余额', unit:'万亿元'},
  ]},
  gold: {items:[
    {name:'黄金当月新增', label:'', unit:'吨'},
  ]},
  m2_market: {items:[
    {name:'M2', label:'M2', unit:'万亿元'},
    {name:'A股总市值', label:'A股市值', unit:'万亿元'},
    {name:'A股总市值/M2', label:'市值/M2', unit:'%'},
    {name:'上证指数', label:'上证', unit:'点'},
  ]},
  buffett: {items:[
    {name:'巴菲特指标', label:'', unit:'%'},
  ]},
  trade_real_rate: {items:[
    {name:'中国实际利率', label:'中国', unit:'%'},
    {name:'美国实际利率', label:'美国', unit:'%'},
  ]},
  finished_inventory: {items:[
    {name:'产成品存货同比', label:'', unit:'%', tail:'month'},
  ]},
  industrial_value: {items:[
    {name:'规上工业增加值同比增长', label:'同比', unit:'%'},
    {name:'规上工业增加值累计增长', label:'累计', unit:'%'},
  ]},
  pmi: {items:[
    {name:'综合PMI产出指数', label:'综合', unit:''},
    {name:'制造业PMI', label:'制造业', unit:''},
    {name:'非制造业PMI', label:'非制造业', unit:''},
  ]},
  pmi_scissors: {special:'pmi_scissors'},
  capacity_utilization: {items:[
    {name:'工业产能利用率累计值', label:'', unit:'%', tail:'quarter'},
  ]},
};
function macroKpiLast(series){
  const data = series && Array.isArray(series.data) ? series.data : [];
  for(let i=data.length-1;i>=0;i--){
    const p = data[i];
    if(!Array.isArray(p)) continue;
    const raw = p[1];
    if(raw==null || raw==='') continue;
    const n = Number(raw);
    if(Number.isFinite(n)) return {date:String(p[0]==null?'':p[0]), value:n};
  }
  return null;
}
function macroKpiFmt(value, unit, dec){
  const n = Number(value);
  if(!Number.isFinite(n)) return '—';
  const text = n.toFixed(dec==null ? 1 : dec);
  if(!unit) return text;
  return unit === '%' ? text + '%' : text + ' ' + unit;
}
function macroQuarterLabel(dateStr){
  const s = String(dateStr||'').slice(0,10);
  const y = s.slice(0,4), m = Number(s.slice(5,7));
  if(!/^\d{4}$/.test(y) || !(m>=1 && m<=12)) return '';
  return `${y}Q${Math.ceil(m/3)}`;
}
function macroKpiHtml(chart){
  const id = chart && chart.id;
  const rule = id ? MACRO_KPI_RULES[id] : null;
  if(!rule) return '';
  const byName = new Map((Array.isArray(chart.series) ? chart.series : [])
    .map(s=>[s && s.name, s]));
  const lastOf = name => macroKpiLast(byName.get(name));
  const title = '当前所选时间区间内各序列最后一个有效值（不插值）';
  if(rule.special === 'pmi_scissors'){
    const sc = lastOf('PMI剪刀差（新订单 − 产成品库存）');
    const ord = lastOf('制造业新订单指数');
    const inv = lastOf('制造业产成品库存指数');
    const val = sc ? macroKpiFmt(sc.value, '百分点', 1) : '—';
    const raw = (ord && inv)
      ? `（新订单 ${ord.value.toFixed(1)} − 库存 ${inv.value.toFixed(1)}）` : '';
    return `<span class="macro-kpi" data-macro-kpi="${esc(id)}" title="${title}">`
      + `最新 剪刀差 <b>${val}</b>${raw}</span>`;
  }
  const parts = (rule.items || []).map(item=>{
    const last = lastOf(item.name);
    const label = item.label ? esc(item.label) + ' ' : '';
    const val = last ? macroKpiFmt(last.value, item.unit, item.dec) : '—';
    let txt = `${label}<b>${val}</b>`;
    if(last && item.tail === 'month' && last.date) txt += `（${last.date.slice(0,7)}）`;
    if(last && item.tail === 'quarter'){
      const q = macroQuarterLabel(last.date);
      if(q) txt += `（${q}）`;
    }
    return txt;
  });
  if(!parts.length) return '';
  return `<span class="macro-kpi" data-macro-kpi="${esc(id)}" title="${title}">`
    + `最新 ${parts.join(' · ')}</span>`;
}
/* ===== 宏观顶部「最近两期速览」卡片 =====
 * 中国 Tab：按宏观分析链条将全部 17 张图 38 项指标划分为 8 大类（MACRO_SNAP_CATEGORIES），
 *   每张卡片对应一个大类，卡内逐行展示指标最近两期值、环比变化与红涨绿跌，关键观察指标高亮；
 *   按行网格排布（auto-fit 列数自适应 + 行等高对齐），行高弹性分配。
 * 美国 / 基金行业 Tab：沿用单指标卡（MACRO_SNAP_SPECS）。
 * 指标与数值取自 renderDash 已完成区间筛选后的图表 series，因此随所选时间区间动态生成。
 * 环比口径：金额/余额/总额类 = (本期 − 上期) ÷ |上期| × 100%；
 *          同比增速/累计增长/比率类 = 本期 − 上期（百分点 pp）；
 *          PMI/指数类 = 本期 − 上期（点）；
 *          可正可负的流量类（贷款/存款当月新增、居民存款同比多增、黄金当月新增）按差额（亿元 / 吨）。
 */
const MACRO_SNAP_KEY_LABELS = '社零同比、CPI-PPI剪刀差、PMI剪刀差、M1-M2剪刀差、社融存量同比、居民存款同比多增';
const MACRO_SNAP_CATEGORIES = [
  {title:'经济增长', charts:['图1','图3','图14','图17'],
   foot:'GDP 为季度累计绝对值（万亿元）；工业增加值 / 固投为同比或累计增速。', rows:[
    {chart:'gdp_trade', series:'GDP', label:'GDP', unit:'万亿元', delta:'rel'},
    {chart:'gdp_trade', series:'GDP同比', label:'GDP同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'industrial_value', series:'规上工业增加值同比增长', label:'规上工业增加值同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'industrial_value', series:'规上工业增加值累计增长', label:'规上工业增加值累计', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'capacity_utilization', series:'工业产能利用率累计值', label:'工业产能利用率累计', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'fai_investment', series:'固定资产投资额累计增长', label:'固定资产投资累计增长', unit:'%', delta:'diff', diffUnit:'pp'},
  ]},
  {title:'消费与物价', charts:['图4'],
   foot:'CPI-PPI剪刀差 = CPI同比 − PPI同比（百分点）。', rows:[
    {chart:'price', series:'社零同比', label:'社零同比', unit:'%', delta:'diff', diffUnit:'pp', key:true},
    {chart:'price', series:'CPI同比', label:'CPI同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'price', series:'PPI同比', label:'PPI同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'price', series:'CPI-PPI剪刀差', label:'CPI-PPI剪刀差', unit:'pp', delta:'diff', diffUnit:'pp', key:true},
  ]},
  {title:'景气与库存', charts:['图13','图15','图16'],
   foot:'PMI 50 为荣枯线；PMI剪刀差 = 制造业新订单指数 − 产成品库存指数；产成品存货同比为工业企业口径。', rows:[
    {chart:'pmi', series:'制造业PMI', label:'制造业PMI', unit:'', delta:'diff', diffUnit:'点'},
    {chart:'pmi', series:'非制造业PMI', label:'非制造业PMI', unit:'', delta:'diff', diffUnit:'点'},
    {chart:'pmi', series:'综合PMI产出指数', label:'综合PMI产出指数', unit:'', delta:'diff', diffUnit:'点'},
    {chart:'pmi_scissors', series:'制造业新订单指数', label:'制造业新订单指数', unit:'', delta:'diff', diffUnit:'点'},
    {chart:'pmi_scissors', series:'制造业产成品库存指数', label:'产成品库存指数', unit:'', delta:'diff', diffUnit:'点'},
    {chart:'pmi_scissors', series:'PMI剪刀差（新订单 − 产成品库存）', label:'PMI剪刀差', unit:'pp', delta:'diff', diffUnit:'pp', key:true},
    {chart:'finished_inventory', series:'产成品存货同比', label:'产成品存货同比', unit:'%', delta:'diff', diffUnit:'pp'},
  ]},
  {title:'外贸与外需', charts:['图2'],
   foot:'金额类环比 = (本期 − 上期) ÷ |上期| × 100%；进出口同比为官方累计口径。', rows:[
    {chart:'import_export', series:'出口额', label:'出口额', unit:'亿美元', delta:'rel'},
    {chart:'import_export', series:'进口额', label:'进口额', unit:'亿美元', delta:'rel'},
    {chart:'import_export', series:'进出口同比', label:'进出口同比', unit:'%', delta:'diff', diffUnit:'pp'},
  ]},
  {title:'货币与信用', charts:['图5','图6','图10'],
   foot:'M1 / M2 为同比增速；贷款当月新增为余额差分；贷款同比为余额同比。', rows:[
    {chart:'money_gap', series:'M1同比增速', label:'M1同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'money_gap', series:'M2同比增速', label:'M2同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'money_gap', series:'M1-M2剪刀差', label:'M1-M2剪刀差', unit:'pp', delta:'diff', diffUnit:'pp', key:true},
    {chart:'m2_market', series:'M2', label:'M2余额', unit:'万亿元', delta:'rel'},
    {chart:'credit', series:'社融存量同比', label:'社融存量同比', unit:'%', delta:'diff', diffUnit:'pp', key:true},
    {chart:'credit', series:'人民币贷款当月新增', label:'人民币贷款当月新增', unit:'亿元', delta:'diff', diffUnit:'亿元'},
    {chart:'credit', series:'人民币贷款当月新增同比', label:'人民币贷款当月新增同比', unit:'%', delta:'diff', diffUnit:'pp'},
  ]},
  {title:'存款与居民', charts:['图7','图8'],
   foot:'人民币存款当月新增为余额差分；居民存款同比多增 = 本月新增 − 去年同月新增（差额）。', rows:[
    {chart:'loan_new_chart', series:'人民币存款当月新增', label:'人民币存款当月新增', unit:'亿元', delta:'diff', diffUnit:'亿元'},
    {chart:'loan_new_chart', series:'人民币存款当月新增同比', label:'人民币存款当月新增同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'hh_deposit', series:'居民存款同比多增', label:'居民存款同比多增', unit:'亿元', delta:'diff', diffUnit:'亿元', key:true},
    {chart:'hh_deposit', series:'居民存款余额', label:'居民存款余额', unit:'万亿元', delta:'rel'},
  ]},
  {title:'资产与估值', charts:['图10','图11'],
   foot:'巴菲特指标 = 当日 A股总市值 ÷ 最近一期 GDP_TTM × 100%（日频）；上证指数取月末值。', rows:[
    {chart:'m2_market', series:'A股总市值', label:'A股总市值', unit:'万亿元', delta:'rel'},
    {chart:'m2_market', series:'A股总市值/M2', label:'A股总市值/M2', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'m2_market', series:'上证指数', label:'上证指数', unit:'点', delta:'diff', diffUnit:'点'},
    {chart:'buffett', series:'巴菲特指标', label:'巴菲特指标', unit:'%', delta:'diff', diffUnit:'pp'},
  ]},
  {title:'利率与储备', charts:['图9','图12'],
   foot:'实际利率 = 10年期国债收益率 − CPI同比（日频，保留三位小数）；黄金当月新增由央行黄金储备差分换算（吨）。', rows:[
    {chart:'trade_real_rate', series:'中国实际利率', label:'中国实际利率', unit:'%', delta:'diff', diffUnit:'pp', prec:3, deltaPrec:3},
    {chart:'trade_real_rate', series:'美国实际利率', label:'美国实际利率', unit:'%', delta:'diff', diffUnit:'pp', prec:3, deltaPrec:3},
    {chart:'gold', series:'黄金当月新增', label:'黄金当月新增', unit:'吨', delta:'diff', diffUnit:'吨'},
  ]},
];
const MACRO_SNAP_SPECS = {
  macro: [],
  macro_us: [
    {chart:'us_gdp', series:'美国GDP季调环比', label:'美国GDP季调环比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'us_prices', series:'美国CPI同比', label:'美国CPI同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'us_prices', series:'美国核心CPI同比', label:'美国核心CPI同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'us_prices', series:'美国核心PPI同比', label:'美国核心PPI同比', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'us_employment', series:'美国新增非农就业人数', label:'新增非农就业', unit:'千', delta:'rel'},
    {chart:'us_employment', series:'美国失业率', label:'美国失业率', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'us_rates', series:'联邦基金目标利率上限', label:'联邦基金上限', unit:'%', delta:'diff', diffUnit:'pp'},
    {chart:'us_rates', series:'联邦基金目标利率下限', label:'联邦基金下限', unit:'%', delta:'diff', diffUnit:'pp'},
  ],
  fund: [
    {chart:'amac_fund_scale', series:'公募基金净值', label:'公募基金净值', unit:'万亿元', delta:'rel'},
    {chart:'amac_fund_scale', series:'公募基金份额', label:'公募基金份额', unit:'万亿份', delta:'rel'},
    {chart:'amac_fund_scale', series:'公募基金数量', label:'公募基金数量', unit:'千只', delta:'rel'},
    {chart:'amac_fund_class', series:'股票基金', valueKind:'净值', label:'股票基金净值', unit:'万亿元', delta:'rel'},
    {chart:'amac_fund_class', series:'混合基金', valueKind:'净值', label:'混合基金净值', unit:'万亿元', delta:'rel'},
    {chart:'amac_fund_class', series:'债券基金', valueKind:'净值', label:'债券基金净值', unit:'万亿元', delta:'rel'},
    {chart:'amac_fund_class', series:'货币市场基金', valueKind:'净值', label:'货币基金净值', unit:'万亿元', delta:'rel'},
    {chart:'amac_fund_class', series:'QDII基金', valueKind:'净值', label:'QDII基金净值', unit:'万亿元', delta:'rel'},
  ],
};
function macroSnapLastTwo(data){
  const pts = [];
  for(const p of (Array.isArray(data)?data:[])){
    if(!Array.isArray(p) || p[1]==null || p[1]==='') continue;
    const n = Number(p[1]);
    if(!Number.isFinite(n)) continue;
    pts.push({date:String(p[0]==null?'':p[0]).slice(0,10), value:n});
  }
  if(pts.length<2) return null;
  return {prev:pts[pts.length-2], cur:pts[pts.length-1]};
}
function macroSnapDate(d, isQuarter){
  const s = String(d||'');
  if(isQuarter && /^(\d{4})-(03|06|09|12)/.test(s)) return `${RegExp.$1}Q${Number(RegExp.$2)/3}`;
  return s.slice(0,7) || '—';
}
function macroSnapNum(v, prec){
  const p = prec==null ? 2 : prec;
  return Number(v).toLocaleString('zh-CN',{minimumFractionDigits:p, maximumFractionDigits:p});
}
function macroSnapDelta(sp, two){
  const diff = two.cur.value - two.prev.value;
  if(sp.delta==='rel'){
    if(Math.abs(two.prev.value)<=1e-12) return {text:'—', dir:'flat'};
    const pct = diff/Math.abs(two.prev.value)*100;
    const rounded = Number(pct.toFixed(2));
    const dir = rounded===0 ? 'flat' : (rounded>0?'up':'down');
    return {text:`${rounded>0?'+':''}${rounded.toFixed(2)}%`, dir};
  }
  const prec = sp.deltaPrec==null ? 2 : sp.deltaPrec;
  const rounded = Number(diff.toFixed(prec));
  const dir = rounded===0 ? 'flat' : (rounded>0?'up':'down');
  const unit = sp.diffUnit || 'pp';
  const absTxt = (unit==='pp' || unit==='点')
    ? Math.abs(rounded).toFixed(prec)
    : Math.abs(rounded).toLocaleString('zh-CN',{minimumFractionDigits:prec, maximumFractionDigits:prec});
  const sign = rounded>0 ? '+' : (rounded<0 ? '-' : '');
  return {text:`${sign}${absTxt} ${unit}`, dir};
}
function macroSnapFocus(chartId, tileEl){
  const view = tileEl.closest('.view') || document;
  const card = view.querySelector(`[data-chart-card="${chartId}"]`);
  if(!card) return;
  card.scrollIntoView({behavior:'smooth', block:'center'});
  card.classList.remove('macro-snap-flash');
  void card.offsetWidth;
  card.classList.add('macro-snap-flash');
  clearTimeout(card._macroSnapTimer);
  card._macroSnapTimer = setTimeout(()=>card.classList.remove('macro-snap-flash'), 2200);
}
function macroSnapFind(chart, sp, byChart){
  const c = byChart.get(chart);
  const s = (c?.series||[]).find(x=>x && x.name===sp.series
    && (!sp.valueKind || x.value_kind===sp.valueKind));
  return {c, s};
}
function macroSnapRowHtml(sp, byChart){
  const {c, s} = macroSnapFind(sp.chart, sp, byChart);
  const two = macroSnapLastTwo(s?.data);
  let period = '样本不足';
  let title = `${sp.label} · 当前区间有效样本不足两期，点击定位对应图表`;
  let prevTxt = '—', curTxt = '—', unitHtml = '', chgTxt = '—', dir = 'flat';
  if(two){
    const isQuarter = sp.chart==='gdp_trade' || sp.chart==='capacity_utilization';
    const d0 = macroSnapDate(two.prev.date, isQuarter);
    const d1 = macroSnapDate(two.cur.date, isQuarter);
    period = (d0 && d0!==d1) ? `${d0} → ${d1}` : (d1 || '—');
    title = `${sp.label} · ${period} · 点击定位到「${c?.title||sp.chart}」`;
    const prec = sp.prec==null ? 2 : sp.prec;
    prevTxt = macroSnapNum(two.prev.value, prec);
    curTxt = macroSnapNum(two.cur.value, prec);
    if(sp.unit) unitHtml = `<small>${esc(sp.unit)}</small>`;
    const d = macroSnapDelta(sp, two);
    chgTxt = d.text; dir = d.dir;
  }
  return `<div class="macro-snap-row${sp.key?' key':''}" data-snap-chart="${esc(sp.chart)}" title="${esc(title)}">
    <span class="snap-row-label" title="${esc(sp.label)}">${esc(sp.label)}</span>
    <span class="snap-row-vals"><span class="prev">${esc(prevTxt)}</span><span class="arrow">→</span><span class="cur">${esc(curTxt)}${unitHtml}</span></span>
    <span class="pill ${dir}">${esc(chgTxt)}</span>
  </div>`;
}
function renderMacroSnapCategories(host, charts){
  const byChart = new Map((charts||[]).map(c=>[c && c.id, c]));
  const total = MACRO_SNAP_CATEGORIES.reduce((n,cat)=>n+cat.rows.length,0);
  const chain = MACRO_SNAP_CATEGORIES.map(cat=>esc(cat.title)).join('<i>→</i>');
  const cards = MACRO_SNAP_CATEGORIES.map(cat=>{
    const rows = cat.rows.map(sp=>macroSnapRowHtml(sp, byChart)).join('');
    const tags = (cat.charts||[]).map(t=>`<span class="snap-cat-tag">${esc(t)}</span>`).join('');
    return `<div class="macro-snap-cat" data-snap-cat="${esc(cat.title)}">
      <div class="snap-cat-head"><span class="snap-cat-name"><i></i>${esc(cat.title)}<span class="snap-cat-count">${cat.rows.length} 项</span></span><span class="snap-cat-tags">${tags}</span></div>
      <div class="snap-cat-rows">${rows}</div>
      <div class="snap-cat-foot">${esc(cat.foot)}</div>
    </div>`;
  }).join('');
  host.innerHTML = `<div class="card macro-snap-card macro-snap-cn">
    <div class="card-header"><h3><i class="ti ti-chart-dots" style="color:var(--blue)"></i> 宏观全景速览 <span class="tag new">新</span></h3>
      <span class="sub">${MACRO_SNAP_CATEGORIES.length} 大类 · ${total} 项指标 · 按当前所选区间 · 各指标最近两期有效值</span></div>
    <div class="card-body">
      <div class="macro-snap-chain"><b>宏观链条</b><i>·</i>${chain}</div>
      <div class="macro-snap-cats">${cards}</div>
      <div class="macro-snap-note"><b>口径</b>：金额 / 余额 / 总额类环比 = (本期 − 上期) ÷ |上期| × 100%；同比增速 / 累计增长 / 比率类环比 = 本期 − 上期（百分点 pp）；PMI / 指数类 = 本期 − 上期（点）；可正可负的流量类（贷款 / 存款当月新增、居民存款同比多增、黄金当月新增）按本期 − 上期（差额）。各指标按自身最近两期有效样本计算、不插值；<span class="snap-key-legend">★ 关键观察指标（6 项：${esc(MACRO_SNAP_KEY_LABELS)}）</span>；点击任意一行定位并高亮对应图表。</div>
    </div></div>`;
  host.querySelectorAll('[data-snap-chart]').forEach(el=>{
    el.addEventListener('click',()=>macroSnapFocus(el.dataset.snapChart, el));
  });
}
function renderMacroSnap(host, charts, grp){
  if(!host) return;
  if(grp==='macro'){ renderMacroSnapCategories(host, charts); return; }
  const specs = MACRO_SNAP_SPECS[grp];
  if(!specs || !specs.length){ host.innerHTML=''; return; }
  const byChart = new Map((charts||[]).map(c=>[c && c.id, c]));
  const tiles = specs.map(sp=>{
    const {c, s} = macroSnapFind(sp.chart, sp, byChart);
    const two = macroSnapLastTwo(s?.data);
    if(!two){
      return `<div class="macro-snap-tile" data-snap-chart="${esc(sp.chart)}" title="${esc(sp.label)} · 当前区间有效样本不足两期，点击定位对应图表">
        <div class="macro-snap-name"><span>${esc(sp.label)}</span><em>样本不足</em></div>
        <div class="macro-snap-vals"><span class="prev">—</span><span class="arrow">→</span><span class="cur">—</span></div>
        <div class="macro-snap-chg"><span class="pill flat">—</span><span class="rule">${sp.delta==='rel'?'环比%':(sp.diffUnit==='pp'?'百分点':'点差')}</span></div>
      </div>`;
    }
    const d = macroSnapDelta(sp, two);
    const isQuarter = sp.chart==='gdp_trade';
    const d0 = macroSnapDate(two.prev.date, isQuarter);
    const d1 = macroSnapDate(two.cur.date, isQuarter);
    const period = (d0 && d0!==d1) ? `${d0} → ${d1}` : (d1 || '—');
    const title = `${period} · 点击定位到「${c?.title||sp.chart}」`;
    return `<div class="macro-snap-tile" data-snap-chart="${esc(sp.chart)}" title="${esc(title)}">
      <div class="macro-snap-name"><span>${esc(sp.label)}</span><em>${esc(period)}</em></div>
      <div class="macro-snap-vals"><span class="prev">${macroSnapNum(two.prev.value)}</span><span class="arrow">→</span><span class="cur">${macroSnapNum(two.cur.value)}${sp.unit?`<small>${esc(sp.unit)}</small>`:''}</span></div>
      <div class="macro-snap-chg"><span class="pill ${d.dir}">${esc(d.text)}</span><span class="rule">${sp.delta==='rel'?'环比%':(sp.diffUnit==='pp'?'百分点':'点差')}</span></div>
    </div>`;
  });
  host.innerHTML = `<div class="card macro-snap-card">
    <div class="card-header"><h3><i class="ti ti-chart-dots" style="color:var(--blue)"></i> 最近两期速览 <span class="tag new">新</span></h3>
      <span class="sub">按当前所选区间 · 各指标最近两期有效值 · 环比变化 · 红涨绿跌</span></div>
    <div class="card-body"><div class="macro-snap-grid">${tiles.join('')}</div>
      <div class="macro-snap-note"><b>口径</b>：金额 / 余额 / 总额 / 份额类环比 = (本期 − 上期) ÷ |上期| × 100%；同比增速 / 累计增长 / 指数 / 景气 / 利率类环比 = 本期 − 上期（百分点 pp / 指数点）。各指标按自身最近两期有效样本计算、不插值；点击卡片定位并高亮对应图表。</div>
    </div></div>`;
  host.querySelectorAll('[data-snap-chart]').forEach(el=>{
    el.addEventListener('click',()=>macroSnapFocus(el.dataset.snapChart, el));
  });
}

/* 图5/图6 标题栏「当前值 · 百分位」徽标：当前值在所选时间区间全部样本中的排名百分位 */
function tradePctKpiHtml(chart){
  const st = chart.stats || {};
  if(st.value==null && st.cur_pct==null) return '';
  const num = v => v==null ? '—' : (Number(v).toFixed(2) + '%');
  const pct = v => v==null ? '—' : (Number(v).toFixed(1) + '%');
  return `<span class="trade-pct-kpi" title="当前值在所选时间区间有效样本中的百分位（中位秩口径）">`
    + `当前 <b>${num(st.value)}</b> · 百分位 <b>${pct(st.cur_pct)}</b></span>`;
}
/* ===== 估值总览 Tab（默认）：12 指数 PE/PB + 中证红利/沪深300 风险溢价率/股息率/股息溢价率 =====
 * 数据来自后端 overview（trade_risk_premium_percentile 每序列最新一行），固定近3/5/10年滚动窗口。
 * 颜色语义：PE/PB 百分位越低越绿（便宜）；风险溢价率/股息率/股息溢价率百分位越高越绿（性价比高）。 */
const VO_WINDOWS = [['3y','近3年'], ['5y','近5年'], ['10y','近10年']];
const VO_LEVELS = [
  {max:20, label:'低估', color:'#35c98b'},
  {max:40, label:'偏低', color:'#86cf6f'},
  {max:60, label:'中性', color:'#f4c430'},
  {max:80, label:'偏高', color:'#f97316'},
  {max:Infinity, label:'高估', color:'#ef4444'},
];
function voNum(v){ const n = (v==null || v==='') ? NaN : Number(v); return Number.isFinite(n) ? n : null; }
function voStatus(pct, invert){
  const n = voNum(pct);
  if(n == null) return null;
  const sem = invert ? 100 - n : n;
  return VO_LEVELS.find(l=>sem <= l.max) || VO_LEVELS[VO_LEVELS.length-1];
}
function voColor(pct, invert){
  const st = voStatus(pct, invert);
  return st ? st.color : '#6b7f99';
}
function voValueHtml(row){
  const n = voNum(row.value);
  if(n == null) return '—';
  const unit = row.kind === 'premium' ? '%' : '倍';
  return `${n.toFixed(2)}<span class="unit">${unit}</span>`;
}
function voPctCell(row, key, label, thresholds){
  const p = voNum(row['pct_'+key]);
  if(p == null) return '<td class="vo-pct"><span class="vo-na">—</span></td>';
  const n = voNum(row['n_'+key]);
  const color = voColor(p, row.invert);
  const th = Number(thresholds?.[key]) || 0;
  const short = n != null && th > 0 && n < th;
  const flag = short
    ? `<sup class="vo-short" title="窗口样本不足（${n} 天），按已有样本计算">*</sup>` : '';
  const tip = `${row.metric} ${label}百分位 ${p.toFixed(2)}%，样本 ${n == null ? '—' : n} 天`
    + (short ? '（窗口样本不足，按已有样本计算）' : '');
  return `<td class="vo-pct" title="${esc(tip)}">`
    + `<div class="vo-pct-wrap"><div class="vo-pct-track">`
    + `<i style="width:${Math.max(1.5, Math.min(100, p)).toFixed(2)}%;background:${color}"></i>`
    + `</div><span class="vo-pct-num" style="color:${color}">${p.toFixed(2)}%${flag}</span></div></td>`;
}
function valuationOverviewHtml(ov){
  if(!ov || !Array.isArray(ov.indexes) || !ov.indexes.length){
    return '<div class="val-empty" data-val-empty style="padding:42px 12px;text-align:center;color:var(--muted);font-size:13px">暂无估值总览数据</div>';
  }
  const thresholds = ov.thresholds || {'3y':700, '5y':1180, '10y':2400};
  const pe3 = [];
  let rowCount = 0;
  ov.indexes.forEach(ix=>(ix.rows||[]).forEach(r=>{
    rowCount++;
    if(r.kind === 'pe' || r.kind === 'pb'){
      const p = voNum(r.pct_3y);
      if(p != null) pe3.push(p);
    }
  }));
  const low30 = pe3.filter(v=>v <= 30).length;
  const low20 = pe3.filter(v=>v <= 20).length;
  const high70 = pe3.filter(v=>v >= 70).length;
  const high80 = pe3.filter(v=>v > 80).length;
  const rowsHtml = [];
  ov.indexes.forEach((ix, gi)=>{
    const rows = ix.rows || [];
    rows.forEach((r, j)=>{
      const cls = ['vo-row', r.kind === 'premium' ? 'vo-prem-row' : 'vo-metric-row'];
      if(gi % 2 === 1) cls.push('vo-grp-alt');
      if(r.highlight) cls.push('vo-hl-row');
      if(r.focus) cls.push('vo-focus-row');
      if(j === 0) cls.push('vo-sep');
      const idxTd = j === 0
        ? `<td class="vo-idx" rowspan="${rows.length}"><div class="vo-idx-name">${esc(ix.name)}</div>`
          + `<span class="vo-idx-grp">${esc(ix.group || '')}</span></td>`
        : '';
      let metricHtml;
      if(r.kind === 'premium'){
        metricHtml = (r.highlight ? '<span class="vo-star">★</span>' : '')
          + `<span class="vo-prem-name">${esc(r.metric)}</span>`;
      }else{
        metricHtml = (r.focus ? '<span class="vo-focus-mark">◆</span>' : '')
          + `<span class="vo-badge ${r.kind}">${esc(r.metric)}</span>`;
      }
      const st = voStatus(r.pct_3y, r.invert);
      const stHtml = st
        ? `<span class="vo-status" style="color:${st.color};background:${st.color}1f;border:1px solid ${st.color}66">${st.label}</span>`
        : '<span class="vo-na">—</span>';
      const pctTds = VO_WINDOWS.map(([k, lab])=>voPctCell(r, k, lab, thresholds)).join('');
      rowsHtml.push(
        `<tr class="${cls.join(' ')}" data-vo-index="${esc(ix.name)}" data-vo-metric="${esc(r.metric)}">`
        + `${idxTd}<td class="vo-metric">${metricHtml}</td>`
        + `<td class="vo-val">${voValueHtml(r)}</td>`
        + `<td class="vo-status-td">${stHtml}</td>${pctTds}`
        + `<td class="vo-date">${esc(r.date || '—')}</td></tr>`
      );
    });
  });
  const idxCount = ov.indexes.length;
  return `<div class="vo-wrap" data-val-overview>`
    + `<div class="vo-head"><div class="vo-window">统计窗口：<b>近3年</b> / <b>近5年</b> / <b>近10年</b>（固定自然日滚动窗口，截至各指标最新交易日）</div>`
    + `<div class="vo-legend">估值温度：`
    + `<span class="vo-lg"><i style="background:#35c98b"></i>0–20 低估/性价比高</span>`
    + `<span class="vo-lg"><i style="background:#86cf6f"></i>20–40 偏低</span>`
    + `<span class="vo-lg"><i style="background:#f4c430"></i>40–60 中性</span>`
    + `<span class="vo-lg"><i style="background:#f97316"></i>60–80 偏高</span>`
    + `<span class="vo-lg"><i style="background:#ef4444"></i>80–100 高估/性价比低</span></div></div>`
    + `<div class="vo-summary">`
    + `<div class="vo-stat vo-b"><div class="k">覆盖指数</div><div class="v">${idxCount}<small>个</small></div></div>`
    + `<div class="vo-stat"><div class="k">指标行数（同表展示）</div><div class="v">${rowCount}<small>行 = PE/PB 24 + 额外 5</small></div></div>`
    + `<div class="vo-stat vo-g"><div class="k">PE/PB 近3年百分位 ≤30%</div><div class="v">${low30}<small>项（其中 ≤20% ${low20} 项）</small></div></div>`
    + `<div class="vo-stat vo-r"><div class="k">PE/PB 近3年百分位 ≥70%</div><div class="v">${high70}<small>项（其中 &gt;80% ${high80} 项）</small></div></div>`
    + `</div>`
    + `<div class="vo-sec"><h3>全部指数 PE / PB 百分位 + 中证红利、沪深300 风险溢价率 / 股息率 / 股息溢价率</h3>`
    + `<span class="sub">额外指标排在对应指数的 PE/PB 下方，同一张表展示</span></div>`
    + `<div class="vo-foot">颜色统一为「估值温度」：绿=便宜/性价比高，红=贵/性价比低。`
    + `<b>PE / PB</b>：百分位越低越绿（便宜）、越高越红（贵）；`
    + `<b>风险溢价率 / 股息率 / 股息溢价率</b>（浅金底行）：百分位越高越绿（性价比高）、越低越红（性价比低）。`
    + `带 <sup class="vo-short">*</sup> 表示该窗口历史样本不足，按已有样本计算（悬停百分位可看样本天数）；`
    + `<span class="vo-star">★</span> 浅金高亮行突出展示：<b>沪深300 风险溢价率</b>、<b>中证红利 股息溢价率</b>；`
    + `<span class="vo-focus-mark">◆</span> 蓝底行区别显示：<b>上证指数 PE</b>、<b>科创50 PE</b>、<b>创业板指 PE</b>。`
    + `<b>估值状态</b>列按<b>近3年百分位</b>五档划分（0–20 低估 / 20–40 偏低 / 40–60 中性 / 60–80 偏高 / 80–100 高估）；`
    + `风险溢价率、股息率、股息溢价率的百分位越高越便宜，按反向（100 − 百分位）映射估值状态。</div>`
    + `<div class="vo-table-wrap"><table class="vo-table"><colgroup>`
    + `<col style="width:9%"><col style="width:9.5%"><col style="width:6.5%"><col style="width:7.2%">`
    + `<col style="width:19.6%"><col style="width:19.6%"><col style="width:19.6%"><col style="width:9%">`
    + `</colgroup><thead><tr><th>指数</th><th>指标</th><th>当前值</th><th>估值状态</th>`
    + `<th>近3年百分位</th><th>近5年百分位</th><th>近10年百分位</th><th>数据截至</th></tr></thead>`
    + `<tbody>${rowsHtml.join('')}</tbody></table></div>`
    + `<div class="vo-note">`
    + `<div class="vo-nrow"><span class="no">口径</span><span><b>百分位</b>：沿用现有 <code>trade_risk_premium_percentile</code> 的固定滚动窗口（近3年 / 近5年 / 近10年，自然日回推并含端点，终点为各序列最新交易日），公式 <code>(窗口内低于当前值天数 + 0.5 × 等于当前值天数) ÷ 窗口有效样本天数 × 100</code>；窗口历史不足按已有样本计算并在 n 字段记录。PE/PB 为当日值在近 N 年历史中的百分位，越高代表估值越贵；风险溢价率、股息率、股息溢价率的定义均为「数值越高 → 股票相对债券越有吸引力」，故其百分位越高代表性价比越高。</span></div>`
    + `<div class="vo-nrow"><span class="no">范围</span><span><b>指数范围（${idxCount} 个）</b>：万得全A、上证指数、沪深300、中证红利、科创50、科创综指、创业板指、中证500、中证1000、中证2000、纳斯达克100、标普500，每指数展示 PE、PB。中证红利追加 <b>风险溢价率、股息率、股息溢价率</b> 3 行；沪深300 追加 <b>风险溢价率、股息溢价率</b> 2 行（<b>不含股息率</b>）。合计 ${rowCount} 行。</span></div>`
    + `<div class="vo-nrow"><span class="no">数据</span><span>数据取自本地库 <code>trade_risk_premium_percentile</code> 每序列最新一行；PE/PB 截至 ${esc(ov.updated?.pe_pb || '—')}，权益溢价/股息类截至 ${esc(ov.updated?.premium || '—')}。中证红利股息溢价率由「股息率 − 10年期国债收益率」计算；沪深300 不展示股息率、不新增其它序列。本 Tab 为固定近3/5/10年窗口，不随顶部日期区间变化。</span></div>`
    + `</div></div>`;
}
function valuationKpiHtml(chart){
  const st = chart.stats || {};
  const ir = st.index_return || {};
  const metricLabel = chart.metric_label || '指标';
  const unit = chart.metric_unit || '%';
  const unitSuffix = unit === '%' ? ' %' : (' ' + unit);
  const n = st.n==null ? 0 : st.n;
  const num = v => v==null ? '—' : (Number(v).toFixed(2) + unitSuffix);
  const pct = st.cur_pct==null ? '—' : (Number(st.cur_pct).toFixed(2) + '%');
  const pctText = v => v==null ? '—' : ((v>=0?'+':'') + Number(v).toFixed(2) + '%');
  const pctCls = v => v==null ? '' : (v>=0 ? 'val-pct-up' : 'val-pct-down');
  const ptText = v => v==null ? '—' : Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
  const main = `<div class="val-kpi val-kpi-main"><div class="k"><i style="background:${VAL_CLR.metric}"></i>${esc(metricLabel)}</div>`
    + `<div class="v">${num(st.value)}</div>`
    + `<div class="foot"><span class="pct-line">当前百分位 <b class="pct" style="color:var(--ink)">${pct}</b></span></div></div>`;
  const mean = `<div class="val-kpi"><div class="k"><i style="background:${VAL_CLR.mean}"></i>历史均值</div>`
    + `<div class="v">${num(st.mean)}</div><div class="d">区间样本均值 · ${fmt(n)} 天</div></div>`;
  const qItem = (k,color,v)=>`<div><span class="val-quantile-k">${k}</span><b style="color:${color}">${num(v)}</b></div>`;
  const quant = `<div class="val-kpi wide"><div class="k"><i style="background:${VAL_CLR.p10}"></i>区间分位参考</div>`
    + `<div class="val-quantile-row">`
    + qItem('10 分位', VAL_CLR.p10, st.p10) + qItem('20 分位', VAL_CLR.p20, st.p20)
    + qItem('50 分位', VAL_CLR.p50, st.p50) + qItem('80 分位', VAL_CLR.p80, st.p80)
    + qItem('90 分位', VAL_CLR.p90, st.p90) + `</div></div>`;
  const mItem = (k,v)=>`<div><span class="val-metric-k">${k}</span><b class="${pctCls(v)}">${pctText(v)}</b></div>`;
  const metrics = `<div class="val-kpi wide"><div class="k"><i style="background:${VAL_CLR.metric}"></i>指数区间表现</div>`
    + `<div class="val-metric-row">`
    + mItem('区间涨幅', ir.pct) + mItem('最大回撤', ir.max_drawdown?.pct) + mItem('最大涨幅', ir.max_gain?.pct)
    + `</div></div>`;
  return `<div class="val-kpis">${main}${mean}${quant}${metrics}</div>`;
}
function renderValuationStatsNode(node, chart, months){
  if(!node) return null;
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const srcSeries = chart.series || [];
  const metricSeries = srcSeries.find(s=>s.y_axis_index!==1) || null;
  const idxSeries = srcSeries.find(s=>s.y_axis_index===1) || null;
  const metricName = chart.metric_label || metricSeries?.name || '指标';
  const metricUnit = chart.metric_unit || '%';
  const idxName = chart.index_name || idxSeries?.name || '指数';
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const metricData = dataOf(metricSeries || {data:[]});
  const st = chart.stats || {};
  const flat = v => v==null ? categories.map(()=>null) : categories.map(()=>v);
  const line = (name, data, color, opt={}) => ({
    name, type:'line', data, smooth:false, showSymbol:false, connectNulls:true,
    yAxisIndex: opt.axis||0,
    lineStyle:{width:opt.width||1.6, color, type:opt.type||'solid', opacity:opt.opacity==null?1:opt.opacity},
    itemStyle:{color},
  });
  // 924 / 1127 事件竖线：只有所选区间包含该交易日时才画，避免区间外标记误导
  const EVENT_MARKS = [
    {date:'2024-09-24', label:'924', color:'#f5b85c'},
    {date:'2026-11-27', label:'1127', color:'#22d3ee'},
  ].filter(m => categories.includes(m.date)).map(m => ({
    xAxis:m.date,
    label:{formatter:m.label, color:m.color, position:'insideEndTop', rotate:0, distance:[0,6],
      fontSize:12, fontWeight:700, backgroundColor:'rgba(7,22,40,.85)', padding:[2,5], borderRadius:3},
    lineStyle:{color:m.color, type:'dashed', width:1.8},
  }));
  const metricLine = line(metricName, metricData, VAL_CLR.metric, {width:2.6});
  if(EVENT_MARKS.length) metricLine.markLine = {silent:true, symbol:['none','none'], data:EVENT_MARKS};
  const series = [
    metricLine,
    line('历史均值', flat(st.mean), VAL_CLR.mean, {type:'dashed', width:1.6}),
    line('10分位值', flat(st.p10), VAL_CLR.p10, {type:'dotted', width:1.6}),
    line('20分位值', flat(st.p20), VAL_CLR.p20, {type:'dotted', width:1.6}),
    line('50分位值', flat(st.p50), VAL_CLR.p50, {type:'dotted', width:1.6}),
    line('80分位值', flat(st.p80), VAL_CLR.p80, {type:'dotted', width:1.6}),
    line('90分位值', flat(st.p90), VAL_CLR.p90, {type:'dotted', width:1.6}),
  ];
  if(idxSeries && (idxSeries.data||[]).length){
    series.push(line(idxName, dataOf(idxSeries), VAL_CLR.idx, {axis:1, width:1.8, opacity:.95}));
  }
  const colors = [VAL_CLR.metric, VAL_CLR.mean, VAL_CLR.p10, VAL_CLR.p20,
                  VAL_CLR.p50, VAL_CLR.p80, VAL_CLR.p90, VAL_CLR.idx];
  ins.setOption({animation:false,color:colors,
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true,
      formatter: params => {
        const rows = Array.isArray(params) ? params : (params ? [params] : []);
        if(!rows.length) return '';
        const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
        const body = rows.map(p=>{
          const nm = esc(p.seriesName ?? '');
          const isIdx = p.seriesName === idxName;
          const raw = p.value;
          const val = (raw==null||raw==='') ? '—'
            : isIdx ? Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:0}) + ' 点'
                    : fmtNum(raw) + ' ' + metricUnit;
          return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
            + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${nm}</span>`
            + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
        }).join('');
        return `<div style="min-width:185px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
      }},
    legend:{top:2,type:'scroll',textStyle:{fontSize:10}},
    grid:{left:58,right:(idxSeries && (idxSeries.data||[]).length)?64:38,top:42,bottom:56},
    xAxis:{type:'category',data:categories,axisLabel:{fontSize:9,hideOverlap:true,rotate:categories.length>18?30:0},axisLine:{lineStyle:{color:'#e3e9f2'}}},
    yAxis:[
      {type:'value',scale:true,name:`${metricName} (${metricUnit})`,nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:v=>Number(v).toFixed(1)+metricUnit},splitLine:{lineStyle:{color:'#edf1f7'}}},
      {type:'value',scale:true,name:`${idxName} (点)`,position:'right',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:v=>Number(v).toFixed(0)},splitLine:{show:false}},
    ],
    dataZoom:[{type:'inside'},{type:'slider',height:16,bottom:6,brushSelect:false}],
    series,
  },{notMerge:true});
  // 区间最高/最低点位：后端 stats.index_return 给出日期与点位，按右轴坐标叠加标注；
  // 用 graphic 而非 markPoint，避免右轴系列 markPoint 在部分 ECharts 版本下不渲染。
  const ir = st.index_return || {};
  const hi = ir.high || {}, lo = ir.low || {};
  const ptText = v => v==null ? '—' : Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
  const pixelOf = p => {
    if(!p || !p.date || p.value==null || !categories.includes(p.date)) return null;
    const xy = ins.convertToPixel({xAxisIndex:0, yAxisIndex:1}, [p.date, p.value]);
    return (Array.isArray(xy) && xy.every(v=>Number.isFinite(v))) ? xy : null;
  };
  const graphics = [];
  const hp = pixelOf(hi), lp = pixelOf(lo);
  if(hp){
    graphics.push(
      {type:'circle', shape:{cx:hp[0], cy:hp[1], r:5}, style:{fill:'#ff5b52', stroke:'#fff', lineWidth:1}, silent:true, z:100},
      {type:'text', style:{text:'最高 '+ptText(hi.value), x:hp[0]-44, y:hp[1]-30, fill:'#ffd7d4', fontSize:11, fontWeight:700,
        backgroundColor:'rgba(7,22,40,.9)', padding:[3,5], borderRadius:3}, silent:true, z:101});
  }
  if(lp){
    graphics.push(
      {type:'circle', shape:{cx:lp[0], cy:lp[1], r:5}, style:{fill:'#35c98b', stroke:'#fff', lineWidth:1}, silent:true, z:100},
      {type:'text', style:{text:'最低 '+ptText(lo.value), x:lp[0]-44, y:lp[1]+14, fill:'#b7f0d5', fontSize:11, fontWeight:700,
        backgroundColor:'rgba(7,22,40,.9)', padding:[3,5], borderRadius:3}, silent:true, z:101});
  }
  if(graphics.length) ins.setOption({graphic:graphics});
  return ins;
}
/* ==========================================================================
 * ETF 维度图表（1:1 复刻生产）：
 *  - etf_overlay：上下双 grid（上=指数折线，下=份额/净流入柱），联动 dataZoom
 *  - etf_rank：ETF 净流入横向排名柱，点击柱子展开该 ETF 每日明细
 *  - 普通 ETF 时间序列：份额/净流入柱线 + 竖向网格
 * ========================================================================== */
const ETF_RANGE = () => {
  const view = $('.view.active');
  const s = view?.querySelector('[data-range-start]')?.value || '';
  const e = view?.querySelector('[data-range-end]')?.value || '';
  const months = readQuickMonths(view, 12);
  const p = { months };
  if (s) p.start = s;
  if (e) p.end = e;
  return p;
};
const fmtNum = (v, d=2) => (v==null||v==='') ? '—' : Number(v).toLocaleString('zh-CN',{maximumFractionDigits:d});
const signed = (v, unit) => { const n=Number(v||0); return `<span class="${n>=0?'up':'down'}">${n>=0?'+':''}${fmtNum(n)} <small>${unit}</small></span>`; };
// ETF 排名图 X 轴名称：完整中文名不截断，过长时按 7 字换行，避免省略号导致「名称显示不全」。
function wrapEtfAxisLabel(v){
  // ECharts 会用 (value, index) 调用 formatter，这里不能把第二参数当换行宽度。
  const size = 7;
  const s = String(v ?? '').trim();
  if(s.length <= size) return s;
  const lines = [];
  for(let i=0; i<s.length; i+=size) lines.push(s.slice(i, i+size));
  return lines.join('\n');
}
// ETF 排名图为双轴：份额变化用「亿份」，净流入用「亿元」，不能统一写死亿元。
function etfRankTooltipFormatter(params){
  const rows = Array.isArray(params) ? params : (params ? [params] : []);
  if(!rows.length) return '';
  const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
  const body = rows.map(p=>{
    const name = esc(p.seriesName ?? '');
    const unit = name.includes('份额变化') ? '亿份' : '亿元';
    const raw = p.value;
    const val = (raw==null||raw==='') ? '—'
      : (Number.isFinite(Number(raw))
          ? Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:2})
          : esc(raw)) + ' ' + unit;
    return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
      + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${name}</span>`
      + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
  }).join('');
  return `<div style="min-width:180px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
}

function renderEtfChartNode(node, chart, months){
  if(!node) return null;
  const ins = initChart(node);
  const isRank = chart.layout==='etf_rank';
  // 紧凑化只用于 ETF 维度「宽基」的 Top5 柱状排名图；汇金细分图保持原布局
  const isBroadRank = isRank && chart.dim==='broad';
  const allCats = [...new Set((chart.series||[]).flatMap(s=>(s.data||[]).map(p=>p[0])))];
  const categories = isRank ? allCats : allCats.sort();
  const dataOf = s => { const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const hasBar = (chart.series||[]).some(s=>s.type==='bar');
  // 双轴柱状图（宽基 Top5 排名图 + 汇金/黄金/宽基主图）：左右轴量纲不同，但同为「正流入/负流出」，
  // 必须共享同一「0 点高度」，否则一条图出现两条 0 线，正负无法目测对比。
  // 做法：把纵轴切成 N 格，按各轴正负幅度算出 0 点该落在第几格（占格取整，两轴共用同一格位），
  // 再让每轴的刻度间隔取「整齐值」。这样 0 线像素位置一致，刻度标签也不会出现 12 位小数。
  const zeroRanges = (() => {
    if(!(isBroadRank || chart.zero_align === true)) return [];
    if((chart.y_axes||[]).length < 2) return [];
    const axisStats = (chart.y_axes||[]).map((_,axisIndex)=>{
      const vals = (chart.series||[])
        .filter(s=>(s.y_axis_index||0)===axisIndex)
        .flatMap(s=>(s.data||[]).map(p=>p[1]))
        .filter(v=>v!==null&&v!==undefined&&v!=='')
        .map(Number)
        .filter(Number.isFinite);
      if(!vals.length) return null;
      const hi = Math.max(...vals, 0), lo = Math.min(...vals, 0);
      return {pos:hi>0?hi*1.08:0, neg:lo<0?-lo*1.08:0};
    });
    const valid = axisStats.filter(Boolean);
    if(!valid.length) return axisStats.map(()=>({}));
    const N = 5;   // 每轴 5 格
    const ratios = valid.map(s => (s.pos+s.neg)>0 ? s.neg/(s.pos+s.neg) : 0.5);
    const avg = Math.min(0.9, Math.max(0.1, ratios.reduce((a,b)=>a+b,0)/ratios.length));
    // 存量轴（只有正值、没有负值）与正负流轴并存时，两轴「自然的 0 点」方向相反：
    // 存量轴想贴底（0 在最低格），流轴想居中。此时若仍按平均比例取格位，
    // 存量轴的正值会被挤进 1 格，step 被放大到 -10000 这类无意义量级。
    // 故混合方向时固定 0 点在第 2 格（40% 高度）：两轴各自按自身幅度定 step，0 线仍重合。
    const isLevelAxis = s => s.neg === 0 && s.pos > 0;
    const mixedLevel = valid.some(isLevelAxis) && valid.some(s => !isLevelAxis(s));
    // 0 点所在格位：两轴必须一致，否则 0 线又错开
    const slot = mixedLevel ? 2 : Math.min(N-1, Math.max(1, Math.round(avg*N)));
    // 向上取到 1/2/2.5/5/10×10^k，保证标签是整数倍、位数可控
    const niceCeil = v => {
      if(!(v>0)) return 0;
      const exp = Math.floor(Math.log10(v));
      const base = Math.pow(10, exp);
      const n = v/base;
      const step = n<=1?1 : n<=2?2 : n<=2.5?2.5 : n<=5?5 : 10;
      return step*base;
    };
    return axisStats.map(s=>{
      if(!s) return {};
      let step = Math.max(
        niceCeil(s.pos/Math.max(N-slot,1)),
        niceCeil(s.neg/Math.max(slot,1)),
      );
      if(!(step>0)) step = 1;   // 该轴全 0 时给个兜底刻度，避免 min/max 退化成 1e-9
      return {min:-step*slot, max:step*(N-slot), interval:step};
    });
  })();

  if(chart.layout==='etf_overlay'){
    // 上格可叠多条线（黄金主图 = COMEX 黄金 + 美元指数）：overlays 优先，
    // 旧的单叠加数据结构（index_name/index_data）仍兼容。
    const overlays = (Array.isArray(chart.overlays) && chart.overlays.length)
      ? chart.overlays
      : [{name: chart.index_name || '上证指数 (点)', data: chart.index_data || []}];
    const OVERLAY_COLORS = ['#3b5bdb','#e8590c','#0ca678','#7048e8'];
    const idxAxes = overlays.map((ov, i)=>({
      type:'value', name: ov.name || '', position: i===0 ? 'left' : 'right', offset: i>1 ? (i-1)*54 : 0,
      gridIndex:0, scale:true,
      nameTextStyle:{fontSize:9},axisLabel:{fontSize:9,formatter:v=>Number(v).toFixed(0)},
      splitLine:{show:i===0,lineStyle:{color:'#e6eaf0'}},
    }));
    const overlaySeries = overlays.map((ov, i)=>{
      const lookup = new Map((ov.data||[]).map(p=>[String(p[0]), p[1]]));
      const color = OVERLAY_COLORS[i % OVERLAY_COLORS.length];
      return {
        name: ov.name || '指数', type:'line', xAxisIndex:0, yAxisIndex:i,
        data: categories.map(c=>lookup.has(c)?lookup.get(c):null),
        smooth:true, showSymbol:false, connectNulls:true,
        lineStyle:{width:2,color}, itemStyle:{color},
        ...(i===0 ? {areaStyle:{color,opacity:.08}} : {}),
      };
    });
    // 上格主叠加线（A 股指数 / COMEX 黄金）在所选区间内标注最高/最低点；
    // 黄金主图的第二条美元指数不标；下格份额 / 净流入柱保持原样。
    let overlaySpec = null;
    if(overlaySeries[0]){
      const vals = overlaySeries[0].data || [];
      const color = OVERLAY_COLORS[0];
      const mp = seriesExtremaMarkPoint(vals, categories, color, exFmtPoint);
      if(mp){
        overlaySeries[0].markPoint = mp;
        overlaySpec = {values:vals, categories, xAxisIndex:0, yAxisIndex:0,
          color, fmt:exFmtPoint};
      }
    }
    const lowerAxes = (chart.y_axes||[]).map((a,i)=>({
      type:'value', name:a.name||'', position:a.position||'left', offset:a.offset||0, gridIndex:1,
      ...(zeroRanges[i]||{}),
      nameGap:zeroRanges[i]?26:undefined,
      nameTextStyle:{fontSize:9,padding:[0,0,0,a.offset?32:0]}, axisLabel:{fontSize:9},
      splitLine:{show:true,lineStyle:{color:i===0?'#e6eaf0':'#eef1f6',type:i===0?'solid':'dashed'}},
    }));
    // 「存量 + 净流入」图（宽基六类合计图）：份额与指数同属点位/存量量纲，
    // 把份额叠到上格、与指数分列左右轴；下格只留净流入单轴，并用柱状图表达每日增减。
    // 这样两格各自按数据自适应，不必为「0 线重合」在份额轴下方留负半区，曲线不会被压平。
    const shareOnIndex = chart.share_on_index === true && overlays.length === 1 && (chart.series||[]).length >= 2;
    if(shareOnIndex){
      const share = chart.series[0], flow = chart.series[1];
      ins.setOption({animation:false,color:CLR,
        grid:[{left:62,right:62,top:52,height:'32%'},
              {left:62,right:34,top:'48%',bottom:96}],
        axisPointer:{link:[{xAxisIndex:'all'}]},
        legend:{top:4,type:'scroll',textStyle:{fontSize:10}},
        tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true},
        xAxis:[
          {type:'category',gridIndex:0,data:categories,boundaryGap:hasBar,axisLabel:{show:false},axisTick:{show:false},splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
          // 下格是柱状图：类目轴必须留 boundaryGap，否则首尾两根柱子会被网格边缘切掉一半。
          {type:'category',gridIndex:1,data:categories,boundaryGap:true,splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}},axisLabel:{fontSize:9,hideOverlap:true,rotate:30,margin:14}},
        ],
        yAxis:[idxAxes[0],
          {type:'value',name:(chart.y_axes[0]||{}).name||'',position:'right',gridIndex:0,scale:true,
           nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
          {type:'value',name:(chart.y_axes[1]||{}).name||'',position:'left',gridIndex:1,
           nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},
           splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
        ],
        dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
        series:[
          overlaySeries[0],
          {name:share.name,type:'line',xAxisIndex:0,yAxisIndex:1,data:dataOf(share),smooth:false,showSymbol:false,connectNulls:true,
           lineStyle:{width:2,color:CLR[1]},itemStyle:{color:CLR[1]}},
          // 净流入是有正有负的每日流量，用柱状图表达增减；颜色沿用该系列原有的橙色，
          // 与宽基主图、Top5 里的「申赎净流入」保持同一视觉标识。
          {name:flow.name,type:'bar',xAxisIndex:1,yAxisIndex:2,data:dataOf(flow),barWidth:'60%',
           itemStyle:{color:CLR[2]}},
        ],
      },{notMerge:true});
      bindSeriesExtrema(ins, overlaySpec ? [overlaySpec] : []);
      return ins;
    }
    ins.setOption({animation:false,color:CLR,
      // 上格指数图只需看趋势，给 28% 即可；下格是份额/净流入主图，分到 50% 左右，
      // 否则图区加高后仍会被上格挤住，曲线起伏还是压在一条窄带里。
      // 上格叠多条线时每条多占一根纵轴，上下两格一起让出右侧轴宽，保持网格对齐。
      grid:[{left:62,right:34+(lowerAxes.length-1)*62+(idxAxes.length-1)*62,top:52,height:'28%'},
            {left:62,right:34+(lowerAxes.length-1)*62+(idxAxes.length-1)*62,top:'44%',bottom:96}],
      axisPointer:{link:[{xAxisIndex:'all'}]},
      legend:{top:4,type:'scroll',textStyle:{fontSize:10}},
      tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true},
      xAxis:[
        {type:'category',gridIndex:0,data:categories,boundaryGap:hasBar,axisLabel:{show:false},axisTick:{show:false},splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
        {type:'category',gridIndex:1,data:categories,boundaryGap:hasBar,splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}},axisLabel:{fontSize:9,hideOverlap:true,rotate:30,margin:14}},
      ],
      yAxis:[...idxAxes,...lowerAxes],
      dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
      series:[
        ...overlaySeries,
        ...(chart.series||[]).map((s,i)=>({name:s.name,type:s.type||'bar',xAxisIndex:1,yAxisIndex:(s.y_axis_index||0)+idxAxes.length,data:dataOf(s),barMaxWidth:20,barGap:'20%',itemStyle:{color:CLR[(i+1)%CLR.length]}})),
      ],
    },{notMerge:true});
    bindSeriesExtrema(ins, overlaySpec ? [overlaySpec] : []);
    return ins;
  }

  const axisCount=(chart.y_axes||[]).length||1;
  ins.setOption({animation:false,color:CLR,
    grid: isRank ? (isBroadRank ? {left:58,right:48,top:44,bottom:78} : {left:62,right:24,top:30,bottom:82})
                 : {left:62,right:34+(axisCount-1)*62,top:54,bottom:92},
    legend: isRank?{show:false}:{top:6,type:'scroll',textStyle:{fontSize:10}},
    tooltip:{trigger:'axis',axisPointer:{type:isRank?'shadow':'cross'},confine:true,
      formatter:isRank?etfRankTooltipFormatter:undefined},
    xAxis:{type:'category',data:categories,boundaryGap:hasBar,
      splitLine:{show:!isRank,lineStyle:{color:'#eef1f6',type:'dashed'}},
      axisLabel:{fontSize:9,hideOverlap:!isRank,rotate:isRank?(isBroadRank?0:42):30,
        interval:isRank?0:'auto',margin:isRank?(isBroadRank?10:8):14,
        formatter:isBroadRank?wrapEtfAxisLabel:undefined}},
    yAxis:(chart.y_axes||[{name:''}]).map((a,i)=>({
      type:'value',name:a.name||'',position:a.position||'left',
      ...(zeroRanges[i]||{}),
      axisLabel:{fontSize:9,margin:isBroadRank?8:undefined,
        formatter:isBroadRank?(v)=>Number(v).toLocaleString('zh-CN',{maximumFractionDigits:0}):undefined},
      // 0 轴对齐的图 min/max 贴到 grid 顶端，轴名会与最上面的刻度标签重叠，
      // 用更大的 nameGap 把轴名提到 grid 之外
      nameGap:isBroadRank?10:(zeroRanges[i]?26:undefined),
      nameTextStyle:isBroadRank
        ? {fontSize:9,align:a.position==='right'?'right':'left',padding:a.position==='right'?[0,2,0,0]:[0,0,0,2]}
        : {fontSize:9},
      splitLine:{show:i===0,lineStyle:{color:i===0?'#e6eaf0':'#eef1f6',type:i===0?'solid':'dashed'}}
    })),
    series:(chart.series||[]).map((s,i)=>({name:s.name,type:s.type||'line',data:dataOf(s),yAxisIndex:s.y_axis_index||0,
      smooth:s.type!=='bar',showSymbol:false,connectNulls:true,barMaxWidth:isRank?(isBroadRank?22:16):20,barGap:'20%',
      lineStyle:{width:2,color:CLR[i%CLR.length]},itemStyle:{color:CLR[i%CLR.length]}})),
  },{notMerge:true});
  return ins;
}
;

/* ===== 11-etf.js ===== */
/* ===== 11-etf.js · ETF 明细交互（按天 / 单 ETF / 总份额） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---- ETF 明细交互（按天 / 单 ETF / 总份额） ---- */
// 宽基 Top5 每图独立保存明细状态，避免六组图之间串页/串标的
const ETF_RANK_PAGE_SIZE = 10;
const etfBroadRankStateOf = chartId => {
  if(!State.etfBroadRankStates.has(chartId)){
    State.etfBroadRankStates.set(chartId,{code:'',page:1,start:'',end:'',seq:0});
  }
  return State.etfBroadRankStates.get(chartId);
};
function etfCloseBroadRankDetail(chartId){
  const st=etfBroadRankStateOf(chartId);
  st.seq++; st.code=''; st.page=1;
  const panel=$(`[data-detail-for="${chartId}"]`);
  if(panel){ panel.hidden=true; panel.innerHTML=''; }
}
function etfCloseOtherBroadRankDetails(chartId){
  document.querySelectorAll('[data-detail-for]').forEach(panel=>{
    const id=panel.dataset.detailFor;
    if(id && id!==chartId && id.endsWith('_top5') && !panel.hidden) etfCloseBroadRankDetail(id);
  });
}

async function etfLoadDailyDetail(){
  const seq = ++State.etfDailySeq;
  let tableBox = byId('etfDailyTable'), totalBox = byId('etfDailyTotal');
  if(!tableBox||!totalBox) return;
  const p = ETF_RANGE();
  const qs = new URLSearchParams({months:String(p.months||12)});
  if(p.start) qs.set('start',p.start); if(p.end) qs.set('end',p.end);
  try{
    const res = await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq !== State.etfDailySeq) return;  // 已有更新的加载请求，丢弃本次结果
    // DOM 可能在 await 期间被重建，重新取当前文档中的节点
    totalBox = byId('etfDailyTotal') || totalBox;
    tableBox = byId('etfDailyTable') || tableBox;
    const t=res.total||{share:0,cap:0,net:0,days:0};
    totalBox.innerHTML=`
      <div class="etf-daily-total-card"><span>区间合计申赎净流入</span><b class="${t.net>=0?'up':'down'}">${t.net>=0?'+':''}${fmtNum(t.net)} <small>亿元</small></b></div>
      <div class="etf-daily-total-card"><span>区间合计流通份额变化</span><b class="${t.share>=0?'up':'down'}">${t.share>=0?'+':''}${fmtNum(t.share)} <small>亿份</small></b></div>
      <div class="etf-daily-total-card"><span>统计范围</span><b class="neutral">${t.days} 个交易日 · ${esc(res.range||'')}</b></div>`;
    const rows=res.rows||[];
    tableBox.innerHTML=`<table><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>流通份额变化(亿份)</th><th>ETF数</th><th style="width:72px">当日明细</th></tr></thead>
      <tbody>${rows.map(r=>`<tr class="etf-day-row" data-date="${esc(r.date)}">
        <td>${esc(r.date)}</td><td class="num"><span class="${(r.net||0)>=0?'up':'down'}">${r.net==null?'—':((r.net>=0?'+':'')+fmtNum(r.net))}</span></td>
        <td class="num"><span class="${(r.share||0)>=0?'up':'down'}">${r.share>=0?'+':''}${fmtNum(r.share)}</span></td><td class="num">${r.count}</td>
        <td><button type="button" class="btn btn-sm etf-day-toggle" data-date="${esc(r.date)}">展开</button></td></tr>
        <tr class="etf-day-detail-row" data-detail-date="${esc(r.date)}" hidden><td colspan="5"></td></tr>`).join('')}</tbody></table>`;
    tableBox.querySelectorAll('.etf-day-toggle').forEach(b=>b.addEventListener('click',()=>etfToggleDayDetail(b.dataset.date)));
  }catch(e){ tableBox.innerHTML=`<div class="hint">按天明细加载失败：${esc(e.message||e)}</div>`; }
}
async function etfToggleDayDetail(date){
  const row=$(`.etf-day-row[data-date="${date}"]`), detail=$(`.etf-day-detail-row[data-detail-date="${date}"]`);
  if(!row||!detail) return;
  const btn=row.querySelector('.etf-day-toggle');
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  detail.hidden=false; btn.textContent='收起';
  const cell=detail.querySelector('td'); cell.innerHTML='<div class="hint">加载当日明细…</div>';
  try{
    const p=ETF_RANGE(), qs=new URLSearchParams({months:String(p.months||12),date});
    if(p.start)qs.set('start',p.start); if(p.end)qs.set('end',p.end);
    const res=await api('/api/dashboard/etf-daily?'+qs.toString());
    const rows=res.rows||[];
    cell.innerHTML=`<div class="etf-day-detail-title">${esc(date)} 当日各 ETF 明细（按申赎净流入降序，共 ${rows.length} 只）· 申赎净流入=份额变化×当日净值，剔除市值波动与份额折算</div>
      <table class="etf-day-detail-table"><thead><tr><th>ETF 名称</th><th>代码</th><th>申赎净流入(亿元)</th><th>份额变化(亿份)</th><th>变化率</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.code)}</td>
        <td class="num"><span class="${(r.net||0)>=0?'up':'down'}">${r.net==null?'折算日':((r.net>=0?'+':'')+fmtNum(r.net))}</span></td>
        <td class="num"><span class="${(r.share||0)>=0?'up':'down'}">${r.share>=0?'+':''}${fmtNum(r.share)}</span></td>
        <td class="num">${r.share_rate==null?'—':fmtNum(r.share_rate)+'%'}</td></tr>`).join('')}</tbody></table>`;
  }catch(e){ cell.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)}</div>`; }
}
async function etfOpenRankDetail(chart, meta){
  const panel=$(`[data-detail-for="${chart.id}"]`); if(!panel) return;
  if(!panel.hidden && State.etfDetailState.code===meta.code){ panel.hidden=true; State.etfDetailState.code=''; return; }
  State.etfDetailState.code=meta.code; State.etfDetailState.page=1;
  State.etfDetailState.start=chart.detail_start||''; State.etfDetailState.end=chart.detail_end||'';
  panel.hidden=false; panel.innerHTML='<div class="hint">加载每日明细…</div>';
  await etfRenderRankPage(panel, chart, meta);
}
async function etfRenderRankPage(panel, chart, meta){
  const qs=new URLSearchParams({code:meta.code,page:String(State.etfDetailState.page),page_size:'100',order:'desc'});
  if(State.etfDetailState.start)qs.set('start',State.etfDetailState.start); if(State.etfDetailState.end)qs.set('end',State.etfDetailState.end);
  try{
    const res=await api('/api/data/etf?'+qs.toString());
    if(State.etfDetailState.code!==meta.code) return;
    const rows=res.rows||[];
    const netCell=v=>v==null?'<span class="muted-inline">折算日</span>':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${fmtNum(v)} <small>亿元</small></span>`;
    panel.innerHTML=`<div class="etf-day-detail-title">${esc(meta.name)}（${esc(meta.code)}）· 每日申赎明细（共 ${fmtNum(res.total)} 条，第 ${res.page} 页）</div>
      <table class="etf-day-detail-table"><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>份额(亿份)</th><th>份额变化(亿份)</th><th>变化率(%)</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r['交易日期'])}</td><td class="num">${netCell(r['净流入(亿元)'])}</td>
        <td class="num">${fmtNum(r['份额(亿份)'])}</td><td class="num">${signed(r['份额变化(亿份)'],'亿份')}</td>
        <td class="num">${r['份额变化率(%)']==null?'—':fmtNum(r['份额变化率(%)'])+'%'}</td></tr>`).join('')}</tbody></table>
      <div class="pager" style="margin-top:8px">${res.page>1?`<button class="btn btn-sm" data-act="etf-rank-prev">上一页</button>`:''}<span class="hint"> 第 ${res.page}/${res.pages} 页 </span>${res.page<res.pages?`<button class="btn btn-sm" data-act="etf-rank-next">下一页</button>`:''}</div>`;
    panel.querySelector('[data-act="etf-rank-prev"]')?.addEventListener('click',()=>{State.etfDetailState.page--;etfRenderRankPage(panel,chart,meta);});
    panel.querySelector('[data-act="etf-rank-next"]')?.addEventListener('click',()=>{State.etfDetailState.page++;etfRenderRankPage(panel,chart,meta);});
  }catch(e){ panel.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)}</div>`; }
}
async function etfOpenBroadRankDetail(chart, meta){
  const panel=$(`[data-detail-for="${chart.id}"]`); if(!panel||!meta?.code) return;
  const st=etfBroadRankStateOf(chart.id);
  // 同一根柱子再次点击即收起；不同柱子/不同宽基图则替换当前明细
  if(!panel.hidden && st.code===meta.code){ etfCloseBroadRankDetail(chart.id); return; }
  etfCloseOtherBroadRankDetails(chart.id);
  st.code=meta.code; st.page=1; st.start=chart.detail_start||''; st.end=chart.detail_end||''; st.seq++;
  panel.hidden=false; panel.innerHTML='<div class="hint">加载每日明细…</div>';
  await etfRenderBroadRankPage(panel, chart, meta);
}
async function etfRenderBroadRankPage(panel, chart, meta){
  const st=etfBroadRankStateOf(chart.id);
  const seq=++st.seq;
  const qs=new URLSearchParams({code:meta.code,page:String(st.page),page_size:String(ETF_RANK_PAGE_SIZE),order:'desc'});
  if(st.start) qs.set('start',st.start); if(st.end) qs.set('end',st.end);
  const bindClose=()=>panel.querySelector('[data-act="etf-rank-close"]')?.addEventListener('click',()=>etfCloseBroadRankDetail(chart.id));
  try{
    const res=await api('/api/data/etf?'+qs.toString());
    if(seq!==st.seq || panel.hidden || st.code!==meta.code) return;
    const rows=res.rows||[];
    const netCell=v=>v==null?'<span class="muted-inline">折算日</span>':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${fmtNum(v)} <small>亿元</small></span>`;
    panel.innerHTML=`<div class="etf-rank-detail-head">
        <div class="etf-day-detail-title">${esc(meta.name)}（${esc(meta.code)}）· 每日申赎明细（共 ${fmtNum(res.total)} 条，第 ${res.page}/${res.pages} 页 · 每页 ${ETF_RANK_PAGE_SIZE} 行）</div>
        <button type="button" class="btn btn-sm etf-rank-close" data-act="etf-rank-close" title="收起每日明细">收起</button>
      </div>
      <div class="etf-rank-detail-scroll"><table class="etf-day-detail-table"><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>份额(亿份)</th><th>份额变化(亿份)</th><th>变化率(%)</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r['交易日期'])}</td><td class="num">${netCell(r['净流入(亿元)'])}</td>
        <td class="num">${fmtNum(r['份额(亿份)'])}</td><td class="num">${signed(r['份额变化(亿份)'],'亿份')}</td>
        <td class="num">${r['份额变化率(%)']==null?'—':fmtNum(r['份额变化率(%)'])+'%'}</td></tr>`).join('')}</tbody></table></div>
      <div class="pager etf-rank-pager">${res.page>1?`<button class="btn btn-sm" data-act="etf-rank-prev">上一页</button>`:''}<span class="hint"> 第 ${res.page}/${res.pages} 页 · 每页 ${ETF_RANK_PAGE_SIZE} 行 </span>${res.page<res.pages?`<button class="btn btn-sm" data-act="etf-rank-next">下一页</button>`:''}</div>`;
    bindClose();
    panel.querySelector('[data-act="etf-rank-prev"]')?.addEventListener('click',()=>{st.page=Math.max(1,(res.page||st.page)-1);etfRenderBroadRankPage(panel,chart,meta);});
    panel.querySelector('[data-act="etf-rank-next"]')?.addEventListener('click',()=>{st.page=Math.min(res.pages||st.page+1,(res.page||st.page)+1);etfRenderBroadRankPage(panel,chart,meta);});
  }catch(e){
    if(seq!==st.seq||panel.hidden) return;
    panel.innerHTML=`<div class="etf-rank-detail-head"><div class="hint">加载失败：${esc(e.message||e)}</div><button type="button" class="btn btn-sm etf-rank-close" data-act="etf-rank-close">收起</button></div>`;
    bindClose();
  }
}
function etfRenderSharesBlock(totalBox, tableBox, res, rangeParams){
  const t=res.total||{shares:0,days:0};
  const calcMode = !!State.ETF_CALC_TABLES.shares.calcMode;
  const asc=[...(res.rows||[])].sort((a,b)=>String(a.date).localeCompare(String(b.date)));
  let running=0;
  asc.forEach(r=>{
    // 后端已在全量历史上算好累计值；无 cum_share 的旧接口回退为窗口内累加
    if(r.cum_share==null){ running+=(r.change||0); r._cum=Number(running.toFixed(4)); }
    else { running=Number(r.cum_share)||0; r._cum=running; }
  });
  const cum=Number(running.toFixed(4));
  const cards=[`<div class="etf-daily-total-card"><span>最新交易日总份额</span><b class="neutral">${fmtNum(t.shares)} <small>亿份</small></b></div>`];
  if(calcMode){
    cards.push(`<div class="etf-daily-total-card"><span>最新交易日总规模</span><b class="neutral">${fmtNum(t.cap)} <small>亿元</small></b></div>`);
  }
  cards.push(`<div class="etf-daily-total-card"><span>区间累计份额变化</span><b class="${cum>=0?'up':'down'}">${cum>=0?'+':''}${fmtNum(cum)} <small>亿份</small></b></div>`);
  if(calcMode){
    const cumNet=Number(t.cum_net||0);
    cards.push(`<div class="etf-daily-total-card"><span>区间累计申赎净流入</span><b class="${cumNet>=0?'up':'down'}">${cumNet>=0?'+':''}${fmtNum(cumNet)} <small>亿元</small></b></div>`);
  }
  cards.push(`<div class="etf-daily-total-card"><span>统计交易日数</span><b class="neutral">${t.days} 个交易日 · ${esc(res.range||'')}</b></div>`);
  totalBox.innerHTML=cards.join('');
  const desc=[...asc].reverse();
  Object.assign(State.ETF_CALC_TABLES.shares,{rows:desc,page:1,total:desc.length,rangeParams});
  // 看板卡片自带 #etfSharesTable 容器，必须直接写它：renderEtfCalcTable('shares')
  // 只找数据处理页的 [data-etfcalc-shares-body]，在看板上找不到容器会静默 return，
  // 表格就永远停在「加载中…」（表现为「加载失败 / 无数据」）。
  if(tableBox){
    tableBox.innerHTML = etfSharesTableHtml(desc, calcMode);
    tableBox.querySelectorAll('.etf-shares-toggle').forEach(b=>b.addEventListener(
      'click',()=>etfToggleSharesDayDetail(b.dataset.date, tableBox, rangeParams)));
  }
  return {asc,cum};
}
async function etfLoadSharesDetail(){
  const seq = ++State.etfSharesSeq;
  let tableBox=byId('etfSharesTable'), totalBox=byId('etfSharesTotal');
  if(!tableBox||!totalBox) return;
  const p=ETF_RANGE(); const rangeParams={months:p.months||12};
  if(p.start)rangeParams.start=p.start; if(p.end)rangeParams.end=p.end;
  try{
    const qs=new URLSearchParams({...rangeParams,view:'total'});
    const res=await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq !== State.etfSharesSeq) return;  // 已有更新的加载请求，丢弃本次结果
    // DOM 可能在 await 期间被重建，重新取当前文档中的节点
    totalBox = byId('etfSharesTotal') || totalBox;
    tableBox = byId('etfSharesTable') || tableBox;
    State.ETF_CALC_TABLES.shares.calcMode = false;  // 看板汇金卡片保持原列，不带入数据处理页新增字段
    const {asc}=etfRenderSharesBlock(totalBox,tableBox,res,rangeParams);
    const box=byId('etfSharesCumChart');
    if(box){
      const ins=initChart(box);
      ins.setOption({animation:false,color:CLR,
        grid:{left:62,right:44,top:30,bottom:70},
        legend:{top:2,type:'scroll',textStyle:{fontSize:9}},tooltip:{trigger:'axis',axisPointer:{type:'shadow'},confine:true},
        xAxis:{type:'category',data:asc.map(r=>r.date),axisLabel:{fontSize:9,hideOverlap:true,rotate:30,margin:12}},
        yAxis:[{type:'value',name:'总份额 (亿份)',position:'left',axisLabel:{fontSize:9},nameTextStyle:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
               {type:'value',name:'累计变化 (亿份)',position:'right',axisLabel:{fontSize:9},nameTextStyle:{fontSize:9},splitLine:{show:false}}],
        series:[{name:'汇金总份额',type:'bar',data:asc.map(r=>r.shares),yAxisIndex:0,itemStyle:{color:CLR[0]}},
                {name:'累计份额变化',type:'line',data:asc.map(r=>r._cum),yAxisIndex:1,smooth:true,showSymbol:false,lineStyle:{width:2,color:CLR[1]},itemStyle:{color:CLR[1]}}],
      },{notMerge:true});
      ins.off('click');
      ins.on('click',pp=>{
        if(pp.componentType!=='series'||pp.seriesType!=='bar'||pp.dataIndex==null) return;
        const date=asc[pp.dataIndex]?.date; if(!date) return;
        const st=State.ETF_CALC_TABLES.shares, idx=st.rows.findIndex(r=>r.date===date);
        if(idx>=0){ st.page=Math.floor(idx/st.size)+1; renderEtfCalcTable('shares'); }
        etfToggleSharesDayDetail(date,tableBox,rangeParams);
        const row=tableBox.querySelector(`.etf-shares-row[data-date="${date}"]`);
        if(row) row.scrollIntoView({behavior:'smooth',block:'center'});
      });
    }
  }catch(e){ tableBox.innerHTML=`<div class="hint">总份额明细加载失败：${esc(e.message||e)}</div>`; }
}
async function etfToggleSharesDayDetail(date, tableBox, rangeParams){
  const row=tableBox.querySelector(`.etf-shares-row[data-date="${date}"]`), detail=tableBox.querySelector(`.etf-shares-detail-row[data-detail-date="${date}"]`);
  if(!row||!detail) return;
  const btn=row.querySelector('.etf-shares-toggle');
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  detail.hidden=false; btn.textContent='收起';
  const calcMode = !!State.ETF_CALC_TABLES.shares.calcMode;
  const cell=detail.querySelector('td'); cell.innerHTML='<div class="hint">加载当日明细…</div>';
  try{
    const qs=new URLSearchParams({...(rangeParams||{}),view:'total',dim:'huijin',date});
    ['start','end'].forEach(k=>{if(!qs.get(k))qs.delete(k);});
    const res=await api('/api/dashboard/etf-daily?'+qs.toString());
    const rows=res.rows||[];
    const extra = calcMode
      ? ` · 总规模 ${fmtNum(res.total_cap||0)} 亿元 · 当日净流入 ${signed(res.total_net||0,'亿元')}`
      : '';
    const head = calcMode
      ? ['ETF 名称','代码','份额(亿份)','规模(亿元)','占比','较上日变化(亿份)','申赎净流入(亿元)']
      : ['ETF 名称','代码','份额(亿份)','占比','较上日变化(亿份)'];
    const body = rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.code)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td>${
      calcMode?`<td class="num">${fmtNum(r.cap)}</td>`:''
    }<td class="num">${fmtNum(r.pct)}%</td><td class="num"><span class="${(r.change||0)>=0?'up':'down'}">${r.change==null?'—':((r.change>=0?'+':'')+fmtNum(r.change))}</span></td>${
      calcMode?`<td class="num">${r.net==null?'<span class="muted-inline">折算日</span>':signed(r.net,'')}</td>`:''
    }</tr>`).join('');
    cell.innerHTML=`<div class="etf-day-detail-title">${esc(date)} 当日各 ETF 份额明细（按份额降序，共 ${rows.length} 只 · 合计 ${fmtNum(res.total_shares||0)} 亿份${extra}）· 占比=该 ETF 份额 / 汇金总份额</div>
      <table class="etf-day-detail-table"><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>`;
  }catch(e){ cell.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)}</div>`; }
}
function etfCloseCalcDayDetails(tableBox, kind, exceptDate){
  const c = ETF_CALC_DETAIL_CFG[kind];
  tableBox.querySelectorAll('.'+c.detail).forEach(d=>{
    const dDate = d.dataset.calcDetailDate;
    if(dDate===exceptDate || d.hidden) return;
    d.hidden = true;
    const row = tableBox.querySelector(`.${c.row}[data-date="${dDate}"]`);
    const btn = row?.querySelector('.'+c.toggle);
    if(btn) btn.textContent = '展开';
  });
}
async function etfToggleCalcDayDetail(date, tableBox, rangeParams, kind){
  const c = ETF_CALC_DETAIL_CFG[kind];
  const row=tableBox.querySelector(`.${c.row}[data-date="${date}"]`);
  const detail=tableBox.querySelector(`.${c.detail}[data-calc-detail-date="${date}"]`);
  if(!row||!detail) return;
  const btn=row.querySelector('.'+c.toggle);
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  etfCloseCalcDayDetails(tableBox, kind, date);
  detail.hidden=false; btn.textContent='收起';
  const st=State.ETF_CALC_DETAIL[kind].get(date)||{page:1,size:10};
  State.ETF_CALC_DETAIL[kind].set(date,st);
  await etfRenderCalcDetailPage(date, tableBox, rangeParams, st, kind);
}
async function etfRenderCalcDetailPage(date, tableBox, rangeParams, st, kind){
  const c = ETF_CALC_DETAIL_CFG[kind];
  const detail=tableBox.querySelector(`.${c.detail}[data-calc-detail-date="${date}"]`);
  if(!detail) return;
  const cell=detail.querySelector('td'); cell.innerHTML='<div class="hint">加载当日明细…</div>';
  try{
    const qs=new URLSearchParams({...(rangeParams||{}),view:'total',dim:c.dim,date,
                                  page:String(st.page||1),page_size:String(st.size||10)});
    ['start','end'].forEach(k=>{if(!qs.get(k))qs.delete(k);});
    const res=await api('/api/dashboard/etf-daily?'+qs.toString());
    st.page=Number(res.page||st.page||1);
    const rows=res.rows||[];
    const head=['ETF 名称','代码','份额(亿份)','规模(亿元)','占比','份额变化(亿份)','申赎净流入(亿元)'];
    const body=rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.code)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num">${fmtNum(r.cap)}</td><td class="num">${fmtNum(r.pct)}%</td><td class="num">${r.change==null?'—':signed(r.change,'')}</td><td class="num">${r.net==null?'<span class="muted-inline">折算日</span>':signed(r.net,'')}</td></tr>`).join('');
    cell.innerHTML=`<div class="etf-rank-detail-head"><div class="hint">${esc(date)} 当日各 ETF 明细 · 共 ${res.total||rows.length} 只 · 合计份额 ${fmtNum(res.total_shares||0)} 亿份 · 合计规模 ${fmtNum(res.total_cap||0)} 亿元 · 净流入 ${signed(res.total_net||0,'亿元')} · 第 ${res.page||1}/${res.pages||1} 页</div>
        <button type="button" class="btn btn-sm ${c.close}">收起</button></div>
      <table class="etf-day-detail-table"><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>
      <div class="pager etf-rank-pager">${(res.page||1)>1?`<button type="button" class="btn btn-sm ${c.prev}">上一页</button>`:''}<span class="hint"> 每页 ${st.size} 行 </span>${(res.page||1)<(res.pages||1)?`<button type="button" class="btn btn-sm ${c.next}">下一页</button>`:''}</div>`;
    const close=()=>{ const row=tableBox.querySelector(`.${c.row}[data-date="${date}"]`); const b=row?.querySelector('.'+c.toggle); if(b)b.textContent='展开'; detail.hidden=true; };
    cell.querySelector('.'+c.close)?.addEventListener('click',close);
    cell.querySelector('.'+c.prev)?.addEventListener('click',()=>{ st.page=Math.max(1,(res.page||st.page)-1); etfRenderCalcDetailPage(date,tableBox,rangeParams,st,kind); });
    cell.querySelector('.'+c.next)?.addEventListener('click',()=>{ st.page=Math.min(res.pages||st.page+1,(res.page||st.page)+1); etfRenderCalcDetailPage(date,tableBox,rangeParams,st,kind); });
  }catch(e){ cell.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)} <button type="button" class="btn btn-sm ${c.close}">收起</button></div>`;
    cell.querySelector('.'+c.close)?.addEventListener('click',()=>{ detail.hidden=true; const row=tableBox.querySelector(`.${c.row}[data-date="${date}"]`); const b=row?.querySelector('.'+c.toggle); if(b)b.textContent='展开'; });
  }
}

/* 单张看板卡片的 HTML：ETF 宽基子维度按需追加时也要复用同一套模板，
 * 因此从 renderDash 内部提为顶层函数（无闭包依赖）。 */
function dashCardHtml(c){
  // pair 图由外层 chart-row-pair 并排承载，自身不再跨整行
  const wide = !!c.wide || (!c.pair && (c.layout==='etf_overlay' || c.layout==='etf_rank' || c.layout==='valuation_stats' || c.layout==='trade_margin_split' || c.layout==='trade_market_split' || c.layout==='trade_futures_split' || c.layout==='trade_bond_yield' || c.layout==='breadth_split'));
  const tall = c.layout==='trade_margin_split' || c.layout==='trade_market_split' || c.layout==='trade_futures_split' || c.layout==='breadth_split' || c.layout==='etf_rank' || c.tall;
  // 汇金专属明细卡片只挂在汇金主图，避免其他维度重复出现汇金明细。
  // 只按 id 判断，不要求 layout=etf_overlay：叠加指数取不到数据（或用户选「无」）时
  // 主图会退化成普通双柱，但「按天明细 / 每日总份额」与叠加指数无关，仍应展示。
  const extra = c.id==='etf_huijin' ? `<div class="card extra-detail-card" data-extra="daily">
      <div class="card-header"><h3 style="font-size:12.5px">汇金维度 · 按天流通份额 / 申赎净流入明细</h3><span class="hint" style="margin-left:auto">点击某天展开当日各 ETF 明细</span></div>
      <div class="card-body"><div class="etf-daily-total" id="etfDailyTotal"></div><div class="table-wrap" id="etfDailyTable"><div class="hint">加载中…</div></div></div></div>
    <div class="card extra-detail-card" data-extra="shares">
      <div class="card-header"><h3 style="font-size:12.5px">汇金维度 · 每日总份额（含累计变化）</h3><span class="hint" style="margin-left:auto">柱子=每日份额存量，折线=累计变化，点击柱子展开当日 ETF 明细</span></div>
      <div class="card-body"><div class="chart-box" id="etfSharesCumChart" style="height:300px"></div><div class="etf-daily-total" id="etfSharesTotal"></div><div class="table-wrap" id="etfSharesTable"><div class="hint">加载中…</div></div></div></div>` : '';
  const rankDetail = c.layout==='etf_rank' ? `<div class="etf-daily-detail" data-detail-for="${esc(c.id)}" hidden></div>` : '';
  const subtitle = c.subtitle
    ? `<span class="futures-subtitle" title="${esc(c.subtitle)}">${esc(c.subtitle)}${c.fallback?' · 主力表同合约兜底':''}</span>` : '';
  const breadthKpi = c.layout==='breadth_split'
    ? `<span class="breadth-kpi" data-breadth-kpi="${esc(c.id)}"></span>` : '';
  const breadthRef = (c.layout==='breadth_split' && c.pct_lines)
    ? `<div class="breadth-pct-ref" data-breadth-ref="${esc(c.id)}"></div>` : '';
  const macroKpi = macroKpiHtml(c);
  const pctKpi = (c.id==='trade_turnover'||c.id==='trade_financing_pct') ? tradePctKpiHtml(c) : '';
  const valKpi = c.layout==='valuation_stats' ? valuationKpiHtml(c) : '';
  // 利差图顶部「最新利差」小条（按已选期限展示区间最后有效值，随重绘由 paintBondSpreadLatest 填充）
  const spreadLatest = c.id==='trade_bond_spread'
    ? `<div class="bond-spread-latest" data-bond-spread-latest></div>` : '';
  return `<div class="card ${wide?'wide-card':''}" data-chart-card="${esc(c.id)}" data-pair="${esc(c.pair||'')}"><div class="card-header" style="padding:9px 13px"><h3 style="font-size:12.5px">${esc(c.title)}</h3>${breadthKpi}${macroKpi}${pctKpi}${subtitle}${c.note?`<i class="ti ti-info-circle" style="margin-left:auto;color:#8fa6c4" title="${esc(c.note)}"></i>`:''}</div>
    <div class="card-body" style="padding:6px">${valKpi}${spreadLatest}${breadthRef}<div class="chart-box ${tall?'tall':''} ${c.layout==='etf_overlay'?'overlay':''} ${c.layout==='valuation_stats'?'val-chart':''} ${(c.layout==='trade_market_split'||c.layout==='trade_futures_split')?'tm-tall':''} ${c.layout==='breadth_split'?'breadth-tall':''}"></div>${rankDetail}</div></div>${extra}`;
}

/* 渲染单张 ETF 图（含排名图的柱子点击展开明细）。renderDash 与宽基子维度增量
 * 追加共用，避免两处各写一遍点击绑定逻辑。 */
function paintEtfChart(box, c, renderMonths){
  const card = box.querySelector(`[data-chart-card="${c.id}"]`);
  const target = card?.querySelector('.chart-box');
  if(!target) return;
  const ins = renderEtfChartNode(target, c, renderMonths);
  if(c.layout==='etf_rank' && ins){
    target.style.cursor='pointer';
    target.title = c.dim==='broad'
      ? '点击 ETF 柱子展开每日明细；再次点击柱子或点「收起」关闭'
      : '点击任意 ETF 柱子，展开该 ETF 每日明细';
    ins.off('click');
    ins.on('click', p=>{
      if(p.componentType!=='series'||p.dataIndex==null) return;
      const m=(c.rank_meta||[])[p.dataIndex]; if(!m?.code) return;
      if(c.dim==='broad') etfOpenBroadRankDetail(c,m);
      else etfOpenRankDetail(c,m);
    });
  }
  return ins;
}

/* ===== 图表按需绘制 =====
 * 宽基一屏 14 张图，全部 init+setOption 会产生 13 次长任务、合计 1454ms（实测），
 * 而用户一屏只看得到 2–3 张。这里用 IntersectionObserver 只画视口内（含 250px 预读），
 * 滚动到再画；ECharts 只在首次绘制时建实例，后续 resize 复用。
 * 不用 requestIdleCallback：它会在主线程空闲时才跑，滚动时反而更晚出图。 */
let _chartObserver = null;
function scheduleChartPaint(box, charts, months){
  const list = (charts||[]).filter(Boolean);
  if(!list.length) return;
  const draw = (chart, target) => {
    if(!chart || !target || target.dataset.painted === '1') return;
    target.dataset.painted = '1';
    paintEtfChart(box, chart, months);
  };
  if(!('IntersectionObserver' in window)){
    setTimeout(()=>list.forEach(c=>{
      const t = box.querySelector(`[data-chart-card="${c.id}"] .chart-box`);
      draw(c, t);
    }), 30);
    return;
  }
  if(!_chartObserver){
    _chartObserver = new IntersectionObserver(entries=>{
      entries.forEach(en=>{
        if(!en.isIntersecting) return;
        const target = en.target;
        _chartObserver.unobserve(target);
        const host = target.closest('[data-dash-charts]');
        const id = target.closest('[data-chart-card]')?.dataset.chartCard;
        const chart = (State.DB.etf?.charts||[]).find(c=>c.id===id);
        if(host && chart && target.dataset.painted !== '1'){
          target.dataset.painted = '1';
          paintEtfChart(host, chart, readQuickMonths($('.view.active'), 12));
        }
      });
    }, {rootMargin:'250px 0px'});
  }
  list.forEach(c=>{
    const t = box.querySelector(`[data-chart-card="${c.id}"] .chart-box`);
    if(!t || t.dataset.painted === '1') return;
    _chartObserver.observe(t);
  });
}

function renderDash(){
  const grp = State.curView==='dashval' ? 'valuation'
            : State.curView==='dashmacro_us' ? 'macro_us'
            : State.curView.replace('dash','');
  if(!State.DB[grp]) return;
  const view = $('.view.active'); if(!view) return;
  const box = view.querySelector('[data-dash-charts]'); if(!box) return;
  // 市场速览：固定最新快照（指数表现 + 5 观察角度卡 + 5 组指标表 + 对照附表），非 ECharts 图表
  if(grp==='glance'){
    const g = State.DB.glance?.glance || null;
    box.innerHTML = glanceHtml(g);
    const meta = view.querySelector('[data-dash-meta]');
    if(meta){
      const u = (g && g.updated) || {};
      const dates = Object.values(u).filter(Boolean).sort();
      meta.textContent = dates.length
        ? `固定最新快照 · 5 个观察角度 · 数据日 ${dates[0]} ~ ${dates[dates.length - 1]}`
        : '暂无市场速览数据';
    }
    syncTradeDimTabs(view);
    return;
  }
  // 估值总览：固定近3/5/10年窗口的汇总表格（非图表）；隐藏日期区间工具栏与旧口径说明
  if(grp==='valuation'){
    const vdim = VAL_DIMS.some(x=>x[0]===State.valDim) ? State.valDim : 'overview';
    const ctl = view.querySelector('.ctl-params');
    const valNotes = view.querySelector('[data-val-notes]');
    if(vdim==='overview'){
      if(ctl) ctl.style.display = 'none';
      if(valNotes) valNotes.style.display = 'none';
      box.classList.add('val-overview-mode');
      const ov = State.DB[grp].overview;
      box.innerHTML = valuationOverviewHtml(ov);
      const vmeta = view.querySelector('[data-dash-meta]');
      if(vmeta){
        const u = (ov && ov.updated) || {};
        vmeta.textContent = (u.pe_pb || u.premium)
          ? `数据截至 PE/PB ${u.pe_pb || '—'} · 溢价/股息 ${u.premium || '—'} · 固定窗口 近3/5/10年`
          : '暂无估值总览数据';
      }
      syncValDimTabs(view);
      return;
    }
    if(ctl) ctl.style.display = '';
    if(valNotes) valNotes.style.display = '';
    box.classList.remove('val-overview-mode');
  }
  const months = readQuickMonths(view, 12);
  // 宏观 / ETF / 交易统一用日期框的绝对区间过滤（快捷范围会写入日期框）；融资回报按年度全量展示
  const range = grp==='financing' ? {start:'', end:''} : chartRange(view);
  const hasRange = range && (range.start || range.end);
  let allCharts = State.DB[grp].charts||[];
  // ETF 维度：严格按顶部标签（汇金/黄金/宽基）过滤，图表不得跨维度泄漏
  if(grp==='etf') allCharts = allCharts.filter(c=>c.dim===State.etfDim);
  // 估值顶部指数标签：只显示当前指数 Tab 的图表，并按 Tab 内顺序重编「图N」
  if(grp==='valuation'){
    const dim = VAL_DIMS.some(x=>x[0]===State.valDim) ? State.valDim : 'overview';
    const picked = allCharts.filter(c=>valChartDim(c)===dim || valChartDim(c)==='all');
    if(picked.length || allCharts.some(c=>valChartDim(c))) allCharts = picked;
    allCharts = allCharts.map((c,i)=>({...c,
      title:String(c.title||'').replace(/^图\d+：/, `图${i+1}：`)}));
    // 日期框保留用户/快捷选择的区间，不再被改写成数据首末交易日：
    // 实际覆盖范围由响应 meta.actual 显示在图卡头部说明里。
  }
  // 股指期货双口径：默认当前主力单合约（current），可切滚动主力（rolling）；
  // 两口径同批返回，切换只重渲染本地图表，不重新请求/不丢日期筛选。
  if(grp==='futures'){
    const mode = State.futuresMode==='rolling' ? 'rolling' : 'current';
    const picked = allCharts.filter(c=>(c.mode||'current')===mode);
    if(picked.length) allCharts = picked;
    else allCharts = allCharts.filter(c=>(c.mode||'current')==='current');
  }
  // 债券维度：后端一次给全 10 条收益率序列 + 5 条同期限利差序列，前端按多选只保留勾选的（副本，不污染 DB 原数据）。
  // 利差图（第三张）与顶部期限多选共用：任一国家勾选该期限（如 cn_5y 或 us_5y）即展示对应利差线。
  // 第四张美债 10Y−2Y 利差固定展示，不随期限多选隐藏（series 名未出现在 BOND_TERM_OPTIONS 中 → 保留）。
  if(grp==='bond') allCharts = allCharts.map(c=>{
    if(c.id==='trade_bond_spread'){
      return {...c, series:(c.series||[]).filter(s=>{
        const term = String(s.term||'');
        return !!term && State.bondTerms.some(code=>String(code).endsWith('_'+term));
      })};
    }
    return {...c, series:(c.series||[]).filter(s=>{
      const term = BOND_TERM_OPTIONS.find(t=>t[1]===s.name);
      return !term || State.bondTerms.includes(term[0]);
    })};
  });
  // 基金行业图2：后端一次给全 7 类 × 净值/份额，前端按 fund_type 只保留勾选类型（副本）
  if(grp==='fund') allCharts = allCharts.map(c=> c.id==='amac_fund_class' ? {...c,
    series:(c.series||[]).filter(s=>!s.fund_type || State.fundTypes.includes(s.fund_type))} : c);
  // 估值页的后端响应已按当前区间切好 series 与 stats，前端不再二次 rangeChart/filteredData，
  // 避免图形与 KPI 来自两套筛选；其它看板保持原有前端过滤逻辑。
  const list = (grp==='valuation' || !hasRange)
    ? allCharts
    : allCharts.map(c=>rangeChart(c, range, months));
  // 有绝对区间时不再让渲染函数按 months 二次裁剪；融资回报年度序列始终全量展示
  const renderMonths = (hasRange || grp==='financing' || grp==='valuation') ? null : months;
  const valEmpty = grp==='valuation' &&
    !list.some(c=>(c.series||[]).some(s=>(s.data||[]).length));
  // 用户显式选定时间区间（快捷范围写入/手填日期框）时，债券图横轴默认铺满整个区间，
  // 不再被「近 250 交易日」窗口截断；区间为空时才回落到近一年窗口。
  const explicitRange = !!(range.start || (range.end && range.end !== State.LAST));
  const cardHtml = dashCardHtml;
  // 相邻且同 pair 的两张图包进一个整行两列容器，实现「并作一排」
  let cardsHtml = '', openPair = '';
  list.forEach(c=>{
    const card = cardHtml(c);
    if(c.pair){
      if(openPair !== c.pair){
        if(openPair) cardsHtml += '</div>';
        cardsHtml += '<div class="chart-row-pair">';
        openPair = c.pair;
      }
      cardsHtml += card;
    }else{
      if(openPair){ cardsHtml += '</div>'; openPair=''; }
      cardsHtml += card;
    }
  });
  if(openPair) cardsHtml += '</div>';
  box.innerHTML = valEmpty
    ? '<div class="val-empty" data-val-empty style="padding:42px 12px;text-align:center;color:var(--muted);font-size:13px">该区间无数据，请调整日期范围</div>'
    : cardsHtml;
  // 宏观三个 Tab 顶部「最近两期速览」卡片：按当前区间筛选后的图表序列动态生成
  if(grp==='macro'||grp==='macro_us'||grp==='fund'){
    renderMacroSnap(view.querySelector('[data-macro-snap]'), list, grp);
  }
  const meta = view.querySelector('[data-dash-meta]');
  const dimLabel = ETF_DIMS.find(x=>x[0]===State.etfDim)?.[1]||'';
  const periodLabel = ETF_PERIODS.find(x=>x[0]===State.etfPeriod)?.[1]||'日';
  if(grp==='valuation' && meta){
    const m = State.DB.valuation?.meta || {};
    const a = m.actual || {};
    meta.textContent = a.days
      ? `实际数据 ${a.start} ~ ${a.end} · ${a.days} 个交易日`
      : '所选区间无数据';
  }else if(meta) meta.textContent = grp==='financing'
    ? ''
    : grp==='etf' ? `当前维度：${dimLabel} · 时间维度：${periodLabel} · 已渲染 ${list.length} 图`
    : grp==='bond' ? `已选 ${State.bondTerms.length} 项期限（${bondTermLabel()}）· 中美各 1 图 + 中美利差 1 图 + 美债 10Y−2Y 1 图 · ${list.reduce((n,c)=>n+(c.series?.length||0),0)} 条曲线`
    : grp==='futures' ? `${State.futuresMode==='rolling'?'滚动主力':'当前主力单合约'} · 4 品种 · 每图上下双 grid · 多空单量/净仓位 + 结算价/基准指数/基差 · 已渲染 ${list.length} 图`
    : grp==='breadth' ? `上：指数 / 下：指标 · 5 张图 · 上下双图共横轴 · 已渲染 ${list.length} 图`
    : `已渲染 ${list.length} 图`;
  // ETF 顶部标签的点击由全局事件委托统一处理（见 bindEvents），
  // 避免数据尚未加载、renderDash 尚未执行时点击无效而停留在汇金维度。
  if(grp==='etf'){ syncEtfDimTabs(view); syncEtfPeriodBtns(view); syncEtfFlowCards(view); }
  if(grp==='macro'||grp==='macro_us'||grp==='fund') syncMacroDimTabs(view);
  if(grp==='valuation') syncValDimTabs(view);
  if(grp==='trade'||grp==='futures'||grp==='breadth') syncTradeDimTabs(view);
  if(grp==='futures') syncFuturesModeBtns(view);
  setTimeout(()=>{
    if(valEmpty) return;
    // ETF 一屏图多：交给视口调度；其余维度只有 2–3 张，直接画
    if(grp==='etf'){
      scheduleChartPaint(box, list, renderMonths);
    }else{
      list.forEach((c,idx)=>{
        const card = box.querySelector(`[data-chart-card="${c.id}"]`);
        const target = card?.querySelector('.chart-box');
        if(!target) return;
        let ins;
        if(c.layout==='valuation_stats') ins = renderValuationStatsNode(target,c,renderMonths);
        else if(c.layout==='trade_margin_split') ins = renderMarginSplitNode(target,c,renderMonths);
        else if(c.layout==='trade_market_split') ins = renderTradeMarketSplitNode(target,c,renderMonths);
        else if(c.layout==='trade_futures_split') ins = renderTradeFuturesSplitNode(target,c,renderMonths);
        else if(c.layout==='breadth_split') ins = renderBreadthSplitNode(target,c,renderMonths);
        else ins = renderChartNode(target,c,renderMonths,{fullRange:explicitRange, group:grp});
        if(c.id==='trade_bond_spread') paintBondSpreadLatest(card, c);
      });
    }
    // ETF 明细数据加载（防抖：快速切换/连续筛选时合并为一次，避免请求风暴）。
    // 必须放在上面分支之外：旧写法在 ETF 分支里直接 return，这两块明细的请求根本
    // 发不出去，卡片永远停在「加载中…」（表现为「加载失败 / 无数据」）。
    if(grp==='etf') scheduleEtfDetailLoad();
  },40);
}
function scheduleEtfDetailLoad(){
  clearTimeout(State.etfDetailTimer);
  State.etfDetailTimer = setTimeout(()=>{
    if(State.curView!=='dashetf') return;
    if(byId('etfDailyTable')) etfLoadDailyDetail();
    if(byId('etfSharesTable')) etfLoadSharesDetail();
  }, 180);
}
function renderOverview(){
  // DOM 重建后若已有窗口数据，立即回填卡片（取数由 loadOverviewFlow 独立负责）
  if(State.OV_FLOW_DATA) paintOverviewFlow(State.OV_FLOW_DATA);
  if(State.OV_MW_DATA) paintOverviewMarketWatch(State.OV_MW_DATA);
  const node=byId('ovAssetChart'); if(!node) return;
  const cats=State.OV_SUMMARY?.categories||[], rows=[];
  cats.forEach(c=>(c.subs||[]).forEach(s=>rows.push({
    cat:c.name, key:c.key, name:s.name, value:s.rows,
  })));
  const ins=initChart(node);
  ins.setOption({
    animation:false,
    tooltip:{trigger:'item',formatter:p=>`${esc(p.data.cat)} · ${esc(p.data.name)}<br/>存量 ${fmt(p.value)} 行`},
    grid:{left:162,right:54,top:12,bottom:26},
    xAxis:{type:'value',axisLabel:{fontSize:9,color:'#8a97ac'},splitLine:{lineStyle:{color:'#edf1f7'}}},
    yAxis:{type:'category',data:rows.map(r=>`${r.cat} · ${r.name}`),
           axisLabel:{fontSize:9,color:'#51627e',interval:0}},
    series:[{
      type:'bar', barWidth:12,
      data:rows.map(r=>({value:r.value,cat:r.cat,name:r.name,key:r.key})),
      itemStyle:{color:p=>OV_CAT_COLORS[p.data?.key]||CLR[0],borderRadius:[0,4,4,0]},
      label:{show:true,position:'right',fontSize:9,color:'#51627e',formatter:p=>fmt(p.value)},
    }],
  },{notMerge:true});
}
function toggleOvDailyDetail(date, btn){
  const view=byId('v-ovCollect'); if(!view) return;
  const detail=view.querySelector(`.ov-daily-detail-row[data-ov-detail="${date}"]`);
  if(!detail) return;
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  detail.hidden=false; btn.textContent='收起';
  detail.querySelector('td').innerHTML=ovDailyDetailHtml(date);
}
function fillDerived(){
  const box = $('.view.active [data-derived-body]'); if(!box || box.dataset.filled) return;
  const groups=[
    ['A. 市场成交',[['TOTAL_AMOUNT','全A成交额','亿元','沪+深成交额'],['CONCENTRATION5','成交集中度(前5%)','%','个股成交额前5%占比'],['MARGIN_RATIO','平均维持担保比例','%','两融账户直取'],['MARGIN_FINANCING_RATIO','融资保证金比例','%','政策阶梯常量']]],
    ['B. 两融核心',[['MARGIN_BALANCE','两融余额','亿元','融资+融券'],['FINANCING_TO_FLOAT_MV','融资余额占流通市值比','%','融资÷流通市值'],['FINANCING_BUY_PCT','融资买入额占比','%','融资买入÷全A成交'],['TURNOVER_RATE','自由流通换手率','%','全A成交额÷(沪+深自由流通市值)'],['ACTIVE_INVESTORS','参与交易投资者数','万名','直取（人→万名）']]],
    ['C. 国债收益率',[['CN_BOND_1Y','中国国债收益率1年','%','中债国债曲线直取'],['CN_BOND_5Y','中国国债收益率5年','%','中债国债曲线直取'],['CN_BOND_10Y','中国国债收益率10年','%','中债国债曲线直取'],['CN_BOND_30Y','中国国债收益率30年','%','中债国债曲线直取'],['US_BOND_1Y','美国国债收益率1年','%','直取（2023-01 起）'],['US_BOND_5Y','美国国债收益率5年','%','直取'],['US_BOND_10Y','美国国债收益率10年','%','直取'],['US_BOND_30Y','美国国债收益率30年','%','直取']]],
    ['D. 市场宽度',[['UP_COUNT','上涨家数','家','快照涨跌幅>0'],['DOWN_COUNT','下跌家数','家','快照涨跌幅<0']]],
  ];
  box.innerHTML = groups.map(([title,items])=>`<div class="ind-group"><h4>${title}</h4>${items.map(x=>`<div class="ind-item"><span class="code">${x[0]}</span><span class="nm">${x[1]}</span><span class="mini_tag">${x[2]}</span><span class="formula">${x[3]}</span></div>`).join('')}</div>`).join('');
  box.dataset.filled='1';
}
function fillStatic(){
  fillDerived();
}

/* ==========================================================================
 * 通用交互工具
 * ========================================================================== */
function activeView(){ return $('.view.active'); }
function readQuickMonths(view, def=12){
  const b = view?.querySelector('.seg-btn.active[data-months]');
  return b ? Number(b.dataset.months) : def;
}
function applyQuickRange(btn){
  const view = activeView(); if(!view) return;
  const months = Number(btn.dataset.months||12);
  $$('.seg-btn[data-months]',view).forEach(x=>x.classList.toggle('active',x===btn));
  // 快捷区间以当前看板已加载数据的实际末日为基准（而非系统交易日历 State.LAST），
  // 与后端「最新数据日往前滚动 N 个自然月」同口径；无日频数据时回落到 State.LAST
  const group = DASH_GROUP_BY_VIEW[State.curView];
  const span = group ? dataSpanFromCharts(State.DB[group]?.charts || [], true) : null;
  // 估值响应带全历史可用末日（不受当前自定义区间截断影响），优先作为快捷区间终点
  const availEnd = group==='valuation' ? (State.DB.valuation?.meta?.available?.end || '') : '';
  const hi = availEnd || span?.end || State.LAST;
  const lo = shiftMonthDate(hi, months>=999 ? -240 : -months);
  // 看板视图：data-range-start/end，直接重绘
  const s = view.querySelector('[data-range-start]'), e = view.querySelector('[data-range-end]');
  if(s && e){
    s.value = lo; e.value = hi;
    const hint = view.querySelector('[data-range-hint]');
    if(hint) hint.textContent = `已回显 ${lo} ~ ${hi}（快捷范围）`;
    // 看板与 ETF 计算都需要按新范围重新请求后端，否则只能拿到默认近一年数据
    if(State.curView.startsWith('dash')) loadDashboard();
    if(State.curView==='etfcalc') loadEtfCalc();
    toast(`已切换范围：${btn.textContent.trim()}`, 'info');
    return;
  }
  // 预览视图：data-filter-start/end，写入状态并真实重载
  const fs = view.querySelector('[data-filter-start]'), fe = view.querySelector('[data-filter-end]');
  const bar = view.querySelector('[data-preview-filter]');
  if(fs && fe && bar){
    fs.value = lo; fe.value = hi;
    const kind = bar.dataset.kind||State.curView.replace('prev-','');
    const st = State.PREVIEW_STATE[kind]; if(!st) return;
    st.start = lo; st.end = hi; st.page = 1;
    loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety})
      .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); });
    toast(`已切换范围：${btn.textContent.trim()}（${lo} ~ ${hi}）`, 'info');
    return;
  }
  toast(`已切换范围：${btn.textContent.trim()}`, 'info');
}
function setPagerActive(btn){
  const bar = btn.closest('[data-pager]'); if(!bar) return;
  const [scope,kind] = String(bar.dataset.scope||'').split(':');
  const st = scope==='mon' ? State.MONITOR_STATE[kind] : scope==='prev' ? State.PREVIEW_STATE[kind] : scope==='calc' ? State.ETF_CALC_TABLES[kind] : scope==='cfg' ? State.ETF_CFG_STATE : null;
  if(!st && scope!=='timing') return;
  const act = btn.dataset.act;
  const pages = scope==='timing' ? (Number(State.TIMING_DATA.pages)||1) : scope==='mon'
    ? Math.max(1,Math.ceil(monitorFilteredRows(kind).length/(Number(st.size)||25)))
    : (Number(st.pages)||1);
  let page = Number(st.page)||1;
  if(act==='page-go') page = Number(btn.dataset.p)||1;
  else if(act==='page-first') page = 1;
  else if(act==='page-last') page = pages;
  else if(act==='page-prev') page = Math.max(1,page-1);
  else if(act==='page-next') page = Math.min(pages,page+1);
  if(scope==='timing') timingGo(page);
  else if(scope==='mon') monitorGo(kind,page);
  else if(scope==='calc'){ st.page=page; renderEtfCalcTable(kind); }
  else if(scope==='cfg') etfCfgGo(page);
  else previewGo(kind,page);
}
function handleTableAction(act, btn){
  const view = activeView(); if(!view) return;
  const row = btn.closest('tr');
  if(act==='monitor-expand'){
    let next=row?.nextElementSibling;
    if(next?.hasAttribute('data-monitor-detail') && !next.hidden){
      next.hidden=true; btn.textContent='▸'; return;
    }
    const runId=btn.dataset.runId||'';
    if(!next?.hasAttribute('data-monitor-detail')){
      next=document.createElement('tr');
      next.className='etf-day-detail-row';
      next.setAttribute('data-monitor-detail',runId);
      next.innerHTML=`<td colspan="${row?.children.length||10}"></td>`;
      row?.after(next);
    }
    const details=(State.MONITOR_RAW.detail||[]).filter(d=>String(d['运行ID']||'')===runId);
    const cols=['运行时间','接口名称','类别','状态','数据行数','失败原因','耗时(秒)'];
    const head=`<div class="etf-day-detail-title">运行 ${esc(runId)} · 接口调用明细（${details.length} 条）</div>`+
      `<table class="etf-day-detail-table"><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>`;
    const body=details.map(d=>'<tr>'+cols.map(c=>{
      const v=d[c]==null?'':String(d[c]);
      if(c==='状态') return `<td><span class="tag ${v==='success'?'success':'failed'}">${v==='success'?'成功':'失败'}</span></td>`;
      return `<td>${v?esc(v):'—'}</td>`;
    }).join('')+'</tr>').join('');
    const td=next?.querySelector('td');
    if(td){ td.innerHTML=details.length?head+body+'</tbody></table>':`<div class="hint">运行 ${esc(runId)} 无接口调用明细</div>`; next.hidden=false; btn.textContent='▾'; }
    return;
  }
  if(act==='retry-one'){
    const cells = row?.querySelectorAll('td');
    const taskId = btn.dataset.taskId || cells?.[0]?.textContent?.trim()||'';
    if(!taskId){ toast('缺少任务ID','warn'); return; }
    btn.textContent='重跑中…'; btn.disabled=true;
    submitJob('/api/retry/task', {task_id:taskId}, `重跑任务 ${taskId}`).then(()=>{
      btn.textContent='再次重跑'; btn.disabled=false;
    });
    return;
  }
  if(act==='etf-share-detail'){
    const next = row?.nextElementSibling;
    if(next?.classList.contains('log-detail')){ next.remove(); btn.textContent='展开 ▸'; return; }
    const tr=document.createElement('tr'); tr.className='log-detail';
    tr.innerHTML=`<td colspan="4"><div class="log-detail" style="margin:0">汇金 ETF 每日份额明细读取自 etf_observation；点击看板「汇金维度」图可展开每日明细。</div></td>`;
    row?.after(tr); btn.textContent='收起 ▾'; return;
  }
  if(act==='download'){
    const link = row?.querySelector('a[href]') || btn.closest('td')?.querySelector('a[href]');
    if(link){ window.location.href = link.href; } else toast('该文件无下载链接','warn');
    return;
  }
}

/* ==========================================================================
 * 动作分派
 * ========================================================================== */
/* ---------------- 融资回报：新增 / 编辑年度行弹窗（写入 00_数据导入模板 长表） ---------------- */
function openFinancingRowModal(mode, year){
  const st = State.PREVIEW_STATE.financing; if(!st) return;
  const cols = (st.columns||[]).filter(c=>c.kind==='base');
  if(!cols.length){ toast('数据尚未加载完成，请稍候重试','warn'); return; }
  const row = mode==='edit' ? (st.rows||[]).find(r=>r.year===year) : null;
  if(mode==='edit' && !row){ toast('未找到该年度数据，请刷新后重试','warn'); return; }
  const tableLabel = (st.tables||[]).find(t=>t.id===st.table)?.label || '';
  const modalTitle = mode==='add' ? '新增年度行' : `编辑 ${year} 年度行`;
  const fields = cols.map(col=>{
    const raw = row?.values ? row.values[col.key] : null;
    const val = (raw===null || raw===undefined) ? '' : String(raw);
    const hint = col.unit==='%' ? '数值（0–100，不带 %）' : (col.unit ? `单位：${col.unit}` : '');
    return `<div class="fin-field"><label>${esc(col.label)}</label>
      <input class="prec-input" data-fin-col="${esc(col.key)}" data-fin-unit="${esc(col.unit||'')}" value="${esc(val)}" placeholder="${col.unit==='%'?'如 90.8':'请输入数值'}" autocomplete="off">
      <span class="fin-field-hint">${esc(hint)}</span></div>`;
  }).join('');
  const calcNote = (st.columns||[]).some(c=>c.kind==='calc')
    ? '<div class="fin-form-note">融资规模 / 回报规模为自动计算列，由源指标自动求和，无需填写。</div>' : '';
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box fin-modal-box" data-fin-mode="${esc(mode)}" data-fin-year="${esc(year||'')}" data-fin-table="${esc(st.table||'')}">
    <div class="modal-head"><i class="ti ti-table" style="color:var(--blue)"></i>${esc(modalTitle)} <span class="fin-modal-tag">${esc(tableLabel)}</span></div>
    <div class="modal-body">
      <div class="fin-form-grid">
        <div class="fin-field"><label>年份</label><input class="prec-input" id="fin-row-year" value="${esc(year||'')}" placeholder="如 2027 或 2027*" ${mode==='edit'?'disabled':''} autocomplete="off"><span class="fin-field-hint">${mode==='edit'?'年份不可修改':'4 位年份，初步值可带 *'}</span></div>
        ${fields}
      </div>
      ${calcNote}
      <div class="fin-form-err" data-fin-form-err></div>
    </div>
    <div class="modal-foot">
      <span class="fin-modal-tip">${mode==='add'?'保存后该年度同步出现在所有表格中，未填指标显示 —':'修改会同步到其他表同一指标'}</span>
      <button class="btn btn-sm" data-act="financing-row-cancel">取消</button>
      <button class="btn btn-primary btn-sm" data-act="financing-row-save">保存</button>
    </div>
  </div></div>`;
  if(mode==='add') setTimeout(()=>{ const el=byId('fin-row-year'); if(el) el.focus(); }, 30);
}
function saveFinancingRowModal(){
  const box = byId('modalRoot')?.querySelector('.fin-modal-box'); if(!box) return;
  const mode = box.dataset.finMode || 'add';
  const table = box.dataset.finTable || '';
  const st = State.PREVIEW_STATE.financing; if(!st) return;
  const errEl = box.querySelector('[data-fin-form-err]');
  const inputs = [...box.querySelectorAll('.prec-input')];
  inputs.forEach(el=>el.classList.remove('invalid'));
  if(errEl) errEl.textContent = '';
  const fail = (msg, el) => { if(el) el.classList.add('invalid'); if(errEl) errEl.textContent = msg; return false; };
  let year = '';
  const yearEl = box.querySelector('#fin-row-year');
  if(mode==='add'){
    year = (yearEl?.value||'').trim();
    if(!/^\d{4}\*?$/.test(year)) return fail('年份格式应为 4 位年份（可带 *，如 2027 或 2027*）', yearEl);
    if((st.years||[]).includes(year)) return fail(`年度 ${year} 已存在，请直接编辑该行`, yearEl);
  } else {
    year = box.dataset.finYear || '';
  }
  const values = {};
  let hasValue = false;
  for(const el of box.querySelectorAll('[data-fin-col]')){
    const key = el.dataset.finCol || '';
    const unit = el.dataset.finUnit || '';
    const label = el.closest('.fin-field')?.querySelector('label')?.textContent || key;
    const raw = (el.value||'').trim();
    if(raw === ''){ values[key] = null; continue; }
    const num = Number(raw);
    if(!isFinite(num)) return fail(`「${label}」请输入数字`, el);
    if(unit === '%' && (num < 0 || num > 100)) return fail(`「${label}」百分比应在 0–100 之间`, el);
    values[key] = num; hasValue = true;
  }
  if(mode==='add' && !hasValue) return fail('至少填写一个指标数值', null);
  const saveBtn = box.querySelector('[data-act="financing-row-save"]');
  if(saveBtn) saveBtn.disabled = true;
  const payload = {table, year, values};
  const req = mode==='add'
    ? postJSON('/api/data/financing/rows', payload)
    : api('/api/data/financing/rows', {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  req.then(()=>{
    closeModal();
    if(mode==='add'){ st.startYear=''; st.endYear=''; st.page=1; }
    toast(mode==='add' ? `已新增 ${year} 年度行（5 张表同步）` : `已保存 ${year} 年度行修改（关联指标已同步）`, 'ok');
    return loadPreview('financing',{table:st.table, page:st.page, page_size:st.size,
      start_year:st.startYear, end_year:st.endYear})
      .then(()=>rerenderView(State.curView));
  }).catch(err=>{
    if(saveBtn) saveBtn.disabled = false;
    if(errEl) errEl.textContent = err.message || String(err);
    toast('保存失败：'+err.message,'err');
  });
  return false;
}

function handleAction(act, btn, e){
  const view = activeView();
  switch(act){
    case 'sidebar-toggle': { toggleSidebarCollapsed(); break; }
    /* 债券看板 · 期限多选 */
    case 'bond-term-toggle': {
      const menu = btn.closest('[data-bond-picker]')?.querySelector('[data-bond-menu]');
      if(menu){
        menu.hidden = !menu.hidden;
        btn.setAttribute('aria-expanded', String(!menu.hidden));
      }
      break;
    }
    case 'bond-term-reset': {
      State.bondTerms = [...BOND_DEFAULT_TERMS];
      saveBondTerms();
      syncBondTermUi();
      renderDash();
      break;
    }
    /* 基金行业 · 基金类型多选 */
    case 'fund-type-toggle': {
      const menu = btn.closest('[data-fund-picker]')?.querySelector('[data-fund-menu]');
      if(menu){
        menu.hidden = !menu.hidden;
        btn.setAttribute('aria-expanded', String(!menu.hidden));
      }
      break;
    }
    case 'fund-type-reset': {
      State.fundTypes = [...FUND_DEFAULT_TYPES];
      saveFundTypes();
      syncFundTypeUi();
      renderDash();
      break;
    }
    /* 采集控制台 */
    case 'collect-full': {
      const row = btn.closest('.ctl-row');
      const dates = row?.querySelectorAll('input[type="date"]');
      const start = dates?.[0]?.value||'', end = dates?.[1]?.value||'';
      submitJob('/api/collect', {macro_only:false,etf_only:false,index_only:false,start,end}, '全量采集');
      break;
    }
    case 'collect-prec': {
      const row = btn.closest('.ctl-row');
      const cat = row?.querySelector('[data-act="prec-cat"]')?.value || 'macro';
      const code = row?.querySelector('[data-prec-code]')?.value || '';
      let codes = code ? [code] : [];
      let label = `精确采集(${cat}${code?'·'+code:'·全部'})`;
      if(cat==='macro' && code==='AMAC_FUND_GROUP'){
        // 聚合项「公募基金行业」展开为全部 AMAC 指标代码，避免后端收到展示用占位符
        codes = (State.CATALOG.macro||[]).filter(x=>x.category==='公募基金行业').map(x=>x.code);
        if(!codes.length){ toast('未加载到公募基金指标目录，请刷新页面重试','warn'); break; }
        label = `精确采集(宏观·公募基金行业·${codes.length}项)`;
      }
      const start = row?.querySelector('[data-prec-start]')?.value||'';
      const end = row?.querySelector('[data-prec-end]')?.value||'';
      const payload = {category:cat,codes,start,end};
      if(cat==='trade' && code==='risk_premium'){
        const panel = precRowPanel(row);
        const picked = precSelectedCodes(panel);
        if(panel && !picked.length){ toast('请至少勾选 1 项权益溢价/指数估值指标','warn'); break; }
        if(picked.length){ payload.series_codes = picked; label = `精确采集(交易·权益溢价与指数估值·${picked.length}项)`; }
      }
      submitJob('/api/collect/interface', payload, label);
      break;
    }
    case 'prec-one': {
      const panel = btn.closest('[data-prec-series-panel]');
      const row = panel?.previousElementSibling;
      const code = btn.dataset.code || '';
      if(!code || !row) break;
      panel.querySelectorAll('[data-prec-series]').forEach(x=>{ x.checked = (x.value===code); });
      syncPrecSeriesPanel(row);
      const start = row?.querySelector('[data-prec-start]')?.value||'';
      const end = row?.querySelector('[data-prec-end]')?.value||'';
      const meta = PREMIUM_PICK_SERIES.find(x=>x.code===code);
      submitJob('/api/collect/interface', {category:'trade',codes:['risk_premium'],series_codes:[code],start,end},
        `精确采集(交易·${meta?.name||code}单采)`);
      break;
    }
    case 'date-default': {
      const row = btn.closest('.ctl-row');
      const dates = row?.querySelectorAll('input[type="date"]');
      if(dates?.length===2){ dates[0].value=State.LAST; dates[1].value=State.LAST; }
      toast('日期已恢复为默认交易日','info'); break;
    }
    case 'import': {
      const f = view?.querySelector('[data-import-file]');
      if(!f?.files?.length){ toast('请先选择文件','warn'); break; }
      const form = new FormData();
      Array.from(f.files).forEach(x=>form.append('files', x));
      setBusy(true,'文件导入'); appendLog(`[导入] 上传 ${f.files.length} 个文件`, 'INFO');
      api('/api/import/etf', {method:'POST', body:form}).then(res=>{
        setBusy(false);
        const errs = res.errors||[];
        if(errs.length){
          appendLog(`[导入] 完成：成功 ${(res.imported||[]).length} / 失败 ${errs.length}`,'WARN');
          errs.forEach(e=>appendLog(`[导入] 拒绝 ${e.file||'未知文件'}：${e.error||''}`,'ERR'));
          toast(`导入完成，${errs.length} 个文件被拒绝：${errs[0].error||''}`,'warn');
        } else {
          appendLog(`[导入] 完成：${res.total_rows||0} 行全部成功`,'OK');
          toast('文件导入完成','ok');
        }
        loadStatus();
      }).catch(err=>{ setBusy(false); appendLog(`[导入] 失败：${err.message}`,'ERR'); toast('导入失败：'+err.message,'err'); });
      break;
    }
    case 'retry-all': modal('批量重跑失败','将重跑最近一次失败批次的全部接口。此操作不可撤销。',()=>{
      submitJob('/api/retry', {}, '批量重跑失败');
    },'确认重跑'); break;
    case 'log-bottom': { const w=byId('logBodyWrap'); if(w) w.scrollTop=w.scrollHeight; break; }
    case 'log-toggle': {
      const p = byId('logBodyWrap')?.closest('.log-panel');
      if(p){ p.classList.toggle('collapsed'); btn.textContent = p.classList.contains('collapsed')?'收起':'展开'; }
      break;
    }
    /* 配置 */
    /* 交易参数配置：新增弹窗填写，删除后统一保存 */
    case 'trade-add': { openTradeAddModal(); break; }
    case 'trade-src-remove': {
      const code = btn?.dataset?.code||'';
      if(!code) break;
      State.TRADE_CFG.sources = (State.TRADE_CFG.sources||[]).filter(x=>x!==code);
      rerenderView('tradecfg');
      toast(`已移除交易源：${code}（保存配置后生效）`,'info');
      break;
    }
    case 'save-trade-config': {
      saveTradeConfigUI({
        sources: State.TRADE_CFG.sources||[],
        start_date: '',
        end_date: '',
      });
      break;
    }
    case 'save-config': {
      if(State.curView==='etfcfg') { saveEtfConfigUI(view); }
      else if(State.curView==='idxcfg') { saveIndexConfigUI(view); }
      else if(State.curView==='maccfg') { saveMacroConfigUI(view); }
      else toast('配置已保存','ok');
      break;
    }
    case 'save-sched': {
      const en = $('#dpSchedEnabled')?.checked ?? true;
      const tm = $('#dpSchedTime')?.value || State.S.scheduler?.time || '08:30';
      const rt = $('#dpSchedRunType')?.value || 'full';
      const lb = Number($('#dpSchedLookback')?.value ?? 2);
      const pl = $('#dpSchedPipeline')?.value || 'collect_process';
      const cu = Number($('#dpSchedCatchUp')?.value ?? 30);
      const rep = Number($('#dpSchedRepeat')?.value ?? 0);
      const payload = {enabled:en, time:tm, run_type:rt, catch_up_minutes:cu, repeat_minutes:rep, macro_lookback_months:lb};
      if(pl==='custom'){
        const flow = currentSchedFlow();
        if(!flow.length){ toast('自定义编排至少勾选 1 个步骤','err'); break; }
        payload.flow = flow;
      } else {
        payload.pipeline = pl;
      }
      postJSON('/api/scheduler', payload)
        .then(()=>{
          State.SCHED_UI = {pipeline:null, stages:null};   // 保存成功，回落服务端配置
          toast('调度配置已保存','ok');
          Promise.all([loadStatus(),loadScheduleWindows()]).then(()=>rerenderView('tasksched'));
        })
        .catch(err=>toast('保存失败：'+err.message,'err'));
      break;
    }
    case 'sched-pipeline': {
      // 切到「自定义编排」时才展开步骤勾选框；切回预设则折叠，避免误以为预设也能改
      State.SCHED_UI.pipeline = btn.value;
      if(btn.value==='custom' && !State.SCHED_UI.stages){
        // 首次进入自定义：以当前生效编排为起点，用户只改需要改的
        State.SCHED_UI.stages = (State.S.scheduler?.flow||[]).map(f=>f.stage);
      }
      const row = byId('dpSchedFlowRow');
      if(row) row.style.display = (btn.value==='custom') ? 'flex' : 'none';
      break;
    }
    case 'sched-step': {
      State.SCHED_UI.pipeline = 'custom';
      State.SCHED_UI.stages = $$('[data-sched-stage]').filter(x=>x.checked).map(x=>x.dataset.schedStage);
      const el = byId('dpSchedFlowRow');
      if(el) el.style.display = 'flex';
      const sel = $('#dpSchedPipeline'); if(sel) sel.value = 'custom';
      break;
    }
    case 'sched-run-now': {
      // 「立即触发一次」= 按当前编排跑一个编排任务，与定时触发走同一执行体
      const pl = $('#dpSchedPipeline')?.value || State.S.scheduler?.pipeline || 'collect_process';
      const rt = $('#dpSchedRunType')?.value || 'full';
      const params = {pipeline:pl, run_type:rt};
      if(pl==='custom'){
        const flow = currentSchedFlow();
        if(!flow.length){ toast('自定义编排至少勾选 1 个步骤','err'); break; }
        params.steps = flow;
      }
      postJSON('/api/tasks', {kind:'orchestration', params:params})
        .then(r=>{ toast('编排任务已提交：'+(r.task_id||''),'ok'); loadTasks(); })
        .catch(e=>toast('提交失败：'+e.message,'err'));
      break;
    }
    case 'schedtask-add': { openSchedTaskModal(null); break; }
    case 'schedtask-edit': {
      const t = (State.SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(t) openSchedTaskModal(t);
      break;
    }
    case 'schedtask-toggle': {
      const t = (State.SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(!t) break;
      api('/api/scheduled-tasks/'+encodeURIComponent(t.id),{method:'PUT',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:!t.enabled})})
        .then(()=>{ toast(t.enabled?'任务已停用':'任务已启用','ok');
          loadScheduledTasks().then(()=>rerenderView('tasksched')); })
        .catch(e=>toast('操作失败：'+e.message,'err'));
      break;
    }
    case 'schedtask-run': {
      postJSON('/api/scheduled-tasks/'+encodeURIComponent(btn.dataset.id)+'/run',{})
        .then(r=>{ toast('任务已提交：'+(r.task_id||''),'ok'); loadTasks(); })
        .catch(e=>toast('提交失败：'+e.message,'err'));
      break;
    }
    case 'schedtask-del': {
      const t = (State.SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(!t) break;
      modal('删除定时任务', `确认删除定时任务 <code>${esc(t.name)}</code>？仅删除定时器配置，不影响已采集数据与执行留痕，删除后不可恢复。`, ()=>{
        api('/api/scheduled-tasks/'+encodeURIComponent(t.id),{method:'DELETE'})
          .then(()=>{ toast('任务已删除','ok'); closeModal();
            loadScheduledTasks().then(()=>rerenderView('tasksched')); })
          .catch(e=>toast('删除失败：'+e.message,'err'));
      }, '删除');
      break;
    }
    case 'etf-add': { openEtfAddModal(); break; }
    case 'idx-add': { openIndexAddModal(); break; }
    case 'macro-add': { openMacroAddModal(); break; }
    case 'macro-remove': {
      const row = btn.closest('tr');
      const code = row?.querySelectorAll('td')[1]?.textContent?.trim();
      State.MACRO_INDS = (State.MACRO_INDS||[]).filter(r=>String(r[0]).trim()!==code);
      row?.remove(); toast('已从配置表删除宏观指标','info'); break;
    }
    case 'etf-tag-edit': {
      const code = btn?.dataset?.code;
      const idx = (State.ETF_CFG.items||[]).findIndex(x=>x.code===code);
      openEtfTagEditor(idx>=0?idx:Number(btn?.dataset?.i||0));
      break;
    }
    case 'etfcfg-filter': case 'etfcfg-reset': {
      if(act==='etfcfg-reset'){
        State.ETF_CFG_STATE.keyword=''; State.ETF_CFG_STATE.tag=''; State.ETF_CFG_STATE.page=1;
        const kwEl=view?.querySelector('[data-etfcfg-kw]'); if(kwEl) kwEl.value='';
        const tagEl=view?.querySelector('[data-etfcfg-tag]'); if(tagEl) tagEl.value='';
      } else {
        State.ETF_CFG_STATE.keyword=view?.querySelector('[data-etfcfg-kw]')?.value?.trim()||'';
        State.ETF_CFG_STATE.tag=view?.querySelector('[data-etfcfg-tag]')?.value||'';
        State.ETF_CFG_STATE.page=1;
      }
      renderEtfCfgTable();
      break;
    }
    case 'idx-row-remove': case 'etf-row-remove': {
      const isIdx=act==='idx-row-remove';
      const cfg=isIdx?State.INDEX_CFG:State.ETF_CFG;
      const row=btn.closest('tr');
      let code = btn?.dataset?.code;
      if(!code && btn.dataset.i!=null && cfg.items[Number(btn.dataset.i)]) code = cfg.items[Number(btn.dataset.i)].code;
      if(!code) code = row?.querySelector('td')?.textContent?.trim();
      cfg.items=cfg.items.filter(x=>x.code!==code);
      (isIdx?saveIndexConfigUI:saveEtfConfigUI)(view, true).then(()=>{
        if(act==='etf-row-remove') rerenderView('etfcfg');
        else if(isIdx) rerenderView('idxcfg');
        toast(`已删除标的 ${code}`,'ok');
      });
      break;
    }
    /* 预览 */
    case 'trade-tab': {
      // 日交易表名标签：切表只换 code 重取，不重建视图（保留滚动位置与筛选条件）
      const table = btn.dataset.table || 'exchange';
      const st = State.PREVIEW_STATE.trade; if(!st) break;
      st.code = table; st.page = 1; st.variety = ''; // 切表重置品种筛选（默认全部）
      document.querySelectorAll('[data-trade-tabs] .em-tab')
        .forEach(b=>b.classList.toggle('active', b.dataset.table===table));
      // 表头筛选条随表变化：仅股指期货表显示「品种」下拉
      const barHost = view?.querySelector('[data-preview-filter]');
      if(barHost) barHost.outerHTML = filterBar('trade');
      loadPreview('trade',{page:1,page_size:st.size,code:table,start:st.start,end:st.end,order:st.order,variety:''})
        .then(()=>{ renderPreviewTable('trade'); renderPreviewPager('trade'); });
      break;
    }
    case 'mktcap-filter': {
      const st = State.PREVIEW_STATE.mktcap; if(!st) break;
      const card = btn.closest('[data-trade-mktcap-card]');
      st.start = card?.querySelector('[data-mktcap-start]')?.value || '';
      st.end = card?.querySelector('[data-mktcap-end]')?.value || '';
      st.size = Number(card?.querySelector('[data-mktcap-size]')?.value) || st.size || 25;
      st.page = 1;
      loadPreview('mktcap',{page:1,page_size:st.size,start:st.start,end:st.end,order:st.order||'desc'})
        .then(()=>{ renderPreviewTable('mktcap'); renderPreviewPager('mktcap'); toast('筛选条件已应用','ok'); });
      break;
    }
    case 'mktcap-reset': {
      const st = State.PREVIEW_STATE.mktcap; if(!st) break;
      Object.assign(st,{page:1,start:'',end:'',order:'desc'});
      const card = btn.closest('[data-trade-mktcap-card]');
      if(card){
        const sEl=card.querySelector('[data-mktcap-start]'), eEl=card.querySelector('[data-mktcap-end]');
        if(sEl) sEl.value=''; if(eEl) eEl.value='';
        const szEl=card.querySelector('[data-mktcap-size]'); if(szEl) szEl.value=String(st.size||25);
      }
      loadPreview('mktcap',{page:1,page_size:st.size||25,start:'',end:'',order:'desc'})
        .then(()=>{ renderPreviewTable('mktcap'); renderPreviewPager('mktcap'); toast('已重置A股总市值筛选','info'); });
      break;
    }
    case 'financing-import': {
      const f = view?.querySelector('[data-financing-file]');
      if(!f?.files?.length){ toast('请先选择融资回报模板文件（.xlsx）','warn'); break; }
      const form = new FormData();
      form.append('file', f.files[0]);
      const btnEl = btn;
      if(btnEl) btnEl.disabled = true;
      setBusy(true,'融资回报导入'); appendLog(`[导入] 融资回报模板 ${f.files[0].name}`,'INFO');
      api('/api/import/financing',{method:'POST', body:form}).then(res=>{
        setBusy(false); if(btnEl) btnEl.disabled = false;
        appendLog(`[导入] 融资回报完成：新增 ${res.inserted} / 覆盖 ${res.updated} / 跳过合计 ${res.skipped_total}`,'OK');
        toast(`融资回报导入完成：新增 ${res.inserted} 行，覆盖 ${res.updated} 行，跳过合计 ${res.skipped_total} 行`,'ok');
        const fst = State.PREVIEW_STATE.financing;
        if(fst){
          fst.startYear=''; fst.endYear=''; fst.page=1; fst.table=fst.table||'market_total';
          loadPreview('financing',{table:fst.table, page:1, page_size:fst.size||25});
        }
      }).catch(err=>{
        setBusy(false); if(btnEl) btnEl.disabled = false;
        appendLog(`[导入] 融资回报失败：${err.message}`,'ERR');
        toast('导入失败：'+err.message,'err');
      });
      break;
    }
    /* 融资回报：页签切换 / 年份筛选重置 / 行增删改 */
    case 'financing-tab': {
      const st = State.PREVIEW_STATE.financing; if(!st) break;
      const table = btn.dataset.table || 'market_total';
      if(table === st.table) break;
      st.table = table; st.page = 1;
      loadPreview('financing',{table, page:1, page_size:st.size,
        start_year:st.startYear, end_year:st.endYear})
        .then(()=>rerenderView(State.curView));
      break;
    }
    case 'financing-reset': {
      const st = State.PREVIEW_STATE.financing; if(!st) break;
      st.startYear = ''; st.endYear = ''; st.page = 1;
      loadPreview('financing',{table:st.table, page:1, page_size:st.size})
        .then(()=>rerenderView(State.curView));
      toast('已重置年份区间','info');
      break;
    }
    case 'financing-add': openFinancingRowModal('add'); break;
    case 'financing-edit': openFinancingRowModal('edit', btn.dataset.year||''); break;
    case 'financing-row-cancel': closeModal(); break;
    case 'financing-row-save': saveFinancingRowModal(); break;
    case 'financing-delete': {
      const st = State.PREVIEW_STATE.financing; if(!st) break;
      const year = btn.dataset.year || '';
      const table = st.table;
      if(!year) break;
      const tabLabel = (st.tables||[]).find(t=>t.id===table)?.label || table;
      const wholeYear = table==='market_total';
      const msg = wholeYear
        ? `确认删除 <b>${esc(year)}</b> 整年数据？<br>市场总量汇总该年度全部指标，删除后 00_数据导入模板 中该年度全部指标一并移除，5 张表同步消失；此操作不可撤销。`
        : `确认删除 <b>${esc(year)}</b> 在「${esc(tabLabel)}」的数据？<br>仅移除本表展示的指标，其它表（如 IPO、定增、分红等）的数据不受影响；此操作不可撤销。`;
      modal('删除年度行', msg, ()=>{
        delJSON('/api/data/financing/rows', {table, year}).then(()=>{
          toast(wholeYear ? `已删除 ${year} 整年数据（5 张表同步）`
            : `已删除 ${year}「${tabLabel}」数据（其它表不受影响）`,'ok');
          if(st.startYear===year || st.endYear===year){ st.startYear=''; st.endYear=''; }
          st.page = 1;
          return loadPreview('financing',{table, page:1, page_size:st.size,
            start_year:st.startYear, end_year:st.endYear})
            .then(()=>rerenderView(State.curView));
        }).catch(e=>toast('删除失败：'+e.message,'err'));
      }, '确认删除');
      break;
    }
    case 'filter': {
      const bar=view?.querySelector('[data-preview-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('prev-','');
      const st=State.PREVIEW_STATE[kind]; if(!st) break;
      if(kind==='financing'){
        st.year = bar.querySelector('[data-filter-year]')?.value||'';
        st.category = bar.querySelector('[data-filter-category]')?.value||'';
        st.keyword = (bar.querySelector('[data-filter-keyword]')?.value||'').trim();
        st.size = Number(bar.querySelector('[data-filter-size]')?.value)||st.size;
        st.page = 1;
        loadPreview('financing',{page:1,page_size:st.size,year:st.year,category:st.category,keyword:st.keyword,order:st.order}).then(()=>{
          rerenderView(State.curView); toast('筛选条件已应用','ok');
        });
        break;
      }
      // 日交易没有代码输入框（表名由标签条切换），沿用当前表，别让「筛选」把表切回默认
      const codeEl=bar.querySelector('[data-filter-code]');
      st.code = codeEl ? (codeEl.value||'').trim() : (st.code||'exchange');
      st.variety = bar.querySelector('[data-filter-variety]')?.value||'';
      st.start=bar.querySelector('[data-filter-start]')?.value||'';
      st.end=bar.querySelector('[data-filter-end]')?.value||'';
      st.size=Number(bar.querySelector('[data-filter-size]')?.value)||st.size;
      st.page=1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety}).then(()=>{
        rerenderView(State.curView); toast('筛选条件已应用','ok');
      });
      break;
    }
    case 'filter-reset': {
      const bar=view?.querySelector('[data-preview-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('prev-','');
      const st=State.PREVIEW_STATE[kind]; if(!st) break;
      if(kind==='financing'){
        Object.assign(st,{page:1,year:'',category:'',keyword:'',order:'asc'});
        loadPreview('financing',{page:1,page_size:st.size,year:'',category:'',keyword:'',order:'asc'}).then(()=>{
          rerenderView(State.curView); toast('已重置融资回报筛选','info');
        });
        break;
      }
      if(kind==='tradepct'){
        // 交易计算页的权益溢价百分位：默认展示全部逐日历史，而不是只取最新交易日
        Object.assign(st,{page:1,code:'premium_percentile',variety:'',start:'',end:'',order:'desc'});
        loadPreview(kind,{page:1,page_size:st.size,code:'premium_percentile',start:'',end:'',order:'desc',variety:''}).then(()=>{
          rerenderView(State.curView); toast('已恢复全历史','info');
        });
        break;
      }
      Object.assign(st,{page:1,code:kind==='trade'?'exchange':'',variety:'',start:State.LAST,end:State.LAST});
      st.order='desc';
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:State.LAST,end:State.LAST,order:st.order,variety:''}).then(()=>{
        rerenderView(State.curView); toast('已恢复默认区间','info');
      });
      break;
    }
    case 'sort-date': {
      const kind = btn.dataset.kind || State.curView.replace('prev-','');
      const st = State.PREVIEW_STATE[kind]; if(!st) break;
      st.order = st.order==='asc' ? 'desc' : 'asc';
      st.page = 1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety})
        .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); toast(`日期已切换为${st.order==='asc'?'升序':'降序'}`,'info'); });
      break;
    }
    /* 接口监控筛选 */
    case 'monitor-filter': {
      const bar=view?.querySelector('[data-monitor-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('mon-','');
      const st=State.MONITOR_STATE[kind]; if(!st) break;
      st.keyword=bar.querySelector('[data-mon-keyword]')?.value?.trim()||'';
      st.category=bar.querySelector('[data-mon-category]')?.value||'';
      st.subcode=bar.querySelector('[data-mon-subcode]')?.value||'';
      st.status=bar.querySelector('[data-mon-status]')?.value||'';
      st.start=bar.querySelector('[data-mon-start]')?.value||'';
      st.end=bar.querySelector('[data-mon-end]')?.value||'';
      st.size=Number(bar.querySelector('[data-mon-size]')?.value)||st.size;
      st.page=1;
      renderMonitorTable(kind); renderMonitorPager(kind);
      toast('筛选条件已应用','ok');
      break;
    }
    case 'monitor-reset': {
      const bar=view?.querySelector('[data-monitor-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('mon-','');
      const st=State.MONITOR_STATE[kind]; if(!st) break;
      Object.assign(st,{page:1,keyword:'',run_type:'',category:'',subcode:'',start:State.WEEK_START,end:State.LAST});
      st.status='';
      rerenderView(State.curView); toast('已重置筛选（最近一周）','info');
      break;
    }
    case 'timing-filter': {
      const bar=view?.querySelector('[data-timing-filter]'); if(!bar) break;
      State.TIMING_STATE.keyword=bar.querySelector('[data-tm-keyword]')?.value?.trim()||'';
      State.TIMING_STATE.cache_status=bar.querySelector('[data-tm-cache]')?.value||'';
      State.TIMING_STATE.start=bar.querySelector('[data-tm-start]')?.value||'';
      State.TIMING_STATE.end=bar.querySelector('[data-tm-end]')?.value||'';
      State.TIMING_STATE.size=Number(bar.querySelector('[data-tm-size]')?.value)||25;
      State.TIMING_STATE.page=1;
      State.TIMING_SELECTED.clear();
      loadApiTiming().then(()=>{ renderTimingTable(); });
      toast('筛选条件已应用','ok');
      break;
    }
    case 'timing-reset': {
      Object.assign(State.TIMING_STATE,{page:1,size:25,keyword:'',cache_status:'',start:'',end:''});
      State.TIMING_SELECTED.clear();
      rerenderView(State.curView);
      loadApiTiming().then(()=>{ renderTimingTable(); });
      toast('已重置筛选','info');
      break;
    }
    case 'timing-delete': {
      deleteSelectedTiming();
      break;
    }
    case 'export': {
      const urls={macro:'/api/export/macro',etf:'/api/export/etf',index:'/api/export/index',full:'/api/export/full',monitor:'/api/export/monitor',apitiming:'/api/export/api-timing',derived:'/api/derived/export',etfcalc:'/api/export/etf'};
      const url=urls[btn.dataset.k];
      if(!url){ toast('未知导出类型','warn'); break; }
      toast('导出任务已提交，请稍后在输出文件查看','ok');
      let req;
      if(url.includes('derived/export')) req = api(url);
      else if(btn.dataset.k==='apitiming'){
        const qs=new URLSearchParams();
        const s=State.TIMING_STATE.start||TIMING_DEFAULT_START;
        if(s) qs.set('start',s);
        if(State.TIMING_STATE.end) qs.set('end',State.TIMING_STATE.end);
        req = postJSON(url+(qs.toString()?'?'+qs.toString():''), {});
      } else req = postJSON(url, {});
      req.then(()=>{ pollLiveOnce(); }).catch(err=>toast('导出失败：'+err.message,'err'));
      break;
    }
    case 'page-go': case 'page-first': case 'page-last': case 'page-prev': case 'page-next': setPagerActive(btn); break;
    /* 清理 */
    case 'clean-cat': {
      $$('[data-clean-cat] .seg-btn',view).forEach(x=>x.classList.toggle('active',x===btn));
      const sel=view?.querySelector('[data-clean-code]');
      const items = State.CATALOG[btn.dataset.cat]||[];
      if(sel) sel.innerHTML='<option value="">全部（该类别整体）</option>'+items.slice(0,80).map(x=>`<option value="${esc(x.code)}">${esc(x.name)}（${esc(x.code)}）</option>`).join('');
      break;
    }
    case 'clean-preview': {
      const p = cleanPayloadFrom(view);
      const r=view?.querySelector('[data-clean-result]');
      postJSON('/api/clean/preview', p).then(res=>{
        if(r) r.innerHTML=`预览结果：<b>将删除 ${res.matched} 行</b>（该类别当前共 ${res.total} 行）。此操作不可撤销。`;
        toast('已计算影响范围','warn');
      }).catch(err=>{ if(r) r.textContent='预览失败：'+err.message; });
      break;
    }
    case 'clean-exec': {
      const p = cleanPayloadFrom(view);
      postJSON('/api/clean/preview', p).then(pre=>{
        if(!pre.matched){ toast('无匹配数据，无需清理','info'); return; }
        modal('执行数据清理',`确认删除 ${pre.matched} 行数据？此操作不可撤销，且不影响配置、监控与导出记录。`,()=>{
          postJSON('/api/clean', {...p, confirm:true}).then(res=>{
            const r=activeView()?.querySelector('[data-clean-result]');
            if(r) r.innerHTML=`清理完成：<b>已删除 ${res.deleted} 行</b>，剩余 ${res.after} 行。`;
            toast(`数据清理完成 · 已删除 ${res.deleted} 行`,'ok');
            loadAllBase();
          }).catch(err=>toast('清理失败：'+err.message,'err'));
        },'确认清理');
      });
      break;
    }
    case 'clean-reset': {
      const r=view?.querySelector('[data-clean-result]');
      if(r) r.innerHTML='预览结果：<span class="hint">将删除 0 行（请先预览影响）。宏观指标计算表不在清理范围内。</span>';
      $$('input[type="date"]',view).forEach(x=>x.value=''); break;
    }
    /* 监控 */
    case 'monitor-clean-toggle': {
      const box=view?.querySelector('[data-monitor-clean]');
      if(box){ box.style.display = box.style.display==='none'?'block':'none'; toast(box.style.display==='none'?'已关闭清理面板':'已展开清理面板','info'); }
      break;
    }
    case 'mc-preview': {
      const p = monitorCleanPayload(view);
      const r=view?.querySelector('[data-mc-result]');
      postJSON('/api/monitor/clean/preview', p).then(res=>{
        if(r) r.innerHTML=`预览 <b>${res.matched}</b> 条接口监控记录将被删除（共 ${res.total||fmt(State.S.today_calls)} 条）。`;
        toast('已计算监控清理影响','warn');
      }).catch(err=>{ if(r) r.textContent='预览失败：'+err.message; });
      break;
    }
    case 'mc-exec': {
      const p = monitorCleanPayload(view);
      postJSON('/api/monitor/clean/preview', p).then(pre=>{
        modal('清理接口监控',`确认按当前口径删除 ${pre.matched} 条监控记录？`,()=>{
          postJSON('/api/monitor/clean', {...p, confirm:true}).then(res=>{
            const r=activeView()?.querySelector('[data-mc-result]');
            if(r) r.innerHTML=`已删除 <b>${res.deleted||pre.matched}</b> 条接口监控记录。`;
            toast('监控记录清理完成','ok'); loadAllBase();
          }).catch(err=>toast('清理失败：'+err.message,'err'));
        },'确认清理');
      });
      break;
    }
    case 'mc-reset': {
      const r=view?.querySelector('[data-mc-result]'); if(r){ r.className='clean-result'; r.textContent='—'; }
      break;
    }
    case 'range': applyQuickRange(btn); break;
    case 'dash-refresh': State.ETF_FLOW_CACHE.clear(); loadDashboard(true).then(()=>toast('图表已刷新','ok')); break;
    /* 宏观指标 / 交易计算 */
    case 'derived-month-step': case 'derived-month-now': {
      const inp = view?.querySelector('[data-derived-view-month]');
      let m = (inp?.value || State.DERIVED_MONTH || PREV_MONTH).slice(0,7);
      if(act==='derived-month-now') m = CURRENT_MONTH;
      else {
        const step = Number(btn.dataset.step||0);
        m = shiftMonth(m+'-01', step).slice(0,7);
      }
      if(inp) inp.value = m;
      State.DERIVED_MONTH = m;
      loadDerived(m);
      break;
    }
    case 'recalc-all': {
      // 全量重算可能耗时较久，异步提交后在任务中心跟踪进度
      submitJob('/api/derived/recompute', {month:'', code:'', async:true}, '宏观指标全量重算'); break;
    }
    /* 任务中心 */
    case 'task-refresh': loadTasks().then(()=>toast('任务列表已刷新','ok')); break;
    case 'task-filter': {
      State.TASK_STATE.filter = btn.dataset.filter || 'all';
      State.TASK_STATE.page = 1;   // 换筛选条件回到第一页，否则可能停在越界页
      loadTasks(); break;
    }
    case 'task-page': {
      const p = Number(btn.dataset.page||1);
      if(!Number.isFinite(p) || p<1 || p>State.TASK_STATE.pages) break;
      State.TASK_STATE.page = p; loadTasks(); break;
    }
    case 'task-pagesize': {
      State.TASK_STATE.pageSize = Number(btn.value||20);
      State.TASK_STATE.page = 1; loadTasks(); break;
    }
    case 'task-detail': openTaskDetail(btn.dataset.id); break;
    case 'task-cancel': {
      postJSON('/api/tasks/'+encodeURIComponent(btn.dataset.id)+'/cancel', {})
        .then(r=>{ toast(r.reason||'已请求取消','ok'); loadTasks(); })
        .catch(e=>toast('取消失败：'+e.message,'err'));
      break;
    }
    case 'task-force-stop': {
      const id = btn.dataset.id;
      // 详情弹窗打开时停掉 2s 自动刷新，避免把确认弹窗刷掉；确认后如需再打开详情
      const reopen = State.TASK_DETAIL_ID === id;
      stopTaskDetailTimer();
      modal('强制停止任务', `确认强制停止任务 <code>${esc(id)}</code>？<br>将立即把任务置为已取消并释放任务队列，后续排队任务可继续执行；已写入的数据不会回滚，正在阻塞的外部请求可能稍后才结束。`, ()=>{
        postJSON('/api/tasks/'+encodeURIComponent(id)+'/force-stop', {})
          .then(r=>{
            toast(r.reason||'已强制停止','ok'); loadTasks();
            if(reopen) openTaskDetail(id);
          })
          .catch(e=>toast('强制停止失败：'+e.message,'err'));
      }, '强制停止');
      break;
    }
    case 'exchange-cooldown-recover': {
      const market = btn.dataset.market || 'all';
      const label = market==='szse' ? '深交所' : (market==='sse' ? '上交所' : '交易所');
      const auto = market === 'szse';
      modal(auto ? '立即恢复采集' : '手动恢复采集',
        auto
          ? `确认提前解除${esc(label)}的采集失败冷却？<br>解除后下次采集（定时或手动）会重新请求${esc(label)}；<b>不会自动重跑本次失败任务</b>。若网络仍不可达，会再次失败并重新进入冷却。`
          : `确认解除${esc(label)}的采集失败冷却？<br>解除后下次采集（定时或手动）会重新请求${esc(label)}；若网络仍不可达，会再次失败并重新进入冷却。`,
        ()=>{
        postJSON('/api/tasks/exchange-cooldown/recover', {market})
          .then(r=>{ toast(r.reason||'已手动恢复','ok'); loadTasks(); })
          .catch(e=>toast('恢复失败：'+e.message,'err'));
      }, auto ? '立即恢复' : '手动恢复');
      break;
    }
    case 'task-retry': {
      const mode = btn.dataset.mode === 'resume' ? 'resume' : 'restart';
      postJSON('/api/tasks/'+encodeURIComponent(btn.dataset.id)+'/retry?mode='+mode, {})
        .then(r=>{
          if(mode==='resume'){
            const at = Number(r.resume_from ?? 0) + 1;
            toast(`已从第 ${at} 步续跑：${r.task_id||''}`,'ok');
          } else {
            toast('已重头重跑：'+(r.task_id||''),'ok');
          }
          loadTasks();
        })
        .catch(e=>toast((mode==='resume'?'续跑失败：':'重跑失败：')+e.message,'err'));
      break;
    }
    case 'task-delete': {
      if(btn.disabled) return;   // 最近一周任务置灰，后端也会兜底拒绝
      const id = btn.dataset.id;
      modal('删除任务记录', `确认删除任务 <code>${esc(id)}</code>？仅删除执行留痕，不改动任何采集原数据，删除后不可恢复。当天定时调度记录被删后，重启时冷却依据消失，可能重复触发一次。`, ()=>{
        postJSON('/api/tasks/'+encodeURIComponent(id)+'/delete', {})
          .then(()=>{ toast('任务记录已删除','ok'); loadTasks(); })
          .catch(e=>toast('删除失败：'+e.message,'err'));
      }, '删除');
      break;
    }
    case 'recalc-month': case 'recalc-code': {
      const m = view?.querySelector('[data-derived-recalc-month]')?.value||State.DERIVED_MONTH;
      const code = view?.querySelector('select')?.value||'';
      submitJob('/api/derived/recompute', {month:act==='recalc-month'?m:'', code:act==='recalc-code'?code:''}, act==='recalc-month'?'宏观指标按月重算':'宏观指标按指标重算');
      break;
    }
    case 'etfcalc-refresh': loadEtfCalc().then(()=>toast('ETF 计算已按当前日期范围刷新','ok')); break;
    case 'etfcalc-export': downloadEtfCalcCsv(); break;
    case 'trade-recalc-all': submitJob('/api/trade/recompute', {full:true, async:true}, '交易指标全量重算'); break;
    case 'trade-recalc-date': {
      const d = view?.querySelector('[data-trade-recalc-date]')?.value||State.LAST;
      submitJob('/api/trade/recompute', {trade_date:d, async:true}, `交易指标重算(${d})`); break;
    }
    /* 表格内操作 */
    case 'row-expand': case 'monitor-expand': case 'retry-one': case 'etf-share-detail': case 'download': handleTableAction(act,btn); break;
    /* 权限管理 */
    case 'auth-login': showLoginModal(); break;
    case 'auth-login-submit': submitLogin(); break;
    case 'auth-change-password': showChangePasswordModal(); break;
    case 'auth-change-password-submit': submitChangePassword(); break;
    case 'auth-logout':
      api('/api/auth/logout',{method:'POST'}).catch(()=>{}).finally(()=>location.reload());
      break;
    case 'user-add': showUserModal(); break;
    case 'user-edit': {
      const uid = Number(btn.dataset.id||0);
      showUserModal(State.AUTH_USERS.find(u=>u.id===uid));
      break;
    }
    case 'user-save': saveUser(btn); break;
    case 'user-reset': showResetModal(btn.dataset.id); break;
    case 'user-reset-save': resetUserPassword(btn); break;
    case 'user-delete': {
      const uid = Number(btn.dataset.id||0);
      const u = State.AUTH_USERS.find(x=>x.id===uid);
      modal('删除用户', `确定删除用户「${esc(u?.username||'')}」吗？此操作不可恢复。`, async ()=>{
        try{ await api('/api/users/'+uid,{method:'DELETE'}); toast('用户已删除','ok'); loadUsers(); }
        catch(e){ toast('删除失败：'+e.message,'err'); }
      }, '删除');
      break;
    }
    /* 弹窗 */
    case 'modal-cancel': closeModal(); break;
    case 'modal-ok': { const cb=byId('modalRoot')._onOk; closeModal(); if(cb) cb(); break; }
    default: toast(`操作已触发：${act}`,'info');
  }
}
;

/* ===== 12-breadth.js ===== */
/* ===== 12-breadth.js · 日交易看板「市场宽度与出清度」Tab 图表渲染 =====
 * 5 张图均为上下双图（上：指数叠加 / 下：宽度或出清指标）：
 *   图1/图2：20/60/120日新高、新低家数 + 上证指数（区间 90/50 分位线 + 当前分位）
 *   图3：5/20/60日均线以上比例 + 上证指数（50% 分界虚线）
 *   图4：5/20/60日均线以上家数（分组柱状）+ 上证指数
 *   图5：沪深300回撤超50%占比 + 沪深300 收盘（20% 阈值虚线）
 * 上下两图共用横轴，底部滑块 / 滚轮缩放，纵轴自适应且下方留白。
 * 注：项目精简版 ECharts 不渲染 markPoint / scatter，指数极值改用 graphic 叠加。
 */
const BREADTH_COLORS = ['#5b9bff', '#f5b85c', '#35c98b'];
const BREADTH_INDEX_COLOR = '#ffe066';
const BREADTH_FG_COLOR = '#22d3ee';
/* 恐贪指数情绪五档（官方阈值与配色；后端 chart.fear_greed.moods 提供时优先） */
const BREADTH_MOODS = [
  {lo:0, hi:10, label:'极度恐惧', color:'#00b070', band:'rgba(0,176,112,.08)'},
  {lo:10, hi:30, label:'恐惧', color:'#5fb87a', band:'rgba(95,184,122,.07)'},
  {lo:30, hi:70, label:'中立', color:'#f4c430', band:'rgba(244,196,48,.05)'},
  {lo:70, hi:90, label:'贪婪', color:'#f97316', band:'rgba(249,115,22,.07)'},
  {lo:90, hi:100, label:'极度贪婪', color:'#ef4444', band:'rgba(239,68,68,.09)'},
];
function breadthMoodOf(v, moods){
  const n = breadthNum(v);
  if(n == null) return null;
  const list = (Array.isArray(moods) && moods.length) ? moods : BREADTH_MOODS;
  return list.find(m=>n >= m.lo && n < m.hi) || list[list.length - 1];
}
/* 按数值或档位名称取情绪档位元数据（预览表沿用同一套阈值与配色） */
function breadthMoodMeta(v, moods){
  const list = (Array.isArray(moods) && moods.length) ? moods : BREADTH_MOODS;
  if(typeof v === 'string' && v.trim() !== '' && !Number.isFinite(Number(v))){
    return list.find(m=>m.label === v.trim()) || null;
  }
  return breadthMoodOf(v, moods);
}
function breadthMoodBadgeHtml(label, moods){
  const text = esc(String(label == null || label === '' ? '—' : label));
  const m = breadthMoodMeta(label, moods);
  if(!m) return text;
  return `<span class="mood-pill" style="color:${m.color};background:${m.color}22;border:1px solid ${m.color}66">${text}</span>`;
}

function breadthNum(v){
  if(v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}
function breadthIntText(v){
  const n = breadthNum(v);
  return n == null ? '—' : Math.round(n).toLocaleString('zh-CN');
}
function breadthValText(v, unit, dp){
  const n = breadthNum(v);
  if(n == null) return '—';
  if(unit === '%') return n.toFixed(dp == null ? 2 : dp) + '%';
  if(dp === 0 || (dp == null && Number.isInteger(n))) return Math.round(n).toLocaleString('zh-CN');
  return n.toFixed(dp == null ? 2 : dp);
}
function breadthIndexText(v){
  const n = breadthNum(v);
  return n == null ? '—' : n.toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
}
function breadthSeriesOf(chart){
  return ((chart && chart.series) || []).filter(s=>s && !s.aux);
}
function breadthShortName(s){
  return s.short || (String(s.name || '').match(/^\d+日/) || [s.name || ''])[0];
}

/* 区间分位统计（与生产口径一致）：
 * 样本 = 所选区间全部有效交易日；50/90 分位线性插值；
 * 当前分位 = 中位秩 (低于数 + 0.5×等于数) ÷ 样本数 × 100。 */
function breadthQuantile(sorted, q){
  const n = sorted.length;
  if(!n) return null;
  const pos = (n - 1) * q;
  const lo = Math.floor(pos), hi = Math.ceil(pos);
  if(lo === hi) return sorted[lo];
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}
function breadthRangeStats(vals){
  const arr = [];
  let cur = null;
  (vals || []).forEach(raw=>{
    const n = breadthNum(raw);
    if(n == null) return;
    arr.push(n);
    cur = n;
  });
  const n = arr.length;
  if(!n || cur == null) return null;
  const sorted = arr.slice().sort((a, b)=>a - b);
  let lt = 0, eq = 0;
  for(let i = 0; i < n; i++){
    if(sorted[i] < cur) lt++;
    else if(sorted[i] === cur) eq++;
    else break;
  }
  return {n, cur, p50:breadthQuantile(sorted, 0.5), p90:breadthQuantile(sorted, 0.9),
          pct:(lt + 0.5 * eq) / n * 100};
}

/* 纵轴自适应：非 0 起点，下限下方留 12% 波幅空白，下限<0 截到 0，边界对齐整齐步长 */
function breadthNiceStep(span, split){
  const raw = Math.max(span / split, 1e-9);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / mag;
  const f = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return f * mag;
}
function breadthPadAxis(floorZero){
  return {min:v=>{
    const lo = Number(v.min), hi = Number(v.max);
    if(!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
    const span = Math.max(hi - lo, Math.abs(hi) * 0.02, 1e-6);
    let padLo = lo - span * 0.12;
    if(floorZero && lo >= 0) padLo = Math.max(0, padLo);
    const step = breadthNiceStep((hi + span * 0.06) - padLo, 5);
    let mn = Math.floor(padLo / step) * step;
    if(floorZero && lo >= 0) mn = Math.max(0, mn);
    return +mn.toFixed(6);
  }};
}

function breadthKpiHtml(chart, cats, visible, idxVals, seriesData, statsMap, auxMap, fgInfo){
  const lastIdx = cats.length - 1;
  const lastDate = cats[lastIdx];
  let idxLatest = null;
  for(let i = idxVals.length - 1; i >= 0; i--){
    if(breadthNum(idxVals[i]) != null){ idxLatest = idxVals[i]; break; }
  }
  let html = `<span class="bk-date">${esc(lastDate)}</span>`;
  if(idxLatest != null){
    html += `<span class="bk-item"><i style="background:${BREADTH_INDEX_COLOR}"></i>${esc(chart.index_name || '指数')} `
      + `<b>${breadthIndexText(idxLatest)}</b> 点</span><span class="bk-sep">|</span>`;
  }
  if(fgInfo){
    let fgLatest = null;
    for(let i = fgInfo.vals.length - 1; i >= 0; i--){
      if(breadthNum(fgInfo.vals[i]) != null){ fgLatest = fgInfo.vals[i]; break; }
    }
    if(fgLatest != null){
      const mood = breadthMoodOf(fgLatest, fgInfo.moods);
      html += `<span class="bk-item"><i style="background:${BREADTH_FG_COLOR}"></i>恐贪指数 `
        + `<b>${Number(fgLatest).toFixed(2)}</b></span>`;
      if(mood){
        html += `<span class="bk-mood" style="color:${mood.color};background:${mood.band};border:1px solid ${mood.color}66" `
          + `title="恐贪指数 0–100：越低越恐惧、越高越贪婪，50 为中立">${esc(mood.label)}</span>`;
      }
      html += `<span class="bk-sep">|</span>`;
    }
  }
  visible.forEach((s, si)=>{
    const m = seriesData[si];
    let val = null;
    if(m && m.has(lastDate)) val = m.get(lastDate);
    else if(m){ // 末点缺失时向前找最近有效值
      for(let i = cats.length - 1; i >= 0; i--){ if(m.has(cats[i])){ val = m.get(cats[i]); break; } }
    }
    const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
    let extra = '';
    if(chart.id === 'breadth_hs300_dd50' && auxMap){
      const cntMap = auxMap['dd50_count'], validMap = auxMap['valid_count'];
      const cnt = cntMap ? cntMap.get(lastDate) : null;
      const valid = validMap ? validMap.get(lastDate) : null;
      if(breadthNum(cnt) != null && breadthNum(valid) != null){
        extra = `<span class="bk-extra">（${breadthIntText(cnt)} / ${breadthIntText(valid)} 只）</span>`;
      }
    }
    let pct = '';
    if(chart.pct_lines && statsMap && statsMap[si]){
      pct = `<span class="bk-pct" title="最新值在所选时间区间内的百分位（中位秩口径）">分位 ${statsMap[si].pct.toFixed(1)}%</span>`;
    }
    html += `<span class="bk-item"><i style="background:${color}"></i>${esc(s.name)} `
      + `<b>${breadthValText(val, chart.unit, chart.dp)}</b>${extra}${pct}</span>`;
  });
  return html;
}

function breadthRefHtml(chart, visible, statsMap){
  if(!chart.pct_lines || !statsMap) return '';
  const items = visible.map((s, si)=>{
    const st = statsMap[si];
    if(!st) return '';
    const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
    const short = breadthShortName(s);
    return `<span class="bp-ref-item" title="${esc(s.name)}：区间样本 ${st.n} 个交易日">`
      + `<i class="bp-dot" style="background:${color}"></i><span class="bp-nm">${esc(short)}</span>`
      + `<span class="bp-sw"><i class="bp-line d90" style="color:${color}"></i>P90 <b>${breadthIntText(st.p90)}</b></span>`
      + `<span class="bp-sw"><i class="bp-line d50" style="color:${color}"></i>P50 <b>${breadthIntText(st.p50)}</b></span>`
      + `</span>`;
  }).join('');
  return `<span class="bp-ref-title">区间分位参考（虚线=90分位 · 点线=50分位）</span>${items}`;
}

/* 指数极值标注（graphic 叠加）：标记当前可视区间最高点 / 最低点 */
function breadthVisibleRange(ins, n){
  const dzs = ins.getOption().dataZoom || [];
  const z = dzs.find(x=>x.type === 'slider') || dzs[0] || {};
  const s = Number.isFinite(Number(z.start)) ? Number(z.start) : 0;
  const e = Number.isFinite(Number(z.end)) ? Number(z.end) : 100;
  const i0 = Math.max(0, Math.floor((n - 1) * s / 100));
  const i1 = Math.min(n - 1, Math.ceil((n - 1) * e / 100));
  return [i0, Math.max(i0, i1)];
}
function drawBreadthOverlay(ins){
  const st = ins.__breadthState;
  if(!ins || !st || !st.cats || !st.cats.length) return;
  const w = ins.getWidth(), h = ins.getHeight();
  if(!(w > 0) || !(h > 0)) return;
  const cats = st.cats, vals = st.idxVals;
  const [i0, i1] = breadthVisibleRange(ins, cats.length);
  let maxI = -1, minI = -1, maxV = -Infinity, minV = Infinity;
  for(let i = i0; i <= i1; i++){
    const v = breadthNum(vals[i]);
    if(v == null) continue;
    if(v > maxV){ maxV = v; maxI = i; }
    if(v < minV){ minV = v; minI = i; }
  }
  const plotBottom = 44 + 0.32 * h + 10; // 上网格底边（top=44, height=32%）
  const items = [];
  const pushItem = (idx, isMax)=>{
    if(idx < 0) return;
    const val = vals[idx];
    const p = ins.convertToPixel({xAxisIndex:0, yAxisIndex:0}, [cats[idx], val]);
    if(!Array.isArray(p) || !p.every(Number.isFinite)) return;
    const px = p[0], py = p[1];
    if(px < 52 || px > w - 20 || py < 40 || py > plotBottom) return;
    items.push({isMax, px, py,
      text:`${isMax ? '最高' : '最低'} ${breadthIndexText(val)} · ${String(cats[idx]).slice(5)}`});
  };
  if(maxI >= 0){
    pushItem(maxI, true);
    if(minI !== maxI) pushItem(minI, false);
  }
  const placed = [], graphics = [];
  items.forEach(it=>{
    const tw = it.text.length * 6.6 + 12, th = 16;
    let x = Math.min(Math.max(it.px - tw / 2, 68), w - tw - 6);
    let y = it.isMax ? it.py - th - 9 : it.py + 9;
    if(y < 26) y = it.py + 9;
    if(y + th > plotBottom) y = it.py - th - 9;
    for(let k = 0; k < 6; k++){
      const hit = placed.some(r=>!(x + tw + 4 < r.x || r.x + r.tw + 4 < x
        || y + th + 2 < r.y || r.y + r.th + 2 < y));
      if(!hit) break;
      y += (it.isMax ? -1 : 1) * 18;
    }
    placed.push({x, y, tw, th});
    graphics.push(
      {type:'circle', shape:{cx:it.px, cy:it.py, r:4},
       style:{fill:BREADTH_INDEX_COLOR, stroke:'#0d1d33', lineWidth:1.5}, silent:true, z:100},
      {type:'text', style:{
        text:it.text, x, y, fill:BREADTH_INDEX_COLOR, fontSize:9.5, fontWeight:600,
        backgroundColor:'rgba(13,29,51,.92)', borderColor:'rgba(255,224,102,.5)', borderWidth:1,
        borderRadius:4, padding:[2,5]}, silent:true, z:101}
    );
  });
  ins.setOption({graphic: graphics}, {replaceMerge:['graphic']});
}

function renderBreadthSplitNode(node, chart, months){
  if(!node) return null;
  const visible = breadthSeriesOf(chart);
  const card = node.closest('[data-chart-card]');
  const kpiEl = card ? card.querySelector('[data-breadth-kpi]') : null;
  const refEl = card ? card.querySelector('[data-breadth-ref]') : null;

  // 横轴日期：取可见序列日期并集；若未走日期框区间（months 传入）再按近 N 个月裁剪
  let cats = [];
  const seen = new Set();
  const fg = (chart.fear_greed && typeof chart.fear_greed === 'object') ? chart.fear_greed : null;
  const fgData = fg && Array.isArray(fg.data) ? fg.data : [];
  const fgMoods = fg && Array.isArray(fg.moods) && fg.moods.length ? fg.moods : BREADTH_MOODS;
  visible.forEach(s=>(s.data || []).forEach(p=>{
    if(Array.isArray(p) && p[0] != null){
      const d = String(p[0]);
      if(!seen.has(d)){ seen.add(d); cats.push(d); }
    }
  }));
  // 图1 叠加恐贪指数：其日期并入横轴（与新高/指数按日期并集对齐，缺值不插值）
  fgData.forEach(p=>{
    if(Array.isArray(p) && p[0] != null){
      const d = String(p[0]);
      if(!seen.has(d)){ seen.add(d); cats.push(d); }
    }
  });
  // 指数日线日期并入横轴：图1 上证指数直接取指数日线，可比新高/恐贪覆盖更长区间
  (chart.index_data || []).forEach(p=>{
    if(Array.isArray(p) && p[0] != null){
      const d = String(p[0]);
      if(!seen.has(d)){ seen.add(d); cats.push(d); }
    }
  });
  cats.sort();
  if(months && months < 999 && cats.length){
    const end = new Date(cats[cats.length - 1] || State.LAST);
    if(!isNaN(end.getTime())){
      const st = new Date(end); st.setMonth(st.getMonth() - months);
      const lo = st.toISOString().slice(0, 10);
      cats = cats.filter(d=>d >= lo);
    }
  }
  if(!cats.length){
    const old = (typeof echarts !== 'undefined') ? echarts.getInstanceByDom(node) : null;
    if(old) old.dispose();
    node.innerHTML = '<div class="hint" style="height:100%;display:flex;align-items:center;justify-content:center;font-size:12px">该区间暂无数据，请调整日期范围</div>';
    if(kpiEl) kpiEl.innerHTML = '<span class="bk-date">所选区间暂无数据</span>';
    if(refEl) refEl.innerHTML = '';
    return null;
  }
  const catSet = new Set(cats);
  const idxMap = new Map();
  (chart.index_data || []).forEach(p=>{ if(Array.isArray(p) && p[0] != null) idxMap.set(String(p[0]), p[1]); });
  const idxVals = cats.map(d=>idxMap.has(d) ? idxMap.get(d) : null);

  const seriesData = {};
  const statsMap = {};
  visible.forEach((s, si)=>{
    const m = new Map();
    (s.data || []).forEach(p=>{
      if(Array.isArray(p) && p[0] != null && catSet.has(String(p[0]))) m.set(String(p[0]), p[1]);
    });
    seriesData[si] = m;
    if(chart.pct_lines) statsMap[si] = breadthRangeStats(cats.map(d=>m.has(d) ? m.get(d) : null));
  });
  const auxMap = {};
  ((chart.series || []).filter(s=>s && s.aux)).forEach(s=>{
    const m = new Map();
    (s.data || []).forEach(p=>{ if(Array.isArray(p) && p[0] != null) m.set(String(p[0]), p[1]); });
    auxMap[s.key || s.name] = m;
  });
  const hasFg = !!(fg && fgData.length);
  const fgMap = new Map();
  if(hasFg) fgData.forEach(p=>{ if(Array.isArray(p) && p[0] != null) fgMap.set(String(p[0]), p[1]); });
  const fgVals = hasFg ? cats.map(d=>fgMap.has(d) ? fgMap.get(d) : null) : [];
  const fgInfo = hasFg ? {vals:fgVals, moods:fgMoods} : null;

  if(kpiEl){
    kpiEl.innerHTML = breadthKpiHtml(chart, cats, visible, idxVals, seriesData, statsMap, auxMap, fgInfo);
    kpiEl.style.display = '';
  }
  if(refEl){
    refEl.innerHTML = breadthRefHtml(chart, visible, statsMap);
    refEl.style.display = chart.pct_lines ? '' : 'none';
  }

  const ins = initChart(node);
  const axisStyle = {fontSize:9.5, color:'#9fb3d1'};
  const gridLine = {color:'#223852'};
  const isBar = !!chart.bar;
  const thresholdSeries = (chart.mark_lines || []).map((l, i)=>({
    id:'brthr_' + i, name:'__brthr_' + i, type:'line', xAxisIndex:1, yAxisIndex:1,
    data:cats.map(()=> (breadthNum(l.y) || 0) * 1.08), showSymbol:false, silent:true,
    animation:false, lineStyle:{opacity:0}, itemStyle:{opacity:0},
    emphasis:{disabled:true}, tooltip:{show:false}, legendHoverLink:false, z:-5,
  }));

  const indSeries = visible.map((s, si)=>{
    const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
    const vals = cats.map(d=> seriesData[si].has(d) ? seriesData[si].get(d) : null);
    let out;
    if(isBar){
      out = {id:'brm_' + (s.key || si), name:s.name, type:'bar', xAxisIndex:1, yAxisIndex:1,
        data:vals, barMaxWidth:7, barGap:'25%', itemStyle:{color, opacity:.92}, z:3};
    }else{
      out = {id:'brm_' + (s.key || si), name:s.name, type:'line', xAxisIndex:1, yAxisIndex:1,
        data:vals, smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
        lineStyle:{width:1.9, color}, itemStyle:{color}, z:3};
      if(s.area){
        out.lineStyle = {width:2, color};
        out.areaStyle = {color:new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          {offset:0, color:'rgba(255,91,82,.30)'}, {offset:1, color:'rgba(255,91,82,.02)'}])};
      }
    }
    const mlData = [];
    if(si === 0 && (chart.mark_lines || []).length){
      chart.mark_lines.forEach(l=>{
        mlData.push({
          yAxis:l.y,
          lineStyle:{color:l.color || '#ff9f43', type:'dashed', width:1.4, opacity:.92},
          label:{show:true, formatter:l.label || '', position:'insideEndTop',
            color:l.color || '#ff9f43', fontSize:10,
            backgroundColor:'rgba(13,29,51,.78)', padding:[2, 5], borderRadius:3},
        });
      });
    }
    if(chart.pct_lines && statsMap[si]){
      const st = statsMap[si];
      if(st.p90 != null){
        mlData.push({yAxis:st.p90,
          lineStyle:{color, type:[7, 3], width:1.7, opacity:1,
            shadowBlur:4, shadowColor:'rgba(0,0,0,.45)'}, label:{show:false}});
      }
      if(st.p50 != null){
        mlData.push({yAxis:st.p50,
          lineStyle:{color, type:[2.5, 2.5], width:1.6, opacity:.95,
            shadowBlur:3, shadowColor:'rgba(0,0,0,.35)'}, label:{show:false}});
      }
    }
    if(mlData.length){
      out.markLine = {silent:true, symbol:'none', animation:false, data:mlData};
    }
    return out;
  });

  const indexSeries = [{
    id:'brm_idx', name:chart.index_name || '上证指数', type:'line',
    xAxisIndex:0, yAxisIndex:0, data:idxVals,
    smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
    lineStyle:{width:1.8, color:BREADTH_INDEX_COLOR}, itemStyle:{color:BREADTH_INDEX_COLOR},
    areaStyle:{color:new echarts.graphic.LinearGradient(0, 0, 0, 1, [
      {offset:0, color:'rgba(255,224,102,.14)'}, {offset:1, color:'rgba(255,224,102,.01)'}])},
    z:3,
  }];
  // 图1 上图右侧叠加恐贪指数（0–100 固定刻度、从 0 开始）+ 情绪五档背景色带 + 30/70 分界 + 50 中立线
  const fgSeries = hasFg ? [{
    id:'brm_fg', name:'恐贪指数', type:'line', xAxisIndex:0, yAxisIndex:2, data:fgVals,
    smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
    lineStyle:{width:2, color:BREADTH_FG_COLOR}, itemStyle:{color:BREADTH_FG_COLOR},
    markArea:{silent:true, animation:false,
      data:fgMoods.map(m=>[{yAxis:m.lo, itemStyle:{color:m.band}}, {yAxis:m.hi}])},
    markLine:{silent:true, symbol:'none', animation:false, data:[
      {yAxis:30, lineStyle:{color:'#f4c430', type:'dashed', width:1.2, opacity:.75}, label:{show:false}},
      {yAxis:70, lineStyle:{color:'#f97316', type:'dashed', width:1.2, opacity:.75}, label:{show:false}},
      {yAxis:50, lineStyle:{color:'#93a9c6', type:'dotted', width:1.1, opacity:.6}, label:{show:false}},
    ]},
    z:4,
  }] : [];

  const unit = chart.unit || '家';
  const dp = chart.dp;
  const idxUnit = chart.index_unit || '点';
  const fmtUnitVal = v=>{
    const n = breadthNum(v);
    if(n == null) return '—';
    if(unit === '%') return n.toFixed(dp == null ? 2 : dp) + ' %';
    if(dp === 0 || (dp == null && Number.isInteger(n))) return Math.round(n).toLocaleString('zh-CN') + ' ' + unit;
    return n.toFixed(dp == null ? 2 : dp) + ' ' + unit;
  };
  const ttFormatter = params =>{
    const arr = Array.isArray(params) ? params : (params ? [params] : []);
    const p0 = arr.find(p=>p && p.axisValue != null) || arr[0] || {};
    let i = cats.indexOf(String(p0.axisValue));
    if(i < 0) i = (p0.dataIndex != null ? p0.dataIndex : 0);
    const dt = cats[i];
    let html = `<div style="font-weight:650;margin-bottom:4px">${esc(dt)}</div>`;
    html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center">`
      + `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${BREADTH_INDEX_COLOR};display:inline-block"></i>${esc(chart.index_name || '上证指数')}</span>`
      + `<b style="margin-left:auto;color:#fff">${breadthIndexText(idxVals[i])} ${idxUnit}</b></div>`;
    if(hasFg){
      const fv = fgVals[i];
      const mood = breadthMoodOf(fv, fgMoods);
      html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center;margin-top:3px">`
        + `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${BREADTH_FG_COLOR};display:inline-block"></i>恐贪指数</span>`
        + `<b style="margin-left:auto;color:#fff">${fv == null ? '—' : Number(fv).toFixed(2) + (mood ? ' · ' + mood.label : '')}</b></div>`;
    }
    html += `<div style="margin-top:5px;border-top:1px solid rgba(155,176,204,.18);padding-top:2px"></div>`;
    visible.forEach((s, si)=>{
      const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
      const val = seriesData[si].has(dt) ? seriesData[si].get(dt) : null;
      html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center;margin-top:3px">`
        + `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${color};display:inline-block"></i>${esc(s.name)}</span>`
        + `<b style="margin-left:auto;color:#fff">${fmtUnitVal(val)}</b></div>`;
    });
    if(chart.id === 'breadth_hs300_dd50'){
      const cnt = auxMap['dd50_count'] ? auxMap['dd50_count'].get(dt) : null;
      const valid = auxMap['valid_count'] ? auxMap['valid_count'].get(dt) : null;
      if(breadthNum(cnt) != null || breadthNum(valid) != null){
        html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center;margin-top:3px;color:#9fb3d1">`
          + `<span>回撤超50%只数 / 有效样本</span><b style="margin-left:auto;color:#dfe9f7;font-weight:500">${breadthIntText(cnt)} / ${breadthIntText(valid)} 只</b></div>`;
      }
    }
    return html;
  };

  const pad = breadthPadAxis(true);
  ins.setOption({
    animation:false,
    backgroundColor:'transparent',
    textStyle:{color:'#e8f0fb'},
    grid:[
      {left:64, right:hasFg ? 56 : 28, top:44, height:'32%'},
      {left:64, right:hasFg ? 56 : 28, top:'55%', bottom:88},
    ],
    axisPointer:{link:[{xAxisIndex:'all'}], lineStyle:{color:'#4a6b96', width:1}},
    legend:{
      top:4, left:'center', type:'scroll', itemWidth:15, itemHeight:8, itemGap:16,
      textStyle:{fontSize:10.5, color:'#a8bad4'},
      data:visible.map(s=>s.name).concat(hasFg ? ['恐贪指数'] : []),
    },
    tooltip:{
      trigger:'axis', axisPointer:{type:'cross', crossStyle:{color:'#4a6b96'}},
      confine:true, transitionDuration:0,
      backgroundColor:'#0d1d33', borderColor:'#2b4467', borderWidth:1,
      textStyle:{color:'#eaf1fb', fontSize:11},
      extraCssText:'box-shadow:0 8px 24px rgba(0,0,0,.45);border-radius:6px;',
      formatter:ttFormatter,
    },
    xAxis:[
      {type:'category', gridIndex:0, data:cats, boundaryGap:isBar,
       axisLabel:{show:false}, axisTick:{show:false}, axisLine:{lineStyle:{color:'#2b4467'}},
       splitLine:{show:true, lineStyle:{color:gridLine, type:'dashed'}}},
      {type:'category', gridIndex:1, data:cats, boundaryGap:isBar,
       axisTick:{show:false}, axisLine:{lineStyle:{color:'#2b4467'}},
       splitLine:{show:true, lineStyle:{color:gridLine, type:'dashed'}},
       axisLabel:{fontSize:10, color:'#9fb3d1', hideOverlap:true, margin:12,
         formatter:v=>String(v).slice(5)}},
    ],
    yAxis:[
      {type:'value', gridIndex:0, position:'left', name:(chart.index_name || '上证指数') + ' (点)',
       scale:true, min:pad.min,
       nameTextStyle:{...axisStyle},
       axisLabel:{...axisStyle, formatter:v=>Number(v).toLocaleString('zh-CN', {maximumFractionDigits:2})},
       axisLine:{show:false}, axisTick:{show:false},
       splitLine:{show:true, lineStyle:{color:gridLine}}},
      {type:'value', gridIndex:1, position:'left',
       name: (unit === '%' ? (chart.id === 'breadth_hs300_dd50' ? '回撤超50%占比 (%)' : '均线上方占比 (%)')
                           : (chart.id === 'breadth_ma_cnt' ? '均线上方家数 (家)' : '新高/新低家数 (家)')),
       scale:true, min:isBar ? 0 : pad.min,
       nameTextStyle:{...axisStyle},
       axisLabel:{...axisStyle, formatter:v=>Number(v).toLocaleString('zh-CN', {maximumFractionDigits:unit === '%' ? 2 : 0})},
       axisLine:{show:false}, axisTick:{show:false},
       splitLine:{show:true, lineStyle:{color:gridLine}}},
      ...(hasFg ? [{
        type:'value', gridIndex:0, position:'right', name:'恐贪指数 (0–100)',
        min: breadthNum(fg.min) == null ? 0 : fg.min,
        max: breadthNum(fg.max) == null ? 100 : fg.max,
        interval:20,
        nameTextStyle:{...axisStyle, color:BREADTH_FG_COLOR},
        axisLabel:{...axisStyle, color:BREADTH_FG_COLOR, formatter:v=>Number(v).toFixed(0)},
        axisLine:{show:false}, axisTick:{show:false}, splitLine:{show:false},
      }] : []),
    ],
    dataZoom:[
      {type:'inside', xAxisIndex:[0, 1], start:0, end:100, zoomOnMouseWheel:true, moveOnMouseMove:true},
      {type:'slider', xAxisIndex:[0, 1], start:0, end:100, height:18, bottom:10,
       brushSelect:false, showDetail:true, handleSize:'110%',
       backgroundColor:'#10243d', fillerColor:'rgba(91,155,255,.18)', borderColor:'#2b4467',
       textStyle:{color:'#9fb3d1', fontSize:9.5},
       dataBackground:{lineStyle:{color:'#3a5a82', opacity:.5}, areaStyle:{color:'rgba(91,155,255,.12)'}}},
    ],
    series:[...indSeries, ...thresholdSeries, ...indexSeries, ...fgSeries],
  }, {notMerge:true});

  ins.__breadthState = {cats, idxVals, chartId:chart.id};
  if(!ins.__breadthBound){
    ins.__breadthBound = true;
    const rawResize = ins.resize.bind(ins);
    ins.resize = (...args)=>{
      rawResize(...args);
      drawBreadthOverlay(ins);
    };
    ins.on('dataZoom', ()=>{
      if(ins.__breadthRaf) cancelAnimationFrame(ins.__breadthRaf);
      ins.__breadthRaf = requestAnimationFrame(()=>{
        ins.__breadthRaf = 0;
        drawBreadthOverlay(ins);
      });
    });
  }
  drawBreadthOverlay(ins);
  return ins;
}
;

/* ===== 13-glance.js ===== */
/* ===== 13-glance.js · 日交易看板「市场速览」 =====
 * 数据来自后端 /api/dashboard/glance 的 glance（固定最新快照）：
 *   指数表现条（8 行：A 股 5 指数 + 纳斯达克100 / 美元指数 / COMEX黄金）
 *   + 5 张观察角度卡 + 4 组指标表（各行：最新值/较前日/较5日/较20日/近3年分位/近5年分位/近60日走势/观察要点）
 *   + 股指期货矩阵 + 口径注释。
 * 文案片段（read_html / note_html / lines_html / foot_html）由后端按真实数据生成，
 * 本文件只负责按结构拼装 HTML 与渲染迷你走势。 */
function glNum(v){
  const n = (v == null || v === '') ? NaN : Number(v);
  return Number.isFinite(n) ? n : null;
}
function glFmt(v, dp){
  const n = glNum(v);
  if(n == null) return '—';
  const d = dp == null ? 2 : dp;
  return n.toLocaleString('en-US', {minimumFractionDigits:d, maximumFractionDigits:d});
}
function glChg(delta, dp, pp){
  const n = glNum(delta);
  if(n == null) return '<span class="gl-chg gl-flat">—</span>';
  const d = dp == null ? 2 : dp;
  const eps = d ? 0.5 * Math.pow(10, -d) : 0.5;
  const suffix = pp ? ' pp' : '';
  if(Math.abs(n) < eps) return `<span class="gl-chg gl-flat">0.00${suffix}</span>`;
  const up = n > 0;
  const abs = Math.abs(n).toLocaleString('en-US', {minimumFractionDigits:d, maximumFractionDigits:d});
  return `<span class="gl-chg ${up ? 'gl-up' : 'gl-down'}">${up ? '▲' : '▼'} ${up ? '+' : '−'}${abs}${suffix}</span>`;
}
function glRet(r){
  const n = glNum(r);
  if(n == null) return '<span class="gl-chg gl-flat">—</span>';
  if(Math.abs(n) < 0.005) return '<span class="gl-chg gl-flat">0.00%</span>';
  const up = n > 0;
  return `<span class="gl-chg ${up ? 'gl-up' : 'gl-down'}">${up ? '▲' : '▼'} ${up ? '+' : '−'}${Math.abs(n).toFixed(2)}%</span>`;
}
function glSpark(spark, w, h){
  const raw = (spark && Array.isArray(spark.points)) ? spark.points : [];
  const pts = raw.map(Number).filter(Number.isFinite);
  const color = (spark && spark.color) || '#5b9bff';
  if(pts.length < 2) return `<svg class="gl-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"></svg>`;
  const mn = Math.min(...pts), mx = Math.max(...pts);
  const span = mx === mn ? 1 : mx - mn;
  const pad = 2, n = pts.length;
  const xy = pts.map((v, i)=>[
    pad + (w - 2 * pad) * i / (n - 1),
    pad + (h - 2 * pad) * (1 - (v - mn) / span),
  ]);
  const line = xy.map(p=>`${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
  const area = `${xy[0][0].toFixed(1)},${h} ${line} ${xy[n - 1][0].toFixed(1)},${h}`;
  const lx = xy[n - 1][0].toFixed(1), ly = xy[n - 1][1].toFixed(1);
  return `<svg class="gl-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">`
    + `<polygon points="${area}" fill="${esc(color)}" opacity="0.10"/>`
    + `<polyline points="${line}" fill="none" stroke="${esc(color)}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>`
    + `<circle cx="${lx}" cy="${ly}" r="2.3" fill="${esc(color)}"/></svg>`;
}
function glPctCell(info){
  const p = info ? glNum(info.pct) : null;
  if(p == null) return '<td class="gl-pct"><span class="gl-na">—</span></td>';
  const cls = p <= 20 ? 'lo' : (p >= 80 ? 'hi' : 'mid');
  const color = {lo:'#22d3ee', hi:'#f5b85c', mid:'#5b9bff'}[cls];
  const short = !!info.short;
  const label = info.label || '';
  let tip = `${label}分位 ${p.toFixed(1)}% · 样本 ${info.n} 天（${info.start} ~ 最新）`;
  if(short) tip += ' · 窗口样本不足，按已有样本计算';
  const flag = short
    ? `<sup class="gl-short" title="${esc(label)}窗口样本不足（${info.n} 天，自 ${esc(info.start)} 起），按已有样本计算">*</sup>`
    : '';
  return `<td class="gl-pct" title="${esc(tip)}"><div class="gl-pct-wrap">`
    + `<div class="gl-pct-track"><i style="width:${Math.max(2, Math.min(100, p)).toFixed(1)}%;background:${color}"></i></div>`
    + `<span class="gl-pct-num" style="color:${color}">${p.toFixed(1)}%${flag}</span></div></td>`;
}
function glIndexCard(strip){
  const rows = (strip && strip.rows) || [];
  const body = rows.map(r=>{
    const cls = [r.sep ? 'gl-idx-sep' : '', r.highlight ? 'gl-idx-hl' : ''].filter(Boolean).join(' ');
    const star = r.highlight ? '<span class="gl-hl-star">★</span>' : '';
    const close = glNum(r.close) == null
      ? '<span class="gl-na">—</span>'
      : `${glFmt(r.close, r.dp)}<span class="unit">${esc(r.unit || '')}</span>`;
    const hover = [r.t5, r.t20].filter(Boolean).join('；');
    return `<tr class="${cls}"${hover ? ` title="${esc(hover)}"` : ''} data-gl-idx="${esc(r.name)}">`
      + `<td class="gl-idx-name-td">${star}<i style="background:${esc(r.color)}"></i>`
      + `<span class="gl-idx-name">${esc(r.name)}</span></td>`
      + `<td class="gl-idx-close-td">${close}</td>`
      + `<td class="gl-idx-ret-td"${r.t1 ? ` title="${esc(r.t1)}"` : ''}>${glRet(r.r1)}</td>`
      + `<td class="gl-idx-ret-td"${r.t5 ? ` title="${esc(r.t5)}"` : ''}>${glRet(r.r5)}</td>`
      + `<td class="gl-idx-ret-td"${r.t20 ? ` title="${esc(r.t20)}"` : ''}>${glRet(r.r20)}</td>`
      + `<td class="gl-idx-date-td">${esc(r.date || '—')}</td></tr>`;
  }).join('');
  const hlNames = (strip && strip.highlight_names) || [];
  const hlTag = hlNames.length
    ? `<span class="gl-idx-hl-tag"><span class="gl-hl-star" style="font-size:10.5px;margin-right:0">★</span> 重点突出：${esc(hlNames.join('、'))}</span>`
    : '';
  return `<div class="gl-idx-card" data-gl-index-card>`
    + `<div class="gl-idx-head"><h3>指数表现</h3>${hlTag}`
    + `<span class="gl-idx-sub">${(strip && strip.sub_html) || ''}</span></div>`
    + `<table class="gl-idx-table"><colgroup>`
    + `<col style="width:22%"><col style="width:16%"><col style="width:15%">`
    + `<col style="width:15%"><col style="width:15%"><col style="width:17%"></colgroup>`
    + `<thead><tr><th>指数</th><th style="text-align:left">收盘</th><th>最新涨幅</th>`
    + `<th>近一周</th><th>近一个月</th><th>数据日期</th></tr></thead>`
    + `<tbody>${body}</tbody></table></div>`;
}
function glToolbar(){
  return `<div class="gl-toolbar">`
    + `<span>观察框架：<b>① 量能</b> → <b>② 杠杆资金</b> → <b>③ 市场宽度</b> → `
    + `<b>④ 出清与情绪</b> → <b>⑤ 期指定价</b> · <b>固定最新快照</b>，不随日期区间变化 · `
    + `较前日 / 较5日 / 较20日 = 最新值 − N 个交易日前值 · 近3年 / 近5年分位 = 中位秩百分位</span>`
    + `<span class="gl-sp"></span><span class="gl-legend">`
    + `<span class="gl-lg"><span class="gl-chg gl-up">▲ 涨</span> / <span class="gl-chg gl-down">▼ 跌</span></span>`
    + `<span class="gl-lg"><i style="background:#22d3ee"></i>≤20% 区间低位</span>`
    + `<span class="gl-lg"><i style="background:#5b9bff"></i>中间</span>`
    + `<span class="gl-lg"><i style="background:#f5b85c"></i>≥80% 区间高位</span></span></div>`;
}
function glFocusBar(names){
  if(!names || !names.length) return '';
  const items = names.map(n=>`<b>${esc(n)}</b>`).join('<span class="gl-sep">·</span>');
  return `<div class="gl-focus-bar"><span class="gl-hl-star" style="font-size:12.5px">★</span>`
    + `<b>重点观察指标（金色高亮行）：</b>${items}</div>`;
}
function glCard(c){
  const tagCls = esc(c.tag_class || 'info');
  const head = `<div class="gl-ac-top glc-head">`
    + `<span class="gl-ac-no glc-no" style="color:${esc(c.accent)}">${esc(c.no)}</span>`
    + `<span class="gl-ac-title glc-title">${esc(c.title)}</span>`
    + `<span class="gl-ac-tag gl-ac-tag-${tagCls} glc-tag glc-tag-${tagCls}">${esc(c.tag)}</span></div>`;
  // 新结构：左指标 / 右指标值，主读数 + 变化 + 结构化明细 + 底部走势
  if(Array.isArray(c.details)){
    const mainStar = c.main_hl ? '<span class="gl-hl-star">★</span>' : '';
    const mainRow = `<div class="glc-main-row">`
      + `<span class="glc-main-label">${mainStar}${esc(c.main_label || c.label || '')}</span>`
      + `<span class="glc-main-val">${esc(c.main)}`
      + (c.unit ? `<span class="glc-main-unit">${esc(c.unit)}</span>` : '') + `</span></div>`;
    const chgRow = `<div class="glc-main-chg">`
      + `<span class="glc-main-chg-lbl">${esc(c.chg_label || '较前日')}</span>`
      + `<span class="glc-main-chg-val">${c.chg_html || ''}</span></div>`;
    const details = (c.details || []).map(d=>{
      const vstr = d.value == null ? '—' : String(d.value);
      const stack = vstr.length > 13;
      const cls = 'glc-detail' + (d.hl ? ' glc-hl' : '') + (stack ? ' glc-stack' : '');
      const star = d.hl ? '<span class="gl-hl-star">★</span>' : '';
      const valCls = 'glc-d-val' + (d.val_cls === 'gold' ? ' glc-gold' : '');
      const pills = (Array.isArray(d.pills) && d.pills.length)
        ? `<div class="glc-pills">` + d.pills.map(p=>
            `<span class="glc-pill ${esc(p.tone || 'mid')}">${esc(p.k)} <b>${esc(p.v)}</b></span>`).join('') + `</div>`
        : '';
      const sub = d.sub ? `<div class="glc-d-sub">${esc(d.sub)}</div>` : '';
      return `<div class="${cls}"><div class="glc-d-top">`
        + `<span class="glc-d-lbl">${star}${esc(d.label || '')}</span>`
        + `<span class="${valCls}">${esc(vstr)}</span></div>`
        + pills + sub + `</div>`;
    }).join('');
    return `<div class="gl-acard glc-card" style="--ac:${esc(c.accent)}" data-gl-card="${esc(c.title)}">`
      + head
      + `<div class="glc-main">${mainRow}${chgRow}</div>`
      + `<div class="glc-details">${details}</div>`
      + `<div class="glc-spark-box">${glSpark(c.spark, 232, 30)}</div></div>`;
  }
  // 兜底：旧结构
  const lines = (c.lines_html || []).map(ln=>`<div>${ln}</div>`).join('');
  const label = (c.label_hl ? '<span class="gl-hl-star">★</span>' : '') + esc(c.label || '');
  return `<div class="gl-acard" style="border-top-color:${esc(c.accent)}" data-gl-card="${esc(c.title)}">`
    + `<div class="gl-ac-top"><span class="gl-ac-no" style="color:${esc(c.accent)}">${esc(c.no)}</span>`
    + `<span class="gl-ac-title">${esc(c.title)}</span>`
    + `<span class="gl-ac-tag gl-ac-tag-${tagCls}">${esc(c.tag)}</span></div>`
    + `<div class="gl-ac-main"><span class="gl-ac-val">${esc(c.main)}</span>`
    + `<span class="gl-ac-unit">${esc(c.unit || '')}</span></div>`
    + `<div class="gl-ac-label">${label}</div>`
    + `<div class="gl-ac-sub">${c.sub_html || ''}</div>`
    + `<div class="gl-ac-lines">${lines}</div>`
    + glSpark(c.spark, 240, 36) + `</div>`;
}
function glRow(r){
  const star = r.hl ? '<span class="gl-hl-star">★</span>' : '';
  const val = glNum(r.value) == null
    ? '<span class="gl-na">—</span>'
    : `${glFmt(r.value, r.dp)}<span class="unit">${esc(r.unit || '')}</span>`;
  return `<tr class="gl-body-row${r.hl ? ' gl-hl-row' : ''}" data-gl-row="${esc(r.label)}">`
    + `<td class="gl-ind-td">${star}${esc(r.label)}</td>`
    + `<td class="gl-val-td">${val}</td>`
    + `<td class="gl-chg-td">${glChg(r.d1, r.dp, r.pp)}</td>`
    + `<td class="gl-chg-td">${glChg(r.d5, r.dp, r.pp)}</td>`
    + `<td class="gl-chg-td">${glChg(r.d20, r.dp, r.pp)}</td>`
    + glPctCell(r.pct3) + glPctCell(r.pct5)
    + `<td class="gl-spark-td">${glSpark(r.spark, 120, 26)}</td>`
    + `<td class="gl-note-td">${r.note_html || ''}</td></tr>`;
}
function glSecBand(s){
  const main = s.main_title || s.title || '';
  const subtitle = s.subtitle || '';
  const sep = (main && subtitle) ? '<span class="gl-sec-sep">/</span>' : '';
  const subEl = subtitle ? `<span class="gl-sec-subtitle">${esc(subtitle)}</span>` : '';
  const desc = s.sub ? `<span class="gl-sec-desc">${esc(s.sub)}</span>` : '';
  const map = s.map ? `<span class="gl-sec-map">${esc(s.map)}</span>` : '';
  return `<div class="gl-sec-band">`
    + `<span class="gl-sec-no">${esc(s.no)}</span>`
    + `<span class="gl-sec-main">${esc(main)}</span>${sep}${subEl}${desc}${map}</div>`;
}
function glSection(sec){
  const cols = (sec.columns || []).map(w=>`<col style="width:${esc(w)}">`).join('');
  const body = (sec.rows || []).map(glRow).join('');
  return `<div class="gl-sec" style="--gl-ac:${esc(sec.accent)};--ac:${esc(sec.accent)}" data-gl-sec="${esc(sec.no)}">`
    + glSecBand(sec)
    + `<div class="gl-read">${sec.read_html || ''}</div>`
    + `<div class="gl-tbl-wrap"><table class="gl-table"><colgroup>${cols}</colgroup>`
    + `<thead><tr><th class="l">指标</th><th class="l">最新值</th><th>较前日</th><th>较5日</th><th>较20日</th>`
    + `<th>近3年分位</th><th>近5年分位</th><th>近60日走势</th><th class="l">观察要点</th></tr></thead>`
    + `<tbody>${body}</tbody></table></div>`
    + `<div class="gl-foot">${sec.foot_html || ''}</div></div>`;
}
function glFutures(f){
  const rows = (f.rows || []).map((r, i)=>{
    const cls = 'gl-body-row' + (i % 2 === 1 ? ' gl-band-alt' : '');
    const rate = glNum(r.basis_rate);
    let basis = glNum(r.basis) == null
      ? '<span class="gl-na">—</span>'
      : `${glFmt(r.basis, 2)}<span class="unit">点</span>`;
    if(rate != null){
      const word = rate > 0 ? '贴水' : (rate < 0 ? '升水' : '平水');
      basis += `<span class="gl-sub-rate">${rate.toFixed(2)}% ${word}</span>`;
    }
    return `<tr class="${cls}" data-gl-fut="${esc(r.code)}">`
      + `<td class="gl-fut-name"><b>${esc(r.code)}</b><span class="gl-fut-idx">${esc(r.idx_name)}</span>`
      + (r.contract ? `<span class="gl-fut-contract">${esc(r.contract)}</span>` : '') + `</td>`
      + `<td class="gl-val-td">${glFmt(r.settle, 2)}</td>`
      + `<td class="gl-val-td">${basis}</td>`
      + `<td class="gl-val-td">${glFmt(r.net, 0)}</td>`
      + `<td class="gl-chg-td">${glChg(r.net_d1, 0)}</td>`
      + `<td class="gl-chg-td">${glChg(r.net_d5, 0)}</td>`
      + `<td class="gl-chg-td">${glChg(r.net_d20, 0)}</td>`
      + `<td class="gl-val-td">${glFmt(r.ratio, 2)}</td>`
      + `<td class="gl-spark-td">${glSpark(r.spark, 126, 26)}</td>`
      + `<td class="gl-date-td">${esc(r.date || '—')}</td></tr>`;
  }).join('');
  const cols = (f.columns || []).map(w=>`<col style="width:${esc(w)}">`).join('');
  return `<div class="gl-sec" style="--gl-ac:${esc(f.accent)};--ac:${esc(f.accent)}" data-gl-sec="futures">`
    + glSecBand(f)
    + `<div class="gl-read">${f.read_html || ''}</div>`
    + `<div class="gl-tbl-wrap"><table class="gl-table"><colgroup>${cols}</colgroup><thead><tr>`
    + `<th class="l">品种 / 主力合约</th><th>期指结算价</th><th>基差 / 基差率</th><th>净仓位(手)</th>`
    + `<th>较前日</th><th>较5日</th><th>较20日</th><th>多空比</th><th>近60日净仓位走势</th><th>数据日期</th>`
    + `</tr></thead><tbody>${rows}</tbody></table></div>`
    + `<div class="gl-foot">${f.foot_html || ''}</div></div>`;
}
function glNotes(notes){
  if(!notes || !notes.length) return '';
  const rows = notes.map(n=>`<div class="gl-note-row"><span class="no">${esc(n.no)}</span>`
    + `<span>${n.html || ''}</span></div>`).join('');
  return `<div class="gl-notes">${rows}</div>`;
}
function glanceHtml(g){
  if(!g){
    return '<div class="gl-empty" style="padding:42px 12px;text-align:center;color:var(--muted);font-size:13px">暂无市场速览数据</div>';
  }
  return `<div class="gl-wrap" data-glance>`
    + glIndexCard(g.index_strip)
    + glToolbar()
    + glFocusBar(g.focus_names)
    + `<div class="gl-cards">${(g.cards || []).map(glCard).join('')}</div>`
    + (g.sections || []).map(glSection).join('')
    + (g.futures ? glFutures(g.futures) : '')
    + glNotes(g.notes)
    + `</div>`;
}
;

/* ===== 12-actions.js ===== */
/* ===== 12-actions.js · 动作辅助：从 UI 组装 payload + 事件委托 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---- 动作辅助：从 UI 组装 payload ---- */
function cleanPayloadFrom(view){
  const cat = view?.querySelector('[data-clean-cat] .seg-btn.active')?.dataset.cat || 'macro';
  const code = view?.querySelector('[data-clean-code]')?.value?.trim()||'';
  const dates = view?.querySelectorAll('.card-body > .ctl-params input[type="date"]');
  const allDates = view?.querySelectorAll('input[type="date"]')||[];
  return {category:cat, code, start:allDates[0]?.value?.trim()||'', end:allDates[1]?.value?.trim()||''};
}
function monitorCleanPayload(view){
  const inputs = view?.querySelectorAll('[data-monitor-clean] input')||[];
  const sels = view?.querySelectorAll('[data-monitor-clean] select')||[];
  const p = {status:'', run_type:'', category:'', keyword:inputs[2]?.value?.trim()||'', start:view?.querySelector('[data-mc-start]')?.value||'', end:view?.querySelector('[data-mc-end]')?.value||''};
  const norm = s => (s||'').includes('成功')?'success':(s||'').includes('失败')?'failed':'';
  if(sels[0]) p.status=norm(sels[0].value);
  if(sels[1]) p.run_type=(sels[1].value||'').includes('全量')?'full':(sels[1].value||'').includes('定时')?'scheduled':(sels[1].value||'').includes('精确')?'interface':'';
  if(sels[2]) p.category=(sels[2].value||'').includes('宏观')?'macro':(sels[2].value||'').includes('ETF')?'etf':'';
  return p;
}
async function saveTradeConfigUI(payload, quiet){
  try {
    const res = await postJSON('/api/trade/config', payload);
    if(res.config) State.TRADE_CFG = Object.assign({}, State.TRADE_CFG, res.config);
    if(!quiet) toast(`交易配置已保存：${(res.config?.sources||[]).length} 类采集源`,'ok');
    rerenderView('tradecfg');
    return true;
  } catch(e){ if(!quiet) toast('保存失败：'+e.message,'err'); return false; }
}
async function saveMacroConfigUI(view, quiet){
  const valOr = (sel, fallback) => { const el=view?.querySelector(sel); return el ? el.value.trim() : (fallback||''); };
  const payload = {start_date:valOr('[data-macro-start]', State.MACRO_CFG.start_date), end_date:valOr('[data-macro-end]', State.MACRO_CFG.end_date)};
  try {
    const res = await postJSON('/api/macro/config', payload);
    if(res.config) State.MACRO_CFG = res.config;
    if(!quiet) toast('宏观采集默认区间已保存','ok');
    return true;
  } catch(e){ if(!quiet)toast('保存失败：'+e.message,'err'); return false; }
}
async function saveEtfConfigUI(view, quiet){
  const valOr = (sel, fallback) => { const el=view?.querySelector(sel); return el ? el.value.trim() : (fallback||''); };
  const payload = {
    codes:(State.ETF_CFG.items||[]).map(x=>x.code),
    tags:{}, names:{}, listing_dates:{},
    start_date:'',
    end_date:'',
    default_trade_days:Number(valOr('[data-etf-days]', State.ETF_CFG.default_trade_days)) || 1,
  };
  (State.ETF_CFG.items||[]).forEach(x=>{
    if(x.tags?.length) payload.tags[x.code]=x.tags;
    if(x.name) payload.names[x.code]=x.name;
    if(x.listing_date) payload.listing_dates[x.code]=x.listing_date;
  });
  try { const res=await postJSON('/api/etf/config', payload); if(res.config) State.ETF_CFG=res.config; loadCatalog(); if(!quiet)toast('ETF 配置已保存','ok'); return true; }
  catch(e){ if(!quiet)toast('保存失败：'+e.message,'err'); return false; }
}
async function saveIndexConfigUI(view, quiet, onFail){
  const valOr = (sel, fallback) => { const el=view?.querySelector(sel); return el ? el.value.trim() : (fallback||''); };
  // 名称映射：目录外新增的指数（如 399330 深证100）目录里查不到名称，
  // 必须由这里回传，否则配置表与看板叠加下拉只剩一串代码。
  const names = {};
  (State.INDEX_CFG.items||[]).forEach(x=>{ if(x.name) names[x.code] = String(x.name).trim(); });
  const payload = {
    codes:(State.INDEX_CFG.items||[]).map(x=>x.code),
    names,
    start_date:valOr('[data-idx-start]', State.INDEX_CFG.start_date),
    end_date:valOr('[data-idx-end]', State.INDEX_CFG.end_date),
    lookback_days:Number(valOr('[data-idx-lookback]', State.INDEX_CFG.lookback_days)) || Number(State.INDEX_CFG.lookback_days||1),
  };
  try { const res=await postJSON('/api/index/config', payload); if(res.config) State.INDEX_CFG=res.config; loadCatalog(); if(!quiet)toast('指数配置已保存','ok'); return true; }
  catch(e){ if(!quiet) toast('保存失败：'+e.message,'err'); else if(onFail) onFail(e); return false; }
}
function bindEvents(){
  document.addEventListener('click', e=>{
    // 债券期限 / 基金类型下拉：点击组件外任意位置关闭（不拦截后续业务处理）
    if(!e.target.closest('[data-bond-picker]')){
      $$('[data-bond-menu]').forEach(m=>{ m.hidden = true; });
      $$('[data-act="bond-term-toggle"]').forEach(b=>{ b.setAttribute('aria-expanded','false'); });
    }
    if(!e.target.closest('[data-fund-picker]')){
      $$('[data-fund-menu]').forEach(m=>{ m.hidden = true; });
      $$('[data-act="fund-type-toggle"]').forEach(b=>{ b.setAttribute('aria-expanded','false'); });
    }
    const mod = e.target.closest('.mod');
    if(mod){ switchMod(mod.dataset.mod); return; }
    const fn = e.target.closest('.fn');
    if(fn){
      // 日交易默认进入「市场速览」（置顶默认 Tab）；其余 Tab 仍按各自视图切换
      switchView(fn.dataset.view==='dashtrade' ? 'dashglance' : fn.dataset.view);
      return;
    }
    // 宏观顶部标签：中国 / 美国 / 基金行业，形式同 ETF 维度标签，切换对应看板视图
    const macroTab = e.target.closest('.macro-dim-tab');
    if(macroTab){
      const next = macroTab.dataset.macroDim;
      const viewId = next==='macro_us' ? 'dashmacro_us' : next==='fund' ? 'dashfund' : next==='macro' ? 'dashmacro' : '';
      if(viewId && viewId!==State.curView) switchView(viewId);
      else syncMacroDimTabs(macroTab.closest('.view'));
      return;
    }
    // ETF 计算页顶部标签：汇金 / 宽基（与看板的 ETF 维度标签互不干扰）
    const calcDim = e.target.closest('[data-calc-dim]');
    if(calcDim){
      const next = calcDim.dataset.calcDim;
      if(next && next!==State.etfCalcDim){
        State.etfCalcDim = next;
        syncEtfCalcDimTabs(calcDim.closest('.view') || activeView());
        loadEtfCalc();
      }else syncEtfCalcDimTabs(calcDim.closest('.view') || activeView());
      return;
    }
    // 日交易顶部标签：市场速览 / 市场成交与两融 / 股指期货 / 市场宽度与出清度（各自独立视图，按需加载分组）
    const tradeTab = e.target.closest('.trade-dim-tab');
    if(tradeTab){
      const next = tradeTab.dataset.tradeDim;
      const viewId = next==='glance' ? 'dashglance'
                   : next==='futures' ? 'dashfutures'
                   : next==='breadth' ? 'dashbreadth' : 'dashtrade';
      if(viewId!==State.curView) switchView(viewId);
      else syncTradeDimTabs(tradeTab.closest('.view'));
      return;
    }
    // 股指期货口径切换：当前主力单合约 / 滚动主力（仅重渲染已加载的两套图，不重新请求）
    const futuresModeBtn = e.target.closest('.futures-mode-btn');
    if(futuresModeBtn){
      const next = futuresModeBtn.dataset.futuresMode==='rolling' ? 'rolling' : 'current';
      const host = futuresModeBtn.closest('.view') || activeView();
      if(next!==State.futuresMode){
        State.futuresMode = next;
        syncFuturesModeBtns(host);
        renderDash();
      }else syncFuturesModeBtns(host);
      return;
    }
    // 估值顶部指数标签：万得全A / 沪深300 / 中证红利 / 科技 / 中小盘 / 海外。
    // 接口只返回当前 Tab 的图（带 dim 请求），切换 Tab 需按当前区间重新取数。
    const valTab = e.target.closest('.val-dim-tab');
    if(valTab){
      const next = valTab.dataset.valDim;
      const host = valTab.closest('.view') || activeView();
      if(next && VAL_DIMS.some(x=>x[0]===next) && next!==State.valDim){
        State.valDim = next;
        syncValDimTabs(host);
        loadDashboard();
      }else syncValDimTabs(host);
      return;
    }
    // ETF 维度标签：全局委托，数据加载前点击也能立即切换并高亮
    const dim = e.target.closest('.etf-dim-tab');
    if(dim){
      const next = dim.dataset.etfDim;
      if(next && next!==State.etfDim){
        State.etfDim = next;
        syncEtfDimTabs(dim.closest('.view'));
        // 拆分接口按 dim 取数：切维度要重新加载当前维度图表；卡片仍走独立四窗口接口
        loadDashboard();
        syncEtfFlowCards(dim.closest('.view'));
      }
      return;
    }
    // ETF 时间维度（日/周/月）：全局委托，数据加载前点击也能立即生效
    const pTab = e.target.closest('[data-etf-period]');
    if(pTab){
      const next = pTab.dataset.etfPeriod;
      if(next && next!==State.etfPeriod){
        State.etfPeriod = next;
        syncEtfPeriodBtns(pTab.closest('.view') || activeView());
        loadDashboard();
      }else syncEtfPeriodBtns(pTab.closest('.view') || activeView());
      return;
    }
    const ovToggle = e.target.closest('.ov-daily-toggle');
    if(ovToggle){ toggleOvDailyDetail(ovToggle.dataset.date, ovToggle); return; }
    const act = e.target.closest('[data-act]');
    if(act){ handleAction(act.dataset.act, act, e); return; }
  });
  document.addEventListener('change', e=>{
    const t = e.target;
    if(t.matches('[data-etfcfg-tag]')){ State.ETF_CFG_STATE.tag = t.value; return; }
    if(t.matches('[data-tm-all]')){
      const boxes=[...document.querySelectorAll('[data-tm-key]')];
      boxes.forEach(x=>{ x.checked=t.checked; });
      State.TIMING_SELECTED.clear();
      if(t.checked) boxes.forEach(x=>State.TIMING_SELECTED.add(x.dataset.tmKey));
      syncTimingSelection();
      return;
    }
    if(t.matches('[data-tm-key]')){
      if(t.checked) State.TIMING_SELECTED.add(t.dataset.tmKey);
      else State.TIMING_SELECTED.delete(t.dataset.tmKey);
      syncTimingSelection();
      return;
    }
    if(t.matches('[data-bond-term]')){
      const code = t.dataset.bondTerm;
      if(t.checked){
        if(!State.bondTerms.includes(code)) State.bondTerms.push(code);
      }else{
        if(State.bondTerms.length === 1){ t.checked = true; toast('至少保留 1 项期限','warn'); return; }
        State.bondTerms = State.bondTerms.filter(x=>x!==code);
      }
      saveBondTerms();
      syncBondTermUi();
      renderDash();
      return;
    }
    if(t.matches('[data-fund-type]')){
      const cn = t.dataset.fundType;
      if(t.checked){
        if(!State.fundTypes.includes(cn)) State.fundTypes.push(cn);
      }else{
        if(State.fundTypes.length === 1){ t.checked = true; toast('至少保留 1 类基金','warn'); return; }
        State.fundTypes = State.fundTypes.filter(x=>x!==cn);
      }
      saveFundTypes();
      syncFundTypeUi();
      renderDash();
      return;
    }
    if(t.matches('[data-act="prec-cat"]')){
      const row = t.closest('.ctl-row');
      const sel = row?.querySelector('[data-prec-code]');
      if(sel) sel.innerHTML = precCodeOptionsHtml(t.value);
      syncPrecSeriesPanel(row);
      const n = precCodeOptions(t.value).length;
      toast(`类别已切换为「${t.selectedOptions[0]?.text}」，可选「全部」或单个（共 ${n} 项）`,'info');
      return;
    }
    if(t.matches('[data-prec-code]')){
      syncPrecSeriesPanel(t.closest('.ctl-row'));
      return;
    }
    if(t.matches('[data-prec-series-all]')){
      const panel = t.closest('[data-prec-series-panel]');
      panel?.querySelectorAll('[data-prec-series]').forEach(b=>{ b.checked = t.checked; });
      syncPrecSeriesPanel(panel?.previousElementSibling);
      return;
    }
    if(t.matches('[data-prec-series]')){
      const panel = t.closest('[data-prec-series-panel]');
      syncPrecSeriesPanel(panel?.previousElementSibling);
      return;
    }
    if(t.matches('[data-filter-variety]')){
      // 股指期货预览：品种下拉选择后立即按当前已应用的区间/排序筛选（默认全部）
      const bar = t.closest('[data-preview-filter]');
      const kind = bar?.dataset.kind||'trade';
      const st = State.PREVIEW_STATE[kind]; if(!st) return;
      st.variety = t.value||'';
      st.page = 1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety})
        .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); });
      return;
    }
    if(t.matches('[data-financing-start],[data-financing-end]')){
      // 融资回报·年份区间：起止交叉自动对齐；变更即重载并重绘当前视图
      const st = State.PREVIEW_STATE.financing; if(!st) return;
      const view = activeView() || document;
      let start = view.querySelector('[data-financing-start]')?.value || '';
      let end = view.querySelector('[data-financing-end]')?.value || '';
      if(start && end && finYearKey(start) > finYearKey(end)){
        if(t.matches('[data-financing-start]')) end = start; else start = end;
      }
      st.startYear = start; st.endYear = end; st.page = 1;
      loadPreview('financing',{table:st.table, page:1, page_size:st.size,
        start_year:start, end_year:end})
        .then(()=>rerenderView(State.curView));
      return;
    }
    if(t.matches('[data-ov-days]')){
      loadOverviewSummary(t.value).then(()=>{ rerenderView('ovCollect'); renderOverview(); });
    }
    if(t.matches('[data-stat-dim1]')){
      const bar = t.closest('[data-monitor-filter]');
      const sub = bar?.querySelector('[data-mon-subcode]');
      if(sub){ sub.innerHTML = subcodeOptionsHtml(t.value, ''); sub.disabled = !t.value; }
      const st = State.MONITOR_STATE.stats; if(st){ st.category = t.value; st.subcode = ''; st.page = 1; }
    }
    if(t.matches('[data-calc-index-type]')){
      // 宽基「指数类型」条件筛选：切换后按当前区间重新汇总
      const next = t.value || 'all';
      if(next!==State.etfCalcIndexType){
        State.etfCalcIndexType = next;
        if(State.curView==='etfcalc') loadEtfCalc();
      }
      return;
    }
    if(t.matches('[data-act="overlay-index"]')) loadDashboard();
    if(t.matches('[data-derived-view-month]')) loadDerived(t.value);
    if(t.matches('[data-range-start],[data-range-end]')){
      const view=activeView();
      $$('.seg-btn[data-months]',view).forEach(x=>x.classList.remove('active'));
      const hint=view?.querySelector('[data-range-hint]');
      if(State.curView==='dashval'){
        // 估值自定义区间：前端先校验，非法不发请求并提示；合法按区间重新取当前 Tab 的切片
        const s=view?.querySelector('[data-range-start]')?.value||'';
        const e=view?.querySelector('[data-range-end]')?.value||'';
        const err=validateValuationRange(s,e,State.DB.valuation?.meta?.available);
        if(err){
          if(hint){ hint.textContent=err; hint.style.color='#ff5b52'; }
          return;
        }
        if(hint){ hint.textContent='已进入自定义日期范围'; hint.style.color=''; }
        loadDashboard();
        return;
      }
      if(hint) hint.textContent='已进入自定义日期范围';
      if(State.curView.startsWith('dash')) loadDashboard();
      if(State.curView==='etfcalc') loadEtfCalc();
    }
    if(t.matches('[data-page-size]')){
      const [scope,kind] = String(t.dataset.scope||'').split(':');
      const size = Number(t.value)||25;
      if(scope==='mon' && State.MONITOR_STATE[kind]){
        Object.assign(State.MONITOR_STATE[kind],{page:1,size});
        renderMonitorTable(kind); renderMonitorPager(kind);
      } else if(scope==='prev' && State.PREVIEW_STATE[kind]){
        previewGo(kind,1,size);
      } else if(scope==='calc' && State.ETF_CALC_TABLES[kind]){
        Object.assign(State.ETF_CALC_TABLES[kind],{page:1,size});
        renderEtfCalcTable(kind);
      } else if(scope==='cfg'){
        etfCfgGo(1,size);
      } else if(scope==='timing'){
        timingGo(1,size);
      }
    }
    if(t.matches('[data-clean-cat] [data-act="clean-cat"]')) handleAction('clean-cat',t,e);
    if(t.matches('[data-act="task-pagesize"]')) handleAction('task-pagesize',t,e);
    if(t.matches('[data-sched-stage]')) handleAction('sched-step',t,e);
    if(t.matches('[data-act="sched-pipeline"]')) handleAction('sched-pipeline',t,e);
  });
  document.addEventListener('input', e=>{
    if(e.target.matches('[data-import-file]')) {
      const fs=Array.from(e.target.files||[]);
      if(fs.length===1) toast(`已选择文件：${fs[0].name}`,'info');
      else if(fs.length>1) toast(`已选择 ${fs.length} 个文件（最多 10 个）`,'info');
    }
    // 输入即写进 State：配置表随时可能被后台刷新重绘，重绘按 State 回填输入框，
    // 不回写就会把用户刚敲的关键字冲掉（点「查询」时读到空值，结果不变）。
    if(e.target.matches('[data-etfcfg-kw]')) State.ETF_CFG_STATE.keyword = e.target.value;
    if(e.target.matches('[data-etfcfg-tag]')) State.ETF_CFG_STATE.tag = e.target.value;
  });
}
;

/* ===== 14-assets.js ===== */
/* ===== 14-assets.js · 数据资产：表清单 / 采集指标 / 数据质量 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State.ASSETS。
 *
 * 三个视图共用一份取数逻辑：进入视图时按需拉取，结果缓存在 State.ASSETS 里，
 * 再次切换不重复请求；「刷新」按钮带 refresh=1 让后端丢缓存重算。
 * 视图函数通过 Object.assign 挂到 VIEWS（09-views.js 先加载，对象已存在）。
 */
const ASSET_KIND_LABEL = {business:'业务数据', runtime:'运行数据'};
const ASSET_LOADING = {tables:false, metrics:false, quality:false};
/* 进行中的请求 Promise：并发调用（如切换窗口/刷新）复用同一请求，
 * force=true 时等上一次完成后再补发一次，避免被 `if(loading) return` 静默丢弃导致
 * 调用方的 .then() 立即执行却拿到旧数据。 */
const ASSET_INFLIGHT = {tables:null, metrics:null, quality:null};

/* ---------------- 取数 ---------------- */
function _assetLoad(kind, force, url, apply){
  if(ASSET_INFLIGHT[kind]){
    return force ? ASSET_INFLIGHT[kind].then(()=>_assetLoad(kind, true, url, apply))
                 : ASSET_INFLIGHT[kind];
  }
  ASSET_LOADING[kind] = true;
  const p = (async()=>{
    try{
      apply(await api(url));
      State.ASSETS.ERR[kind] = '';
    }catch(e){
      State.ASSETS.ERR[kind] = e.message || String(e);
    }finally{
      ASSET_LOADING[kind] = false;
      ASSET_INFLIGHT[kind] = null;
    }
  })();
  ASSET_INFLIGHT[kind] = p;
  return p;
}
function loadAssetsTables(force){
  if(State.ASSETS.TABLES && !force) return Promise.resolve();
  return _assetLoad('tables', !!force,
    '/api/assets/tables' + (force?'?refresh=1':''),
    d=>{ State.ASSETS.TABLES = d; });
}
function loadAssetsMetrics(force){
  if(State.ASSETS.METRICS && !force) return Promise.resolve();
  const q = `?days=${State.ASSETS.MDAYS}${force?'&refresh=1':''}`;
  return _assetLoad('metrics', !!force, '/api/assets/metrics' + q,
    d=>{ State.ASSETS.METRICS = d; });
}
function loadAssetsQuality(force){
  if(State.ASSETS.QUALITY && !force) return Promise.resolve();
  const q = `?days=${State.ASSETS.QDAYS}${force?'&refresh=1':''}`;
  return _assetLoad('quality', !!force, '/api/assets/quality' + q,
    d=>{ State.ASSETS.QUALITY = d; });
}
function loadAssetView(id){
  const map = {
    'assets-tables': [loadAssetsTables, 'tables'],
    'assets-metrics': [loadAssetsMetrics, 'metrics'],
    'assets-quality': [loadAssetsQuality, 'quality'],
  };
  const hit = map[id];
  if(!hit) return;
  hit[0]().then(()=>{ if(State.curView === id) rerenderView(id); });
}

/* ---------------- 小工具 ---------------- */
function assetMib(bytes){
  if(!bytes) return '—';
  if(bytes >= 1073741824) return (bytes/1073741824).toFixed(2) + ' GiB';
  if(bytes >= 1048576) return (bytes/1048576).toFixed(2) + ' MiB';
  return Math.round(bytes/1024) + ' KiB';
}
function assetColor(score){
  if(score >= 90) return 'var(--tblr-green)';
  if(score >= 75) return 'var(--tblr-orange)';
  return 'var(--tblr-red)';
}
function assetBar(score){
  const w = Math.max(0, Math.min(100, Number(score) || 0));
  return `<div style="height:6px;border-radius:3px;background:var(--line);overflow:hidden">`
       + `<div style="height:100%;width:${w}%;background:${assetColor(score)}"></div></div>`;
}
function assetStatusPill(status){
  const map = {ok:['正常','var(--tblr-green)'], warn:['关注','var(--tblr-orange)'], error:['异常','var(--tblr-red)'], info:['说明','var(--muted)']};
  const [txt, color] = map[status] || ['—','var(--muted)'];
  return `<span style="font-size:11px;color:${color}">● ${txt}</span>`;
}
function assetPlaceholder(kind, title, err){
  if(err) return `<div class="card"><div class="card-header"><h3>${esc(title)}</h3></div><div class="card-body"><div class="hint">加载失败：${esc(err)}　<button class="btn btn-sm" data-asset-refresh="${kind}">重试</button></div></div></div>`;
  return `<div class="card"><div class="card-header"><h3>${esc(title)}</h3><span class="sub">加载中…</span></div><div class="card-body"><div class="hint">正在汇总表结构与统计，通常 1 秒内完成…</div></div></div>`;
}
const assetRefreshBtn = kind => `<button class="btn btn-sm" data-asset-refresh="${kind}" style="margin-left:auto"><i class="ti ti-refresh"></i> 重新汇总</button>`;

/* 词典里的释义是 Markdown 风格（反引号包字段名），弹窗里是纯文本，先剥掉反引号再转义 */
const _plain = s => esc(String(s||'').replace(/`/g,''));
function assetCell(k, v){ return `<div class="asset-meta-cell"><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`; }

/* 表明细：字段 / 索引 / 触发器的完整元数据，数据来自 GET /api/assets/tables */
function assetTableModal(name){
  const D = State.ASSETS.TABLES;
  const t = (D && D.tables || []).find(x=>x.name===name);
  if(!t) return;
  const cols = t.columns || [], idxs = t.indexes || [], trgs = t.triggers || [];
  const commented = cols.filter(c=>c.comment).length;

  const colRows = cols.map(c=>[
    `<code style="font-size:11.5px">${esc(c.name)}</code>`,
    `<span class="hint">${esc(c.type||'—')}</span>`,
    [c.pk?'PK':'', c.notnull?'NOT NULL':''].filter(Boolean).map(x=>`<span style="font-size:11px">${x}</span>`).join(' · ') || '<span class="hint">—</span>',
    c.comment ? _plain(c.comment) : '<span class="hint">未收录释义</span>',
  ]);
  const idxRows = idxs.map(x=>[
    `<code style="font-size:11px">${esc(x.name)}</code>`,
    x.unique ? '<span style="color:var(--tblr-green)">唯一</span>' : '<span class="hint">普通</span>',
    `<span style="font-size:11.5px">${esc((x.columns||[]).join(', ')||'—')}</span>`,
    x.purpose ? _plain(x.purpose) : '<span class="hint">—</span>',
  ]);
  const trgRows = trgs.map(x=>[`<code style="font-size:11px">${esc(x.name)}</code>`,
    '<span class="hint">AFTER INSERT 向 new_row_log 写一条新增流水</span>']);

  const summary = `<div class="asset-meta-grid">`
    + assetCell('分组', esc(t.group_name||'—'))
    + assetCell('行数', fmt(t.rows))
    + assetCell('体积', `${assetMib(t.size_bytes)}<span class="hint" style="font-weight:400"> · 含索引</span>`)
    + assetCell('字段 / 索引 / 触发器', `${cols.length} / ${idxs.length} / ${trgs.length}`)
    + assetCell('数据范围', t.span ? `${esc(t.span.oldest)} → ${esc(t.span.latest)}` : '无数据')
    + `</div>`;

  const html = summary
    + (t.purpose ? `<div class="asset-meta-note">${_plain(t.purpose)}</div>` : '')
    + (t.note ? `<div class="asset-meta-note" style="border-left-color:rgba(245,159,0,.5)">${_plain(t.note)}</div>` : '')
    + `<div class="asset-meta-sec"><i class="ti ti-list-details" style="color:var(--blue)"></i> 字段（${cols.length}）`
      + `<span class="hint" style="font-weight:400">${commented} 个有释义</span></div>`
    + tbl(['字段','类型','约束','释义'], colRows)
    + (idxs.length ? `<div class="asset-meta-sec"><i class="ti ti-binary-tree" style="color:var(--tblr-teal)"></i> 索引（${idxs.length}）</div>`
        + tbl(['索引','类型','字段','用途'], idxRows) : '')
    + (trgs.length ? `<div class="asset-meta-sec"><i class="ti ti-bolt" style="color:var(--orange)"></i> 触发器（${trgs.length}）</div>`
        + tbl(['触发器','作用'], trgRows) : '')
    + `<div class="hint" style="margin-top:12px">释义来自 <code>market_data/schema_catalog.py</code>，与《数据字典》同源；行数、体积、数据范围为现场统计（60 秒缓存）。</div>`;

  byId('modalRoot').innerHTML = `<div class="modal-mask" data-asset-mask><div class="modal-box" style="width:min(920px,100%)">
    <div class="modal-head"><i class="ti ti-table" style="color:var(--blue)"></i>${esc(t.name)}
      <span class="hint" style="font-weight:400;margin-left:auto">${esc(t.kind==='runtime'?'运行支撑表':'业务数据表')}</span></div>
    <div class="modal-body">${html}</div>
    <div class="modal-foot"><button class="btn btn-sm" data-asset-modal-close>关闭</button></div>
  </div></div>`;
}
function closeAssetModal(){ byId('modalRoot').innerHTML = ''; }

/* ---------------- 待处理问题：点击查看明细 ---------------- */
const ASSET_ISSUE_KIND = {
  empty:'表无数据', freshness:'新鲜度', null_rate:'字段空值率', continuity:'交易日缺口',
  consistency:'一致性对账', non_trading:'非交易日说明', interface_fail:'接口失败',
  task_fail:'任务失败',
};
const ASSET_ISSUE_LEVEL_COLOR = {error:'var(--tblr-red)', warn:'var(--tblr-orange)', info:'var(--muted)'};
const ASSET_CONSISTENCY_MODE = {row_count:'行数一致', date_cover:'日期覆盖', version_sync:'版本同步'};
const assetIssueKind = it => ASSET_ISSUE_KIND[it.kind] || '数据质量';

function assetDateChips(dates, opts){
  const list = (dates || []).map(String);
  if(!list.length) return '<div class="hint">接口未返回具体日期</div>';
  const shown = list.slice(0, 120);
  const tips = [];
  const total = opts && opts.total;
  if(total != null && Number(total) > shown.length) tips.push(`共 ${_n(total)} 天`);
  if(opts && opts.note) tips.push(opts.note);
  return `<div class="asset-date-chips">${shown.map(d=>`<code>${esc(d)}</code>`).join('')}</div>`
    + (tips.length ? `<div class="hint" style="margin-top:6px">${tips.join(' · ')}</div>` : '');
}

function assetIssueDetailHtml(it){
  const d = it.detail || {};
  const kind = it.kind || '';
  const grid = cells => `<div class="asset-meta-grid">${cells.filter(Boolean).join('')}</div>`;

  if(kind === 'empty'){
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('基准日', esc(d.expected || '—')),
    ]) + `<div class="asset-meta-note">该表尚无数据行，未参与新鲜度评分；请确认对应采集任务已执行成功，采集入库后重新查看即可。</div>`;
  }

  if(kind === 'freshness'){
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('最新日期', esc(d.latest || '—')),
      assetCell('基准日', esc(d.expected || '—')),
      assetCell('落后', `${esc(String(d.gap ?? '—'))} ${esc(d.unit || '')}`),
      assetCell('容差', `${esc(String(d.tol ?? '—'))} ${esc(d.unit || '')}`),
    ]) + `<div class="asset-meta-note">最新日期落后基准日 ${esc(String(d.gap ?? '—'))} ${esc(d.unit || '')}，超出容差 ${esc(String(d.tol ?? '—'))} ${esc(d.unit || '')}。</div>`;
  }

  if(kind === 'null_rate'){
    const w = d.window_from || d.window_to
      ? `${esc(d.window_from || '—')} ~ ${esc(d.window_to || '—')}${d.window_days ? `（${d.window_days} 个交易日）` : ''}`
      : '—';
    const dates = d.dates || [];
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('字段', `<code>${esc(d.column || '—')}</code>`),
      assetCell('空值率', `<span style="color:${d.null_pct >= 20 ? 'var(--tblr-red)' : 'var(--tblr-orange)'}">${esc(String(d.null_pct ?? '—'))}%</span>`),
      assetCell('空值 / 样本行数', `${_n(d.nulls)} / ${_n(d.total)}`),
      assetCell('统计窗口', w),
    ]) + `<div class="asset-meta-sec"><i class="ti ti-calendar-event" style="color:var(--tblr-orange)"></i> 空值出现的日期（${dates.length} 天）</div>`
      + assetDateChips(dates, {total: dates.length})
      + `<div class="hint" style="margin-top:8px">空值指该字段为 NULL 或空字符串；空值率 = 窗口内空值行数 / 窗口内样本行数。</div>`;
  }

  if(kind === 'continuity'){
    const missing = d.missing_dates || [];
    const w = d.window_from
      ? `${esc(d.window_from)} ~ ${esc(d.window_to)}（${_n(d.window_days)} 个交易日）`
      : `${_n(d.window_days)} 个交易日`;
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('检查窗口', w),
      assetCell('实有 / 应有', `${_n(d.actual_days)} / ${_n(d.window_days)} 天`),
      assetCell('缺口', `<span style="color:var(--tblr-orange)">${_n(d.missing_days)} 天</span>`),
    ]) + `<div class="asset-meta-sec"><i class="ti ti-calendar-stats" style="color:var(--tblr-orange)"></i> 缺失的交易日（${_n(d.missing_days)} 天）</div>`
      + assetDateChips(missing, {total: d.missing_days})
      + `<div class="hint" style="margin-top:8px">窗口以 A 股交易日历为全集，只列出该表应有但未入库的日期。</div>`;
  }

  if(kind === 'consistency'){
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('检查项', esc(d.label || '—')),
      assetCell('左表', `<code>${esc(d.left || it.table || '—')}</code>`),
      assetCell('右表', `<code>${esc(d.right || '—')}</code>`),
      assetCell('对账方式', esc(ASSET_CONSISTENCY_MODE[d.mode] || d.mode || '—')),
    ]) + `<div class="asset-meta-note">${esc(d.detail || it.msg || '')}</div>`;
  }

  if(kind === 'non_trading'){
    const dates = d.dates || [];
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('非 A 股交易日', `${_n(d.non_trading_days)} 天`),
    ]) + `<div class="asset-meta-sec"><i class="ti ti-calendar-event" style="color:var(--muted)"></i> 非 A 股交易日日期</div>`
      + assetDateChips(dates, {note: (d.non_trading_days || 0) > dates.length
          ? `共 ${_n(d.non_trading_days)} 天，此处显示最近 ${dates.length} 天` : ''})
      + `<div class="asset-meta-note">美债等海外源在 A 股休市日仍更新，汇合表会多出这些日期，属预期口径，不是脏数据。</div>`;
  }

  if(kind === 'interface_fail'){
    const by = d.by_interface || [];
    const recs = d.records || [];
    const rate = d.success_rate;
    const rateColor = rate >= 99 ? 'var(--tblr-green)' : rate >= 90 ? 'var(--tblr-orange)' : 'var(--tblr-red)';
    const byRows = by.map(x=>[
      esc(x.category || '—'),
      `<code style="font-size:11px">${esc(x.key || '—')}</code>`,
      esc(x.name || '—'),
      `<span style="color:${x.failed ? 'var(--tblr-orange)' : 'var(--ink)'}">${_n(x.failed)}</span>`,
      esc((x.last_run || '').slice(0,19) || '—'),
    ]);
    const recRows = recs.map(r=>[
      esc((r.run_time || '').slice(0,19) || '—'),
      esc(r.category || '—'),
      esc(r.name || r.key || '—'),
      `<div class="asset-issue-err">${esc(r.error || '—')}</div>`,
    ]);
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('统计窗口', `近 ${esc(String(d.window_days ?? '—'))} 天`),
      assetCell('调用 / 失败', `${_n(d.calls)} / ${_n(d.failed)}`),
      assetCell('成功率', `<span style="color:${rateColor}">${esc(String(rate ?? '—'))}%</span>`),
    ])
      + (byRows.length ? `<div class="asset-meta-sec"><i class="ti ti-plug" style="color:var(--tblr-orange)"></i> 失败接口汇总（${byRows.length} 个）</div>`
          + `<div class="asset-issue-scroll">${tbl(['分类','接口','名称','失败次数','最近失败'], byRows)}</div>` : '')
      + (recRows.length ? `<div class="asset-meta-sec"><i class="ti ti-list" style="color:var(--tblr-orange)"></i> 失败调用明细（最近 ${recRows.length} 条，共 ${_n(d.records_total ?? recRows.length)} 次）</div>`
          + `<div class="asset-issue-scroll">${tbl(['调用时间','分类','接口名称','错误信息'], recRows)}</div>` : '');
  }

  if(kind === 'task_fail'){
    const tasks = d.tasks || [];
    const rows = tasks.map(t=>{
      const param = t.params == null ? '' : (typeof t.params === 'string' ? t.params : JSON.stringify(t.params));
      const meta = [t.kind, t.category].filter(Boolean).join(' / ');
      const time = [t.queued_at, t.end_at].filter(Boolean).join(' → ');
      return [
        `<div style="font-weight:600;color:var(--ink)">${esc(t.name || '未命名任务')}</div>`
          + `<div class="hint"><code>${esc(t.id || '—')}</code>${meta ? ` · ${esc(meta)}` : ''}${t.trigger_type ? ` · 触发 ${esc(t.trigger_type)}` : ''}</div>`,
        `<span style="font-size:11.5px">${esc(time || '—')}</span>`,
        param ? `<code class="asset-issue-code">${esc(param)}</code>` : '<span class="hint">—</span>',
        `<div class="asset-issue-err">${esc(t.error || '—')}</div>`,
      ];
    });
    const names = d.task_name_counts || [];
    const nameSummary = names.length
      ? `<div class="asset-meta-sec"><i class="ti ti-list-check" style="color:var(--tblr-orange)"></i> 失败任务汇总</div>`
        + `<div class="asset-date-chips">${names.map(x=>`<code>${esc(x.name || '未命名任务')} × ${_n(x.count)}</code>`).join('')}</div>`
      : '';
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('统计窗口', `近 ${esc(String(d.window_days ?? '—'))} 天`),
      assetCell('任务总数', _n(d.total)),
      assetCell('失败数', `<span style="color:var(--tblr-orange)">${_n(d.failed)}</span>`),
    ])
      + nameSummary
      + (rows.length
          ? `<div class="asset-meta-sec"><i class="ti ti-alert-triangle" style="color:var(--tblr-red)"></i> 失败任务明细（${rows.length} 条${(d.tasks_total || 0) > rows.length ? `，共 ${_n(d.tasks_total)} 条` : ''}）</div>`
            + `<div class="asset-issue-scroll">${tbl(['任务名称 / ID','入队 → 结束','参数','错误信息'], rows)}</div>`
          : '<div class="hint">未查询到具体失败任务记录。</div>');
  }

  return `<div class="asset-meta-note">${esc(it.msg || '')}</div>`;
}

function assetIssueModal(idx){
  const Q = State.ASSETS.QUALITY;
  const it = (Q && Q.issues || [])[idx];
  if(!it) return;
  const color = ASSET_ISSUE_LEVEL_COLOR[it.level] || 'var(--muted)';
  byId('modalRoot').innerHTML = `<div class="modal-mask" data-asset-mask><div class="modal-box" style="width:min(980px,100%)">
    <div class="modal-head"><i class="ti ti-alert-triangle" style="color:${color}"></i>待处理问题明细
      <span class="hint" style="font-weight:400;margin-left:10px">${esc(assetIssueKind(it))}</span>
      <span class="hint" style="font-weight:400;margin-left:auto">${esc(it.table || '')}</span></div>
    <div class="modal-body">
      <div class="asset-meta-note" style="border-left-color:${color}">${assetStatusPill(it.level)}　${esc(it.msg || '')}</div>
      ${assetIssueDetailHtml(it)}
    </div>
    <div class="modal-foot"><button class="btn btn-sm" data-asset-modal-close>关闭</button></div>
  </div></div>`;
}

/* ==========================================================================
 * 视图一：数据表
 * ========================================================================== */
function assetTablesView(){
  const S = State.ASSETS, D = S.TABLES;
  if(!D) return assetPlaceholder('tables', '数据表', S.ERR.tables);
  const T = D.totals, G = D.groups;
  const head = statRow(
    statCard('table','ic-blue',fmt(T.table_count),'数据表','业务 + 运维','t-blue')+
    statCard('rows','ic-green',fmt(T.row_count),'总行数','现场 COUNT 统计','t-blue')+
    statCard('database','ic-purple',assetMib(T.size_bytes),'占用体积','表 + 索引','t-blue')+
    statCard('binary-tree','ic-orange',fmt(T.index_count)+' / '+fmt(T.trigger_count),'索引 / 触发器','显式索引，不含主键自动索引','t-blue')
  );

  // 分组概览：每组的行数与体积占比
  const totalBytes = Math.max(1, T.size_bytes);
  const groupCards = G.map(g=>{
    const share = Math.round(g.size_bytes*1000/totalBytes)/10;
    return `<div style="border:1px solid var(--line);border-radius:9px;padding:11px 13px;background:var(--card)">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px">
        <b style="font-size:12.5px;color:var(--ink);font-weight:600">${esc(g.name)}</b>
        <span class="hint" style="margin-left:auto">${g.table_count} 表</span>
      </div>
      <div style="font-size:17px;font-weight:700;color:var(--ink);line-height:1.2">${fmt(g.row_count)} <span style="font-size:11px;font-weight:400;color:var(--muted)">行</span></div>
      <div class="hint" style="margin:3px 0 6px">${assetMib(g.size_bytes)} · 占 ${share}%</div>
      ${assetBar(share)}
    </div>`;
  }).join('');

  // 筛选与排序
  const opts = G.map(g=>`<option value="${g.key}" ${S.GROUP===g.key?'selected':''}>${esc(g.name)}（${g.table_count}）</option>`).join('');
  const bar = `<div class="ctl-params" style="margin-bottom:12px;flex-wrap:wrap">
    <label class="prec-field">分组</label>
    <select class="form-select" style="width:190px" data-asset-group><option value="">全部分组（${T.table_count}）</option>${opts}</select>
    <label class="prec-field">排序</label>
    <select class="form-select" style="width:130px" data-asset-sort>
      <option value="size" ${S.SORT==='size'?'selected':''}>按体积</option>
      <option value="rows" ${S.SORT==='rows'?'selected':''}>按行数</option>
      <option value="name" ${S.SORT==='name'?'selected':''}>按表名</option>
    </select>
    <span class="hint">体积含该表索引；点表名查看字段、索引与触发器</span>
    ${assetRefreshBtn('tables')}
  </div>`;

  const list = D.tables.filter(t=>!S.GROUP || t.group===S.GROUP).sort((a,b)=>{
    if(S.SORT==='rows') return b.rows - a.rows;
    if(S.SORT==='name') return a.name.localeCompare(b.name);
    return b.size_bytes - a.size_bytes;
  });
  const rows = list.map(t=>[
    `<code class="asset-tbl-link" data-asset-table="${esc(t.name)}" title="查看字段、索引与触发器">${esc(t.name)}</code>`,
    esc(t.group_name),
    fmt(t.rows),
    assetMib(t.size_bytes),
    String(t.column_count),
    String(t.index_count),
    t.trigger_count ? String(t.trigger_count) : '—',
    t.span ? `${esc(t.span.oldest)} → ${esc(t.span.latest)}` : '—',
    `<span class="hint">${esc(t.purpose||'')}</span>`,
  ]);
  const table = tbl(['表名','分组','行数','体积','列','索引','触发器','数据范围','用途'], rows);

  return head
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-layers-intersect" style="color:var(--blue)"></i> 分层概览</h3>`
      + `<span class="sub">${G.length} 个分组 · 共 ${_n(T.row_count)} 行 / ${assetMib(T.size_bytes)}</span></div>`
      + `<div class="card-body"><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px">${groupCards}</div></div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> 表清单</h3>`
      + `<span class="sub">共 ${list.length} 张 · 页 ${D.database.page_count.toLocaleString()} 个 · 空闲 ${D.database.freelist_pages.toLocaleString()} · 日志 ${esc(D.database.journal_mode)}</span>`
      + `<span class="hint" style="margin-left:auto">生成于 ${esc(D.generated_at)}</span></div>`
      + `<div class="card-body">${bar}${table}</div></div>`;
}
const _n = n => Number(n||0).toLocaleString('zh-CN');

/* ==========================================================================
 * 视图二：采集指标
 * ========================================================================== */
function assetMetricsView(){
  const S = State.ASSETS, D = S.METRICS;
  if(!D) return assetPlaceholder('metrics', '采集指标', S.ERR.metrics);
  const M = D.macro, V = D.derived, E = D.etf, I = D.index;

  const head = statRow(
    statCard('chart-area','ic-blue',fmt(M.count),'宏观采集值',`${_n(M.periods)} 期 · 最新 ${esc(M.latest||'—')}`,'t-blue')+
    statCard('calculator','ic-green',fmt(V.count),'宏观指标',`${_n(V.periods)} 期`,'t-blue')+
    statCard('coins','ic-purple',fmt(E.code_count),'ETF 标的',`${_n(E.day_count)} 交易日 · 最新 ${esc(E.latest||'—')}`,'t-blue')+
    statCard('chart-dots','ic-orange',fmt(I.code_count),'指数标的',`${_n(I.day_count)} 交易日 · 最新 ${esc(I.latest||'—')}`,'t-blue')
  );

  const macroRows = (M.indicators||[]).map(x=>[
    `<code style="font-size:11.5px">${esc(x.code)}</code>`, esc(x.name||''), esc(x.unit||'—'),
    String(x.periods), `${esc(x.oldest||'—')} → ${esc(x.latest||'—')}`, esc((x.updated||'').slice(0,16)),
  ]);
  const derivedRows = (V.indicators||[]).map(x=>[
    `<code style="font-size:11.5px">${esc(x.code)}</code>`, esc(x.name||''), esc(x.grp||'—'),
    esc(x.unit||'—'), String(x.periods), `${esc(x.oldest||'—')} → ${esc(x.latest||'—')}`,
  ]);

  /* 备注只对口径特殊的源给一句说明，其余留空——表格里塞满「—」反而看不清重点 */
  const TRADE_NOTE = {
    margin: 'T+1 披露，晚一个交易日属正常',
    snapshot: '18:00 单独采集，仅保留近期交易日',
  };
  const tradeRows = (D.trade||[]).map(x=>[
    esc(x.name), `<code style="font-size:11.5px">${esc(x.table)}</code>`,
    fmt(x.rows), String(x.days), `${esc(x.oldest||'—')} → ${esc(x.latest||'—')}`,
    TRADE_NOTE[x.code] ? `<span class="hint">${TRADE_NOTE[x.code]}</span>` : '',
  ]);

  const staleTip = E.stale_count
    ? `<span class="hint" style="color:var(--tblr-orange)">${E.stale_count} 只标的落后于最新交易日：${esc(E.stale_codes.map(c=>c.code).join('、'))}</span>`
    : `<span class="hint">全部标的已跟上最新交易日</span>`;

  const ifaceRows = (D.interfaces||[]).map(x=>[
    esc(x.category), `<code style="font-size:11px">${esc(x.key)}</code>`, esc(x.name||''),
    fmt(x.calls), fmt(x.success), fmt(x.failed),
    `<span style="color:${x.success_rate>=99?'var(--tblr-green)':x.success_rate>=90?'var(--tblr-orange)':'var(--tblr-red)'}">${x.success_rate}%</span>`,
    (x.avg_sec||0).toFixed(3)+' s', esc((x.last_run||'').slice(0,16)),
  ]);

  return head
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-coins" style="color:var(--blue)"></i> ETF 与指数覆盖</h3>`
      + `${assetRefreshBtn('metrics')}</div><div class="card-body"><div class="grid-2">`
      + `<div><div class="hint" style="margin-bottom:6px">ETF：${E.code_count} 只 · ${_n(E.row_count)} 行 · ${esc(E.oldest||'—')} 起</div>${staleTip}</div>`
      + `<div><div class="hint" style="margin-bottom:6px">指数：${I.code_count} 个 · ${_n(I.row_count)} 行 · ${esc(I.oldest||'—')} 起</div>`
      + `<span class="hint">最新 ${esc(I.latest||'—')}，${I.stale_count?'<span style="color:var(--tblr-orange)">'+I.stale_count+' 个标的落后</span>':'全部标的已跟上'}</span></div>`
      + `</div></div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-scale" style="color:var(--orange)"></i> 交易各源覆盖</h3>`
      + `<span class="sub">按表聚合 · ${(D.trade||[]).length} 张交易表</span></div>`
      + `<div class="card-body">${tbl(['数据源','表','行数','交易日','覆盖区间','备注'], tradeRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-chart-area" style="color:var(--blue)"></i> 宏观采集值（${M.count}）</h3>`
      + `<span class="sub">接口直接采集的原始值 · 一行一个指标 · 期数即覆盖的统计期个数</span></div>`
      + `<div class="card-body" style="max-height:420px;overflow:auto">${tbl(['代码','名称','单位','期数','统计期范围','最近采集'], macroRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-calculator" style="color:var(--ok)"></i> 宏观指标（${V.count}）</h3>`
      + `<span class="sub">由宏观采集值按公式算出，与采集值分表存放；公式口径见数据处理模块</span></div>`
      + `<div class="card-body">${tbl(['代码','名称','分组','单位','期数','统计期范围'], derivedRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-plug" style="color:var(--blue)"></i> 接口健康（近 ${D.window_days} 天）</h3>`
      + `<span class="sub">${(D.interfaces||[]).length} 个接口 · 成功率与平均耗时</span></div>`
      + `<div class="card-body" style="max-height:420px;overflow:auto">${tbl(['分类','接口','名称','调用','成功','失败','成功率','平均耗时','最近调用'], ifaceRows)}</div></div>`;
}

/* ==========================================================================
 * 视图三：数据质量
 * ========================================================================== */
function assetQualityView(){
  const S = State.ASSETS, Q = S.QUALITY;
  if(!Q) return assetPlaceholder('quality', '数据质量', S.ERR.quality);

  const gradeColor = assetColor(Q.score);
  const hero = `<div class="card"><div class="card-header">
      <h3><i class="ti ti-shield-check" style="color:${gradeColor}"></i> 数据质量总评</h3>
      <span class="sub">基准日 ${esc(Q.as_of)} · 交易日历${Q.calendar_ready?'已就绪':'不可用（退回自然日）'} · 生成于 ${esc(Q.generated_at)}</span>
      <span class="hint" style="margin-left:auto">采集健康窗口</span>
      <select class="form-select" style="width:96px" data-asset-qdays>
        ${[7,30,90].map(d=>`<option value="${d}" ${S.QDAYS===d?'selected':''}>${d} 天</option>`).join('')}
      </select>
      ${assetRefreshBtn('quality')}
    </div>
    <div class="card-body">
      <div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap">
        <div style="min-width:120px">
          <div style="font-size:38px;font-weight:700;color:${gradeColor};line-height:1">${Q.score.toFixed(1)}</div>
          <div class="hint" style="margin-top:4px">综合得分 · 等级 ${esc(Q.grade)}</div>
        </div>
        <div style="flex:1;min-width:320px;display:grid;gap:9px">
          ${Q.dimensions.map(d=>`<div>
            <div style="display:flex;align-items:baseline;gap:8px;font-size:12px">
              <b style="color:var(--ink);font-weight:600">${esc(d.name)}</b>
              <span class="hint">权重 ${Math.round(d.weight*100)}%</span>
              <span style="margin-left:auto;color:${assetColor(d.score)};font-weight:600">${d.score.toFixed(1)}</span>
            </div>
            <div style="margin:3px 0 2px">${assetBar(d.score)}</div>
            <div class="hint">${esc(d.hint)}</div>
          </div>`).join('')}
        </div>
      </div>
    </div></div>`;

  const issueCard = Q.issues.length
    ? `<div class="card"><div class="card-header"><h3><i class="ti ti-alert-triangle" style="color:var(--tblr-orange)"></i> 待处理问题（${Q.issues.length}）</h3>`
      + `<span class="sub">按严重程度排序 · 说明项不扣分 · 点击问题查看具体明细</span></div><div class="card-body" style="padding:6px 14px">`
      + Q.issues.map((i,idx)=>`<div class="asset-issue-row" data-asset-issue="${idx}" role="button" tabindex="0" title="点击查看具体明细">`
        + `<span class="asset-issue-lvl">${assetStatusPill(i.level)}</span>`
        + `<code class="asset-issue-tbl">${esc(i.table || '—')}</code>`
        + `<span class="asset-issue-msg">${esc(i.msg)}</span>`
        + `<span class="asset-issue-more">明细 <i class="ti ti-chevron-right"></i></span></div>`).join('')
      + `</div></div>`
    : `<div class="card"><div class="card-body"><div class="hint">未发现数据质量问题，五个维度全部达标。</div></div></div>`;

  const freshRows = Q.freshness.map(f=>[
    esc(f.label), `<code style="font-size:11.5px">${esc(f.table)}</code>`,
    esc(f.latest||'—'), esc(f.expected),
    `<span style="color:${assetColor(f.score)}">${f.gap==null?'—':f.gap+' '+f.unit}</span>`,
    `容差 ${f.tol} ${esc(f.unit)}`, assetStatusPill(f.status),
  ]);

  const completeRows = [];
  Q.completeness.forEach(c=>{
    c.columns.forEach((col,i)=>{
      completeRows.push([
        i===0 ? esc(c.label) : '', i===0 ? `<code style="font-size:11.5px">${esc(c.table)}</code>` : '',
        `<code style="font-size:11.5px">${esc(col.column)}</code>`,
        `${_n(c.rows)} 行（${esc(c.since)} 起）`,
        `<span style="color:${col.null_pct>=5?'var(--tblr-orange)':'var(--ink)'}">${col.null_pct}%</span>`,
        i===0 ? assetBar(c.score) : '',
      ]);
    });
  });

  const contRows = Q.continuity.map(c=>[
    esc(c.label), `<code style="font-size:11.5px">${esc(c.table)}</code>`,
    String(c.window_days), String(c.actual_days),
    `<span style="color:${c.missing_days?'var(--tblr-orange)':'var(--ink)'}">${c.missing_days}</span>`,
    `<span class="hint">${esc((c.missing_sample||[]).join('、')||'—')}</span>`,
    assetBar(c.score),
  ]);

  const consRows = Q.consistency.map(c=>[
    esc(c.label), `<code style="font-size:11.5px">${esc(c.left)}</code>`,
    esc(c.right), assetStatusPill(c.ok?'ok':'warn'), esc(c.detail),
  ]);

  const P = Q.pipeline;
  const pipelineCard = `<div class="card"><div class="card-header"><h3><i class="ti ti-activity" style="color:var(--blue)"></i> 采集健康（近 ${P.window_days} 天）</h3></div>`
    + `<div class="card-body"><div style="display:flex;gap:26px;flex-wrap:wrap;font-size:12px">`
    + `<div><div class="hint">接口调用</div><div style="font-size:18px;font-weight:600;color:var(--ink)">${_n(P.calls)}</div></div>`
    + `<div><div class="hint">失败</div><div style="font-size:18px;font-weight:600;color:${P.failed?'var(--tblr-orange)':'var(--ink)'}">${_n(P.failed)}</div></div>`
    + `<div><div class="hint">成功率</div><div style="font-size:18px;font-weight:600;color:${assetColor(P.success_rate)}">${P.success_rate}%</div></div>`
    + `<div><div class="hint">任务执行 / 失败</div><div style="font-size:18px;font-weight:600;color:var(--ink)">${_n(P.task_total)} / ${_n(P.task_failed)}</div></div>`
    + `</div></div></div>`;

  return hero
    + issueCard
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-clock" style="color:var(--blue)"></i> 新鲜度</h3>`
      + `<span class="sub">最新日期与基准日的差距</span></div>`
      + `<div class="card-body">${tbl(['数据类','表','最新','基准日','落后','容差','状态'], freshRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-circle-check" style="color:var(--ok)"></i> 完整性</h3>`
      + `<span class="sub">关键字段空值率 · 仅统计近 60 个 A 股交易日</span></div>`
      + `<div class="card-body">${tbl(['数据类','表','字段','样本','空值率','该表评分'], completeRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-calendar-stats" style="color:var(--blue)"></i> 连续性</h3>`
      + `<span class="sub">近 250 个交易日里的缺口</span></div>`
      + `<div class="card-body">${tbl(['数据类','表','应有','实有','缺口','缺口样例','评分'], contRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-git-compare" style="color:var(--purple, #7c5cff)"></i> 一致性</h3>`
      + `<span class="sub">汇总表与源表对账</span></div>`
      + `<div class="card-body">${tbl(['检查项','左表','右表','结果','详情'], consRows)}</div></div>`
    + pipelineCard
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-info-circle" style="color:var(--muted)"></i> 口径说明</h3></div>`
      + `<div class="card-body"><div class="hint" style="line-height:1.8">`
      + `新鲜度按「交易日」计差，非自然日；基准日取磁盘交易日历中最近一个已收盘交易日，15:30 前不把当天算作应收。<br>`
      + `完整性只统计近 60 个 A 股交易日——美债等海外源在 A 股休市日仍更新，汇合表里的非交易日行必然缺列，计入会误判。<br>`
      + `连续性以 A 股交易日历为全集；两融 T+1 披露，容差为 1 个交易日。<br>`
      + `一致性对账行数、日期覆盖与看板快照版本；快照落后不算数据错误，只说明看板会重算一次。`
      + `</div></div></div>`;
}

/* 挂到 VIEWS：09-views.js 先加载，此处追加三个视图 */
Object.assign(VIEWS, {
  'assets-tables': assetTablesView,
  'assets-metrics': assetMetricsView,
  'assets-quality': assetQualityView,
});

/* ==========================================================================
 * 交互：用 data-asset-* 独立绑定，避免与主委托的 data-act 冲突
 * ========================================================================== */
document.addEventListener('change', e=>{
  const t = e.target;
  if(t.matches('[data-asset-group]')){
    State.ASSETS.GROUP = t.value;
    rerenderView('assets-tables');
  }else if(t.matches('[data-asset-sort]')){
    State.ASSETS.SORT = t.value;
    rerenderView('assets-tables');
  }else if(t.matches('[data-asset-qdays]')){
    State.ASSETS.QDAYS = Number(t.value) || 7;
    // 不先清空 QUALITY：旧数据保留到新数据返回，避免加载期间点击问题行读不到明细
    loadAssetsQuality(true).then(()=>{
      if(State.curView === 'assets-quality') rerenderView('assets-quality');
    });
  }
});

document.addEventListener('click', e=>{
  // 问题明细弹窗：点击问题行打开，弹窗内复用遮罩/关闭按钮收起
  const issue = e.target.closest('[data-asset-issue]');
  if(issue){ assetIssueModal(Number(issue.dataset.assetIssue)); return; }
  // 表明细弹窗：点表名打开，点遮罩/关闭按钮收起
  const link = e.target.closest('[data-asset-table]');
  if(link){ assetTableModal(link.dataset.assetTable); return; }
  if(e.target.closest('[data-asset-modal-close]') || e.target.matches('[data-asset-mask]')){ closeAssetModal(); return; }

  const btn = e.target.closest('[data-asset-refresh]');
  if(!btn) return;
  const kind = btn.dataset.assetRefresh;
  if(kind==='tables') loadAssetsTables(true).then(()=>rerenderView('assets-tables'));
  else if(kind==='metrics') loadAssetsMetrics(true).then(()=>rerenderView('assets-metrics'));
  else if(kind==='quality') loadAssetsQuality(true).then(()=>rerenderView('assets-quality'));
  else loadAssetView('assets-'+kind);
});

document.addEventListener('keydown', e=>{
  const row = e.target.closest ? e.target.closest('[data-asset-issue]') : null;
  if(row && (e.key === 'Enter' || e.key === ' ')){
    e.preventDefault();
    assetIssueModal(Number(row.dataset.assetIssue));
    return;
  }
  if(e.key === 'Escape' && byId('modalRoot')?.querySelector('[data-asset-mask]')) closeAssetModal();
});
;

/* ===== 13-init.js ===== */
/* ===== 13-init.js · 身份与角色导航 + 应用初始化 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 身份与角色导航 ---------------- */
async function loadIdentity(){
  if(!AUTH_ON) return;
  try { State.AUTH = await api('/api/auth/me'); }
  catch(e){ console.warn('loadIdentity', e); }
}
function applyIdentity(){
  if(!AUTH_ON) return;
  // 管理员才把「用户管理」挂到运维监控导航下
  if(isAdmin() && !NAV.ops.groups.some(g=>g.cap==='权限管理')){
    NAV.ops.groups.push({cap:'权限管理',items:[{id:'users',name:'用户管理',icon:'users'}]});
  }
  const bar = byId('hdAuth');
  if(bar){
    bar.innerHTML = `<div class="hd-auth">` + (isPreview()
      ? `<div class="hd-chip"><i class="ti ti-eye" style="font-size:13px"></i> 预览模式</div><button class="btn btn-sm" data-act="auth-login">登录</button>`
      // 「改密」不再占用顶栏按钮位：整块用户信息就是入口（title + 键盘可达），
      // 既保留改密能力，又让窄屏顶栏少一个按钮（原先会把状态标签挤成两行）。
      : `<button type="button" class="hd-chip" data-act="auth-change-password" title="修改密码"><i class="ti ti-user" style="font-size:13px"></i> ${esc(State.AUTH.display_name||State.AUTH.username)} · ${esc(State.AUTH.role_name||State.AUTH.role)}</button><button class="btn btn-sm" data-act="auth-logout">退出</button>`) + `</div>`;
  }
  $$('#topMods .mod').forEach(el=>{ el.style.display = canMod(el.dataset.mod) ? '' : 'none'; });
  if(isPreview() && !canMod(State.curMod)){ State.curMod = 'dashboard'; State.curView = 'dashmacro'; }
}
/* 预览模式只加载看板必需的只读接口，不走采集/监控/调度那一整串 */
async function fillPreviewData(){
  await Promise.allSettled([loadCatalog(), loadDashboard()]);
  $('#hdDate').textContent = State.LAST ? ('交易日 ' + State.LAST) : '—';
  renderViews();
  if(State.curView && State.curView.startsWith('dash')) renderDash();
  window.__APP_DATA_READY = true;
}

/* ==========================================================================
 * 初始化
 * ========================================================================== */
$('#hdDate').textContent = State.LAST ? ('交易日 ' + State.LAST) : '—';
$('#hdTime').textContent = nowStamp();
setInterval(()=>{ $('#hdTime').textContent = nowStamp(); },1000);
bindEvents();
(async function init(){
  // 首屏只等 /api/status（约 0.3 秒）就先渲染骨架，其余数据后台补齐后原地重渲染。
  // 之前要等 6 个接口全部返回才 render，其中 /api/catalog 会现拉东方财富全量
  // ETF 列表（16 页、十几秒），页面就一直是白屏。
  window.__APP_DATA_READY = false;
  await loadIdentity();
  applyIdentity();
  await loadStatus();
  $('#hdDate').textContent = State.LAST ? ('交易日 ' + State.LAST) : '—';
  buildSidebar();
  renderViews();
  applyDefaultRanges();
  switchView(isPreview() ? 'dashmacro' : 'ovCollect');
  // 预览用户不轮询采集日志/卡片，也不拉配置与监控接口
  if(isPreview()){
    await fillPreviewData();
    return;
  }
  // 预热日志面板
  pollLiveOnce();
  setInterval(pollLiveOnce, 4000);
  // 采集数量卡片定时刷新（后台定时调度完成后自动更新，无需手动刷新页面）
  setInterval(()=>{ if(State.curView==='console') refreshSummaryCards(); }, 5000);
  // 其余基础数据后台加载，不阻塞首屏
  fillDeferredData();
})();

/* 看板日期控件默认区间（依赖 status 里的最近交易日）；只补空值，不覆盖用户已选/快捷范围。
 * 起始日按该视图高亮的快捷区间回推（估值与宏观维度默认近3年，其余默认近1年），
 * 保证首屏请求带上的 start/end 与 months 一致，走后端窗口归一化命中预生成快照。 */
function applyDefaultRanges(){
  if(!State.LAST) return;
  $$('[data-range-start]').forEach(x=>{
    if(x.value) return;
    const view = x.closest('.view') || x.closest('[id^="v-"]');
    const months = readQuickMonths(view, 12);
    const st = new Date(State.LAST); st.setMonth(st.getMonth()-months);
    x.value = st.toISOString().slice(0,10);
  });
  $$('[data-range-end]').forEach(x=>{ if(!x.value) x.value = State.LAST; });
}

/* 首屏之后的补充数据：目录、各类配置、交易快照、调度窗口、监控总览 */
async function fillDeferredData(){
  await Promise.allSettled([loadCatalog(), loadConfigs(), loadTradeLatest(),
                            loadDashboardMeta(), loadScheduleWindows(), loadScheduledTasks(),
                            loadMonitor(['overview']), loadOverviewSummary(14)]);
  $('#hdDate').textContent = State.LAST ? ('交易日 ' + State.LAST) : '—';
  // 所有视图都要按补齐后的数据重渲染：首屏骨架渲染时目录/配置还是空的，
  // 只重渲染当前视图会让其它页停留在空表格上（切过去也不会自愈）。
  renderViews();
  // renderViews() 整体重建了 #views 内所有视图的 DOM，两个后果要一起处理：
  // ① 重建后的骨架是新节点，原先在这些视图里发起的异步取数回调会指向已被丢弃的
  //    旧节点（ETF 计算页会永远停在「加载中…」，必须手动切走再切回才出数据）；
  // ② 首屏之后用户已经切到别的视图时，不能因为重建把他弹回默认页。
  // 所以按重建后的 curView 重跑一次 switchView，由视图自己的进入钩子重新取数。
  // 首屏尚未完成时 curView 还是初始值，而 init 里的 switchView('ovCollect')
  // 会在本次 await 让出主线程后才执行，此时不重复触发，交给它。
  if(State.curView && State.curView !== 'ovCollect'){
    switchView(State.curView);
  } else {
    if(State.curView==='ovCollect') renderOverview();
  }
  if(State.curView && State.curView.startsWith('dash')) renderDash();   // 重建 DOM 后重画图表
  // 总览净流入卡片：renderViews() 重建了骨架，且 catalog 等慢接口可能耗时数十秒，
  // 期间 60ms 的 switchView 钩子早已结束。这里在 DOM 重建后无条件补跑一次取数，
  // 否则卡片会一直停在「加载中…」。内置序号作废机制保证重复调用不串数据。
  if(State.curView==='ovCollect'){ loadOverviewFlow(); loadOverviewMarketWatch(); }
  // 供自动化测试与「数据是否就绪」判断使用：补齐并重渲染后才置 true
  window.__APP_DATA_READY = true;
}
;
