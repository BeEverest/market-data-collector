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