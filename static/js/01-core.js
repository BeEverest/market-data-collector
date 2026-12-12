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
