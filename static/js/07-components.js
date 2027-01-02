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
