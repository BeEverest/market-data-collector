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
function initChart(node){
  const ins = echarts.getInstanceByDom(node) || echarts.init(node);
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
   AUTH_ON=false 是历史兼容性开关（测试场景），此时所有模块照常可见。 */
const AUTH_ON = window.__AUTH_ENABLED__ === true;
const ALL_MODULES = ['overview','collect','derived','dashboard','ops','users'];
let AUTH = {id:null, username:null, display_name:'预览用户',
            role:'preview', role_name:'预览用户', modules:['dashboard']};
let AUTH_USERS = [];
const authModules = () => AUTH_ON ? (AUTH.modules||[]) : ALL_MODULES;
const canMod = mod => authModules().includes(mod);
const isPreview = () => AUTH_ON && AUTH.role==='preview';
const isAdmin = () => !AUTH_ON || AUTH.role==='admin';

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

/* 全局数据：从真实 API 加载后填充（视图函数读取这些变量） */
let S = { last_run:{}, last_counts:{}, failed_total:0, today_calls:0, macro_rows:0, macro_indicators:0,
  etf_rows:0, etf_codes:0, index_rows:0, index_codes:0, trade_rows:0, trade_raw_rows:{},
  today_new:{}, scheduler:{enabled:false,time:'',run_type:'full',macro_lookback_months:2,next_run:'-',history:[]},
  running:false, server_time:'', last_trade_date:'' };
let DB = { macro:{charts:[]}, macro_us:{charts:[]}, fund:{charts:[]}, etf:{charts:[]},
           trade:{charts:[]}, bond:{charts:[],terms:[],default_terms:[]},
           valuation:{charts:[],summary:{}} };
/* 定时调度采集窗口：从后端按真实配置计算，前端不硬编码 */
let SCHED_WINDOWS = {macro:{start:'',end:'',months:1}, etf:{start:'',end:'',days:1}, index:{start:'',end:''}, trade:{start:'',end:''}, last_trade_date:''};
async function loadScheduleWindows(){
  try { SCHED_WINDOWS = await api('/api/schedule-windows'); } catch(e){ console.warn('loadScheduleWindows', e); }
}
/* 可管理的定时任务清单：任务类型/参数提示全部来自后端目录，前端不硬编码 */
let SCHED_TASKS = {tasks:[], kinds:[]};
async function loadScheduledTasks(){
  try { SCHED_TASKS = await api('/api/scheduled-tasks'); } catch(e){ console.warn('loadScheduledTasks', e); }
}
let LAST = '', WEEK_START = '';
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
/* 本地自然日：运维监控按运行日期筛选，需覆盖当日（不能截到最近交易日） */
const TODAY = (()=>{const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;})();
/* 定时调度宏观滚动窗口：当前月往前 lookback 个月（默认 2），返回 YYYY-MM 起止 */
function macroSchedWindow(){
  const lb = Number(S.scheduler?.macro_lookback_months ?? 2);
  const end = CURRENT_MONTH;
  const [y,mo] = end.split('-').map(Number);
  const total = y*12 + (mo-1) - Math.max(0,Math.min(lb,12));
  const start = `${Math.floor(total/12).toString().padStart(4,'0')}-${(total%12+1).toString().padStart(2,'0')}`;
  return {start, end};
}
let MACRO_INDS = [], ETF_ITEMS = [], INDEX_ITEMS = [], TRADE_LATEST = [];
let TRADE_CFG = {sources:[], start_date:'', end_date:'', catalog:[]};
let OV_SUMMARY = null;  // 总览一屏汇总：资产细分 / 当日完成度 / 每日采集 / 最近任务
let MONITOR_DATA = {overview:[],failures:[],health:[],detail:[],stats:[]};
let MONITOR_RAW = {overview:[],failures:[],health:[],detail:[],stats:[]};
const MONITOR_STATE = Object.fromEntries(['overview','failures','health','detail','stats'].map(k=>
  [k,{page:1,size:25,keyword:'',run_type:'',category:'',subcode:'',status:'',start:'',end:''}]));
/* 看板接口耗时监控：与采集监控独立的数据与筛选状态 */
let TIMING_SUMMARY = null;
let TIMING_DATA = {rows:[],total:0,pages:1,page:1,page_size:25};
const TIMING_STATE = {page:1,size:25,keyword:'',cache_status:'',start:'',end:''};
// 批量删除：只存当前页可见的 biz_key，翻页/筛选后由 loadApiTiming 自动求交集清理
const TIMING_SELECTED = new Set();
// 调用明细默认查最近 3 天（含今天）；与 shiftDate / 后端 req_date 口径一致
const TIMING_DEFAULT_START = shiftDate(TODAY, -2);
const PREVIEW_STATE = Object.fromEntries(['macro','etf','index','trade','files'].map(k=>
  [k,{page:1,size:25,pages:1,total:0,code:'',start:'',end:'',order:'desc'}]));
let DATA_TABS = {macro:[['日期','指标代码','指标名称','数值','单位','数据源','采集时间'],[]],
  etf:[['交易日期','基金代码','基金简称','份额(亿份)','单位净值(元)','净流入(亿元)','采集时间'],[]],
  index:[['交易日期','指数代码','指数名称','开盘价','最高价','最低价','收盘价','涨跌幅(%)','采集时间'],[]],
  trade:[[],[]],
  files:[['文件名','大小(KB)','修改时间','操作'],[]]};
let CATALOG = {macro:[],etf:[],index:[]};
let ETF_CFG = {codes:[],items:[]}, INDEX_CFG = {codes:[],items:[],start_date:'',end_date:'',lookback_days:1};
// ETF 标的配置的本地分页/查询状态
const ETF_CFG_STATE = {page:1, size:10, keyword:'', tag:''};
let MACRO_CFG = {start:'',end:''};
let DERIVED_ROWS = [], DERIVED_MONTH = CURRENT_MONTH;
let liveLogSeq = 0;
const LIVE_DOM_LIMIT = 10000;
/* 已渲染日志的内存副本：renderViews() 会重建全部视图 DOM（含 #logBody），
   若不回放，首屏 poll 消费掉的日志会永久丢失（seq 已推进，增量再拉不到）。 */
const LIVE_LOG_BUFFER = [];
const num = v => (v==null || v==='' ? '—' : (typeof v === 'number' ? (Number.isInteger(v)?fmt(v):v.toLocaleString('zh-CN',{maximumFractionDigits:2})) : v));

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
const ETF_TAG_OPTIONS = ["汇金", "上证50", "沪深300", "中证A500", "中证1000", "科创50", "创业板", "黄金", "宽基"];
let ETF_TAG_EDIT_PICK = [];
function openEtfTagEditor(idx){
  const item = (ETF_CFG.items||[])[idx]; if(!item) return;
  const opts = ETF_CFG.tag_options||ETF_TAG_OPTIONS;
  const cur = item.tags||[];
  const curSet = new Set(cur);
  // 配置中已有的非枚举标签也一并展示，避免编辑其它标的时静默丢失
  const extra = cur.filter(t=>!opts.includes(t));
  const all = [...opts, ...extra];
  ETF_TAG_EDIT_PICK = cur.slice();
  const body = `<div class="etf-tag-picker" style="display:flex;flex-wrap:wrap;gap:9px 16px;padding:4px 0">
    ${all.map(t=>`<label style="display:inline-flex;align-items:center;gap:5px;font-size:13px;cursor:pointer"><input type="checkbox" value="${esc(t)}" ${curSet.has(t)?'checked':''} style="width:auto"> ${esc(t)}${extra.includes(t)?' <small style="color:#8fa6c4">(历史)</small>':''}</label>`).join('')}
  </div><p class="hint" style="margin-top:10px">可多选，保存后立即写入配置；看板「汇金」「黄金」「宽基」维度按此标签归类。</p>`;
  modal(`配置标签 · ${item.code}${item.name?' '+item.name:''}`, body, ()=>{
    item.tags = ETF_TAG_EDIT_PICK.slice();
    saveEtfConfigUI(byId('v-etfcfg'), true).then(ok=>{
      if(ok){ rerenderView('etfcfg'); toast(`已更新 ${item.code} 的标签`,'ok'); }
    });
  }, '保存标签');
  byId('modalRoot').querySelectorAll('.etf-tag-picker input').forEach(el=>{
    el.addEventListener('change', ()=>{
      ETF_TAG_EDIT_PICK = [...byId('modalRoot').querySelectorAll('.etf-tag-picker input:checked')].map(x=>x.value);
    });
  });
}

/* 新增 ETF：代码 / 名称 / 标签(多选) / 上市日期 一次填齐，全部写入 SQLite */
let ETF_ADD_DRAFT = {};
function openEtfAddModal(preCode=''){
  const opts = ETF_CFG.tag_options||ETF_TAG_OPTIONS;
  ETF_ADD_DRAFT = {code:preCode||'', name:'', listing:'', tags:[]};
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
    const {code, name, listing, tags} = ETF_ADD_DRAFT;
    if(!/^\d{1,6}$/.test(code)){ toast('请输入 1~6 位数字的基金代码','warn'); return; }
    const normalized = code.padStart(6,'0');
    if((ETF_CFG.items||[]).some(x=>x.code===normalized)){ toast(`${normalized} 已存在`,'warn'); return; }
    if(!name){ toast('请填写基金名称','warn'); return; }
    // 一次性构造完整标的并整体提交，确保四项都落到 SQLite
    ETF_CFG.items = ETF_CFG.items||[];
    ETF_CFG.items.push({code:normalized, name, listing_date:listing, tags});
    saveEtfConfigUI(byId('v-etfcfg'), true).then(ok=>{
      if(ok){ rerenderView('etfcfg'); toast(`已新增 ${normalized} ${name}`,'ok'); }
      else { ETF_CFG.items = ETF_CFG.items.filter(x=>x.code!==normalized); rerenderView('etfcfg'); }
    });
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    ETF_ADD_DRAFT.code = (root.querySelector('[data-add-code]')?.value||'').trim();
    ETF_ADD_DRAFT.name = (root.querySelector('[data-add-name]')?.value||'').trim();
    ETF_ADD_DRAFT.listing = (root.querySelector('[data-add-listing]')?.value||'').trim();
    ETF_ADD_DRAFT.tags = [...root.querySelectorAll('.etf-tag-picker input:checked')].map(x=>x.value);
  };
  root.querySelectorAll('input').forEach(el=>{
    el.addEventListener('input', sync);
    el.addEventListener('change', sync);
  });
  root.querySelector('[data-add-code]')?.focus();
}

/* 新增宏观指标：代码/名称/类别/数据源/频率 弹窗填写 */
let MACRO_ADD_DRAFT = {};
function openMacroAddModal(){
  MACRO_ADD_DRAFT = {code:'', name:'', cat:'', src:'', freq:''};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">指标代码</span><input class="prec-input" data-m-code placeholder="如：M1_YOY" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-m-name placeholder="如：M1 同比" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">类别</span><input class="prec-input" data-m-cat placeholder="如：金融/景气" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">数据源</span><input class="prec-input" data-m-src placeholder="如：央行/同花顺" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">频率</span><input class="prec-input" data-m-freq placeholder="月 / 季 / 日" value="月" style="flex:1"></label>
  </div>`;
  modal('新增宏观指标', body, ()=>{
    const d = MACRO_ADD_DRAFT;
    const code = (d.code||'').trim(), name = (d.name||'').trim();
    if(!code || !name){ toast('请填写指标代码与名称','warn'); return; }
    if((MACRO_INDS||[]).some(r=>String(r[0]).trim()===code)){ toast(`${code} 已存在`,'warn'); return; }
    MACRO_INDS.push([code, name, (d.cat||'').trim()||'自定义', (d.src||'').trim()||'手动', (d.freq||'').trim()||'月']);
    rerenderView('maccfg');
    toast(`已加入配置表：${name}`,'ok');
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    MACRO_ADD_DRAFT.code = (root.querySelector('[data-m-code]')?.value||'').trim();
    MACRO_ADD_DRAFT.name = (root.querySelector('[data-m-name]')?.value||'').trim();
    MACRO_ADD_DRAFT.cat = (root.querySelector('[data-m-cat]')?.value||'').trim();
    MACRO_ADD_DRAFT.src = (root.querySelector('[data-m-src]')?.value||'').trim();
    MACRO_ADD_DRAFT.freq = (root.querySelector('[data-m-freq]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-m-code]')?.focus();
}

/* 新增指数标的：代码/名称 弹窗填写 */
let INDEX_ADD_DRAFT = {};
const INDEX_PRESETS = [
  ['000001','上证指数'], ['000300','沪深300'], ['000688','科创50'], ['399006','创业板指'],
  ['000905','中证500'], ['000852','中证1000'], ['000016','上证50'],
];
function openIndexAddModal(){
  INDEX_ADD_DRAFT = {code:'', name:''};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">常用</span>
      <select class="form-select" data-idx-preset style="flex:1"><option value="">— 自定义 —</option>${INDEX_PRESETS.map(([c,n])=>`<option value="${c}|${n}">${c} ${n}</option>`).join('')}</select></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">指数代码</span><input class="prec-input" data-i-code placeholder="6 位代码" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-i-name placeholder="如：上证指数" style="flex:1"></label>
  </div>`;
  modal('新增指数标的', body, ()=>{
    const d = INDEX_ADD_DRAFT;
    const code = (d.code||'').trim(), name = (d.name||'').trim();
    if(!/^\d{1,6}$/.test(code)){ toast('请输入 1~6 位数字的指数代码','warn'); return; }
    const normalized = code.padStart(6,'0');
    if((INDEX_CFG.items||[]).some(x=>x.code===normalized)){ toast(`${normalized} 已存在`,'warn'); return; }
    INDEX_CFG.items = INDEX_CFG.items||[];
    INDEX_CFG.items.push({code:normalized, name:name||normalized, tags:[]});
    saveIndexConfigUI(byId('v-idxcfg'), true).then(ok=>{
      if(ok){ rerenderView('idxcfg'); toast(`已新增 ${normalized} ${name||''}`,'ok'); }
      else { INDEX_CFG.items = INDEX_CFG.items.filter(x=>x.code!==normalized); rerenderView('idxcfg'); }
    });
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    INDEX_ADD_DRAFT.code = (root.querySelector('[data-i-code]')?.value||'').trim();
    INDEX_ADD_DRAFT.name = (root.querySelector('[data-i-name]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-idx-preset]')?.addEventListener('change', e=>{
    const [c,n] = String(e.target.value||'').split('|');
    if(c){ root.querySelector('[data-i-code]').value=c; root.querySelector('[data-i-name]').value=n||''; sync(); }
  });
  root.querySelector('[data-i-code]')?.focus();
}

/* 新增交易配置：代码 / 名称 / 接口 / 单位 / 粒度 弹窗填写，仅接受交易源目录内代码 */
let TRADE_ADD_DRAFT = {};
function openTradeAddModal(){
  const cat = TRADE_CFG.catalog||[];
  const chosen = new Set(TRADE_CFG.sources||[]);
  const avail = cat.filter(x=>!chosen.has(x.code));
  TRADE_ADD_DRAFT = {code:avail[0]?.code||'', name:'', iface:'', unit:'', granularity:'交易日'};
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
    const d = TRADE_ADD_DRAFT;
    const code = (d.code||'').trim();
    const item = cat.find(x=>x.code===code);
    if(!code){ toast('请填写源代码','warn'); return; }
    if(!item){ toast(`未知交易源：${code}；可选 ${cat.map(x=>x.code).join('/')}`,'warn'); return; }
    if((TRADE_CFG.sources||[]).includes(code)){ toast(`${code} 已配置`,'warn'); return; }
    TRADE_CFG.sources = [...(TRADE_CFG.sources||[]), code];
    rerenderView('tradecfg');
    toast(`已添加交易配置：${code} ${item.name}（点「保存配置」后生效）`,'ok');
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    TRADE_ADD_DRAFT.code = (root.querySelector('[data-t-code]')?.value||'').trim();
    TRADE_ADD_DRAFT.name = (root.querySelector('[data-t-name]')?.value||'').trim();
    TRADE_ADD_DRAFT.iface = (root.querySelector('[data-t-iface]')?.value||'').trim();
    TRADE_ADD_DRAFT.unit = (root.querySelector('[data-t-unit]')?.value||'').trim();
    TRADE_ADD_DRAFT.granularity = (root.querySelector('[data-t-gran]')?.value||'').trim();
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
  LIVE_LOG_BUFFER.push({text, level, ts});
  if(LIVE_LOG_BUFFER.length > LIVE_DOM_LIMIT) LIVE_LOG_BUFFER.splice(0, LIVE_LOG_BUFFER.length - LIVE_DOM_LIMIT);
  const body = byId('logBody'); if(!body) return;
  body.insertAdjacentHTML('beforeend', logLineHtml(text, level, ts));
  const strip = byId('logMarquee'); if(strip){ strip.className = level; strip.textContent = text; }
  const wrap = byId('logBodyWrap'); if(wrap && byId('logAutoScroll')?.checked) wrap.scrollTop = wrap.scrollHeight;
}
/* renderViews() 重建 DOM 后把缓冲中的日志一次性回放，避免面板空白。 */
function replayLiveLogs(){
  const body = byId('logBody'); if(!body) return;
  body.innerHTML = LIVE_LOG_BUFFER.map(e=>logLineHtml(e.text, e.level, e.ts)).join('');
  const last = LIVE_LOG_BUFFER[LIVE_LOG_BUFFER.length - 1];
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
    const res = await api('/api/live-logs?after=' + liveLogSeq);
    const lines = res.logs || [];
    // 服务重启后可能一次取回上万行，只渲染最近 500 行，序号仍推进到最新
    const render = lines.length > 500 ? lines.slice(-500) : lines;
    render.forEach(l=>{
      const lv = String(l.level||'INFO').toUpperCase();
      appendLog(l.text || l.message || '', ['INFO','OK','WARN','ERROR'].includes(lv)?lv:'INFO', l.time);
    });
    if(lines.length) liveLogSeq = lines[lines.length-1].seq || liveLogSeq;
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
        }
      } catch(e){ clearInterval(timer); setBusy(false); toast(`${label}查询失败：${e.message}`,'err'); }
    }, 1200);
  } catch(e){ setBusy(false); toast(`${label}提交失败：${e.message}`,'err'); appendLog(`[${label}] 提交失败：${e.message}`,'ERROR'); }
}
/* ---------------- 任务中心（采集任务 / 数据处理任务 / 编排任务） ---------------- */
const TASK_STATE = {tasks:[], counts:{}, running:false, filter:'all',
                    page:1, pages:1, total:0, pageSize:20};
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
let TASK_TIMER = null;
function stopTaskTimer(){ if(TASK_TIMER){ clearInterval(TASK_TIMER); TASK_TIMER=null; } }
function startTaskTimer(){
  stopTaskTimer();
  // 页面停留时每 3 秒刷新一次，离开自动停，避免后台空转
  TASK_TIMER = setInterval(()=>{ if(curView==='tasks') loadTasks({silent:true}); else stopTaskTimer(); }, 3000);
}
/* 调度页的「未保存选择」：切换视图或后台刷新会整块重渲染，如果只看已保存配置，
   用户刚勾的步骤会被悄悄重置。这里把 UI 选择单独记一份，保存成功后清空回落服务端值。 */
