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
    if(fn){ switchView(fn.dataset.view); return; }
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
    // 日交易顶部标签：市场成交与两融 / 股指期货（各自独立视图，按需加载分组）
    const tradeTab = e.target.closest('.trade-dim-tab');
    if(tradeTab){
      const next = tradeTab.dataset.tradeDim;
      const viewId = next==='futures' ? 'dashfutures' : 'dashtrade';
      if(viewId!==State.curView) switchView(viewId);
      else syncTradeDimTabs(tradeTab.closest('.view'));
      return;
    }
    // 日交易图1–图6 共用时间区间：60/90/120 交易日
    const tradeDaysBtn = e.target.closest('[data-trade-days]');
    if(tradeDaysBtn){
      const next = Number(tradeDaysBtn.dataset.tradeDays) || 120;
      if(next!==State.tradeDays){
        State.tradeDays = next;
        const host = tradeDaysBtn.closest('.view') || activeView();
        host?.querySelectorAll('[data-trade-days]').forEach(b=>{
          b.classList.toggle('active', Number(b.dataset.tradeDays)===next);
        });
        loadDashboard();
      }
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
