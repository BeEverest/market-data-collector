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