let SCHED_UI = {pipeline:null, stages:null};
function schedUiPipeline(){
  return SCHED_UI.pipeline || S.scheduler?.pipeline || 'collect_process';
}
function schedUiStages(){
  if(SCHED_UI.stages) return SCHED_UI.stages.slice();
  return (S.scheduler?.flow||[]).map(f=>f.stage);
}
/* 从调度页勾选框读出自定义编排步骤：按后端给的阶段顺序排列，避免勾选顺序影响执行顺序 */
function currentSchedFlow(){
  const order = (S.scheduler?.stages||[]).map(s=>s.stage);
  const picked = $$('[data-sched-stage]').filter(x=>x.checked).map(x=>x.dataset.schedStage);
  return order.filter(s=>picked.includes(s)).map(s=>({stage:s, on_error:'stop'}));
}
async function loadTasks(opts){
  opts = opts || {};
  const q = new URLSearchParams();
  if(['collect','process','flow'].includes(TASK_STATE.filter)) q.set('category', TASK_STATE.filter);
  else if(TASK_STATE.filter==='running') q.set('status','running');
  else if(TASK_STATE.filter==='failed') q.set('status','failed');
  q.set('page', String(TASK_STATE.page));
  q.set('page_size', String(TASK_STATE.pageSize));
  try{
    const res = await api('/api/tasks?'+q.toString());
    TASK_STATE.tasks = res.tasks||[];
    TASK_STATE.counts = res.counts||{};
    TASK_STATE.running = !!res.running;
    TASK_STATE.total = res.total||0;
    TASK_STATE.pages = res.pages||1;
    // 后端会把越界页码钳到最后一页，这里同步回来，分页条才不会显示不存在的页
    if(res.page) TASK_STATE.page = res.page;
    if(curView==='tasks') rerenderView('tasks');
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
    <div class="modal-foot">${taskDeleteBtn(t)}<button class="btn btn-sm" data-act="modal-cancel">关闭</button></div>
  </div></div>`;
  byId('modalRoot')._onOk = null;
  // 运行中的任务每 2 秒自动刷新详情，能看着步骤一步步往前走
  if(['queued','running'].includes(t.status)){
    stopTaskDetailTimer();
    TASK_DETAIL_ID = id;
    TASK_DETAIL_TIMER = setInterval(()=>{
      if(!TASK_DETAIL_ID) return;
      const cur = TASK_STATE.tasks.find(x=>x.id===TASK_DETAIL_ID);
      // 列表里已结束就停轮询；列表还没刷新到则继续刷新详情
      if(cur && !['queued','running'].includes(cur.status)){ stopTaskDetailTimer(); return; }
      openTaskDetail(TASK_DETAIL_ID);
    }, 2000);
  } else {
    stopTaskDetailTimer();
  }
}
let TASK_DETAIL_TIMER = null, TASK_DETAIL_ID = null;
function stopTaskDetailTimer(){
  if(TASK_DETAIL_TIMER){ clearInterval(TASK_DETAIL_TIMER); TASK_DETAIL_TIMER = null; }
  TASK_DETAIL_ID = null;
}

/* ==========================================================================
 * 真实数据加载层：把后端 API 响应映射为视图函数所需的变量
 * ========================================================================== */
async function loadStatus(){
  try {
    const status = await api('/api/status');
    S = status;
    applyStatusToSummaryCards(status);
    LAST = S.last_trade_date || '';
    WEEK_START = shiftDate(TODAY, -6);
    // 运维监控按运行日期筛选，默认最近一周且上限为今天；仅初始化，用户改动后不覆盖
    Object.values(MONITOR_STATE).forEach(st=>{
      if(!st.start && !st.end && WEEK_START){ st.start = WEEK_START; st.end = TODAY; }
    });
    const scheduler = S.scheduler || {};
    if($('#dpSchedEnabled')) $('#dpSchedEnabled').checked = !!scheduler.enabled;
    if($('#dpSchedTime') && scheduler.time) $('#dpSchedTime').value = scheduler.time;
    if($('#dpSchedRunType') && scheduler.run_type) $('#dpSchedRunType').value = scheduler.run_type;
    if($('#dpSchedLookback') && scheduler.macro_lookback_months != null) $('#dpSchedLookback').value = scheduler.macro_lookback_months;
    if($('#dpSchedNext')) $('#dpSchedNext').textContent = scheduler.next_run || '-';
    const hdStatus = $('#hdStatus');
    if(hdStatus) hdStatus.textContent = S.running ? '任务正在运行' : '系统正常';
  } catch(e){ console.warn('loadStatus', e); }
}
/* 把最新 /api/status 原地上到两张汇总卡片；初次加载、任务完成、定时刷新共用，避免只改全局状态不改 DOM。 */
function applyStatusToSummaryCards(d){
  if(!d) return;
  S.macro_rows=d.macro_rows; S.index_rows=d.index_rows; S.etf_rows=d.etf_rows;
  S.trade_raw_rows=d.trade_raw_rows||{}; S.today_new=d.today_new||{}; S.today_written=d.today_written||{};
  const wrap = byId('summaryCardsWrap'); if(!wrap) return;
  const stock = {macro:S.macro_rows, index:S.index_rows, etf:S.etf_rows, trade:tradeRawTotal()};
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
    CATALOG = await api('/api/catalog');
    // 宏观指标：code / name / category(推断) / source / granularity
    const items = (CATALOG.macro||[]);
    // 公募基金相关指标（category=公募基金行业）在配置页合并为一个条目展示，
    // 不逐条铺开；采集仍按 catalog 全量执行，合并只影响展示层。
    const grouped = items.filter(x=>x.category === '公募基金行业');
    const rest = items.filter(x=>x.category !== '公募基金行业');
    MACRO_INDS = rest.map(x=>[
      x.code, x.name, x.category || x.granularity || '', x.source || '', (x.granularity||'').replace('月度','月').replace('季度','季')
    ]);
    if(grouped.length){
      const src = grouped[0].source || '';
      MACRO_INDS.unshift([AMAC_GROUP_CODE, `公募基金行业（${grouped.length} 项）`, '公募基金行业', src, '月']);
    }
  } catch(e){ console.warn('loadCatalog', e); }
}
async function loadConfigs(){
  try {
    MACRO_CFG = await api('/api/macro/config');
  } catch(e){ console.warn('macro cfg', e); }
  try {
    ETF_CFG = await api('/api/etf/config');
    ETF_ITEMS = (ETF_CFG.items||[]).map(x=>[x.code, x.name, (x.tags||[]).join('/')||'—', x.listing_date||'—', '—']);
  } catch(e){ console.warn('etf cfg', e); }
  try {
    INDEX_CFG = await api('/api/index/config');
    INDEX_ITEMS = (INDEX_CFG.items||[]).map(x=>[x.code, x.name, '—','—','—']);
  } catch(e){ console.warn('index cfg', e); }
  try {
    TRADE_CFG = await api('/api/trade/config');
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
    TRADE_LATEST = [
      ['TOTAL_AMOUNT','全A成交额', val('TOTAL_AMOUNT'),'亿元','交易所'],
      ['CONCENTRATION5','成交集中度(前5%)', val('CONCENTRATION5'),'%','乐咕/插值'],
      ['MARGIN_BALANCE','两融余额', val('MARGIN_BALANCE'),'亿元','交易所'],
      ['MARGIN_FINANCING_RATIO','融资保证金比例', val('MARGIN_FINANCING_RATIO'),'%','政策阶梯'],
      ['FINANCING_TO_FLOAT_MV','融资余额占流通市值比', val('FINANCING_TO_FLOAT_MV'),'%','计算'],
      ['FINANCING_BUY_PCT','融资买入额占比', val('FINANCING_BUY_PCT'),'%','计算'],
      ['AVG_MAINTENANCE_RATIO','平均维持担保比例', val('margin_ratio'),'%','交易所'],
      ['ACTIVE_INVESTORS','参与交易投资者数', val('active_investors', 1e4),'万名','交易所'],
      ['UP_COUNT','上涨家数', val('up_count'),'家','快照'],
      ['DOWN_COUNT','下跌家数', val('down_count'),'家','快照'],
    ];
  } catch(e){ console.warn('trade latest', e); }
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
      MONITOR_RAW[k] = rows;
      MONITOR_DATA[k] = rows.map(r=>Object.values(r).map(v=>v==null?'—':v));
    });
    const box = $('[data-recent-runs]'); if(box) box.innerHTML = recentRunsTable();
  } catch(e){ console.warn('loadMonitor', e); }
}
/* 看板接口耗时：加载汇总 + 明细分页，不混入采集监控报表 */
async function loadApiTiming(){
  const st=TIMING_STATE;
  const qs=new URLSearchParams({page:st.page,page_size:st.size});
  // 默认口径真正参与查询：日期框为空时也按最近 3 天取数，而不是拉全表
  qs.set('start', st.start || TIMING_DEFAULT_START);
  if(st.end) qs.set('end',st.end);
  if(st.cache_status) qs.set('cache_status',st.cache_status);
  if(st.keyword) qs.set('keyword',st.keyword);
  try{
    const rep=await api('/api/monitor/api-timing?'+qs.toString());
    TIMING_SUMMARY=rep.summary||{};
    TIMING_DATA={rows:rep.rows||[],total:rep.total||0,pages:rep.pages||1,
                 page:rep.page||1,page_size:rep.page_size||st.size};
    // 翻页 / 筛选后，选中项只保留仍在本页的，避免删掉看不见的记录
    const visible=new Set(TIMING_DATA.rows.map(r=>String(r.biz_key)));
    for(const k of [...TIMING_SELECTED]) if(!visible.has(k)) TIMING_SELECTED.delete(k);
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
  const sm=TIMING_SUMMARY||{};
  const ms=fmtMs;
  const cacheOpts=[['','全部缓存状态'],['memory','内存缓存'],['ads','ADS 快照'],['miss','实算'],['direct','子接口直读'],['error','错误']];
  const opt=(arr,val)=>arr.map(([v,l])=>`<option value="${esc(v)}" ${v===val?'selected':''}>${l}</option>`).join('');
  const quantileRows=[['平均',sm.avg_ms],['P50',sm.p50_ms],['P90',sm.p90_ms],['P95',sm.p95_ms],['P99',sm.p99_ms],['最大',sm.max_ms],['最小',sm.min_ms]]
    .map(([k,v])=>`<tr><td>${k}</td><td>${ms(v)}</td></tr>`).join('');
  const hitRate=sm.cache_hit_rate==null?'—':Number(sm.cache_hit_rate).toFixed(1)+'%';
  const byPath=(sm.by_path||[]).map(r=>`<tr><td>${esc(r.path)}</td><td>${fmt(r.calls)}</td><td>${ms(r.avg_ms)}</td><td>${ms(r.p95_ms)}</td><td>${ms(r.max_ms)}</td></tr>`).join('');
  return head('接口监控 · 看板接口耗时','数据看板接口端到端耗时 / 缓存命中 / 分位数')
    +statRow(
      statCard('api','ic-blue',fmt(sm.total||0),'总调用',`成功 ${fmt(sm.success||0)} · 失败 ${fmt(sm.failed||0)}`,'')+
      statCard('clock','ic-green',ms(sm.avg_ms),'平均耗时',`P95 ${ms(sm.p95_ms)}`,'')+
      statCard('bolt','ic-purple',hitRate,'缓存命中率',`内存 ${fmt(sm.memory_hits||0)} · 快照 ${fmt(sm.ads_hits||0)}`,'t-green')+
      statCard('gauge','ic-orange',ms(sm.max_ms),'最慢请求',`P99 ${ms(sm.p99_ms)}`,'t-orange'))
    +`<div class="grid-2">
      <div class="card"><div class="card-header"><h3><i class="ti ti-chart-bar" style="color:var(--blue)"></i> 耗时分位数</h3><span class="sub">端到端耗时（毫秒）</span></div>
        <div class="card-body">${quantileRows?`<div class="table-responsive"><table class="table table-hover"><tbody>${quantileRows}</tbody></table></div>`:'<p class="hint">暂无数据</p>'}</div></div>
      <div class="card"><div class="card-header"><h3><i class="ti ti-list" style="color:var(--purple)"></i> 按接口汇总</h3></div>
        <div class="card-body">${byPath?`<div class="table-responsive"><table class="table table-hover"><thead><tr><th>接口</th><th>调用</th><th>平均</th><th>P95</th><th>最大</th></tr></thead><tbody>${byPath}</tbody></table></div>`:'<p class="hint">暂无数据</p>'}</div></div>
    </div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-activity" style="color:var(--green)"></i> 调用明细</h3>
      <button class="btn btn-sm btn-danger" style="margin-left:auto" data-act="timing-delete" disabled title="删除勾选的耗时记录"><i class="ti ti-trash"></i> 删除选中<span data-tm-del-count></span></button>
      <button class="btn btn-sm" data-act="export" data-k="apitiming"><i class="ti ti-file-export"></i> 导出耗时</button></div>
      <div class="card-body">
        <div class="ctl-params" style="margin-bottom:10px" data-timing-filter>
          <input class="prec-input" data-tm-keyword placeholder="接口 / 参数关键词" style="width:200px" value="${esc(TIMING_STATE.keyword)}">
          <select class="form-select" data-tm-cache style="width:140px">${opt(cacheOpts,TIMING_STATE.cache_status)}</select>
          <label class="prec-field">时间</label><input class="prec-input" type="date" data-tm-start style="width:125px" value="${esc(TIMING_STATE.start||TIMING_DEFAULT_START)}">
          <span class="hint">~</span><input class="prec-input" type="date" data-tm-end style="width:125px" value="${esc(TIMING_STATE.end)}">
          <select class="form-select" data-tm-size style="width:88px">${[25,50,100].map(n=>`<option value="${n}" ${n===TIMING_STATE.size?'selected':''}>${n} 行/页</option>`).join('')}</select>
          <button class="btn btn-primary btn-sm" data-act="timing-filter"><i class="ti ti-filter"></i> 筛选</button>
          <button class="btn btn-sm" data-act="timing-reset">重置</button>
          <span class="hint">共 ${fmt(TIMING_DATA.total)} 行</span></div>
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
    btn.disabled=TIMING_SELECTED.size===0;
    const s=btn.querySelector('[data-tm-del-count]');
    if(s) s.textContent=TIMING_SELECTED.size?` (${TIMING_SELECTED.size})`:'';
  }
}
/* 批量删除勾选的耗时记录：删除后汇总卡片与明细一起刷新 */
async function deleteSelectedTiming(){
  const keys=[...TIMING_SELECTED];
  if(!keys.length){ toast('请先勾选要删除的耗时记录','warn'); return; }
  if(!window.confirm(`确认删除选中的 ${keys.length} 条耗时记录？删除后不可恢复。`)) return;
  try{
    const rep=await delJSON('/api/monitor/api-timing',{biz_keys:keys});
    TIMING_SELECTED.clear();
    toast(`已删除 ${rep.deleted} 条耗时记录`,'ok');
    await loadApiTiming();
    rerenderView('mon-timing');
    renderTimingTable();
  }catch(e){ toast('删除失败：'+e.message,'err'); }
}
function renderTimingTable(){
  const box=document.querySelector('[data-timing-table]'); if(!box) return;
  const rows=TIMING_DATA.rows||[];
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
      <td><input type="checkbox" data-tm-key="${esc(key)}" style="width:auto" ${TIMING_SELECTED.has(key)?'checked':''} title="勾选删除"></td>
      <td><div class="cell-clip" title="${esc(r.req_time)}">${esc(r.req_time)}</div></td>
      <td>${esc(r.path)}</td>
      <td><span class="tag ${cls}">${label}</span></td>
      <td class="${slow?'down':''}">${fmtMs(dur)}</td>
      <td>${build}</td>
      <td>${r.resp_bytes==null?'—':fmt(r.resp_bytes)}</td>
      <td>${r.status_code}</td>
      <td><div class="cell-clip" title="${esc(r.params||'')}">${esc(r.params||'—')}</div></td></tr>`;
  }).join('');
  box.innerHTML=`<div class="table-responsive"><table class="table table-hover"><thead><tr>
    <th style="width:36px"><input type="checkbox" data-tm-all style="width:auto" title="全选本页"></th>
    <th>时间</th><th>接口</th><th>缓存</th><th>耗时</th><th>构建耗时</th><th>响应字节</th><th>状态</th><th>参数</th>
  </tr></thead><tbody>${body}</tbody></table></div>`;
  const pager=document.querySelector('[data-timing-pager]');
  if(pager) pager.innerHTML=pagerBar(TIMING_DATA.total,TIMING_DATA.page,TIMING_DATA.pages,'timing',TIMING_DATA.page_size);
  syncTimingSelection();
}
function timingGo(page,size){
  TIMING_STATE.page=Math.max(1,Number(page)||1);
  if(size) TIMING_STATE.size=Math.min(Number(size)||25,100);
  loadApiTiming().then(()=>{ renderTimingTable(); });
}
async function loadOverviewSummary(days){
  try{
    OV_SUMMARY = await api('/api/overview/summary?days='+encodeURIComponent(days||14));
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
  const rows=(OV_SUMMARY?.recent_tasks||[]).slice(0,6).map(t=>{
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
/* 总览净流入卡片：走服务端专用聚合接口 /api/overview/flow-windows，
 * 一次拿回「最近一个交易日 / 近一周 × 汇金 / 黄金 / 宽基」六个汇总值。
 * 旧实现为每张卡各拉一份 435KB 全量逐日明细再在浏览器里算，首屏经常停在
 * 「加载中…」；新响应只有几 KB，服务端按 ETF 数据版本缓存，口径保持不变。 */
const OV_FLOW_DIMS = [['huijin','汇金'],['gold','黄金'],['broad','宽基']];
function ovFlowSkeleton(){
  return OV_FLOW_DIMS.map(([dim,label])=>`<div class="ov-flow-row" data-ov-flow-dim="${dim}">
    <span class="ov-flow-nm">${label}</span><span class="ov-flow-v muted-inline">—</span><span class="ov-flow-date">…</span></div>`).join('');
}
let OV_FLOW_SEQ = 0;
let OV_FLOW_DATA = null;   // 最近一次成功取到的窗口数据，供 DOM 重建后即时回填
let OV_FLOW_PROMISE = null; // 并发去重：多个渲染钩子只发一次请求
/* 把数据写进当前 DOM：渲染时重新查节点，不持有 await 之前的引用。
 * 这样无论初始化 60ms 钩子、fillDeferredData 末尾补跑，还是切页回来，
 * 只要拿到数据就能落到当下的节点上，不受 renderViews 重建影响。 */
function paintOverviewFlow(data){
  const view = byId('v-ovCollect'); if(!view || !data) return;
  ['day','week'].forEach(key=>{
    const box = view.querySelector(`[data-ov-flow="${key}"]`); if(!box) return;
    const items = OV_FLOW_DIMS.map(([dim,label])=>({label, w:(data[dim]?.windows||[]).find(x=>x.key===key)}));
    const ref = items[0]?.w;
    const sub = view.querySelector(`[data-ov-flow-sub="${key}"]`);
    if(sub) sub.textContent = ref ? (key==='day' ? ref.to : `${ref.from} ~ ${ref.to}`) : '—';
    box.innerHTML = items.map(({label,w})=>{
      if(!w) return `<div class="ov-flow-row"><span class="ov-flow-nm">${label}</span><span class="ov-flow-v muted-inline">—</span><span class="ov-flow-date">暂无数据</span></div>`;
      const net = w.netDays ? signed(w.net,'亿元') : '<span class="muted-inline">无有效净值</span>';
      const span = w.from===w.to ? w.from : `${w.from} ~ ${w.to}`;
      return `<div class="ov-flow-row"><span class="ov-flow-nm">${label}</span><span class="ov-flow-v">${net}</span><span class="ov-flow-date">${esc(span)} · ${w.days}日</span></div>`;
    }).join('');
  });
}
async function loadOverviewFlow(force){
  // 有缓存先落旧值再决定是否刷新；DOM 刚被重建时也能立刻看到数字
  if(OV_FLOW_DATA) paintOverviewFlow(OV_FLOW_DATA);
  if(!force && OV_FLOW_DATA) return;
  if(!force && OV_FLOW_PROMISE) return OV_FLOW_PROMISE;
  const seq = ++OV_FLOW_SEQ;
  OV_FLOW_PROMISE = (async()=>{
    try{
      const res = await apiRetry('/api/overview/flow-windows', {}, 3, 15000);
      if(seq !== OV_FLOW_SEQ) return;
      OV_FLOW_DATA = res.dims || {};
      paintOverviewFlow(OV_FLOW_DATA);
    }catch(e){
      if(seq !== OV_FLOW_SEQ) return;
      const view = byId('v-ovCollect'); if(!view) return;
      $$('[data-ov-flow]',view).forEach(box=>box.innerHTML=`<div class="hint">资金流卡片加载失败：${esc(e.message||e)}</div>`);
      $$('[data-ov-flow-sub]',view).forEach(sub=>sub.textContent='加载失败');
    }finally{
      OV_FLOW_PROMISE = null;
    }
  })();
  return OV_FLOW_PROMISE;
}
function ovTodayCards(){
  const cats=OV_SUMMARY?.categories||[];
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
  const rows=OV_SUMMARY?.daily||[], cats=OV_SUMMARY?.categories||[];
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
  const d=(OV_SUMMARY?.daily||[]).find(x=>x.date===date); if(!d) return '';
  return (OV_SUMMARY?.categories||[]).map(c=>{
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
    DERIVED_MONTH = res.month || '';
    DERIVED_ROWS = res.rows || [];
    const box = $('.view.active [data-derived-body]');
    if(box){
      const groups = {};
      DERIVED_ROWS.forEach(r=>{ (groups[r.grp||'其他'] ||= []).push(r); });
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
      DERIVED_ROWS.forEach(r=>{ if(r.code && !seen.has(r.code)) seen.set(r.code, r); });
      formulaBox.innerHTML = seen.size
        ? `<div class="formula-grid">${Array.from(seen.values()).map(x=>`<div class="formula-item"><b>${esc(x.name)}</b><span>${esc(x.formula||'口径未提供')}</span></div>`).join('')}</div>`
        : '<p class="hint">当前月份暂无口径说明，可切换月份查看。</p>';
    }
  } catch(e){ console.warn('loadDerived', e); }
}
const ETF_CALC_DIMS = [['huijin','汇金'],['broad','宽基']];
let etfCalcDim = 'huijin';
const ETF_CALC_TABLES = {
  huijin:{rows:[], page:1, size:25, pages:1, total:0, rangeParams:{}},
  shares:{rows:[], page:1, size:25, pages:1, total:0, rangeParams:{}, calcMode:false}, // 看板汇金卡片兼容口径
  broad:{rows:[], page:1, size:25, pages:1, total:0, rangeParams:{}},
};
const ETF_CALC_DETAIL = {huijin:new Map(), broad:new Map()};  // dim -> date -> {page, size}
const ETF_CALC_DETAIL_CFG = {
  huijin:{row:'etf-huijin-calc-row', detail:'etf-huijin-calc-detail-row', toggle:'etf-huijin-calc-toggle',
          close:'etf-huijin-detail-close', prev:'etf-huijin-detail-prev', next:'etf-huijin-detail-next', dim:'huijin', label:'汇金'},
  broad:{row:'etf-broad-calc-row', detail:'etf-broad-calc-detail-row', toggle:'etf-broad-calc-toggle',
         close:'etf-broad-detail-close', prev:'etf-broad-detail-prev', next:'etf-broad-detail-next', dim:'broad', label:'宽基'},
};
function syncEtfCalcDimTabs(view){
  const root = view || activeView() || document;
  $$('[data-calc-dim]',root).forEach(b=>b.classList.toggle('active', b.dataset.calcDim===etfCalcDim));
  $$('[data-calc-pane]',root).forEach(p=>{ p.hidden = p.dataset.calcPane !== etfCalcDim; });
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
let ETF_FLOW_SEQ = 0;
const ETF_FLOW_CACHE = new Map();   // dim -> {at, data}
const ETF_FLOW_TTL = 120000;
async function etfFlowData(dim, force){
  const now = Date.now();
  const hit = ETF_FLOW_CACHE.get(dim);
  if(!force && hit && now - hit.at < ETF_FLOW_TTL) return hit.data;
  const qs = new URLSearchParams({months:'6', dim});
  const res = await apiRetry('/api/dashboard/etf-flow?'+qs.toString(), {}, 3, 15000);
  const data = (res.dims||{})[dim] || {windows:[], latest:''};
  ETF_FLOW_CACHE.set(dim, {at:now, data});
  return data;
}
async function loadEtfFlowCards(box, force){
  if(!box || box.hidden) return;
  // 维度在此刻快照：await 期间用户可能切维度，回调里不能再读 etfDim
  const dim = etfDim in ETF_FLOW_LABELS ? etfDim : 'huijin';
  const label = ETF_FLOW_LABELS[dim];
  const seq = ++ETF_FLOW_SEQ;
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
    if(seq !== ETF_FLOW_SEQ || !box.isConnected || box.hidden) return;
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
    if(seq !== ETF_FLOW_SEQ) return;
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

function etfCalcSummaryCfg(kind){
  const c = ETF_CALC_DETAIL_CFG[kind], label = c.label;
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
function renderEtfCalcTable(kind){
  const st = ETF_CALC_TABLES[kind];
  const box = $(kind==='huijin' ? '[data-etfcalc-huijin-body]'
              : kind==='broad' ? '[data-etfcalc-broad-body]'
              : '[data-etfcalc-shares-body]');
  const pagerBox = $(`[data-etfcalc-pager="${kind}"]`);
  if(!st || !box) return;
  st.total = st.rows.length;
  st.pages = Math.max(1, Math.ceil(st.total / st.size));
  st.page = Math.min(Math.max(1, Number(st.page)||1), st.pages);
  const slice = st.rows.slice((st.page-1)*st.size, st.page*st.size);
  let cfg;
  if(kind==='huijin' || kind==='broad'){
    cfg = etfCalcSummaryCfg(kind);
  }else if(st.calcMode){
    cfg = {cols:['交易日期','汇金总份额(亿份)','汇金总规模(亿元)','较上日变化(亿份)','累计份额变化(亿份)','累计申赎净流入(亿元)','ETF数','当日明细'],
      row:r=>`<tr class="etf-shares-row" data-date="${esc(r.date)}"><td>${esc(r.date)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num">${fmtNum(r.cap)}</td><td class="num">${r.change==null?'—':signed(r.change,'')}</td><td class="num">${signed(r._cum??0,'')}</td><td class="num">${signed(r.cum_net??0,'')}</td><td class="num">${r.count}</td><td><button type="button" class="btn btn-sm etf-shares-toggle" data-date="${esc(r.date)}">展开</button></td></tr><tr class="etf-shares-detail-row" data-detail-date="${esc(r.date)}" hidden><td colspan="8"></td></tr>`};
  }else{
    cfg = {cols:['交易日期','汇金总份额(亿份)','较上日变化(亿份)','累计份额变化(亿份)','ETF数','当日明细'],
      row:r=>`<tr class="etf-shares-row" data-date="${esc(r.date)}"><td>${esc(r.date)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num"><span class="${(r.change||0)>=0?'up':'down'}">${r.change==null?'—':((r.change>=0?'+':'')+fmtNum(r.change))}</span></td><td class="num"><span class="${r._cum>=0?'up':'down'}">${r._cum>=0?'+':''}${fmtNum(r._cum)}</span></td><td class="num">${r.count}</td><td><button type="button" class="btn btn-sm etf-shares-toggle" data-date="${esc(r.date)}">展开</button></td></tr><tr class="etf-shares-detail-row" data-detail-date="${esc(r.date)}" hidden><td colspan="6"></td></tr>`};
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
let ETF_CALC_SEQ = 0;
async function loadEtfCalc(){
  const seq = ++ETF_CALC_SEQ;
  const view = activeView();
  if(!view || curView!=='etfcalc') return;
  syncEtfCalcDimTabs(view);
  const p = etfCalcParams(view);
  const rangeParams = {months:p.months, dim:etfCalcDim};
  if(p.start) rangeParams.start = p.start;
  if(p.end) rangeParams.end = p.end;
  const kind = etfCalcDim, label = kind==='broad' ? '宽基' : '汇金';
  const tableSel = kind==='broad' ? '[data-etfcalc-broad-body]' : '[data-etfcalc-huijin-body]';
  const tableBox = view.querySelector(tableSel);
  if(!tableBox) return;
  tableBox.innerHTML = '<div class="hint">加载中…</div>';
  try{
    const qs = new URLSearchParams({...rangeParams, view:'total'});
    const res = await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq!==ETF_CALC_SEQ || curView!=='etfcalc') return;
    const cur = activeView() || view;
    const sumBox = cur.querySelector(kind==='broad'?'[data-etfcalc-broad-summary]':'[data-etfcalc-summary]');
    const count = cur.querySelector('[data-etfcalc-count]');
    const rows = res.rows||[], t = res.total||{};
    if(count) count.textContent = `共 ${fmtNum(rows.length)} 个交易日 · ${res.range||''}`;
    if(sumBox) sumBox.innerHTML = `${label}合计最新总份额 <b>${fmtNum(t.shares)}</b> 亿份 · 总规模 <b>${fmtNum(t.cap)}</b> 亿元 · 区间累计份额变化 ${signed(t.cum_share??0,'亿份')} · 累计申赎净流入 ${signed(t.cum_net??0,'亿元')}${kind==='huijin'?` · 累计规模变化 ${signed(t.cum_cap??0,'亿元')}`:''}`;
    Object.assign(ETF_CALC_TABLES[kind],{rows,page:1,total:rows.length,rangeParams});
    ETF_CALC_DETAIL[kind].clear();
    renderEtfCalcTable(kind);
  }catch(e){
    const box = activeView()?.querySelector(tableSel) || tableBox;
    box.innerHTML = `<div class="hint">${label}汇总加载失败：${esc(e.message||e)}</div>`;
  }
}
function downloadEtfCalcCsv(){
  const view = activeView() || byId('v-etfcalc'); if(!view) return;
  const p = etfCalcParams(view), kind = etfCalcDim;
  const qs = new URLSearchParams({dim:kind, months:p.months});
  if(p.start) qs.set('start',p.start);
  if(p.end) qs.set('end',p.end);
  const sharecode = new URLSearchParams(location.search).get('sharecode');
  if(sharecode) qs.set('sharecode',sharecode);
  const label = kind==='broad'?'宽基':'汇金';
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
async function loadPreview(kind, opts={}){
  try {
    if(kind==='files'){
      const res = await api('/api/files');
      const fileRows = (res.files||[]).map(f=>[f.name, f.size, f.mtime, `<a class="link" href="/api/download?name=${encodeURIComponent(f.name)}">下载</a>`]);
      DATA_TABS.files = [['文件名','大小(KB)','修改时间','操作'], fileRows];
      Object.assign(PREVIEW_STATE.files,{page:1,pages:1,total:fileRows.length,page_size:fileRows.length||25});
      return;
    }
    const params = new URLSearchParams({page:String(opts.page||1), page_size:String(opts.page_size||25)});
    if(opts.code) params.set('code', opts.code);
    if(opts.start) params.set('start', opts.start);
    if(opts.end) params.set('end', opts.end);
    if(opts.order) params.set('order', opts.order);
    const res = await api(`/api/data/${kind}?` + params.toString());
    if(PREVIEW_STATE[kind]) Object.assign(PREVIEW_STATE[kind],{
      page:res.page||1, pages:res.pages||1, total:res.total||0, page_size:res.page_size||PREVIEW_STATE[kind].size,
      code:opts.code||'', start:opts.start||'', end:opts.end||'', order:opts.order||PREVIEW_STATE[kind].order,
    });
    const colsMap = {
      macro:['日期','指标代码','指标名称','数值','单位','数据源','采集时间'],
      etf:['交易日期','基金代码','基金简称','份额(亿份)','单位净值(元)','净流入(亿元)','采集时间'],
      index:['交易日期','指数代码','指数名称','开盘价','最高价','最低价','收盘价','涨跌幅(%)','采集时间'],
    };
    // 日交易 7 张原始表列集合不同：按接口实际返回字段动态渲染，不能沿用 exchange 固定列。
    // 业务键是内部主键，不进入预览；首列保持交易日期以兼容日期排序入口。
    const tradeColsFallback = {
      exchange:['交易日期','沪市成交额(万亿)','沪市成交量(手)','沪市流通市值(万亿)','沪市总市值(万亿)','深市成交额(万亿)','深市流通市值(万亿)','深市总市值(万亿)','数据来源','采集时间'],
      margin:['交易日期','融资余额(万亿)','融券余额(万亿)','融资买入额(万亿)','融券卖出额(万亿)','平均维持担保比例(%)','有负债投资者数(万名)','担保物总价值(万亿)','参与交易投资者数(万名)','个人投资者数(人)','机构投资者数(人)','证券公司数(家)','营业部数(家)','数据来源','采集时间'],
      snapshot:['交易日期','代码','名称','涨跌幅(%)','成交量(手)','成交额(百万)','最新价','数据来源','采集时间'],
      breadth:['交易日期','上涨家数','下跌家数','平盘家数','数据来源','采集时间'],
      congestion:['交易日期','收盘价','前5%成交额(万亿)','全A成交额(万亿)','成交集中度前5%(%)','数据来源','采集时间'],
      risk_premium:['交易日期','沪深300风险溢价率(%)','股债比','沪深300收盘','70日均线','滚动均值','+1σ','-1σ','+2σ','-2σ','数据来源','采集时间'],
      bond_yield:['交易日期','中国国债收益率1年(%)','中国国债收益率5年(%)','中国国债收益率10年(%)','中国国债收益率30年(%)','美国国债收益率1年(%)','美国国债收益率5年(%)','美国国债收益率10年(%)','美国国债收益率30年(%)','数据来源','采集时间'],
    };
    let cols;
    if(kind==='trade'){
      const table = String(opts.code||'exchange').toLowerCase();
      const actual = Object.keys(res.rows?.[0]||{}).filter(k=>k!=='业务键');
      cols = actual.length ? actual : (tradeColsFallback[table]||tradeColsFallback.exchange);
    } else {
      cols = colsMap[kind] || Object.keys(res.rows?.[0]||{});
    }
    const cellFmt = v => (typeof v==='number' ? (Number.isInteger(v)?fmt(v):v.toLocaleString('zh-CN',{maximumFractionDigits:2})) : (v==null||v===''?'—':v));
    const picked = (res.rows||[]).map(r=>cols.map(k=>cellFmt(r[k])));
    DATA_TABS[kind] = [cols, picked];
    return res;
  } catch(e){ console.warn('loadPreview '+kind, e); }
}
let dashLoadSeq = 0;
const DASH_GROUP_KEYS = {}; // group -> 参数签名，按分组复用本地数据
const DASH_GROUP_BY_VIEW = {
  dashmacro:'macro', dashmacro_us:'macro_us', dashfund:'fund', dashetf:'etf',
  dashtrade:'trade', dashbond:'bond', dashval:'valuation',
};
// 前端分组标识与 URL 片段的映射：macro_us 在 REST 路径里用连字符
const DASH_GROUP_PATH = {macro_us:'macro-us'};
let DASH_META = null;

function applyIndexOptions(options){
  if(!options || !options.length) return;
  $$('[data-act="overlay-index"]').forEach(sel=>{
    const cur = sel.value;
    sel.innerHTML = options.map(o=>`<option value="${o.code}">${esc(o.name)}</option>`).join('');
    if(cur) sel.value = cur;
  });
}
async function loadDashboardMeta(force){
  if(!force && DASH_META) return DASH_META;
  try{
    DASH_META = await api('/api/dashboard/meta');
    applyIndexOptions(DASH_META.index_options);
  }catch(e){ console.warn('loadDashboardMeta', e); }
  return DASH_META;
}
function dashGroupParams(group){
  const view = activeView();
  const months = readQuickMonths(view, 12);
  const range = chartRange(view);
  const q = new URLSearchParams();
  if(group==='etf'){
    const overlay = view?.querySelector('[data-act="overlay-index"]')?.value || '000001';
    const dim = ETF_DIMS.some(x=>x[0]===etfDim) ? etfDim : 'huijin';
    q.set('months', String(months)); q.set('period', etfPeriod);
    q.set('overlay_index', overlay); q.set('dim', dim);
  }else{
    q.set('months', String(months));
    if(group==='trade' && view?.querySelector('[data-days]')) q.set('days', view.querySelector('[data-days]').value);
  }
  if(range.start) q.set('start', range.start);
  if(range.end) q.set('end', range.end);
  return q.toString();
}
async function loadDashboardGroup(group, force){
  const key = dashGroupParams(group);
  if(!force && DASH_GROUP_KEYS[group] === key && DB[group]){ renderDash(); return; }
  const seq = ++dashLoadSeq;
  try{
    const path = DASH_GROUP_PATH[group] || group;
    const res = await api('/api/dashboard/' + path + '?' + key);
    if(seq !== dashLoadSeq) return;  // 过期请求：视图已切换，丢弃
    if(res.index_options) applyIndexOptions(res.index_options);
    const data = group==='bond'
      ? {charts:res.charts||[], terms:res.terms||[], default_terms:res.default_terms||[]}
      : group==='valuation'
        ? {charts:res.charts||[], summary:res.summary||{}}
        : {charts:res.charts||[]};
    DB[group] = data;
    DASH_GROUP_KEYS[group] = key;
    renderDash();
    // 宽基维度：主图与累计图先出，六大宽基各 2 图在后台串行补齐
    if(group==='etf' && etfDim==='broad') loadEtfBroadSubDims(force);
  }catch(e){ console.warn('loadDashboardGroup ' + group, e); }
}

/* 宽基六大子维度：dim=broad 只回主图+累计图（2 图 / 30KB），此处在后台按序补 2 图/类。
 * 串行而非并发——每类约 19KB，串行既避免同时打满后端实算闸门，也让主图先呈现。 */
const ETF_BROAD_SUB_DIMS = ['broad-hs300','broad-kc50','broad-cyb',
                            'broad-sz50','broad-a500','broad-a1000'];
const ETF_SUB_CACHE = new Map();   // dim -> charts
let ETF_SUB_SEQ = 0;
function etfSubParams(dim){
  const view = activeView();
  const range = chartRange(view);
  const overlay = view?.querySelector('[data-act="overlay-index"]')?.value || '000001';
  const q = new URLSearchParams({
    months: String(readQuickMonths(view, 12)), period: etfPeriod,
    overlay_index: overlay, dim,
  });
  if(range.start) q.set('start', range.start);
  if(range.end) q.set('end', range.end);
  return q.toString();
}
async function loadEtfBroadSubDims(force){
  const seq = ++ETF_SUB_SEQ;
  const view0 = curView, dim0 = etfDim;
  for(const dim of ETF_BROAD_SUB_DIMS){
    if(seq !== ETF_SUB_SEQ || curView!==view0 || etfDim!==dim0) return;  // 已切走，丢弃
    let charts = ETF_SUB_CACHE.get(dim);
    if(!charts || force){
      try{
        const res = await api('/api/dashboard/etf?' + etfSubParams(dim));
        charts = res.charts||[];
        ETF_SUB_CACHE.set(dim, charts);
      }catch(e){ console.warn('etf sub ' + dim, e); continue; }
    }
    if(seq !== ETF_SUB_SEQ || curView!==view0 || etfDim!==dim0) return;
    appendEtfSubCharts(charts);
  }
}
function appendEtfSubCharts(charts){
  const view = $('.view.active');
  if(!view || curView!=='dashetf') return;
  const box = view.querySelector('[data-dash-charts]'); if(!box) return;
  const fresh = (charts||[]).filter(c=>c && c.id && !box.querySelector(`[data-chart-card="${c.id}"]`));
  if(!fresh.length) return;
  // 并入 DB，切走再切回时 renderDash 不会丢这些图
  if(DB.etf && Array.isArray(DB.etf.charts)){
    const ids = new Set(DB.etf.charts.map(c=>c.id));
    fresh.forEach(c=>{ if(!ids.has(c.id)) DB.etf.charts.push(c); });
  }
  const html = (fresh.length===2 && fresh[0].pair && fresh[0].pair===fresh[1].pair)
    ? `<div class="chart-row-pair">${fresh.map(dashCardHtml).join('')}</div>`
    : fresh.map(dashCardHtml).join('');
  box.insertAdjacentHTML('beforeend', html);
  const months = readQuickMonths(view, 12);
  setTimeout(()=>{ fresh.forEach(c=>paintEtfChart(box, c, months)); }, 30);
  const meta = view.querySelector('[data-dash-meta]');
  if(meta){
    const dimLabel = ETF_DIMS.find(x=>x[0]===etfDim)?.[1]||'';
    const periodLabel = ETF_PERIODS.find(x=>x[0]===etfPeriod)?.[1]||'日';
    meta.textContent = `当前维度：${dimLabel} · 时间维度：${periodLabel} · 已渲染 ${box.querySelectorAll('[data-chart-card]').length} 图`;
  }
}
async function loadDashboard(force){
  const group = DASH_GROUP_BY_VIEW[curView];
  if(!group) return;
  await loadDashboardGroup(group, force);
}
async function loadAllBase(){
  // 监控报表单独按需加载：首屏只要 overview，完整报表留到进入运维页时再拉
  await Promise.allSettled([loadStatus(), loadCatalog(), loadConfigs(), loadTradeLatest(),
                            loadDashboardMeta(), loadScheduleWindows(), loadScheduledTasks(),
                            loadMonitor(['overview'])]);
}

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
    ]},
  ]},
  ops:{name:'运维监控',groups:[
    {cap:'接口监控',items:[
      {id:'mon-overview',name:'运行总览',icon:'activity'},
      {id:'mon-failures',name:'失败明细',icon:'alert-triangle',badge:String(S.failed_total)},
      {id:'mon-health',name:'接口健康度',icon:'heartbeat'},
      {id:'mon-detail',name:'调用明细',icon:'list'},
      {id:'mon-stats',name:'采集量统计',icon:'chart-bar'},
      {id:'mon-timing',name:'看板接口耗时',icon:'stopwatch'},
    ]},
    {cap:'任务管理',items:[{id:'tasks',name:'任务中心',icon:'list-check'}]},
    {cap:'调度管理',items:[{id:'tasksched',name:'任务调度',icon:'calendar-clock'}]},
  ]},
};
let curMod = 'overview', curView = 'ovCollect';

