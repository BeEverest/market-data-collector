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


