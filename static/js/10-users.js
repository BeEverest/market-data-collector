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
