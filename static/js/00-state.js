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
