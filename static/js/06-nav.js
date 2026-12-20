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