/* ---------------- 通用组件 ---------------- */
const statCard = (ic,c,val,lbl,trend,tc) => `<div class="col-sm-6 col-lg-3"><div class="stat-card"><div class="ic ${c}"><i class="ti ti-${ic}"></i></div><div class="val">${val}</div><div class="lbl">${lbl}</div>${trend?`<span class="trend ${tc}">${trend}</span>`:''}</div></div>`;
const statCardWide = (ic,c,val,lbl,trend,tc) => `<div class="col-sm-6 col-lg-4"><div class="stat-card stat-card-wide"><div class="ic ${c}"><i class="ti ti-${ic}"></i></div><div class="val">${val}</div><div class="lbl">${lbl}</div>${trend?`<span class="trend ${tc}">${trend}</span>`:''}</div></div>`;
const statRow = (...c) => `<div class="row row-cards">${c.join('')}</div>`;
/* 分类汇总卡片：标题 + 宏观/指数/ETF/交易 四类小计 */
const CATS4 = [['macro','宏观','ic-blue','t-blue'],['index','指数','ic-purple','t-blue'],['etf','ETF','ic-green','t-green'],['trade','交易','ic-orange','t-orange']];
const NET_SUMMARY_SUB = '今日真实净新增（幂等去重）';
/* 交易采集数量：7 张交易原始表行数之和（与宏观/指数/ETF 观测表行数同口径） */
function tradeRawTotal(){
  const r = S.trade_raw_rows||{};
  return Object.values(r).reduce((a,b)=>a+(Number(b)||0),0);
}
/* 把 collection_stat 的类别 key（中文或英文）归一到 macro/index/etf/trade */
function todayNewByCat(){
  const out = {macro:0, index:0, etf:0, trade:0};
  const alias = {宏观:'macro', 'macro':'macro', 指数:'index', 'index':'index',
                 ETF:'etf', etf:'etf', 交易:'trade', 'trade':'trade'};
  Object.entries(S.today_new||{}).forEach(([k,v])=>{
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
      {macro:S.macro_rows, index:S.index_rows, etf:S.etf_rows, trade:tradeRawTotal()})
    + summaryCard('calendar-plus','ic-purple','当日净新增汇总', NET_SUMMARY_SUB, todayNewByCat())
  );
}
const head = (t,d) => ''; // 视图标题条已移除，导航与卡片标题即可标识当前位置
const tbl = (cols, rows, opts={}) => {
  const headCells = [...(opts.expand?['<th></th>']:[]), ...cols.map((c,ci)=>{
    if(opts.sortFirst && ci===0){
      const ord = opts.sortOrder||'desc';
      const icon = ord==='asc'?'↑':'↓';
      const next = ord==='asc'?'降序':'升序';
      return `<th><button class="th-sort" data-act="sort-date" data-kind="${esc(opts.sortFirst)}" title="点击切换日期${next}">${esc(c)} <span class="sort-ico">${icon}</span></button></th>`;
    }
    return `<th>${esc(c)}</th>`;
  }), ...(opts.action?['<th>操作</th>']:[])];
  const h = `<thead><tr>${headCells.join('')}</tr></thead>`;
  const b = rows.map((r,i)=>{
    const lead = opts.expand ? `<td><button class="btn btn-sm" data-act="row-expand" data-i="${i}">▸</button></td>` : '';
    const cells = r.map(v=>`<td><div class="cell-clip">${v}</div></td>`).join('');
    const tail = opts.action ? `<td><button class="btn btn-sm" data-act="${esc(opts.action)}" data-i="${i}">${esc(opts.actionLabel||'操作')}</button></td>` : '';
    return `<tr${opts.fail&&String(r[opts.fail]).includes('失败')?' class="row-fail"':''}>${lead}${cells}${tail}</tr>`;
  }).join('');
  return `<div class="table-responsive"><table class="table table-hover">${h}<tbody>${b}</tbody></table></div>`;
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
    const items = CATALOG.macro||[];
    const grouped = items.filter(x=>x.category==='公募基金行业');
    const opts = items.filter(x=>x.category!=='公募基金行业')
      .map(x=>({v:x.code, l:`${x.name}（${x.code}）`}));
    if(grouped.length) opts.unshift({v:'AMAC_FUND_GROUP', l:`公募基金行业（${grouped.length} 项，合并查看）`});
    return opts;
  }
  if(kind==='etf') return (ETF_CFG.items||[]).map(x=>({v:x.code, l:`${x.code} ${x.name||''}`.trim()}));
  if(kind==='index') return (INDEX_CFG.items||[]).map(x=>({v:x.code, l:`${x.code} ${x.name||''}`.trim()}));
  if(kind==='trade') return [['exchange','交易所概况'],['margin','两融账户'],['snapshot','全A个股快照'],['breadth','涨跌家数'],['congestion','成交集中度'],['risk_premium','沪深300风险溢价率'],['bond_yield','国债收益率']].map(([v,l])=>({v,l}));
  return [];
}
/* 精确采集代码下拉：首项“全部”，其后为具体指标/标的（value=代码） */
function precCodeOptionsHtml(kind){
  const opts = previewCodeOptions(kind);
  return `<option value="">全部（该类别全部）</option>` +
    opts.map(o=>`<option value="${esc(o.v)}">${esc(o.l)}</option>`).join('');
}
const filterBar = (kind='macro') => {
  const st = PREVIEW_STATE[kind] || {code:'',start:'',end:'',size:25,total:0};
  const opts = previewCodeOptions(kind);
  const listId = `filterCodeOptions-${esc(kind)}`;
  return `<div class="ctl-params" data-preview-filter data-kind="${esc(kind)}">`+
    `<input class="prec-input" list="${listId}" data-filter-code placeholder="选择或输入代码" style="width:150px" value="${esc(st.code)}">`+
    `<datalist id="${listId}">${opts.map(o=>`<option value="${esc(o.v)}">${esc(o.l)}</option>`).join('')}</datalist>`+
    `<input class="prec-input" type="date" data-filter-start style="width:130px" value="${esc(st.start||LAST)}">`+
    `<span class="hint">~</span>`+
    `<input class="prec-input" type="date" data-filter-end style="width:130px" value="${esc(st.end||LAST)}">`+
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
function previewView(kind){
  const names = {macro:'宏观数据',etf:'ETF 日频',index:'指数日线',trade:'日交易',files:'输出文件'};
  return head(`采集数据 · ${names[kind]}`,'筛选 / 排序 / 分页 · 数据读取自业务库；导出请到「输出文件」')
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> ${names[kind]}</h3></div>
    <div class="card-body"><div style="margin-bottom:10px">${filterBar(kind)}</div>
    <div data-preview-table="${kind}"></div><div data-preview-pager="${kind}"></div></div></div>`;
}
/* 采集量统计：采集指标选项（按采集类型级联，来自真实 collection_stat 行） */
function subcodeOptionsHtml(cat, current){
  const seen = new Map();
  (MONITOR_RAW.stats||[]).forEach(r=>{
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
  const st = MONITOR_STATE[kind];
  const opts = (arr,val) => arr.map(([v,l])=>`<option value="${esc(v)}" ${v===val?'selected':''}>${l}</option>`).join('');
  // 采集量统计：采集类型=宏观/指数/ETF/交易，采集指标=对应细分口径（级联）
  const cats = kind==='stats'
    ? [['','采集类型 · 全部'],['宏观','宏观指标'],['指数','指数'],['ETF','ETF'],['交易','交易']]
    : [['','全部类别'],['宏观','宏观'],['ETF','ETF'],['指数','指数'],['交易','交易']];
  const states = [['','全部状态'],['success','成功'],['failed','失败']];
  const subcodeHtml = kind==='stats' ? `<label class="prec-field">采集指标</label><select class="form-select" data-mon-subcode style="width:190px" ${st.category?'':'disabled'}>${subcodeOptionsHtml(st.category, st.subcode)}</select>` : '';
  return head(`接口监控 · ${names[kind]}`,'成功率 / 失败明细 / 接口健康度 / 调用明细 / 采集量统计')
    + statRow(
      statCard('api','ic-blue',fmt(S.today_calls),'今日调用','全通道','')+
      statCard('circle-check','ic-green',fmt(Math.max(0,(S.today_calls||0)-(S.today_failed||0))),'今日成功',`成功率 ${S.today_calls?Math.round(((S.today_calls)-(S.today_failed||0))/S.today_calls*100):100}%`,'t-green')+
      statCard('circle-x','ic-red',fmt(S.today_failed||0),'今日失败',`占今日 ${S.today_calls?Math.round((S.today_failed||0)/S.today_calls*100):0}%`,'t-orange')+
      statCard('calendar','ic-purple',LAST,'最新交易日','',''))
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-activity" style="color:var(--blue)"></i> ${names[kind]}</h3>
      ${kind==='failures'?`<button class="btn btn-warn btn-sm" style="margin-left:auto" data-act="retry-all"><i class="ti ti-rotate-clockwise"></i> 批量重跑</button>`:''}
      <button class="btn btn-sm" ${kind!=='failures'?'style="margin-left:auto"':''} data-act="export" data-k="monitor"><i class="ti ti-file-export"></i> 导出监控</button>
      <button class="btn btn-danger btn-sm" data-act="monitor-clean-toggle"><i class="ti ti-eraser"></i> 清理监控</button></div>
    <div class="card-body">
      <div class="card" data-monitor-clean style="display:none;background:#132842;margin-bottom:12px"><div class="card-body">
        <div class="ctl-params" style="margin-bottom:8px"><label class="prec-field">时间范围</label><input class="prec-input" type="date" data-mc-start style="width:130px" value="${esc(WEEK_START)}"><span class="hint">~</span><input class="prec-input" type="date" data-mc-end style="width:130px" value="${esc(TODAY)}">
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
        <span class="hint" data-filter-count>共 ${fmt(MONITOR_RAW[kind].length)} 行</span>${kind==='failures'?'<span class="hint">失败明细每行可单独重跑</span>':''}</div>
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
  const st = MONITOR_STATE[kind];
  const kw = String(st.keyword||'').trim().toLowerCase();
  return (MONITOR_RAW[kind]||[]).filter(r=>{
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
  const st=MONITOR_STATE[kind], rows=monitorFilteredRows(kind);
  const size=Math.min(Math.max(1,Number(st.size)||25),100);
  const pages=Math.max(1,Math.ceil(rows.length/size));
  if(st.page>pages) st.page=pages;
  const slice=rows.slice((st.page-1)*size, st.page*size);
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
  box.innerHTML=`<div class="table-responsive"><table class="table table-hover"><thead><tr>${headCells.map(c=>`<th>${esc(monitorHeaderLabel(c))}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function renderMonitorPager(kind){
  const box=document.querySelector(`[data-monitor-pager="${kind}"]`); if(!box) return;
  const st=MONITOR_STATE[kind], rows=monitorFilteredRows(kind);
  const size=Math.min(Math.max(1,Number(st.size)||25),100);
  const pages=Math.max(1,Math.ceil(rows.length/size));
  if(st.page>pages) st.page=pages;
  box.innerHTML=pagerBar(rows.length,st.page,pages,'mon:'+kind,size);
}
function monitorGo(kind,page,size){
  const st=MONITOR_STATE[kind]; if(!st) return;
  st.page=Math.max(1,Number(page)||1);
  if(size) st.size=Math.min(Math.max(1,Number(size)||25),100);
  renderMonitorTable(kind); renderMonitorPager(kind);
}
function renderPreviewTable(kind){
  const box=document.querySelector(`[data-preview-table="${kind}"]`); if(!box) return;
  const [cols,rows]=DATA_TABS[kind]||[[],[]];
  const sortOpts = kind==='files' ? {} : {sortFirst:kind, sortOrder:PREVIEW_STATE[kind]?.order||'desc'};
  box.innerHTML=rows.length ? tbl(cols,rows,{...sortOpts,action:kind==='files'?'download':null,actionLabel:'下载'})
    : '<p class="hint">暂无数据，请调整筛选条件</p>';
}
function renderPreviewPager(kind){
  const box=document.querySelector(`[data-preview-pager="${kind}"]`); if(!box) return;
  const st=PREVIEW_STATE[kind]; if(!st) return;
  box.innerHTML=pagerBar(st.total,st.page,st.pages,'prev:'+kind,st.size);
  // 同步当前视图顶部筛选条计数，避免快捷范围/排序后仍显示旧总数
  const filterBar = document.querySelector(`[data-preview-filter][data-kind="${kind}"]`);
  const cnt = filterBar?.querySelector('[data-filter-count]');
  if(cnt) cnt.textContent = `共 ${fmt(st.total)} 条`;
}
function previewGo(kind,page,size){
  const st=PREVIEW_STATE[kind]; if(!st) return;
  st.page=Math.max(1,Number(page)||1);
  if(size){ st.size=Math.min(Math.max(1,Number(size)||25),100); st.page=1; }
  loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order})
    .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); });
}
/* ETF 标的配置：本地多条件查询 + 分页 */
function etfCfgFilteredRows(){
  const kw = (ETF_CFG_STATE.keyword||'').trim().toLowerCase();
  const tag = ETF_CFG_STATE.tag||'';
  return (ETF_CFG.items||[]).filter(x=>{
    const hitKw = !kw || String(x.code).includes(kw) || String(x.name||'').toLowerCase().includes(kw);
    const hitTag = !tag || (x.tags||[]).includes(tag);
    return hitKw && hitTag;
  });
}
function renderEtfCfgTable(){
  const box = document.querySelector('[data-etfcfg-table]'); if(!box) return;
  const rows = etfCfgFilteredRows();
  const size = Math.max(1,Number(ETF_CFG_STATE.size)||10);
  const pages = Math.max(1, Math.ceil(rows.length/size));
  ETF_CFG_STATE.page = Math.min(Math.max(1,Number(ETF_CFG_STATE.page)||1), pages);
  ETF_CFG_STATE.pages = pages; ETF_CFG_STATE.total = rows.length;
  const start = (ETF_CFG_STATE.page-1)*size;
  const slice = rows.slice(start, start+size);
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
    ? `<div class="table-responsive"><table class="table table-hover">${head}<tbody>${body}</tbody></table></div>`
    : '<p class="hint">无匹配的 ETF 标的，请调整查询条件</p>';
  const cnt = document.querySelector('[data-etfcfg-count]');
  if(cnt) cnt.textContent = `共 ${fmt(rows.length)} 条 / ${(ETF_CFG.items||[]).length} 只`;
  renderEtfCfgPager();
}
function renderEtfCfgPager(){
  const box = document.querySelector('[data-etfcfg-pager]'); if(!box) return;
  box.innerHTML = pagerBar(ETF_CFG_STATE.total||0, ETF_CFG_STATE.page||1, ETF_CFG_STATE.pages||1, 'cfg:etf', ETF_CFG_STATE.size||10);
}
function etfCfgGo(page, size){
  ETF_CFG_STATE.page = Math.max(1,Number(page)||1);
  if(size){ ETF_CFG_STATE.size = Math.min(Math.max(1,Number(size)||100),100); ETF_CFG_STATE.page = 1; }
  renderEtfCfgTable();
}
function hydrateTables(){
  Object.keys(MONITOR_STATE).forEach(k=>{ renderMonitorTable(k); renderMonitorPager(k); });
  Object.keys(PREVIEW_STATE).forEach(k=>{ renderPreviewTable(k); renderPreviewPager(k); });
  renderEtfCfgTable();
}
const DASH_TITLE = {macro:'中国宏观',macro_us:'美国宏观',fund:'基金行业',etf:'ETF 维度',trade:'日交易',bond:'债券',valuation:'估值'};
const DASH_SUB = {
  macro:'8 张图 · 统一日期联动',
  macro_us:'3 张图 · FRED 官方口径 · 统一日期联动',
  fund:'2 张图 · AMAC 公募基金月度统计 · 统一日期联动',
  etf:'汇金 / 黄金 / 宽基 · 顶部标签切换 · 日/周/月时间维度 · 日期联动',
  trade:'2 张图 · 图1图2各一行 · 两融双 grid 联动',
  bond:'中美国债收益率曲线 · 期限多选 · 默认 1 年 / 10 年',
  valuation:'沪深300风险溢价率（FED 差值）· ±1σ/±2σ 通道 · 全历史百分位',
};
/* 债券看板期限多选：后端一次给全 8 条序列，前端只控制显示哪几条。
   与 processors/dashboard.py 的 BOND_TERMS / DEFAULT_BOND_TERMS 保持一致。 */
// 第二列与后端 series.name 完全一致，renderDash 靠它匹配并过滤序列
const BOND_TERM_OPTIONS = [
  ['cn_1y','中国国债1年','中国',0], ['cn_5y','中国国债5年','中国',0],
  ['cn_10y','中国国债10年','中国',0], ['cn_30y','中国国债30年','中国',0],
  ['us_1y','美国国债1年','美国',1], ['us_5y','美国国债5年','美国',1],
  ['us_10y','美国国债10年','美国',1], ['us_30y','美国国债30年','美国',1],
];
const BOND_DEFAULT_TERMS = ['cn_1y','cn_10y','us_1y','us_10y'];
const BOND_STATE_KEY = 'mdp_bond_terms';
let bondTerms = (()=>{
  try{
    const saved = JSON.parse(localStorage.getItem(BOND_STATE_KEY)||'null');
    if(Array.isArray(saved)){
      const valid = saved.filter(x=>BOND_TERM_OPTIONS.some(t=>t[0]===x));
      if(valid.length) return valid;
    }
  }catch(_){ /* 存储被禁用或内容损坏时回落到默认 */ }
  return [...BOND_DEFAULT_TERMS];
})();
function saveBondTerms(){ localStorage.setItem(BOND_STATE_KEY, JSON.stringify(bondTerms)); }
/* 勾选变化后同步下拉里的复选框与按钮文字（不重建整页，避免下拉被收起） */
function syncBondTermUi(){
  $$('[data-bond-term]').forEach(el=>{ el.checked = bondTerms.includes(el.dataset.bondTerm); });
  $$('[data-bond-term-label]').forEach(el=>{ el.textContent = bondTermLabel(); });
}
function bondTermLabel(){
  if(bondTerms.length === BOND_TERM_OPTIONS.length) return '全部 8 项';
  if(bondTerms.length === BOND_DEFAULT_TERMS.length
     && bondTerms.every(x=>BOND_DEFAULT_TERMS.includes(x))) return '1年 / 10年';
  return bondTerms.map(c=>BOND_TERM_OPTIONS.find(t=>t[0]===c)?.[1]||c).join('、');
}
function bondTermPicker(){
  const item = (code)=>{
    const t = BOND_TERM_OPTIONS.find(x=>x[0]===code);
    return `<label class="bond-term-item"><input type="checkbox" data-bond-term="${code}" ${bondTerms.includes(code)?'checked':''}>${esc(t[1])}</label>`;
  };
  const cn = BOND_TERM_OPTIONS.filter(t=>t[2]==='中国').map(t=>t[0]);
  const us = BOND_TERM_OPTIONS.filter(t=>t[2]==='美国').map(t=>t[0]);
  return `<div class="bond-term-picker" data-bond-picker>
    <button type="button" class="btn btn-sm bond-term-toggle" data-act="bond-term-toggle" aria-expanded="false" title="选择要展示的国债期限，可多选"><i class="ti ti-filter"></i> 期限：<b data-bond-term-label>${esc(bondTermLabel())}</b><i class="ti ti-chevron-down"></i></button>
    <div class="bond-term-menu" data-bond-menu hidden>
      <div class="bond-term-head"><b>国债期限</b><span class="hint">可多选，至少保留 1 项</span></div>
      <div class="bond-term-cols">
        <div><div class="bond-term-grp">中国国债 · 左轴</div>${cn.map(item).join('')}</div>
        <div><div class="bond-term-grp">美国国债 · 右轴</div>${us.map(item).join('')}</div>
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
let fundTypes = (()=>{
  try{
    const saved = JSON.parse(localStorage.getItem(FUND_TYPE_STATE_KEY)||'null');
    if(Array.isArray(saved)){
      const valid = saved.filter(x=>FUND_TYPE_OPTIONS.includes(x));
      if(valid.length) return valid;
    }
  }catch(_){ /* 存储被禁用或内容损坏时回落到默认 */ }
  return [...FUND_DEFAULT_TYPES];
})();
function saveFundTypes(){ localStorage.setItem(FUND_TYPE_STATE_KEY, JSON.stringify(fundTypes)); }
function syncFundTypeUi(){
  $$('[data-fund-type]').forEach(el=>{ el.checked = fundTypes.includes(el.dataset.fundType); });
  $$('[data-fund-type-label]').forEach(el=>{ el.textContent = fundTypeLabel(); });
}
function fundTypeLabel(){
  if(fundTypes.length === FUND_TYPE_OPTIONS.length) return '全部 7 类';
  if(fundTypes.length === FUND_DEFAULT_TYPES.length
     && fundTypes.every(x=>FUND_DEFAULT_TYPES.includes(x))) return '股票 / 债券';
  return fundTypes.join('、');
}
function fundTypePicker(){
  const item = (cn)=>`<label class="bond-term-item"><input type="checkbox" data-fund-type="${esc(cn)}" ${fundTypes.includes(cn)?'checked':''}>${esc(cn)}</label>`;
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
let etfDim = 'huijin';
// ETF 看板时间维度：日=逐交易日；周/月=该周期内各交易日环比合计（读 DWS 聚合表）
const ETF_PERIODS = [['day','日'],['week','周'],['month','月']];
let etfPeriod = 'day';
const MACRO_DIMS = [['macro','中国'],['macro_us','美国'],['fund','基金行业']];
// 同步标签高亮：renderDash 与切换时共用，确保任何时刻只有一个维度处于激活态
function syncEtfDimTabs(view){
  (view||$('.view.active'))?.querySelectorAll('.etf-dim-tab').forEach(b=>{
    b.classList.toggle('active', b.dataset.etfDim===etfDim);
  });
}
function syncMacroDimTabs(view){
  const grp = curView==='dashmacro_us' ? 'macro_us' : curView==='dashmacro' ? 'macro'
            : curView==='dashfund' ? 'fund' : '';
  (view||$('.view.active'))?.querySelectorAll('.macro-dim-tab').forEach(b=>{
    b.classList.toggle('active', b.dataset.macroDim===grp);
  });
}
// 时间维度按钮高亮：与 etfDim 标签同理，数据加载前点击也能立即生效
function syncEtfPeriodBtns(view){
  (view||$('.view.active'))?.querySelectorAll('[data-etf-period]').forEach(b=>{
    b.classList.toggle('active', b.dataset.etfPeriod===etfPeriod);
  });
}
function dashShell(grp){
  const overlay = grp==='etf'
    ? `<label class="prec-field">叠加指数 <select class="form-select" style="width:135px" data-act="overlay-index" title="ETF 主图上方叠加的指数日线（汇金/宽基主图）"><option value="000001">上证指数 000001</option><option value="000300">沪深300 000300</option><option value="000688">科创50 000688</option><option value="399006">创业板指 399006</option></select></label>`
    : '';
  // 顶部维度标签：ETF 为汇金/黄金/宽基；宏观为中国/美国/基金行业（形式保持一致）
  const dimTabs = grp==='etf'
    ? `<div class="etf-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${ETF_DIMS.map(([k,l])=>
        `<button type="button" class="btn btn-sm etf-dim-tab ${k===etfDim?'active':''}" data-etf-dim="${k}">${l}</button>`).join('')}</div>`
      + `<div class="etf-period-tabs" style="display:flex;gap:6px;align-items:center;margin-bottom:10px">
           <label class="prec-field">时间维度</label>
           <span class="seg">${ETF_PERIODS.map(([k,l])=>
             `<button type="button" class="seg-btn ${k===etfPeriod?'active':''}" data-etf-period="${k}">${l}</button>`).join('')}</span>
           <span class="hint">日=逐交易日；周/月=该周期内各交易日环比合计</span>
         </div>`
    : (grp==='macro'||grp==='macro_us'||grp==='fund')
      ? `<div class="macro-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${MACRO_DIMS.map(([k,l])=>
          `<button type="button" class="btn btn-sm macro-dim-tab ${k===grp?'active':''}" data-macro-dim="${k}">${l}</button>`).join('')}</div>`
      : '';
  // 估值当前摘要卡片（数据到达后由 renderDash 填充）
  const valSummary = grp==='valuation'
    ? `<div class="row row-cards" data-val-summary style="margin-bottom:12px"></div>` : '';
  // ETF 维度：四窗口资金流卡片（汇金/黄金/宽基各自取数，数据到达后由 renderDash 填充）
  const flowCards = grp==='etf' ? `<div class="etf-flow-cards" data-etf-flow-cards hidden></div>` : '';
  const hintText = grp==='macro' ? '数据来源：宏观指标 / 宏观观测 / 上交所日线'
    : grp==='macro_us' ? '数据来源：FRED（美联储 / BLS / BEA）'
    : grp==='fund' ? '数据来源：中国证券投资基金业协会（AMAC）月度统计，2018 年起，缺月留空不插值'
    : grp==='bond' ? '中国 1/5/10/30 年（中债曲线）· 美国 1/5/10/30 年（中美国债 + 新浪），单位 %'
    : grp==='valuation' ? '百分位以全部历史为基准，不随日期窗口变化' : '';
  const ctl = `${overlay}${grp==='bond'?bondTermPicker():''}${grp==='fund'?fundTypePicker():''}
       <label class="prec-field">开始 <input class="prec-input" type="date" data-range-start value="" style="width:125px"></label>
       <label class="prec-field">结束 <input class="prec-input" type="date" data-range-end value="${LAST}" style="width:125px"></label>
       ${rangeQuick('dash-'+grp,12)}${hintText?`<span class="hint">${hintText}</span>`:''}`;
  const title=DASH_TITLE[grp]||'数据看板';
  return head(`数据看板 · ${title}`, DASH_SUB[grp]||'')
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-chart-line" style="color:var(--blue)"></i> ${title}</h3>
      <div style="flex:1"></div><button class="btn btn-sm" data-act="dash-refresh"><i class="ti ti-refresh"></i> 刷新图表</button><span class="hint" data-dash-meta></span></div>
    <div class="card-body">${valSummary}${dimTabs}${flowCards}<div class="ctl-params" style="margin-bottom:12px">${ctl}</div>
      <div class="grid-2 ${grp==='trade'?'one-col':''}" data-dash-charts></div></div></div>`;
}

/* ---------------- 定时任务清单（可增删改查） ---------------- */
function scheduledTaskTable(){
  const tasks = SCHED_TASKS.tasks||[];
  if(!tasks.length) return '<div class="hint">暂无定时任务。点击右上角「新建任务」添加，例如单独排程两融账户采集。</div>';
  const kindName = k => (SCHED_TASKS.kinds||[]).find(x=>x.key===k)?.name || k;
  const rows = tasks.map(t=>{
    const params = Object.keys(t.params||{}).length ? JSON.stringify(t.params) : '—';
    return [
      esc(t.name), esc(kindName(t.kind)), esc(t.time),
      `<span class="tag ${t.enabled?'success':'failed'}">${t.enabled?'启用':'停用'}</span>`,
      `<span class="tag">${esc(t.window_desc||'默认 T-1')}</span>`,
      esc(params), esc(t.next_run||'—'), esc((t.last_trigger||'').slice(5) || '—'),
      `<button class="btn btn-sm" data-act="schedtask-edit" data-id="${esc(t.id)}">编辑</button>
       <button class="btn btn-sm" data-act="schedtask-toggle" data-id="${esc(t.id)}">${t.enabled?'停用':'启用'}</button>
       <button class="btn btn-sm" data-act="schedtask-run" data-id="${esc(t.id)}"><i class="ti ti-player-play"></i> 运行</button>
       <button class="btn btn-sm btn-danger" data-act="schedtask-del" data-id="${esc(t.id)}">删除</button>`,
    ];
  });
  return `<div class="hint" style="margin-bottom:8px">每条任务按自己的时刻/参数独立触发，与主调度并行；重复间隔 0=每天仅一次，补跑窗口内可触发。改动即时生效。</div>`
    + tbl(['任务名称','类型','触发时刻','状态','采集窗口','参数','下次运行','最近触发','操作'], rows);
}
function openSchedTaskModal(task){
  const isEdit = !!task;
  const kinds = SCHED_TASKS.kinds||[];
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
      ${[['default','默认（T-1 最近交易日）'],['t1','T-1 最近一个交易日'],['t2','T-2 最近第二个交易日'],['t3','T-3 最近第三个交易日'],['custom','自定义日期区间']]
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
    const hint = (SCHED_TASKS.kinds||[]).find(k=>k.key===draft.kind)?.params_hint || '';
    const h = byId('stHint'); if(h) h.textContent = hint;
  });
}

const VIEWS = {
  /* ---------------- 总览 ---------------- */
  ovCollect:()=>head('总览','系统数据资产一屏总览 · 最近交易日 '+LAST)+statRow(
    statCard('database','ic-blue',fmt(S.macro_rows),'宏观观测',fmt(S.macro_indicators)+' 指标','t-blue')+
    statCard('coins','ic-green',fmt(S.etf_rows),'ETF 日频',fmt(S.etf_codes)+' 标的','t-blue')+
    statCard('chart-line','ic-purple',fmt(S.index_rows),'指数日线',fmt(S.index_codes)+' 指数','t-blue')+
    statCard('scale','ic-orange',fmt(S.trade_rows),'交易观测','7 张原始表','t-green'))
    +`<div class="grid-2 ov-flow-grid">
      <div class="card"><div class="card-header"><h3><i class="ti ti-calendar-event" style="color:var(--blue)"></i> 最近一个交易日 · 合计申赎净流入</h3><span class="sub" data-ov-flow-sub="day">加载中…</span></div><div class="card-body" data-ov-flow="day">${ovFlowSkeleton()}</div></div>
      <div class="card"><div class="card-header"><h3><i class="ti ti-calendar-week" style="color:var(--ok)"></i> 近一周 · 合计申赎净流入</h3><span class="sub" data-ov-flow-sub="week">加载中…</span></div><div class="card-body" data-ov-flow="week">${ovFlowSkeleton()}</div></div>
    </div>`
    +`<div class="card"><div class="card-header"><h3><i class="ti ti-target" style="color:var(--blue)"></i> 当日采集完成度</h3><span class="sub">基准日 ${esc(OV_SUMMARY?.as_of||LAST||'—')} · 实际/预期按去重标的数统计</span></div><div class="card-body" data-ov-today>${ovTodayCards()}</div></div>
    <div class="grid-2"><div class="card"><div class="card-header"><h3><i class="ti ti-chart-area" style="color:var(--blue)"></i> 数据资产分布 · 细分口径</h3><span class="sub">按观测表存量行数</span></div><div class="card-body"><div id="ovAssetChart" style="height:430px"></div></div></div>
      <div class="card"><div class="card-header"><h3><i class="ti ti-clock" style="color:var(--ok)"></i> 最近运行</h3><span class="sub">任务中心最近 8 条</span></div><div class="card-body" data-recent-runs>${recentRunsTable()}</div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> 每日采集情况</h3><span class="sub" style="margin-left:auto"><label class="prec-field">天数 <select class="form-select" style="width:70px" data-ov-days>${[7,14,30,60].map(n=>`<option value="${n}" ${n===(OV_SUMMARY?.days||14)?'selected':''}>${n}</option>`).join('')}</select></label></span></div><div class="card-body" data-ov-daily>${ovDailyTable()}</div></div>`,

  /* ---------------- 数据采集：控制台 ---------------- */
  console:()=>head('采集控制台','整体 / 部分采集 · 3 种采样方式 + 实时监控')
    + `<div id="summaryCardsWrap">${summaryCards()}</div>`
    +`<div class="card card-console-method"><div class="card-header"><h3><i class="ti ti-player-play" style="color:var(--blue)"></i> 采样方式</h3><span class="sub">整体 / 部分 · 参数行内可调 · 提交任务后查看实时日志</span></div>
      <div class="card-body"><div style="display:grid;grid-template-columns:150px 70px 1fr 70px 90px;gap:8px;font-size:10px;color:#8fa6c4;padding:0 0 6px"><span>采样方式</span><span>范围</span><span>参数（行内可调）</span><span>启用</span><span>操作</span></div>
      <div class="method-list">
      <div class="ctl-row" style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#3b5bdb"><i class="ti ti-refresh"></i></div><div><b>全量采集</b><small>宏观 + ETF + 指数（交易见精确采集）</small></div></div><span class="scope-pill scope-whole">整体</span>
        <div class="ctl-params"><input class="prec-input" type="date" value="${LAST}" style="width:120px"><span class="hint">~</span><input class="prec-input" type="date" value="${LAST}" style="width:120px"><button class="btn btn-sm" data-act="date-default">默认</button></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><button class="btn btn-primary btn-sm" data-act="collect-full">立即采集</button></div></div>
      <div class="ctl-row" style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#16855b"><i class="ti ti-target"></i></div><div><b>精确采集</b><small>类别 → 具体口径 + 时间区间</small></div></div><span class="scope-pill scope-part">部分</span>
        <div class="ctl-params"><select class="form-select" style="width:100px" data-act="prec-cat"><option value="macro">宏观指标</option><option value="etf">ETF 基金</option><option value="index">指数</option><option value="trade">交易（原始）</option></select><span class="hint">→</span><select class="form-select" style="width:150px" data-prec-code>${precCodeOptionsHtml('macro')}</select><input class="prec-input" type="date" value="${LAST}" style="width:118px" data-prec-start><span class="hint">~</span><input class="prec-input" type="date" value="${LAST}" style="width:118px" data-prec-end></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><button class="btn btn-primary btn-sm" data-act="collect-prec">采集所选</button></div></div>
      <div class="ctl-row" style="grid-template-columns:150px 70px 1fr 70px 90px"><div class="ctl-name"><div class="ci" style="background:#c2410c"><i class="ti ti-file-import"></i></div><div><b>文件导入</b><small>份额与规模_代码.xlsx</small></div></div><span class="scope-pill scope-ops">ETF数据</span>
        <div class="ctl-params"><input class="prec-input" type="file" multiple accept=".xlsx,.xlsm" style="width:220px;font-size:10px" data-import-file><button class="btn btn-sm" data-act="import">导入数据</button></div>
        <div style="text-align:center"><span class="s-always">手动</span></div><div><span class="hint" style="font-size:10px">≤10 文件</span></div></div>
      </div>
      <div class="log-panel" style="margin-top:12px;display:block"><div class="log-head"><span>实时监控 · 实时日志</span><span class="log-scope">全部线程 · 最近10000行 · 落盘15M滚动</span><div class="log-tools"><label><input type="checkbox" id="logAutoScroll" checked> 自动滚动</label><button class="log-tool" data-act="log-bottom" title="回到底部">↓</button><button class="log-tool" data-act="log-toggle">展开</button><span class="log-dot"></span></div></div>
        <div class="log-strip" data-act="log-toggle"><span class="log-strip-label">最新</span><span id="logMarquee" class="INFO">正在加载实时日志…</span></div>
        <div class="log-body-wrap" id="logBodyWrap"><div id="logBody"></div></div></div></div></div>`,

  /* ---------------- 数据采集：配置 ---------------- */
  maccfg:()=>head('宏观采集配置','指标可增删 · 数据源与区间配置')+`<div class="card"><div class="card-header"><h3><i class="ti ti-adjustments" style="color:var(--ok)"></i> 宏观指标配置</h3><span class="sub">17 原指标 + GDP + 海外 · 可增删 / 启停</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:12px"><button class="btn btn-primary btn-sm" data-act="macro-add"><i class="ti ti-plus"></i> 新增指标</button><span class="hint" style="margin-left:8px">代码 / 名称 / 类别 / 数据源 / 频率 在弹窗中填写</span></div>
    <div class="ctl-params" style="margin-bottom:12px"><label class="prec-field">默认区间 <input class="prec-input" type="date" value="${esc(MACRO_CFG.start_date||LAST)}" style="width:125px" data-macro-start></label><span class="hint">~</span><input class="prec-input" type="date" value="${esc(MACRO_CFG.end_date||LAST)}" style="width:125px" data-macro-end><button class="btn btn-primary btn-sm" data-act="save-config">保存配置</button><span class="hint" data-config-hint>默认最近一个交易日；留空 = 动态取最近一期</span></div>
    <div class="table-responsive" data-macro-table>${tbl(['启用','指标代码','名称','类别','数据源','频率'],MACRO_INDS.map(r=>[
      `<label class="switch-row"><input type="checkbox" checked data-macro-enable></label>`,...r]),{action:'macro-remove',actionLabel:'删除'})}</div></div></div>`,

  idxcfg:()=>head('指数采集配置','灵活增删 · 日线采集')+`<div class="card"><div class="card-header"><h3><i class="ti ti-chart-dots" style="color:var(--blue)"></i> 指数标的配置</h3><span class="sub">灵活增删 · 自定义区间</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:12px"><button class="btn btn-sm" data-act="idx-add"><i class="ti ti-plus"></i> 新增指数</button><span class="hint" style="margin-left:8px">代码 / 名称在弹窗中填写，可下拉选常用指数</span></div>
    <div class="ctl-params"><label class="prec-field">采集区间 <input class="prec-input" type="date" value="${esc(INDEX_CFG.start_date||LAST)}" style="width:125px" data-idx-start></label><span class="hint">~</span><input class="prec-input" type="date" value="${esc(INDEX_CFG.end_date||LAST)}" style="width:125px" data-idx-end><label class="prec-field">回看 <input class="prec-input" type="number" value="${Number(INDEX_CFG.lookback_days||1)}" style="width:60px" data-idx-lookback></label><button class="btn btn-primary btn-sm" data-act="save-config">保存配置</button><span class="hint">默认最近一个交易日</span></div>
    <div class="table-responsive" style="margin-top:12px">${tbl(['代码','名称'],(INDEX_CFG.items||[]).map(x=>[x.code, x.name||'']),{action:'idx-row-remove',actionLabel:'删除'})}</div></div></div>`,

  etfcfg:()=>head('ETF 采集配置','标的配置 · 分组标签 · 上市日期缓存')+`<div class="card"><div class="card-header"><h3><i class="ti ti-coins" style="color:var(--ok)"></i> ETF 标的配置</h3><span class="sub">分页展示 · 多条件查询 · 分组标签可多选</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:10px"><button class="btn btn-sm" data-act="etf-add"><i class="ti ti-plus"></i> 新增 ETF</button><span class="hint" style="margin-left:8px">代码 / 名称 / 标签 / 上市日期一次填齐，存入 SQLite</span></div>
    <div class="ctl-params" style="margin-bottom:12px;padding:9px 10px;background:#132842;border:1px solid var(--line);border-radius:7px">
      <label class="prec-field">查询</label>
      <input class="prec-input" placeholder="代码 / 名称 关键字" style="width:180px" data-etfcfg-kw value="${esc(ETF_CFG_STATE.keyword)}">
      <label class="prec-field">标签</label>
      <select class="form-select" style="width:150px" data-etfcfg-tag><option value="">全部标签</option>${(ETF_CFG.tag_options||ETF_TAG_OPTIONS).map(t=>`<option value="${esc(t)}" ${ETF_CFG_STATE.tag===t?'selected':''}>${esc(t)}</option>`).join('')}</select>
      <button class="btn btn-primary btn-sm" data-act="etfcfg-filter"><i class="ti ti-search"></i> 查询</button>
      <button class="btn btn-sm" data-act="etfcfg-reset">重置</button>
      <span class="hint" style="margin-left:6px" data-etfcfg-count></span></div>
    <div class="ctl-params"><label class="prec-field">采集区间</label><strong class="hint" data-etf-window>${esc(SCHED_WINDOWS.etf?.start||LAST)} ~ ${esc(SCHED_WINDOWS.etf?.end||LAST)}</strong><label class="prec-field" style="margin-left:12px">默认最近交易日数 <input class="prec-input" type="number" min="1" max="500" value="${Number(ETF_CFG.default_trade_days||1)}" style="width:70px" data-etf-days></label><button class="btn btn-primary btn-sm" data-act="save-config">保存配置</button><span class="hint">采集区间动态锚定最近已结束交易日；不读取配置里的 start_date/end_date，精确采集请在采集控制台临时填日期</span></div>
    <div data-etfcfg-table style="margin-top:12px"></div>
    <div data-etfcfg-pager></div></div></div>`,

  /* ---------------- 数据采集：交易参数配置 ---------------- */
  tradecfg:()=>{
    const cat = TRADE_CFG.catalog||[];
    const sel = TRADE_CFG.sources||[];
    const byCode = Object.fromEntries(cat.map(x=>[x.code,x]));
    return head('交易参数配置','配置参与采集的交易原始数据源 · 可增删 · 区间可调')
      + `<div class="card"><div class="card-header"><h3><i class="ti ti-scale" style="color:var(--orange)"></i> 已配置采集源</h3><span class="sub">${sel.length} / ${cat.length} 类 · 全量/精确采集按此范围执行</span></div><div class="card-body">
        <div class="ctl-params" style="margin-bottom:12px"><button class="btn btn-sm" data-act="trade-add"><i class="ti ti-plus"></i> 新增交易配置</button>
          <span class="hint" style="margin-left:8px">代码 / 名称 / 接口 / 单位 / 粒度在弹窗中填写 · 保存后生效</span></div>
        <div data-trade-src-table>${tbl(['源代码','数据源名称','接口','单位','粒度','操作'],
          sel.length ? sel.map(c=>{const x=byCode[c]||{};return [c, esc(x.name||c), esc(x.iface||'—'), esc(x.unit||'—'), esc(x.granularity||'—'), `<button class="btn btn-sm" data-act="trade-src-remove" data-code="${esc(c)}">删除</button>`];})
            : [['—','尚未配置交易源，请从上方下拉添加','—','—','—','—']])}</div>
        <div class="ctl-params" style="margin-top:12px"><label class="prec-field">采集区间</label><strong class="hint" data-trade-window>${esc(SCHED_WINDOWS.trade?.start||LAST)} ~ ${esc(SCHED_WINDOWS.trade?.end||LAST)}</strong><button class="btn btn-primary btn-sm" data-act="save-trade-config">保存配置</button><span class="hint">动态锚定最近已结束交易日；不读取配置里的 start_date/end_date，精确采集请在采集控制台临时填日期</span></div>
      </div></div>`
      + `<div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 交易源目录（参考）</h3><span class="sub">采集层原始数据源 · 计算层据此派生 11 项交易指标</span></div><div class="card-body">
        <div class="table-responsive">${tbl(['代码','数据源名称','接口','单位','粒度','字段说明','来源'],
          cat.map(x=>[esc(x.code), esc(x.name), esc(x.iface), esc(x.unit), esc(x.granularity), esc(x.fields||'—'), esc(x.source||'—')]))}</div>
        <div class="formula-note" style="margin-top:10px">交易原始表（exchange / margin / snapshot / breadth / congestion / risk_premium / bond_yield）为权威数据，**永不清理**；宏观指标由计算层从原始表重算。</div>
      </div></div>`;
  },

  /* ---------------- 数据采集：预览 ---------------- */
  'prev-macro':()=>previewView('macro'), 'prev-etf':()=>previewView('etf'),
  'prev-index':()=>previewView('index'), 'prev-trade':()=>previewView('trade'),
  'prev-files':()=>previewView('files'),

  /* ---------------- 数据采集：清理 ---------------- */
  clean:()=>head('数据清理','危险操作 · 按口径 / 时间范围精确删除')+`<div class="card"><div class="card-header"><h3><i class="ti ti-eraser" style="color:var(--err)"></i> 清理预览</h3><span class="sub">不可撤销 · 不影响配置 / 监控 / 导出</span></div><div class="card-body">
    <div class="ctl-params" style="margin-bottom:10px"><label class="prec-field">数据类别</label><span class="seg" data-clean-cat><button class="seg-btn active" data-act="clean-cat" data-cat="macro">宏观指标</button><button class="seg-btn" data-act="clean-cat" data-cat="etf">ETF 基金</button><button class="seg-btn" data-act="clean-cat" data-cat="index">指数</button></span></div>
    <div class="ctl-params" style="margin-bottom:10px"><label class="prec-field">细分口径 <span class="muted-inline">(全部)</span></label><select class="form-select" style="width:200px" data-clean-code><option>全部（该类别整体）</option><option>M1 同比</option><option>M2 同比</option></select></div>
    <div class="ctl-params" style="margin-bottom:12px"><label class="prec-field">时间范围 <span class="muted-inline">留空 = 全部</span></label><input class="prec-input" type="date" style="width:130px"><span class="hint">~</span><input class="prec-input" type="date" style="width:130px"></div>
    <div class="ctl-params"><button class="btn btn-sm" data-act="clean-preview"><i class="ti ti-eye"></i> 预览影响</button><button class="btn btn-danger btn-sm" data-act="clean-exec"><i class="ti ti-trash"></i> 执行清理</button><button class="btn btn-sm" data-act="clean-reset">重置</button></div>
    <div class="clean-result" data-clean-result>预览结果：<span class="hint">将删除 0 行（请先预览影响）。宏观指标计算表不在清理范围内。</span></div></div></div>`,

  /* ---------------- 数据处理 ---------------- */
  macrocalc:()=>head('宏观指标','14 项指标 · 按月切换查看 · 手动重算兜底')+`<div class="trigger-grid" style="grid-template-columns:1fr">
    <div class="trigger-card"><div class="tc-head"><h3>🔁 手动重算 <small>兜底</small></h3><span class="badge bg-blue-lt">已就绪</span></div><div class="tc-body">
      <div class="tc-row"><button class="btn btn-primary btn-sm" data-act="recalc-all">重新计算全部</button><button class="btn btn-sm" data-act="export" data-k="derived">导出 CSV</button></div>
      <div class="tc-row"><label class="prec-field">按月 <input class="prec-input" type="month" value="${esc(DERIVED_MONTH||CURRENT_MONTH)}" style="width:110px" data-derived-recalc-month></label><button class="btn btn-sm" data-act="recalc-month">重算该月</button></div>
      <div class="tc-row"><label class="prec-field">按指标 <select class="form-select" style="width:150px"><option>M1 同比</option><option>社融增量</option><option>CPI-PPI 剪刀差</option></select></label><button class="btn btn-sm" data-act="recalc-code">重算该指标</button></div>
      <div class="tc-note">默认月份为当前月；局部重算按业务键幂等覆盖，全量重算才整表替换清理陈旧口径行</div></div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 宏观指标卡片</h3>
      <div class="month-switch" style="margin-left:auto">
        <button class="btn btn-sm" data-act="derived-month-step" data-step="-1" title="上个月"><i class="ti ti-chevron-left"></i></button>
        <input class="prec-input" type="month" value="${esc(DERIVED_MONTH||CURRENT_MONTH)}" style="width:120px;text-align:center" data-derived-view-month>
        <button class="btn btn-sm" data-act="derived-month-step" data-step="1" title="下个月"><i class="ti ti-chevron-right"></i></button>
        <button class="btn btn-sm" data-act="derived-month-now" title="回到当前月">本月</button>
      </div>
    </div><div class="card-body" data-derived-body></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-info-circle" style="color:var(--muted)"></i> 指标口径说明</h3><span class="sub">随当前月份指标自动更新</span></div><div class="card-body" data-derived-formulas><p class="hint">加载中…</p></div></div>`,

  etfcalc:()=>head('ETF 计算','汇金 / 宽基 · 按交易日汇总与明细')+`<div class="card"><div class="card-header"><h3><i class="ti ti-calculator" style="color:var(--blue)"></i> ETF 计算</h3><span class="sub">数据来自 etf_observation 全量历史 · 日期区间与 ETF 看板一致</span></div><div class="card-body">
    <div class="etf-dim-tabs" style="display:flex;gap:6px;margin-bottom:10px">${ETF_CALC_DIMS.map(([k,l])=>`<button type="button" class="btn btn-sm etf-dim-tab ${k===etfCalcDim?'active':''}" data-calc-dim="${k}">${l}</button>`).join('')}</div>
    <div class="formula-note"><div><b>流通份额变化</b> = 当日份额 − 上一交易日份额（亿份）</div><div><b>申赎净流入</b> = 份额变化 × 当日单位净值（亿元），剔除价格涨跌的市值波动；净值单日涨跌超 ±20% 视为份额折算，净流入置空</div><div><b>累计份额变化 / 累计申赎净流入 / 累计规模变化</b> = 从所选区间起始交易日逐日累加，末值即区间净变化 / 净流入 / 规模变化</div></div>
    <div class="ctl-params" style="margin-bottom:12px"><label class="prec-field">开始 <input class="prec-input" type="date" style="width:125px" data-range-start></label><span class="hint">~</span><label class="prec-field">结束 <input class="prec-input" type="date" style="width:125px" data-range-end></label>${rangeQuick('etfcalc',12)}<button class="btn btn-sm" data-act="etfcalc-refresh"><i class="ti ti-refresh"></i> 刷新</button><button class="btn btn-sm" data-act="etfcalc-export"><i class="ti ti-file-export"></i> 导出 CSV（按区间）</button><span class="hint" data-range-hint></span><span class="hint" data-etfcalc-count>加载中…</span></div>
    <div data-calc-pane="huijin" ${etfCalcDim==='huijin'?'':'hidden'}>
      <div class="mini_tag" style="display:inline-block;margin-bottom:8px" data-etfcalc-summary>汇金合计统计中…</div>
      <div data-etfcalc-huijin-body><div class="hint">加载中…</div></div><div data-etfcalc-pager="huijin"></div>
    </div>
    <div data-calc-pane="broad" ${etfCalcDim==='broad'?'':'hidden'}>
      <div class="mini_tag" style="display:inline-block;margin-bottom:8px" data-etfcalc-broad-summary>宽基合计统计中…</div>
      <div data-etfcalc-broad-body><div class="hint">加载中…</div></div><div data-etfcalc-pager="broad"></div>
    </div></div></div>`,

  tradecalc:()=>head('交易计算','从 7 张原始表派生 19 项指标')+`<div class="trigger-grid">
    <div class="trigger-card"><div class="tc-head"><h3>🔁 手动重算 <small>兜底</small></h3><span class="badge bg-blue-lt">已就绪</span></div><div class="tc-body">
      <div class="tc-row"><button class="btn btn-primary btn-sm" data-act="trade-recalc-all">重新计算全部</button><label class="prec-field">按交易日 <input class="prec-input" type="date" value="${LAST}" style="width:130px" data-trade-recalc-date></label><button class="btn btn-sm" data-act="trade-recalc-date">重算该日</button></div>
      <div class="tc-note">全量重算整表替换；按日重算只覆盖该交易日。差分/占比分母始终基于原始值计算。</div></div></div>
    <div class="trigger-card"><div class="tc-head"><h3>📊 原始数据覆盖</h3></div><div class="tc-body">
      <div class="tc-row"><span class="hint">交易所概况 / 两融账户 / 全A个股快照 · 共 ${fmt(S.trade_rows)} 交易日</span></div>
      <div class="tc-note">快照仅当日不可回溯，集中度与涨跌家数自采集日起累计。七类原始表：exchange / margin / snapshot / breadth / congestion / risk_premium / bond_yield。</div></div></div></div>
    <div class="formula-note"><div><b>全A成交额</b> = 沪成交金额(亿元) + 深成交金额(元)÷1e8</div><div><b>成交额20日均线</b> = 全A成交额近20个交易日滚动均值（基于完整历史计算、不随展示窗口截断失真，上图金色基准线）</div><div><b>成交集中度(前5%)</b> = 个股成交额降序前 5% 之和 ÷ 全A成交额 ×100% · <b>两融余额</b> = 融资余额 + 融券余额</div><div><b>融资余额占流通市值比</b> = 融资余额 ÷（沪流通市值 + 深流通市值÷1e8）×100% · <b>融资买入额占比</b> = 融资买入额 ÷ 全A成交额 ×100%</div><div><b>融资保证金比例</b> 为政策阶梯常量（当前 100%），按交易日匹配生效值 · <b>涨跌家数</b> 由快照涨跌幅统计</div><div><b>沪深300风险溢价率</b> = 韭圈儿/股债性价比 FED 差值直采（1/沪深300 PE_TTM − 10年期国债收益率），单位 %，数值越高代表股票性价比越高</div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 11 项指标最新值</h3><span class="sub">${LAST}</span></div><div class="card-body">${tbl(['指标代码','指标名称','最新值','单位','数据来源'],TRADE_LATEST)}</div></div>`,

  /* ---------------- 数据看板 ---------------- */
  dashmacro:()=>dashShell('macro'), dashmacro_us:()=>dashShell('macro_us'), dashfund:()=>dashShell('fund'),
  dashetf:()=>dashShell('etf'), dashtrade:()=>dashShell('trade'), dashbond:()=>dashShell('bond'),
  dashval:()=>dashShell('valuation'),

  /* ---------------- 运维监控 ---------------- */
  'mon-overview':()=>monitorView('overview'), 'mon-failures':()=>monitorView('failures'),
  'mon-health':()=>monitorView('health'), 'mon-detail':()=>monitorView('detail'),
  'mon-stats':()=>monitorView('stats'), 'mon-timing':()=>timingView(),

  /* ---------------- 运维监控：任务中心 ---------------- */
  tasks:()=>{
    const T = TASK_STATE;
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
          ? `<button class="btn btn-sm" data-act="task-cancel" data-id="${esc(t.id)}">取消</button>`
          : `<button class="btn btn-sm" data-act="task-retry" data-id="${esc(t.id)}">重试</button> `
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
    return head('任务中心','采集 / 数据处理 / 编排任务 · 排队执行 · 执行留痕（最近一周保留不删）')
      + `<div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 任务队列</h3>
          <span class="sub">单 worker 串行执行 · ${T.running?'有任务运行中':'空闲'}</span></div><div class="card-body">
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
    const W = SCHED_WINDOWS || {};
    const curPl = schedUiPipeline();
    const curStages = schedUiStages();
    const mw = (W.macro&&W.macro.start) ? W.macro : macroSchedWindow();
    const lb = Number(W.macro?.months ? W.macro.months-1 : (S.scheduler?.macro_lookback_months ?? 2));
    const rp = Number(S.scheduler?.repeat_minutes ?? 0);
    const win = (a,b)=> (a||'—') + ' ~ ' + (b||'—');
    // 各指标/类别采集时间窗口：来自后端 /api/schedule-windows（按真实配置计算，前端不硬编码）
    const timeRows = [
      ['宏观指标（全部）', `月度 · 次月发布`, win(mw.start,mw.end), `当前月往前 ${lb} 个月（共 ${lb+1} 期），幂等 upsert；覆盖刚发布的上月数据`],
      ['ETF 基金（全部）', `日频 · 每交易日`, win(W.etf?.start,W.etf?.end), `按 etf.default_trade_days=${W.etf?.days??'—'}，最近已结束交易日`],
      ['指数日线（全部）', `日频 · 每交易日`, win(W.index?.start,W.index?.end), `最近一个已结束交易日（start=end）`],
      ['交易原始数据（全部）', `日频 · 每交易日`, win(W.trade?.start,W.trade?.end), `交易所 / 两融 / 快照；快照仅当日不可回溯`],
    ];
    (CATALOG.macro||[]).slice(0,12).forEach(x=>timeRows.push([
      `　└ ${esc(x.name)}`, esc(x.code), esc(x.granularity||'月度'), win(mw.start,mw.end),
    ]));
    // 下拉框枚举含义：采集范围 + 任务编排预设，均用后端真实数据生成说明
    const rangeNotes = [
      '<b>全量 full</b>：宏观 + ETF + 指数 + 交易（四类全采）',
      '<b>仅交易 trade</b>：只采交易，跳过宏观/ETF/指数',
      '<b>仅宏观 / 仅 ETF / 仅指数</b>：只采对应一类，不采交易',
    ].join('；');
    const stageNames = Object.fromEntries((S.scheduler?.stages||[]).map(s=>[s.stage,s.name]));
    const presetNotes = (S.scheduler?.presets||[]).filter(p=>p.key!=='custom').map(p=>
      `<b>${esc(p.label)}</b>（${esc(p.key)}）= ${(p.stages||[]).map(s=>esc(stageNames[s]||s)).join(' → ') || '手动勾选'}`
    ).join('；');
    const schedHistory = (S.scheduler?.history||[]).map(h=>[
      esc(h.run_time||'—'), esc(h.run_id||'—'), '全量',
      `<span class="tag ${h.status==='failed'?'failed':'success'}">${h.status==='failed'?'失败':'成功'}</span>`,
      String(h.calls ?? '—'), `${h.duration_sec ?? '—'}s`,
    ]);
    return head('任务调度','每日定时调度 · 采集完成后自动增量重算')+`<div class="trigger-grid" style="grid-template-columns:1fr">
    <div class="trigger-card"><div class="tc-head"><h3>⏰ 定时调度 <small>主触发</small></h3><label class="switch-row"><input type="checkbox" id="dpSchedEnabled" ${S.scheduler?.enabled?'checked':''}> 启用</label></div><div class="tc-body">
      <div class="tc-row"><label>触发时刻</label><input class="prec-input" type="time" id="dpSchedTime" value="${esc(S.scheduler?.time||'')}" style="width:100px"><label>采集范围</label><select class="form-select" id="dpSchedRunType" style="width:160px">${[['full','全量 full'],['macro','仅宏观 macro'],['etf','仅 ETF etf'],['index','仅指数 index'],['trade','仅交易 trade']].map(([v,l])=>`<option value="${v}" ${S.scheduler?.run_type===v?'selected':''}>${l}</option>`).join('')}</select><label>任务编排</label><select class="form-select" id="dpSchedPipeline" style="width:190px" data-act="sched-pipeline">${(S.scheduler?.presets||[{key:'collect_process',label:'采集 + 处理（推荐）'}]).map(p=>`<option value="${p.key}" ${curPl===p.key?'selected':''}>${p.label}</option>`).join('')}</select><label>补跑窗口</label><input class="prec-input" type="number" id="dpSchedCatchUp" min="0" max="720" value="${S.scheduler?.catch_up_minutes ?? 30}" style="width:64px" title="服务在触发时刻没运行时，启动后多少分钟内仍补跑一次"><span class="hint">分钟</span><label>失败重试间隔</label><input class="prec-input" type="number" id="dpSchedRepeat" min="0" max="720" value="${rp}" style="width:64px" title="0=每天只跑一次（失败也不重试）；大于0=窗口内上一次编排失败后，间隔该分钟数再自动重试。当天已成功则不再触发；编排仍在运行时不排队"><span class="hint">分钟（0=每日一次）</span><label>宏观回溯月数</label><input class="prec-input" type="number" id="dpSchedLookback" min="0" max="12" value="${lb}" style="width:64px"><label>下次运行</label><span class="hint" id="dpSchedNext">${S.scheduler.next_run}</span></div>
      <div class="tc-row" id="dpSchedFlowRow" style="display:${curPl==='custom'?'flex':'none'};flex-wrap:wrap;gap:8px">
        <label>编排步骤</label>
        ${(S.scheduler?.stages||[]).map((s,i)=>{
          const on = curStages.includes(s.stage);
          return `<label class="switch-row" title="${esc(s.desc||'')}" style="margin-right:12px">
            <input type="checkbox" data-sched-stage="${s.stage}" ${on?'checked':''}> ${i+1}. ${esc(s.name)}</label>`;
        }).join('')}
        <span class="hint">按「数据采集（含交易） → 宏观指标重算 → 交易指标重算 → 数仓分层重建」固定顺序执行，勾选即参与；未勾选的步骤跳过</span>
      </div>
      <div class="tc-row" style="margin-top:6px"><span class="hint">当前编排：<b>${esc(S.scheduler?.flow_summary||'—')}</b></span></div>
      <div class="tc-row tc-row-foot"><button class="btn btn-primary btn-sm" data-act="save-sched">保存调度配置</button><button class="btn btn-sm" data-act="sched-run-now"><i class="ti ti-player-play"></i> 立即触发一次</button></div>
      <div class="tc-note">宏观采集窗口：${mw.start} ~ ${mw.end}（当前月 + 前 ${lb} 月）· 采集完成后自动增量重算 · 重复间隔 ${rp} 分钟（0=每日一次）· 忙时排队等待</div></div></div></div>
    <div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 定时任务清单 <small>独立管理 · 可增删改查</small></h3><span class="sub"><button class="btn btn-primary btn-sm" data-act="schedtask-add"><i class="ti ti-plus"></i> 新建任务</button></span></div><div class="card-body">${scheduledTaskTable()}</div></div>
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
    <div class="card"><div class="card-header"><h3><i class="ti ti-clock" style="color:var(--blue)"></i> 各指标默认采集时间</h3><span class="sub">定时调度下每类数据的采集口径与窗口</span></div><div class="card-body">${tbl(['数据类别 / 指标','代码 / 频率','默认采集窗口','说明'], timeRows)}</div></div>`;
  },
};

/* ==========================================================================
 * 渲染 / 导航
 * ========================================================================== */
const SIDEBAR_STATE_KEY = 'mdc_sidebar_collapsed';
let sidebarCollapsed = localStorage.getItem(SIDEBAR_STATE_KEY) === '1';
function applySidebarCollapsed(){
  const layout = document.querySelector('.layout');
  if(layout) layout.classList.toggle('sidebar-collapsed', sidebarCollapsed);
  const btn = document.querySelector('#sidebar [data-act="sidebar-toggle"]');
  if(btn){
    const title = sidebarCollapsed ? '展开导航' : '收起导航';
    btn.title = title;
    btn.setAttribute('aria-label', title);
    btn.innerHTML = `<i class="ti ti-${sidebarCollapsed?'chevron-right':'chevron-left'}"></i>`;
  }
}
function toggleSidebarCollapsed(){
  sidebarCollapsed = !sidebarCollapsed;
  localStorage.setItem(SIDEBAR_STATE_KEY, sidebarCollapsed ? '1' : '0');
  applySidebarCollapsed();
  // 侧栏宽度变化后同步重排已渲染的 ECharts，避免图表仍按旧宽度绘制
  setTimeout(()=>{ $$('.chart-box').forEach(dom=>window.echarts?.getInstanceByDom(dom)?.resize()); }, 200);
}
/* ---------------- 权限管理（管理员） ---------------- */
function userTableHtml(){
  const rows = (AUTH_USERS||[]).map(u=>[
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
  <tr><td>管理员</td><td>总览、数据采集、数据处理、数据看板、运维监控、用户管理</td></tr>
  <tr><td>普通用户</td><td>总览、数据采集、数据处理、数据看板</td></tr>
  <tr><td>运维用户</td><td>总览、数据看板、运维监控</td></tr>
  <tr><td>预览用户</td><td>仅数据看板（免登录，未登录访问自动进入）</td></tr>
  </tbody></table></div></div>`;
async function loadUsers(){
  try { const r = await api('/api/users'); AUTH_USERS = r.users||[]; }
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
async function submitLogin(){
  try{
    await api('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:byId('authUser')?.value||'', password:byId('authPass')?.value||''})});
    toast('登录成功，正在加载…','ok');
    closeModal();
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
  let h = `<button type="button" class="sidebar-toggle" data-act="sidebar-toggle" title="${sidebarCollapsed?'展开导航':'收起导航'}"><i class="ti ti-${sidebarCollapsed?'chevron-right':'chevron-left'}"></i></button>`;
  NAV[curMod].groups.forEach(g=>{
    h += `<div class="cap" title="${esc(g.cap)}">${g.cap}</div>`;
    g.items.forEach(it=>{
      h += `<div class="fn ${it.id===curView?'active':''}" data-view="${it.id}" title="${esc(it.name)}"><i class="ti ti-${it.icon}"></i><span>${it.name}</span>${it.badge?`<span class="badge badge-sm ${it.badge==='TODO'?'bg-secondary':'bg-red'}">${it.badge}</span>`:''}</div>`;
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
  $('#views').innerHTML = Object.entries(VIEWS).map(([k,v])=>`<section class="view ${k===curView?'active':''}" id="v-${k}">${v()}</section>`).join('');
  Object.entries(ranges).forEach(([id, r])=>{
    const v = byId(id); if(!v) return;
    const s = v.querySelector('[data-range-start]'), e = v.querySelector('[data-range-end]');
    if(s && r.s) s.value = r.s;
    if(e && r.e) e.value = r.e;
  });
  applyDefaultRanges();
  hydrateTables();
  // 视图 DOM 重建会清空 #logBody / 汇总卡片：从内存缓冲回放日志，并立即补一次最新状态。
  // 否则首屏 poll 已推进 seq 后日志永久空白，卡片要等下一个 15s 周期才刷新。
  replayLiveLogs();
  applyStatusToSummaryCards(S);
}
function switchView(id, forceDash=false){
  if(!VIEWS[id]) return;
  // 预览身份只允许看板视图；导航隐藏之外的兜底，后端接口仍会独立鉴权。
  if(isPreview() && !id.startsWith('dash')) return;
  curView = id;
  $$('.view').forEach(x=>x.classList.remove('active'));
  const el = byId('v-'+id); if(el) el.classList.add('active');
  // 宏观顶部中国/美国/基金行业标签切换视图时，左侧导航仍统一高亮「宏观指标」
  const navId = (id==='dashmacro_us'||id==='dashfund') ? 'dashmacro' : id;
  $$('.fn').forEach(x=>x.classList.toggle('active',x.dataset.view===navId));
  if(id==='dashmacro'||id==='dashmacro_us'||id==='dashfund') syncMacroDimTabs(byId('v-'+id));
  if(id.startsWith('dash')) setTimeout(()=>{ loadDashboard(forceDash); }, 30);
  if(id==='ovCollect') setTimeout(()=>{ renderOverview(); loadOverviewFlow(); }, 60);
  // 进入采集控制台立即补最新状态并回放日志，不等 15s 定时周期
  if(id==='console'){ refreshSummaryCards(); replayLiveLogs(); }
  if(id==='macrocalc') setTimeout(()=>loadDerived(DERIVED_MONTH||CURRENT_MONTH), 30);
  if(id==='etfcalc'){ syncEtfCalcDimTabs(byId('v-etfcalc')); setTimeout(()=>loadEtfCalc(), 30); }
  if(id.startsWith('prev-')) setTimeout(()=>loadPreview(id.replace('prev-','')).then(()=>rerenderView(id)), 30);
  if(id==='mon-timing') setTimeout(()=>loadApiTiming().then(()=>{ rerenderView(id); renderTimingTable(); }), 30);
  else if(id.startsWith('mon-')) setTimeout(()=>loadMonitor().then(()=>rerenderView(id)), 30);
  if(id==='tasks') setTimeout(()=>{ loadTasks(); startTaskTimer(); }, 30);
  if(id!=='tasks') stopTaskTimer();
  if(id==='tasksched') setTimeout(()=>Promise.all([loadScheduleWindows(),loadScheduledTasks()]).then(()=>rerenderView('tasksched')), 30);
  if(id==='etfcfg'||id==='tradecfg') setTimeout(()=>loadScheduleWindows().then(()=>rerenderView(id)), 30);
  if(id==='users') setTimeout(()=>loadUsers(), 30);
  window.scrollTo({top:0,behavior:'smooth'});
}
/* 数据到达后重渲染当前视图内容（保留激活态） */
function rerenderView(id){
  if(curView!==id) return;
  const el = byId('v-'+id); if(!el || !VIEWS[id]) return;
  el.innerHTML = VIEWS[id]();
  hydrateTables();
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
  curMod = mod;
  $$('.mod').forEach(x=>x.classList.toggle('active',x.dataset.mod===mod));
  curView = NAV[mod].view || NAV[mod].groups[0].items[0].id;
  buildSidebar(); switchView(curView);
}

/* ==========================================================================
 * 图表（ECharts）
 * ========================================================================== */
/* X 轴必须取所有 series 的日期并集：图1 GDP 是季度点、进出口是月度点，
   若只取第一条 series（GDP）作为 categories，进出口最新月份（如 2026-10）会没有坐标而不展示。 */
function chartCategories(chart){
  const cats = new Set();
  (chart?.series||[]).forEach(s=>(s?.data||[]).forEach(p=>{
    if(Array.isArray(p) && p[0]!=null && p[0]!=='') cats.add(String(p[0]));
  }));
  (chart?.index_data||[]).forEach(p=>{
    if(Array.isArray(p) && p[0]!=null && p[0]!=='') cats.add(String(p[0]));
  });
  return [...cats].sort();
}
function filteredData(chart, months){
  const categories = chartCategories(chart);
  if(!months || months>=999) return categories;
  // 有些图（如 ETF 净流入细分）x 轴是名称而非日期，按时间过滤时原样保留
  const end = new Date(categories[categories.length-1]||LAST);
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
// 美国宏观图2：CPI/核心CPI/PPI 是同比（%），非农是千人，tooltip 不能统一写死单位。
function macroUsTooltipFormatter(params){
  const rows = Array.isArray(params) ? params : (params ? [params] : []);
  if(!rows.length) return '';
  const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
  const body = rows.map(p=>{
    const name = esc(p.seriesName ?? '');
    const unit = name.includes('非农') ? '千人' : '%';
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
function renderChartNode(node, chart, months, opts){
  if(!node) return;
  const fullRange = !!(opts && opts.fullRange);
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const series = (chart.series||[]).map((s,i)=>{
    const values = dataOf(s);
    // 增量类柱状图按数值正负着色：正=红，负=绿；其他序列沿用调色板
    const data = s.color_by_sign
      ? values.map(v=>v==null ? null : ({value:v, itemStyle:{color:Number(v)>=0?SIGN_UP:SIGN_DOWN}}))
      : values;
    return {
      name:s.name, type:s.type||'line', data, yAxisIndex:s.y_axis_index||0,
      smooth:true, showSymbol:false, connectNulls:true,
      lineStyle:{width:2,color:CLR[i%CLR.length],...(s.dash?{type:'dashed'}:{})},
      itemStyle:{color:CLR[i%CLR.length]},
    };
  });
  const maxIdx = Math.max(0,...series.map(s=>s.yAxisIndex));
  const ax = (chart.y_axes||[]).slice();
  while(ax.length<=maxIdx) ax.push({name:'占比 (%)',position:ax.length%2?'right':'left'});
  // tooltip 立即隐藏（无淡出残影）+ 不透明背景 + 清晰文字，避免遮住图表文字/曲线
  const tooltip = {trigger:'axis',axisPointer:{type:'cross'},confine:true,
    transitionDuration:0,backgroundColor:'rgba(14,22,38,.97)',borderColor:'#2b3a52',borderWidth:1,
    textStyle:{color:'#e9eef7',fontSize:11},
    extraCssText:'box-shadow:0 8px 24px rgba(0,0,0,.45);border-radius:6px;'};
  if(chart.id==='us_prices') tooltip.formatter = macroUsTooltipFormatter;
  // 国债收益率：所有序列均为百分比，tooltip 统一带 %
  if(chart.id==='trade_bond'){
    tooltip.formatter = params => {
      const rows = Array.isArray(params) ? params : (params ? [params] : []);
      if(!rows.length) return '';
      const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
      const body = rows.map(p=>{
        const raw = p.value;
        const val = (raw==null||raw==='') ? '—'
          : Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:3}) + ' %';
        return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
          + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${esc(p.seriesName??'')}</span>`
          + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
      }).join('');
      return `<div style="min-width:190px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
    };
  }
  // 国债收益率曲线横轴支持滚动/滑动：inside 滚轮缩放 + slider 底部滑块。
  // 用户显式选定时间区间时（快捷范围/日期框），横轴默认铺满整个区间；未选区间时保留近 1 年（约 250 交易日）窗口，避免全历史过密。
  const isBond = chart.id==='trade_bond';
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
  const zoomStart = categories.length>250 ? Math.round((1-250/categories.length)*100) : 0;
  // fullRange=true：显式区间场景，横轴覆盖区间全量（isFund 一直以来就是全量展示）
  const bondStart = fullRange ? 0 : zoomStart;
  const zoomOpt = (isBond||isFund) ? {dataZoom:[
    {type:'inside',start:isFund?0:bondStart,end:100},
    {type:'slider',height:16,bottom:8,brushSelect:false,showDetail:true,start:isFund?0:bondStart,end:100},
  ]} : {};
  const gridBottom = isBond ? 76 : isFund ? 66 : 52;
  const xLabel = {fontSize:9, hideOverlap:true, rotate:categories.length>18?30:0, margin:8};
  if(isBond){
    // 债券横轴铺满整个区间后点位可达数千：改水平短日期（近半年 MM-DD / 更长 YYYY-MM）并自动抽稀，
    // 避免斜排标签挤成一团；放大（dataZoom）后 ECharts 会自动加密标签。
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
      if(chart.id==='us_prices' && i===0) opt.axisLabel.formatter = v => (v==null?'':`${v}%`);
      // 国债收益率两个轴都是 %，刻度统一加百分号
      if(isBond) opt.axisLabel.formatter = v => (v==null?'':`${v}%`);
      // 基金图刻度保留两位小数，名称与刻度不重叠
      if(isFund) opt.axisLabel.formatter = v => (v==null||v==='')?'':Number(v).toFixed(2);
      return opt;
    }), series, ...zoomOpt,
  },{notMerge:true});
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
  const line = (s,i,gi,yi)=>({name:s.name,type:'line',xAxisIndex:gi,yAxisIndex:yi,data:dataOf(s),
    smooth:true,showSymbol:false,symbolSize:5,connectNulls:true,
    lineStyle:{width:2,color:CLR[i%CLR.length]},itemStyle:{color:CLR[i%CLR.length]}});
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
      {type:'value',name:'两融余额 (亿元)',position:'left',gridIndex:0,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      {type:'value',name:'参与交易投资者数 (万名)',position:'right',gridIndex:0,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
      {type:'value',name:'比例 (%)',position:'left',gridIndex:1,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
      {type:'value',name:'占比 (%)',position:'right',gridIndex:1,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
    ],
    dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
    series:[
      ...upper.map((s,i)=>line(s,i,0,s.y_axis_index===2?1:0)),
      ...lower.map((s,i)=>line(s,i+upper.length,1,2)),
      ...lowerRight.map((s,i)=>line(s,i+upper.length+lower.length,1,3)),
    ],
  },{notMerge:true});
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
  const item = (s,i,gi,yi)=>{
    const o = {
      name:s.name, type:s.type||'line', xAxisIndex:gi, yAxisIndex:yi, data:dataOf(s),
      smooth:s.type!=='bar', showSymbol:false, symbolSize:5, connectNulls:true,
      barMaxWidth:22, barGap:'20%',
      lineStyle:{width:2,color:CLR[i%CLR.length]}, itemStyle:{color:CLR[i%CLR.length]},
    };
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
      {type:'value',name:'集中度 (%)',position:'right',gridIndex:0,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:false}},
      {type:'value',name:'涨跌家数 (家)',position:'left',gridIndex:1,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
    ],
    dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
    series:[
      ...upper.map((s,i)=>item(s,i,0,s.y_axis_index)),
      ...lower.map((s,i)=>item(s,i+upper.length,1,2)),
    ],
  },{notMerge:true});
  return ins;
}
/* ==========================================================================
 * 估值页图表：沪深300风险溢价率（FED 差值）
 *  - valuation_band：折线 + 均值±1σ/±2σ 阴影通道（markArea）
 *  - valuation_percentile：全历史百分位曲线（0~100%）
 * ========================================================================== */
function renderValuationBandNode(node, chart, months){
  if(!node) return null;
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const nameOf = s=>s.name||'';
  const find = key => (chart.series||[]).find(s=>nameOf(s)===key);
  const rpS=find('风险溢价率'), avgS=find('历史均值');
  const u1=find('均值+1σ'), l1=find('均值−1σ'), u2=find('均值+2σ'), l2=find('均值−2σ');
  const mkArea = (lo,hi,color)=>{
    const loS=find(lo), hiS=find(hi);
    if(!loS||!hiS) return undefined;
    const lm=new Map(loS.data||[]), hm=new Map(hiS.data||[]);
    const data=[];
    categories.forEach(c=>{ if(lm.has(c)&&hm.has(c)){
      data.push([{xAxis:c,yAxis:lm.get(c),itemStyle:{color}},{xAxis:c,yAxis:hm.get(c)}]); }});
    return data.length?{silent:true,data}:undefined;
  };
  const area2 = mkArea('均值−2σ','均值+2σ','rgba(37,99,235,.07)');
  const area1 = mkArea('均值−1σ','均值+1σ','rgba(37,99,235,.13)');
  const series = [
    {name:'风险溢价率',type:'line',data:dataOf(rpS||{data:[]}),yAxisIndex:0,smooth:false,showSymbol:false,
      lineStyle:{width:2.4,color:CLR[0]},itemStyle:{color:CLR[0]},
      markArea: area2||area1 ? {silent:true,data:[...(area2?.data||[]),...(area1?.data||[])]} : undefined},
    {name:'历史均值',type:'line',data:dataOf(avgS||{data:[]}),yAxisIndex:0,smooth:false,showSymbol:false,
      lineStyle:{width:1.6,color:CLR[2],type:'dashed'},itemStyle:{color:CLR[2]}},
    {name:'均值+1σ',type:'line',data:dataOf(u1||{data:[]}),yAxisIndex:0,smooth:false,showSymbol:false,
      lineStyle:{width:1,color:CLR[4],type:'dotted',opacity:.8},itemStyle:{color:CLR[4]}},
    {name:'均值−1σ',type:'line',data:dataOf(l1||{data:[]}),yAxisIndex:0,smooth:false,showSymbol:false,
      lineStyle:{width:1,color:CLR[4],type:'dotted',opacity:.8},itemStyle:{color:CLR[4]}},
    {name:'均值+2σ',type:'line',data:dataOf(u2||{data:[]}),yAxisIndex:0,smooth:false,showSymbol:false,
      lineStyle:{width:1,color:CLR[5],type:'dotted',opacity:.6},itemStyle:{color:CLR[5]}},
    {name:'均值−2σ',type:'line',data:dataOf(l2||{data:[]}),yAxisIndex:0,smooth:false,showSymbol:false,
      lineStyle:{width:1,color:CLR[5],type:'dotted',opacity:.6},itemStyle:{color:CLR[5]}},
  ];
  // 叠加沪深300收盘点位（右轴）：与风险溢价率同一交易日，量级为点、与 % 分轴
  const idxS=find('沪深300');
  if(idxS && (idxS.data||[]).length){
    series.push({name:'沪深300',type:'line',data:dataOf(idxS),yAxisIndex:1,smooth:true,showSymbol:false,
      lineStyle:{width:1.6,color:'#e8b339',opacity:.85},itemStyle:{color:'#e8b339'}});
  }
  ins.setOption({animation:false,color:CLR,
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true,
      formatter: params => {
        const rows = Array.isArray(params) ? params : (params ? [params] : []);
        if(!rows.length) return '';
        const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
        const body = rows.map(p=>{
          const nm = esc(p.seriesName ?? '');
          const isIdx = nm === '沪深300';
          const raw = p.value;
          const val = (raw==null||raw==='') ? '—'
            : Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:isIdx?0:2}) + (isIdx?' 点':' %');
          return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
            + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${nm}</span>`
            + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
        }).join('');
        return `<div style="min-width:185px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
      }},
    legend:{top:2,type:'scroll',textStyle:{fontSize:10}},
    grid:{left:58,right:(idxS && (idxS.data||[]).length)?62:38,top:44,bottom:64},
    xAxis:{type:'category',data:categories,axisLabel:{fontSize:9,hideOverlap:true,rotate:categories.length>18?30:0},axisLine:{lineStyle:{color:'#e3e9f2'}}},
    yAxis:[
      {type:'value',scale:true,name:'风险溢价率 (%)',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:v=>Number(v).toFixed(1)+'%'},
        splitLine:{lineStyle:{color:'#edf1f7'}}},
      {type:'value',scale:true,name:'沪深300 (点)',position:'right',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:v=>Number(v).toFixed(0)},splitLine:{show:false}},
    ],
    dataZoom:[{type:'inside'},{type:'slider',height:16,bottom:6,brushSelect:false}],
    series,
  },{notMerge:true});
  return ins;
}
function renderValuationPercentileNode(node, chart, months){
  if(!node) return null;
  const ins = initChart(node);
  const categories = filteredData(chart, months);
  const pctS=(chart.series||[]).find(s=>s.name==='历史百分位')||{data:[]};
  const m=new Map(pctS.data||[]);
  const data=categories.map(c=>m.has(c)?m.get(c):null);
  const idxS=(chart.series||[]).find(s=>s.name==='沪深300')||null;
  const idxMap=idxS ? new Map(idxS.data||[]) : null;
  const idxData=idxMap ? categories.map(c=>idxMap.has(c)?idxMap.get(c):null) : null;
  const seriesList=[{name:'历史百分位',type:'line',data,smooth:true,showSymbol:false,connectNulls:true,
      lineStyle:{width:2,color:CLR[1]},itemStyle:{color:CLR[1]},
      areaStyle:{color:CLR[1],opacity:.12},
      markLine:{silent:true,symbol:'none',data:[
        {yAxis:80,lineStyle:{color:CLR[4],type:'dashed',width:1},label:{formatter:'80% 高估区',position:'insideEndTop',color:'#c5282d',fontSize:10}},
        {yAxis:20,lineStyle:{color:CLR[3],type:'dashed',width:1},label:{formatter:'20% 低估区',position:'insideEndTop',color:'#8056d8',fontSize:10}},
      ]}}];
  if(idxData && idxS.data.length) seriesList.push({name:'沪深300',type:'line',data:idxData,yAxisIndex:1,
    smooth:true,showSymbol:false,connectNulls:true,lineStyle:{width:1.6,color:'#e8b339',opacity:.85},itemStyle:{color:'#e8b339'}});
  ins.setOption({animation:false,color:CLR,
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true,
      formatter: params => {
        const rows = Array.isArray(params) ? params : (params ? [params] : []);
        if(!rows.length) return '';
        const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
        const body = rows.map(p=>{
          const nm = esc(p.seriesName ?? '');
          const isIdx = nm === '沪深300';
          const raw = p.value;
          const val = (raw==null||raw==='') ? '—'
            : Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:isIdx?0:1}) + (isIdx?' 点':'%');
          return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
            + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${nm}</span>`
            + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
        }).join('');
        return `<div style="min-width:185px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
      }},
    legend:{top:2,type:'scroll',show:!!(idxData && idxS.data.length),textStyle:{fontSize:10}},
    grid:{left:58,right:(idxData && idxS.data.length)?62:38,top:44,bottom:64},
    xAxis:{type:'category',data:categories,axisLabel:{fontSize:9,hideOverlap:true,rotate:categories.length>18?30:0},axisLine:{lineStyle:{color:'#e3e9f2'}}},
    yAxis:[
      {type:'value',min:0,max:100,name:'历史百分位 (%)',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:'{value}%'},splitLine:{lineStyle:{color:'#edf1f7'}}},
      {type:'value',scale:true,name:'沪深300 (点)',position:'right',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:v=>Number(v).toFixed(0)},splitLine:{show:false}},
    ],
    dataZoom:[{type:'inside'},{type:'slider',height:16,bottom:6,brushSelect:false}],
    series:seriesList,
  },{notMerge:true});
  return ins;
}
function renderValuationSummary(){
  const box=$('.view.active [data-val-summary]'); if(!box) return;
  const s=DB.valuation?.summary||{};
  const pct=s.percentile;
  const pctCls = pct==null?'neutral':(pct>=80?'down':pct<=20?'up':'neutral');
  const pctTag = pct==null?'—':(pct>=80?'高估区（股票偏贵）':pct<=20?'低估区（股票便宜）':'中性区间');
  box.innerHTML =
    statCard('gauge','ic-blue', s.risk_premium==null?'—':fmtNum(s.risk_premium)+'%', `当前风险溢价率 · ${s.date||'—'}`, s.avg==null?'':`均值 ${fmtNum(s.avg)}%`, 't-blue')+
    statCard('percent','ic-green', pct==null?'—':fmtNum(pct)+'%', '当前全历史百分位', pctTag, pctCls)+
    statCard('trending-up','ic-orange', s.upper1std==null?'—':`${fmtNum(s.lower1std)}% ~ ${fmtNum(s.upper1std)}%`, '均值 ±1σ 区间', s.upper2std==null?'':`±2σ ${fmtNum(s.lower2std)}% ~ ${fmtNum(s.upper2std)}%`, 't-orange')+
    statCard('calendar','ic-purple', fmt(s.total_days||0), '历史交易日样本', s.close==null?'':`沪深300收盘 ${fmtNum(s.close)}`, 't-blue');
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
    // 0 点所在格位：两轴必须一致，否则 0 线又错开
    const slot = Math.min(N-1, Math.max(1, Math.round(avg*N)));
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
    const idxName = chart.index_name || '上证指数 (点)';
    const idxLookup = new Map(chart.index_data||[]);
    const idxValues = categories.map(c=>idxLookup.has(c)?idxLookup.get(c):null);
    const lowerAxes = (chart.y_axes||[]).map((a,i)=>({
      type:'value', name:a.name||'', position:a.position||'left', offset:a.offset||0, gridIndex:1,
      ...(zeroRanges[i]||{}),
      nameGap:zeroRanges[i]?26:undefined,
      nameTextStyle:{fontSize:9,padding:[0,0,0,a.offset?32:0]}, axisLabel:{fontSize:9},
      splitLine:{show:true,lineStyle:{color:i===0?'#e6eaf0':'#eef1f6',type:i===0?'solid':'dashed'}},
    }));
    ins.setOption({animation:false,color:CLR,
      grid:[{left:62,right:34+(lowerAxes.length-1)*62,top:52,height:'30%'},
            {left:62,right:34+(lowerAxes.length-1)*62,top:'50%',bottom:96}],
      axisPointer:{link:[{xAxisIndex:'all'}]},
      legend:{top:4,type:'scroll',textStyle:{fontSize:10}},
      tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true},
      xAxis:[
        {type:'category',gridIndex:0,data:categories,boundaryGap:hasBar,axisLabel:{show:false},axisTick:{show:false},splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}}},
        {type:'category',gridIndex:1,data:categories,boundaryGap:hasBar,splitLine:{show:true,lineStyle:{color:'#eef1f6',type:'dashed'}},axisLabel:{fontSize:9,hideOverlap:true,rotate:30,margin:14}},
      ],
      yAxis:[{type:'value',name:idxName,position:'left',gridIndex:0,scale:true,nameTextStyle:{fontSize:9},axisLabel:{fontSize:9,formatter:v=>Number(v).toFixed(0)},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},...lowerAxes],
      dataZoom:[{type:'inside',xAxisIndex:[0,1]},{type:'slider',xAxisIndex:[0,1],height:20,bottom:8,brushSelect:false,showDetail:true,handleSize:'110%',dataBackground:{lineStyle:{opacity:.3},areaStyle:{opacity:.1}}}],
      series:[
        {name:idxName,type:'line',xAxisIndex:0,yAxisIndex:0,data:idxValues,smooth:true,showSymbol:false,connectNulls:true,lineStyle:{width:2,color:'#3b5bdb'},itemStyle:{color:'#3b5bdb'},areaStyle:{color:'#3b5bdb',opacity:.08}},
        ...(chart.series||[]).map((s,i)=>({name:s.name,type:s.type||'bar',xAxisIndex:1,yAxisIndex:(s.y_axis_index||0)+1,data:dataOf(s),barMaxWidth:20,barGap:'20%',itemStyle:{color:CLR[(i+1)%CLR.length]}})),
      ],
    },{notMerge:true});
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

/* ---- ETF 明细交互（按天 / 单 ETF / 总份额） ---- */
let etfDetailState = {code:'', page:1, start:'', end:''};
// 宽基 Top5 每图独立保存明细状态，避免六组图之间串页/串标的
const ETF_RANK_PAGE_SIZE = 10;
const etfBroadRankStates = new Map();
const etfBroadRankStateOf = chartId => {
  if(!etfBroadRankStates.has(chartId)){
    etfBroadRankStates.set(chartId,{code:'',page:1,start:'',end:'',seq:0});
  }
  return etfBroadRankStates.get(chartId);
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

let _etfDailySeq = 0;
async function etfLoadDailyDetail(){
  const seq = ++_etfDailySeq;
  let tableBox = byId('etfDailyTable'), totalBox = byId('etfDailyTotal');
  if(!tableBox||!totalBox) return;
  const p = ETF_RANGE();
  const qs = new URLSearchParams({months:String(p.months||12)});
  if(p.start) qs.set('start',p.start); if(p.end) qs.set('end',p.end);
  try{
    const res = await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq !== _etfDailySeq) return;  // 已有更新的加载请求，丢弃本次结果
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
  if(!panel.hidden && etfDetailState.code===meta.code){ panel.hidden=true; etfDetailState.code=''; return; }
  etfDetailState.code=meta.code; etfDetailState.page=1;
  etfDetailState.start=chart.detail_start||''; etfDetailState.end=chart.detail_end||'';
  panel.hidden=false; panel.innerHTML='<div class="hint">加载每日明细…</div>';
  await etfRenderRankPage(panel, chart, meta);
}
async function etfRenderRankPage(panel, chart, meta){
  const qs=new URLSearchParams({code:meta.code,page:String(etfDetailState.page),page_size:'100',order:'desc'});
  if(etfDetailState.start)qs.set('start',etfDetailState.start); if(etfDetailState.end)qs.set('end',etfDetailState.end);
  try{
    const res=await api('/api/data/etf?'+qs.toString());
    if(etfDetailState.code!==meta.code) return;
    const rows=res.rows||[];
    const netCell=v=>v==null?'<span class="muted-inline">折算日</span>':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${fmtNum(v)} <small>亿元</small></span>`;
    panel.innerHTML=`<div class="etf-day-detail-title">${esc(meta.name)}（${esc(meta.code)}）· 每日申赎明细（共 ${fmtNum(res.total)} 条，第 ${res.page} 页）</div>
      <table class="etf-day-detail-table"><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>份额(亿份)</th><th>份额变化(亿份)</th><th>变化率(%)</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r['交易日期'])}</td><td class="num">${netCell(r['净流入(亿元)'])}</td>
        <td class="num">${fmtNum(r['份额(亿份)'])}</td><td class="num">${signed(r['份额变化(亿份)'],'亿份')}</td>
        <td class="num">${r['份额变化率(%)']==null?'—':fmtNum(r['份额变化率(%)'])+'%'}</td></tr>`).join('')}</tbody></table>
      <div class="pager" style="margin-top:8px">${res.page>1?`<button class="btn btn-sm" data-act="etf-rank-prev">上一页</button>`:''}<span class="hint"> 第 ${res.page}/${res.pages} 页 </span>${res.page<res.pages?`<button class="btn btn-sm" data-act="etf-rank-next">下一页</button>`:''}</div>`;
    panel.querySelector('[data-act="etf-rank-prev"]')?.addEventListener('click',()=>{etfDetailState.page--;etfRenderRankPage(panel,chart,meta);});
    panel.querySelector('[data-act="etf-rank-next"]')?.addEventListener('click',()=>{etfDetailState.page++;etfRenderRankPage(panel,chart,meta);});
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
  const calcMode = !!ETF_CALC_TABLES.shares.calcMode;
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
  Object.assign(ETF_CALC_TABLES.shares,{rows:desc,page:1,total:desc.length,rangeParams});
  renderEtfCalcTable('shares');
  return {asc,cum};
}
let _etfSharesSeq = 0;
async function etfLoadSharesDetail(){
  const seq = ++_etfSharesSeq;
  let tableBox=byId('etfSharesTable'), totalBox=byId('etfSharesTotal');
  if(!tableBox||!totalBox) return;
  const p=ETF_RANGE(); const rangeParams={months:p.months||12};
  if(p.start)rangeParams.start=p.start; if(p.end)rangeParams.end=p.end;
  try{
    const qs=new URLSearchParams({...rangeParams,view:'total'});
    const res=await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq !== _etfSharesSeq) return;  // 已有更新的加载请求，丢弃本次结果
    // DOM 可能在 await 期间被重建，重新取当前文档中的节点
    totalBox = byId('etfSharesTotal') || totalBox;
    tableBox = byId('etfSharesTable') || tableBox;
    ETF_CALC_TABLES.shares.calcMode = false;  // 看板汇金卡片保持原列，不带入数据处理页新增字段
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
        const st=ETF_CALC_TABLES.shares, idx=st.rows.findIndex(r=>r.date===date);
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
  const calcMode = !!ETF_CALC_TABLES.shares.calcMode;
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
  const st=ETF_CALC_DETAIL[kind].get(date)||{page:1,size:10};
  ETF_CALC_DETAIL[kind].set(date,st);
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
  const wide = !!c.wide || (!c.pair && (c.layout==='etf_overlay' || c.layout==='etf_rank' || c.layout==='trade_margin_split' || c.layout==='trade_market_split' || c.layout==='trade_bond_yield'));
  const tall = c.layout==='trade_margin_split' || c.layout==='trade_market_split' || c.layout==='etf_rank';
  // 汇金专属明细卡片只挂在汇金主图，避免其他叠加指数图重复出现汇金明细
  const extra = (c.id==='etf_huijin' && c.layout==='etf_overlay') ? `<div class="card extra-detail-card" data-extra="daily">
      <div class="card-header"><h3 style="font-size:12.5px">汇金维度 · 按天流通份额 / 申赎净流入明细</h3><span class="hint" style="margin-left:auto">点击某天展开当日各 ETF 明细</span></div>
      <div class="card-body"><div class="etf-daily-total" id="etfDailyTotal"></div><div class="table-wrap" id="etfDailyTable"><div class="hint">加载中…</div></div></div></div>
    <div class="card extra-detail-card" data-extra="shares">
      <div class="card-header"><h3 style="font-size:12.5px">汇金维度 · 每日总份额（含累计变化）</h3><span class="hint" style="margin-left:auto">柱子=每日份额存量，折线=累计变化，点击柱子展开当日 ETF 明细</span></div>
      <div class="card-body"><div class="chart-box" id="etfSharesCumChart" style="height:300px"></div><div class="etf-daily-total" id="etfSharesTotal"></div><div class="table-wrap" id="etfSharesTable"><div class="hint">加载中…</div></div></div></div>` : '';
  const rankDetail = c.layout==='etf_rank' ? `<div class="etf-daily-detail" data-detail-for="${esc(c.id)}" hidden></div>` : '';
  return `<div class="card ${wide?'wide-card':''}" data-chart-card="${esc(c.id)}" data-pair="${esc(c.pair||'')}"><div class="card-header" style="padding:9px 13px"><h3 style="font-size:12.5px">${esc(c.title)}</h3>${c.note?`<i class="ti ti-info-circle" style="margin-left:auto;color:#8fa6c4" title="${esc(c.note)}"></i>`:''}</div>
    <div class="card-body" style="padding:6px"><div class="chart-box ${tall?'tall':''} ${c.layout==='etf_overlay'?'overlay':''} ${c.layout==='trade_market_split'?'tm-tall':''}"></div>${rankDetail}</div></div>${extra}`;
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

function renderDash(){
  const grp = curView==='dashval' ? 'valuation'
            : curView==='dashmacro_us' ? 'macro_us'
            : curView.replace('dash','');
  if(!DB[grp]) return;
  const view = $('.view.active'); if(!view) return;
  const box = view.querySelector('[data-dash-charts]'); if(!box) return;
  const months = readQuickMonths(view, 12);
  // 宏观 / ETF / 交易统一用日期框的绝对区间过滤（快捷范围会写入日期框）
  const range = chartRange(view);
  const hasRange = range && (range.start || range.end);
  let allCharts = DB[grp].charts||[];
  // ETF 维度：严格按顶部标签（汇金/黄金/宽基）过滤，图表不得跨维度泄漏
  if(grp==='etf') allCharts = allCharts.filter(c=>c.dim===etfDim);
  // 债券维度：后端一次给全 8 条期限，前端按多选只保留勾选的序列（副本，不污染 DB 原数据）
  if(grp==='bond') allCharts = allCharts.map(c=>({...c,
    series:(c.series||[]).filter(s=>{
      const term = BOND_TERM_OPTIONS.find(t=>t[1]===s.name);
      return !term || bondTerms.includes(term[0]);
    })}));
  // 基金行业图2：后端一次给全 7 类 × 净值/份额，前端按 fund_type 只保留勾选类型（副本）
  if(grp==='fund') allCharts = allCharts.map(c=> c.id==='amac_fund_class' ? {...c,
    series:(c.series||[]).filter(s=>!s.fund_type || fundTypes.includes(s.fund_type))} : c);
  const list = allCharts.map(c=>hasRange ? rangeChart(c, range, months) : c);
  // 有绝对区间时不再让渲染函数按 months 二次裁剪
  const renderMonths = hasRange ? null : months;
  // 用户显式选定时间区间（快捷范围写入/手填日期框）时，债券图横轴默认铺满整个区间，
  // 不再被「近 250 交易日」窗口截断；区间为空时才回落到近一年窗口。
  const explicitRange = !!(range.start || (range.end && range.end !== LAST));
  if(grp==='valuation') renderValuationSummary();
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
  box.innerHTML = cardsHtml;
  const meta = view.querySelector('[data-dash-meta]');
  const dimLabel = ETF_DIMS.find(x=>x[0]===etfDim)?.[1]||'';
  const periodLabel = ETF_PERIODS.find(x=>x[0]===etfPeriod)?.[1]||'日';
  if(meta) meta.textContent = grp==='valuation'
    ? `风险溢价率 · 均值±1σ/±2σ · 全历史百分位 · 2 图`
    : grp==='etf' ? `当前维度：${dimLabel} · 时间维度：${periodLabel} · 已渲染 ${list.length} 图`
    : grp==='bond' ? `已选 ${bondTerms.length} 项期限（${bondTermLabel()}）· ${list[0]?.series?.length||0} 条曲线`
    : `已渲染 ${list.length} 图`;
  // ETF 顶部标签的点击由全局事件委托统一处理（见 bindEvents），
  // 避免数据尚未加载、renderDash 尚未执行时点击无效而停留在汇金维度。
  if(grp==='etf'){ syncEtfDimTabs(view); syncEtfPeriodBtns(view); syncEtfFlowCards(view); }
  if(grp==='macro'||grp==='macro_us'||grp==='fund') syncMacroDimTabs(view);
  setTimeout(()=>{
    list.forEach((c,idx)=>{
      if(grp==='etf'){ paintEtfChart(box, c, renderMonths); return; }
      const card = box.querySelector(`[data-chart-card="${c.id}"]`);
      const target = card?.querySelector('.chart-box');
      if(!target) return;
      let ins;
      if(c.layout==='valuation_band') ins = renderValuationBandNode(target,c,renderMonths);
      else if(c.layout==='valuation_percentile') ins = renderValuationPercentileNode(target,c,renderMonths);
      else if(c.layout==='trade_margin_split') ins = renderMarginSplitNode(target,c,renderMonths);
      else if(c.layout==='trade_market_split') ins = renderTradeMarketSplitNode(target,c,renderMonths);
      else ins = renderChartNode(target,c,renderMonths,{fullRange:explicitRange});
    });
    // ETF 明细数据加载（防抖：快速切换/连续筛选时合并为一次，避免请求风暴）
    if(grp==='etf') scheduleEtfDetailLoad();
  },40);
}
let _etfDetailTimer = null;
function scheduleEtfDetailLoad(){
  clearTimeout(_etfDetailTimer);
  _etfDetailTimer = setTimeout(()=>{
    if(curView!=='dashetf') return;
    if(byId('etfDailyTable')) etfLoadDailyDetail();
    if(byId('etfSharesTable')) etfLoadSharesDetail();
  }, 180);
}
function renderOverview(){
  // DOM 重建后若已有窗口数据，立即回填卡片（取数由 loadOverviewFlow 独立负责）
  if(OV_FLOW_DATA) paintOverviewFlow(OV_FLOW_DATA);
  const node=byId('ovAssetChart'); if(!node) return;
  const cats=OV_SUMMARY?.categories||[], rows=[];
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
    ['B. 两融核心',[['MARGIN_BALANCE','两融余额','亿元','融资+融券'],['FINANCING_TO_FLOAT_MV','融资余额占流通市值比','%','融资÷流通市值'],['FINANCING_BUY_PCT','融资买入额占比','%','融资买入÷全A成交'],['ACTIVE_INVESTORS','参与交易投资者数','万名','直取（人→万名）']]],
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
  const end = new Date(LAST);
  const start = new Date(LAST);
  if(months>=999) start.setFullYear(start.getFullYear()-20); else start.setMonth(start.getMonth()-months);
  const lo = start.toISOString().slice(0,10);
  // 看板视图：data-range-start/end，直接重绘
  const s = view.querySelector('[data-range-start]'), e = view.querySelector('[data-range-end]');
  if(s && e){
    s.value = lo; e.value = LAST;
    const hint = view.querySelector('[data-range-hint]');
    if(hint) hint.textContent = `已回显 ${lo} ~ ${LAST}（快捷范围）`;
    // 看板与 ETF 计算都需要按新范围重新请求后端，否则只能拿到默认近一年数据
    if(curView.startsWith('dash')) loadDashboard();
    if(curView==='etfcalc') loadEtfCalc();
    toast(`已切换范围：${btn.textContent.trim()}`, 'info');
    return;
  }
  // 预览视图：data-filter-start/end，写入状态并真实重载
  const fs = view.querySelector('[data-filter-start]'), fe = view.querySelector('[data-filter-end]');
  const bar = view.querySelector('[data-preview-filter]');
  if(fs && fe && bar){
    fs.value = lo; fe.value = LAST;
    const kind = bar.dataset.kind||curView.replace('prev-','');
    const st = PREVIEW_STATE[kind]; if(!st) return;
    st.start = lo; st.end = LAST; st.page = 1;
    loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order})
      .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); });
    toast(`已切换范围：${btn.textContent.trim()}（${lo} ~ ${LAST}）`, 'info');
    return;
  }
  toast(`已切换范围：${btn.textContent.trim()}`, 'info');
}
function setPagerActive(btn){
  const bar = btn.closest('[data-pager]'); if(!bar) return;
  const [scope,kind] = String(bar.dataset.scope||'').split(':');
  const st = scope==='mon' ? MONITOR_STATE[kind] : scope==='prev' ? PREVIEW_STATE[kind] : scope==='calc' ? ETF_CALC_TABLES[kind] : scope==='cfg' ? ETF_CFG_STATE : null;
  if(!st && scope!=='timing') return;
  const act = btn.dataset.act;
  const pages = scope==='timing' ? (Number(TIMING_DATA.pages)||1) : scope==='mon'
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
    const details=(MONITOR_RAW.detail||[]).filter(d=>String(d['运行ID']||'')===runId);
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
      bondTerms = [...BOND_DEFAULT_TERMS];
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
      fundTypes = [...FUND_DEFAULT_TYPES];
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
      const codes = code ? [code] : [];
      const start = row?.querySelector('[data-prec-start]')?.value||'';
      const end = row?.querySelector('[data-prec-end]')?.value||'';
      submitJob('/api/collect/interface', {category:cat,codes,start,end}, `精确采集(${cat}${code?'·'+code:'·全部'})`);
      break;
    }
    case 'date-default': {
      const row = btn.closest('.ctl-row');
      const dates = row?.querySelectorAll('input[type="date"]');
      if(dates?.length===2){ dates[0].value=LAST; dates[1].value=LAST; }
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
      TRADE_CFG.sources = (TRADE_CFG.sources||[]).filter(x=>x!==code);
      rerenderView('tradecfg');
      toast(`已移除交易源：${code}（保存配置后生效）`,'info');
      break;
    }
    case 'save-trade-config': {
      saveTradeConfigUI({
        sources: TRADE_CFG.sources||[],
        start_date: '',
        end_date: '',
      });
      break;
    }
    case 'save-config': {
      if(curView==='etfcfg') { saveEtfConfigUI(view); }
      else if(curView==='idxcfg') { saveIndexConfigUI(view); }
      else if(curView==='maccfg') { saveMacroConfigUI(view); }
      else toast('配置已保存','ok');
      break;
    }
    case 'save-sched': {
      const en = $('#dpSchedEnabled')?.checked ?? true;
      const tm = $('#dpSchedTime')?.value || S.scheduler?.time || '08:30';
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
          SCHED_UI = {pipeline:null, stages:null};   // 保存成功，回落服务端配置
          toast('调度配置已保存','ok');
          Promise.all([loadStatus(),loadScheduleWindows()]).then(()=>rerenderView('tasksched'));
        })
        .catch(err=>toast('保存失败：'+err.message,'err'));
      break;
    }
    case 'sched-pipeline': {
      // 切到「自定义编排」时才展开步骤勾选框；切回预设则折叠，避免误以为预设也能改
      SCHED_UI.pipeline = btn.value;
      if(btn.value==='custom' && !SCHED_UI.stages){
        // 首次进入自定义：以当前生效编排为起点，用户只改需要改的
        SCHED_UI.stages = (S.scheduler?.flow||[]).map(f=>f.stage);
      }
      const row = byId('dpSchedFlowRow');
      if(row) row.style.display = (btn.value==='custom') ? 'flex' : 'none';
      break;
    }
    case 'sched-step': {
      SCHED_UI.pipeline = 'custom';
      SCHED_UI.stages = $$('[data-sched-stage]').filter(x=>x.checked).map(x=>x.dataset.schedStage);
      const el = byId('dpSchedFlowRow');
      if(el) el.style.display = 'flex';
      const sel = $('#dpSchedPipeline'); if(sel) sel.value = 'custom';
      break;
    }
    case 'sched-run-now': {
      // 「立即触发一次」= 按当前编排跑一个编排任务，与定时触发走同一执行体
      const pl = $('#dpSchedPipeline')?.value || S.scheduler?.pipeline || 'collect_process';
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
      const t = (SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(t) openSchedTaskModal(t);
      break;
    }
    case 'schedtask-toggle': {
      const t = (SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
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
      const t = (SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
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
      MACRO_INDS = (MACRO_INDS||[]).filter(r=>String(r[0]).trim()!==code);
      row?.remove(); toast('已从配置表删除宏观指标','info'); break;
    }
    case 'etf-tag-edit': {
      const code = btn?.dataset?.code;
      const idx = (ETF_CFG.items||[]).findIndex(x=>x.code===code);
      openEtfTagEditor(idx>=0?idx:Number(btn?.dataset?.i||0));
      break;
    }
    case 'etfcfg-filter': case 'etfcfg-reset': {
      if(act==='etfcfg-reset'){
        ETF_CFG_STATE.keyword=''; ETF_CFG_STATE.tag=''; ETF_CFG_STATE.page=1;
        const kwEl=view?.querySelector('[data-etfcfg-kw]'); if(kwEl) kwEl.value='';
        const tagEl=view?.querySelector('[data-etfcfg-tag]'); if(tagEl) tagEl.value='';
      } else {
        ETF_CFG_STATE.keyword=view?.querySelector('[data-etfcfg-kw]')?.value?.trim()||'';
        ETF_CFG_STATE.tag=view?.querySelector('[data-etfcfg-tag]')?.value||'';
        ETF_CFG_STATE.page=1;
      }
      renderEtfCfgTable();
      break;
    }
    case 'idx-row-remove': case 'etf-row-remove': {
      const isIdx=act==='idx-row-remove';
      const cfg=isIdx?INDEX_CFG:ETF_CFG;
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
    case 'filter': {
      const bar=view?.querySelector('[data-preview-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||curView.replace('prev-','');
      const st=PREVIEW_STATE[kind]; if(!st) break;
      st.code=bar.querySelector('[data-filter-code]')?.value?.trim()||'';
      st.start=bar.querySelector('[data-filter-start]')?.value||'';
      st.end=bar.querySelector('[data-filter-end]')?.value||'';
      st.size=Number(bar.querySelector('[data-filter-size]')?.value)||st.size;
      st.page=1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order}).then(()=>{
        rerenderView(curView); toast('筛选条件已应用','ok');
      });
      break;
    }
    case 'filter-reset': {
      const bar=view?.querySelector('[data-preview-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||curView.replace('prev-','');
      const st=PREVIEW_STATE[kind]; if(!st) break;
      Object.assign(st,{page:1,code:'',start:LAST,end:LAST});
      st.order='desc';
      loadPreview(kind,{page:st.page,page_size:st.size,code:'',start:LAST,end:LAST,order:st.order}).then(()=>{
        rerenderView(curView); toast('已恢复默认区间','info');
      });
      break;
    }
    case 'sort-date': {
      const kind = btn.dataset.kind || curView.replace('prev-','');
      const st = PREVIEW_STATE[kind]; if(!st) break;
      st.order = st.order==='asc' ? 'desc' : 'asc';
      st.page = 1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order})
        .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); toast(`日期已切换为${st.order==='asc'?'升序':'降序'}`,'info'); });
      break;
    }
    /* 接口监控筛选 */
    case 'monitor-filter': {
      const bar=view?.querySelector('[data-monitor-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||curView.replace('mon-','');
      const st=MONITOR_STATE[kind]; if(!st) break;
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
      const kind=bar.dataset.kind||curView.replace('mon-','');
      const st=MONITOR_STATE[kind]; if(!st) break;
      Object.assign(st,{page:1,keyword:'',run_type:'',category:'',subcode:'',start:WEEK_START,end:LAST});
      st.status='';
      rerenderView(curView); toast('已重置筛选（最近一周）','info');
      break;
    }
    case 'timing-filter': {
      const bar=view?.querySelector('[data-timing-filter]'); if(!bar) break;
      TIMING_STATE.keyword=bar.querySelector('[data-tm-keyword]')?.value?.trim()||'';
      TIMING_STATE.cache_status=bar.querySelector('[data-tm-cache]')?.value||'';
      TIMING_STATE.start=bar.querySelector('[data-tm-start]')?.value||'';
      TIMING_STATE.end=bar.querySelector('[data-tm-end]')?.value||'';
      TIMING_STATE.size=Number(bar.querySelector('[data-tm-size]')?.value)||25;
      TIMING_STATE.page=1;
      TIMING_SELECTED.clear();
      loadApiTiming().then(()=>{ renderTimingTable(); });
      toast('筛选条件已应用','ok');
      break;
    }
    case 'timing-reset': {
      Object.assign(TIMING_STATE,{page:1,size:25,keyword:'',cache_status:'',start:'',end:''});
      TIMING_SELECTED.clear();
      rerenderView(curView);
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
        const s=TIMING_STATE.start||TIMING_DEFAULT_START;
        if(s) qs.set('start',s);
        if(TIMING_STATE.end) qs.set('end',TIMING_STATE.end);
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
      const items = CATALOG[btn.dataset.cat]||[];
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
        if(r) r.innerHTML=`预览 <b>${res.matched}</b> 条接口监控记录将被删除（共 ${res.total||fmt(S.today_calls)} 条）。`;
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
    case 'dash-refresh': ETF_FLOW_CACHE.clear(); loadDashboard(true).then(()=>toast('图表已刷新','ok')); break;
    /* 宏观指标 / 交易计算 */
    case 'derived-month-step': case 'derived-month-now': {
      const inp = view?.querySelector('[data-derived-view-month]');
      let m = (inp?.value || DERIVED_MONTH || CURRENT_MONTH).slice(0,7);
      if(act==='derived-month-now') m = CURRENT_MONTH;
      else {
        const step = Number(btn.dataset.step||0);
        m = shiftMonth(m+'-01', step).slice(0,7);
      }
      if(inp) inp.value = m;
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
      TASK_STATE.filter = btn.dataset.filter || 'all';
      TASK_STATE.page = 1;   // 换筛选条件回到第一页，否则可能停在越界页
      loadTasks(); break;
    }
    case 'task-page': {
      const p = Number(btn.dataset.page||1);
      if(!Number.isFinite(p) || p<1 || p>TASK_STATE.pages) break;
      TASK_STATE.page = p; loadTasks(); break;
    }
    case 'task-pagesize': {
      TASK_STATE.pageSize = Number(btn.value||20);
      TASK_STATE.page = 1; loadTasks(); break;
    }
    case 'task-detail': openTaskDetail(btn.dataset.id); break;
    case 'task-cancel': {
      postJSON('/api/tasks/'+encodeURIComponent(btn.dataset.id)+'/cancel', {})
        .then(r=>{ toast(r.reason||'已请求取消','ok'); loadTasks(); })
        .catch(e=>toast('取消失败：'+e.message,'err'));
      break;
    }
    case 'task-retry': {
      postJSON('/api/tasks/'+encodeURIComponent(btn.dataset.id)+'/retry', {})
        .then(r=>{ toast('已重新提交：'+(r.task_id||''),'ok'); loadTasks(); })
        .catch(e=>toast('重试失败：'+e.message,'err'));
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
      const m = view?.querySelector('[data-derived-recalc-month]')?.value||DERIVED_MONTH;
      const code = view?.querySelector('select')?.value||'';
      submitJob('/api/derived/recompute', {month:act==='recalc-month'?m:'', code:act==='recalc-code'?code:''}, act==='recalc-month'?'宏观指标按月重算':'宏观指标按指标重算');
      break;
    }
    case 'etfcalc-refresh': loadEtfCalc().then(()=>toast('ETF 计算已按当前日期范围刷新','ok')); break;
    case 'etfcalc-export': downloadEtfCalcCsv(); break;
    case 'trade-recalc-all': submitJob('/api/trade/recompute', {full:true, async:true}, '交易指标全量重算'); break;
    case 'trade-recalc-date': {
      const d = view?.querySelector('[data-trade-recalc-date]')?.value||LAST;
      submitJob('/api/trade/recompute', {trade_date:d, async:true}, `交易指标重算(${d})`); break;
    }
    /* 表格内操作 */
    case 'row-expand': case 'monitor-expand': case 'retry-one': case 'etf-share-detail': case 'download': handleTableAction(act,btn); break;
    /* 权限管理 */
    case 'auth-login': showLoginModal(); break;
    case 'auth-login-submit': submitLogin(); break;
    case 'auth-logout':
      api('/api/auth/logout',{method:'POST'}).catch(()=>{}).finally(()=>location.reload());
      break;
    case 'user-add': showUserModal(); break;
    case 'user-edit': {
      const uid = Number(btn.dataset.id||0);
      showUserModal(AUTH_USERS.find(u=>u.id===uid));
      break;
    }
    case 'user-save': saveUser(btn); break;
    case 'user-reset': showResetModal(btn.dataset.id); break;
    case 'user-reset-save': resetUserPassword(btn); break;
    case 'user-delete': {
      const uid = Number(btn.dataset.id||0);
      const u = AUTH_USERS.find(x=>x.id===uid);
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
    if(res.config) TRADE_CFG = Object.assign({}, TRADE_CFG, res.config);
    if(!quiet) toast(`交易配置已保存：${(res.config?.sources||[]).length} 类采集源`,'ok');
    rerenderView('tradecfg');
    return true;
  } catch(e){ if(!quiet) toast('保存失败：'+e.message,'err'); return false; }
}
async function saveMacroConfigUI(view, quiet){
  const valOr = (sel, fallback) => { const el=view?.querySelector(sel); return el ? el.value.trim() : (fallback||''); };
  const payload = {start_date:valOr('[data-macro-start]', MACRO_CFG.start_date), end_date:valOr('[data-macro-end]', MACRO_CFG.end_date)};
  try {
    const res = await postJSON('/api/macro/config', payload);
    if(res.config) MACRO_CFG = res.config;
    if(!quiet) toast('宏观采集默认区间已保存','ok');
    return true;
  } catch(e){ if(!quiet)toast('保存失败：'+e.message,'err'); return false; }
}
async function saveEtfConfigUI(view, quiet){
  const valOr = (sel, fallback) => { const el=view?.querySelector(sel); return el ? el.value.trim() : (fallback||''); };
  const payload = {
    codes:(ETF_CFG.items||[]).map(x=>x.code),
    tags:{}, names:{}, listing_dates:{},
    start_date:'',
    end_date:'',
    default_trade_days:Number(valOr('[data-etf-days]', ETF_CFG.default_trade_days)) || 1,
  };
  (ETF_CFG.items||[]).forEach(x=>{
    if(x.tags?.length) payload.tags[x.code]=x.tags;
    if(x.name) payload.names[x.code]=x.name;
    if(x.listing_date) payload.listing_dates[x.code]=x.listing_date;
  });
  try { const res=await postJSON('/api/etf/config', payload); if(res.config) ETF_CFG=res.config; loadCatalog(); if(!quiet)toast('ETF 配置已保存','ok'); return true; }
  catch(e){ if(!quiet)toast('保存失败：'+e.message,'err'); return false; }
}
async function saveIndexConfigUI(view, quiet){
  const valOr = (sel, fallback) => { const el=view?.querySelector(sel); return el ? el.value.trim() : (fallback||''); };
  const payload = {
    codes:(INDEX_CFG.items||[]).map(x=>x.code),
    start_date:valOr('[data-idx-start]', INDEX_CFG.start_date),
    end_date:valOr('[data-idx-end]', INDEX_CFG.end_date),
    lookback_days:Number(valOr('[data-idx-lookback]', INDEX_CFG.lookback_days)) || Number(INDEX_CFG.lookback_days||1),
  };
  try { const res=await postJSON('/api/index/config', payload); if(res.config) INDEX_CFG=res.config; loadCatalog(); if(!quiet)toast('指数配置已保存','ok'); return true; }
  catch(e){ if(!quiet)toast('保存失败：'+e.message,'err'); return false; }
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
    if(fn){ switchView(fn.dataset.view); return; }
    // 宏观顶部标签：中国 / 美国 / 基金行业，形式同 ETF 维度标签，切换对应看板视图
    const macroTab = e.target.closest('.macro-dim-tab');
    if(macroTab){
      const next = macroTab.dataset.macroDim;
      const viewId = next==='macro_us' ? 'dashmacro_us' : next==='fund' ? 'dashfund' : next==='macro' ? 'dashmacro' : '';
      if(viewId && viewId!==curView) switchView(viewId);
      else syncMacroDimTabs(macroTab.closest('.view'));
      return;
    }
    // ETF 计算页顶部标签：汇金 / 宽基（与看板的 ETF 维度标签互不干扰）
    const calcDim = e.target.closest('[data-calc-dim]');
    if(calcDim){
      const next = calcDim.dataset.calcDim;
      if(next && next!==etfCalcDim){
        etfCalcDim = next;
        syncEtfCalcDimTabs(calcDim.closest('.view') || activeView());
        loadEtfCalc();
      }else syncEtfCalcDimTabs(calcDim.closest('.view') || activeView());
      return;
    }
    // ETF 维度标签：全局委托，数据加载前点击也能立即切换并高亮
    const dim = e.target.closest('.etf-dim-tab');
    if(dim){
      const next = dim.dataset.etfDim;
      if(next && next!==etfDim){
        etfDim = next;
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
      if(next && next!==etfPeriod){
        etfPeriod = next;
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
    if(t.matches('[data-tm-all]')){
      const boxes=[...document.querySelectorAll('[data-tm-key]')];
      boxes.forEach(x=>{ x.checked=t.checked; });
      TIMING_SELECTED.clear();
      if(t.checked) boxes.forEach(x=>TIMING_SELECTED.add(x.dataset.tmKey));
      syncTimingSelection();
      return;
    }
    if(t.matches('[data-tm-key]')){
      if(t.checked) TIMING_SELECTED.add(t.dataset.tmKey);
      else TIMING_SELECTED.delete(t.dataset.tmKey);
      syncTimingSelection();
      return;
    }
    if(t.matches('[data-bond-term]')){
      const code = t.dataset.bondTerm;
      if(t.checked){
        if(!bondTerms.includes(code)) bondTerms.push(code);
      }else{
        if(bondTerms.length === 1){ t.checked = true; toast('至少保留 1 项期限','warn'); return; }
        bondTerms = bondTerms.filter(x=>x!==code);
      }
      saveBondTerms();
      syncBondTermUi();
      renderDash();
      return;
    }
    if(t.matches('[data-fund-type]')){
      const cn = t.dataset.fundType;
      if(t.checked){
        if(!fundTypes.includes(cn)) fundTypes.push(cn);
      }else{
        if(fundTypes.length === 1){ t.checked = true; toast('至少保留 1 类基金','warn'); return; }
        fundTypes = fundTypes.filter(x=>x!==cn);
      }
      saveFundTypes();
      syncFundTypeUi();
      renderDash();
      return;
    }
    if(t.matches('[data-act="prec-cat"]')){
      const sel = t.closest('.ctl-row')?.querySelector('[data-prec-code]');
      if(sel) sel.innerHTML = precCodeOptionsHtml(t.value);
      const n = previewCodeOptions(t.value).length;
      toast(`类别已切换为「${t.selectedOptions[0]?.text}」，可选「全部」或单个（共 ${n} 项）`,'info');
    }
    if(t.matches('[data-ov-days]')){
      loadOverviewSummary(t.value).then(()=>{ rerenderView('ovCollect'); renderOverview(); });
    }
    if(t.matches('[data-stat-dim1]')){
      const bar = t.closest('[data-monitor-filter]');
      const sub = bar?.querySelector('[data-mon-subcode]');
      if(sub){ sub.innerHTML = subcodeOptionsHtml(t.value, ''); sub.disabled = !t.value; }
      const st = MONITOR_STATE.stats; if(st){ st.category = t.value; st.subcode = ''; st.page = 1; }
    }
    if(t.matches('[data-act="overlay-index"]')) loadDashboard();
    if(t.matches('[data-derived-view-month]')) loadDerived(t.value);
    if(t.matches('[data-range-start],[data-range-end]')){
      const view=activeView();
      $$('.seg-btn[data-months]',view).forEach(x=>x.classList.remove('active'));
      const hint=view?.querySelector('[data-range-hint]'); if(hint) hint.textContent='已进入自定义日期范围';
      if(curView.startsWith('dash')) loadDashboard();
      if(curView==='etfcalc') loadEtfCalc();
    }
    if(t.matches('[data-page-size]')){
      const [scope,kind] = String(t.dataset.scope||'').split(':');
      const size = Number(t.value)||25;
      if(scope==='mon' && MONITOR_STATE[kind]){
        Object.assign(MONITOR_STATE[kind],{page:1,size});
        renderMonitorTable(kind); renderMonitorPager(kind);
      } else if(scope==='prev' && PREVIEW_STATE[kind]){
        previewGo(kind,1,size);
      } else if(scope==='calc' && ETF_CALC_TABLES[kind]){
        Object.assign(ETF_CALC_TABLES[kind],{page:1,size});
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
  });
}

/* ---------------- 身份与角色导航 ---------------- */
async function loadIdentity(){
  if(!AUTH_ON) return;
  try { AUTH = await api('/api/auth/me'); }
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
      : `<div class="hd-chip"><i class="ti ti-user" style="font-size:13px"></i> ${esc(AUTH.display_name||AUTH.username)} · ${esc(AUTH.role_name||AUTH.role)}</div><button class="btn btn-sm" data-act="auth-logout">退出</button>`) + `</div>`;
  }
  $$('#topMods .mod').forEach(el=>{ el.style.display = canMod(el.dataset.mod) ? '' : 'none'; });
  if(isPreview() && !canMod(curMod)){ curMod = 'dashboard'; curView = 'dashmacro'; }
}
/* 预览模式只加载看板必需的只读接口，不走采集/监控/调度那一整串 */
async function fillPreviewData(){
  await Promise.allSettled([loadCatalog(), loadDashboard()]);
  $('#hdDate').textContent = LAST ? ('交易日 ' + LAST) : '—';
  renderViews();
  if(curView && curView.startsWith('dash')) renderDash();
  window.__APP_DATA_READY = true;
}

/* ==========================================================================
 * 初始化
 * ========================================================================== */
$('#hdDate').textContent = LAST ? ('交易日 ' + LAST) : '—';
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
  $('#hdDate').textContent = LAST ? ('交易日 ' + LAST) : '—';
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
  setInterval(()=>{ if(curView==='console') refreshSummaryCards(); }, 5000);
  // 其余基础数据后台加载，不阻塞首屏
  fillDeferredData();
})();

/* 看板日期控件默认近一年（依赖 status 里的最近交易日）；只补空值，不覆盖用户已选/快捷范围 */
function applyDefaultRanges(){
  if(!LAST) return;
  const e = new Date(LAST); const st = new Date(e); st.setMonth(st.getMonth()-12);
  const lo = st.toISOString().slice(0,10);
  $$('[data-range-start]').forEach(x=>{ if(!x.value) x.value = lo; });
  $$('[data-range-end]').forEach(x=>{ if(!x.value) x.value = LAST; });
}

/* 首屏之后的补充数据：目录、各类配置、交易快照、调度窗口、监控总览 */
async function fillDeferredData(){
  await Promise.allSettled([loadCatalog(), loadConfigs(), loadTradeLatest(),
                            loadDashboardMeta(), loadScheduleWindows(), loadScheduledTasks(),
                            loadMonitor(['overview']), loadOverviewSummary(14)]);
  $('#hdDate').textContent = LAST ? ('交易日 ' + LAST) : '—';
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
  if(curView && curView !== 'ovCollect'){
    switchView(curView);
  } else {
    if(curView==='ovCollect') renderOverview();
  }
  if(curView && curView.startsWith('dash')) renderDash();   // 重建 DOM 后重画图表
  // 总览净流入卡片：renderViews() 重建了骨架，且 catalog 等慢接口可能耗时数十秒，
  // 期间 60ms 的 switchView 钩子早已结束。这里在 DOM 重建后无条件补跑一次取数，
  // 否则卡片会一直停在「加载中…」。内置序号作废机制保证重复调用不串数据。
  if(curView==='ovCollect') loadOverviewFlow();
  // 供自动化测试与「数据是否就绪」判断使用：补齐并重渲染后才置 true
  window.__APP_DATA_READY = true;
}


