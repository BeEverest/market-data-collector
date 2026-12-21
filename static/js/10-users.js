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
  <tr><td>管理员</td><td>总览、数据采集、数据处理、数据看板、运维监控、用户管理</td></tr>
  <tr><td>普通用户</td><td>总览、数据采集、数据处理、数据看板</td></tr>
  <tr><td>运维用户</td><td>总览、数据看板、运维监控</td></tr>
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
  const navId = (id==='dashmacro_us'||id==='dashfund') ? 'dashmacro' : id==='dashfutures' ? 'dashtrade' : id;
  $$('.fn').forEach(x=>x.classList.toggle('active',x.dataset.view===navId));
  if(id==='dashmacro'||id==='dashmacro_us'||id==='dashfund') syncMacroDimTabs(byId('v-'+id));
  if(id==='dashtrade'||id==='dashfutures') syncTradeDimTabs(byId('v-'+id));
  if(id.startsWith('dash')) setTimeout(()=>{ loadDashboard(forceDash); }, 30);
  if(id==='ovCollect') setTimeout(()=>{ renderOverview(); loadOverviewFlow(); }, 60);
  // 进入采集控制台立即补最新状态并回放日志，不等 15s 定时周期
  if(id==='console'){ refreshSummaryCards(); replayLiveLogs(); }
  // 默认月份（上月）交给后端回落：上月无派生数据时回落到最近有数据的月份；用户已切到其它月份则保留
  if(id==='macrocalc') setTimeout(()=>loadDerived(State.DERIVED_MONTH && State.DERIVED_MONTH!==PREV_MONTH ? State.DERIVED_MONTH : ''), 30);
  if(id==='etfcalc'){ syncEtfCalcDimTabs(byId('v-etfcalc')); setTimeout(()=>loadEtfCalc(), 30); }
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
  'gdp_trade','price','credit','money_gap','m2_market','hh_deposit','gold','loan_new_chart',  // 中国宏观 8 图
  'us_gdp','us_prices','us_employment','us_rates',                                           // 美国宏观 4 图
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
/* 国债收益率：区间内每条曲线各自标出最高/最低点（空值不参与、并列取首个）。
   取值基于传入的 values（已经按当前横轴区间裁剪），因此随日期区间与期限多选重绘自动更新。 */
function bondExtremaMarkPoint(values, categories, color){
  let hi = -Infinity, lo = Infinity, hiIdx = -1, loIdx = -1;
  (values||[]).forEach((raw, i)=>{
    if(raw==null || raw==='') return;
    const n = Number(raw);
    if(!Number.isFinite(n)) return;
    if(n > hi){ hi = n; hiIdx = i; }
    if(n < lo){ lo = n; loIdx = i; }
  });
  if(hiIdx < 0 || loIdx < 0) return null;
  const fmt = v=>`${String(Number(Number(v).toFixed(3)))}%`;
  const mark = (idx, val, tag, position)=> ({
    name: tag,
    coord: [categories[idx], val],
    value: val,
    label: {
      show: true, position, distance: 4, fontSize: 9, fontWeight: 600,
      color: '#1f2937', backgroundColor: 'rgba(255,255,255,.92)',
      borderColor: color, borderWidth: 1, borderRadius: 3, padding: [2, 4],
      formatter: `${tag} ${fmt(val)}`,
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
function renderChartNode(node, chart, months, opts){
  if(!node) return;
  const fullRange = !!(opts && opts.fullRange);
  // 宏观维度（中国 / 美国）：数值一律两位小数。group 由 renderDash 透传；
  // 未传 group 的复用场景（单测）按图表 id 兜底，保证同一套格式化生效。
  const isMacroDim = !!(opts && (opts.group==='macro' || opts.group==='macro_us'))
    || MACRO_CHART_IDS.has(chart.id);
  // 国债收益率图（中国 / 美国各一张）：% 轴、刻度步长随数据范围自适应、非 0 起点、横轴缩放
  const isBond = chart.layout==='trade_bond_yield'
    || chart.id==='trade_bond' || chart.id==='trade_bond_cn' || chart.id==='trade_bond_us';
  const ins = initChart(node);
  // 融资回报为年度序列（含 2026* 这类非常规日期标签），不走日期窗口过滤；
  // 月度图（宏观图5 / 基金行业图1、图2）只借用自适应轴，仍按时间窗口过滤。
  const categories = chart.annual_axis ? chartCategories(chart) : filteredData(chart, months);
  const dataOf = s=>{ const m=new Map(s.data||[]); return categories.map(c=>m.has(c)?m.get(c):null); };
  const series = (chart.series||[]).map((s,i)=>{
    const values = dataOf(s);
    // 序列色优先级：后端指定 > 调色板轮转；增量柱的图例固定用「涨」色（红），
    // 柱体本身按每根的正负红绿着色，图例只表达「这是净增/净减」这一类。
    const base = s.color || (s.color_by_sign ? SIGN_UP : CLR[i%CLR.length]);
    const data = s.color_by_sign
      ? values.map(v=>v==null ? null : ({value:v, itemStyle:{color:Number(v)>=0?SIGN_UP:SIGN_DOWN}}))
      : values;
    // 国债图：每条曲线在所选区间内标最高/最低点；其余图不加，避免信息过载
    const markPoint = isBond ? bondExtremaMarkPoint(values, categories, base) : null;
    // 参考线（如图2 的 3% 分界线）：后端配置驱动，只在首条序列画一次
    const markLine = i===0 && (chart.mark_lines||[]).length
      ? macroMarkLine(chart.mark_lines) : null;
    return {
      name:s.name, type:s.type||'line', data, yAxisIndex:s.y_axis_index||0,
      smooth:true, showSymbol:false, connectNulls:true,
      lineStyle:{width:2,color:base,...(s.dash?{type:'dashed'}:{})},
      itemStyle:{color:base},
      // 增量柱日频一年 300 根：按类目宽度取 55%，避免柱子挤成色块盖住折线；
      // 用百分比而非固定像素，放大（dataZoom）后柱子会随类目自动变宽。
      ...(s.color_by_sign ? {barWidth:'55%'} : {}),
      ...(markPoint ? {markPoint} : {}),
      ...(markLine ? {markLine} : {}),
    };
  });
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
  // 宏观图（中国 8 图 / 美国 4 图）的 tooltip 在下方统一挂载：两位小数 + 各轴单位。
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
  // 国债收益率：所有序列均为百分比，tooltip 统一带 %
  if(isBond){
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
      // 自适应纵轴（融资回报 5 图 + 宏观图5 + 基金行业图1/图2）：每轴 scale 自适应，
      // 并在最小值下方留 12% 区间高度，避免曲线/柱贴底；非负数据下限不低于 0。
      if(chart.adaptive_axis){
        opt.scale = true;
        opt.min = v => {
          const lo = Number(v.min ?? 0), hi = Number(v.max ?? 0);
          const span = Math.max(hi - lo, Math.abs(hi) * 0.05, 1e-6);
          let next = lo - span * 0.12;
          if(lo >= 0) next = Math.max(0, next);
          return Number(next.toFixed(2));
        };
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
  const line = (s,i,gi,yi)=>{
    const out = {name:s.name,type:'line',xAxisIndex:gi,yAxisIndex:yi,data:dataOf(s),
      smooth:true,showSymbol:false,symbolSize:5,connectNulls:true,
      lineStyle:{width:2,color:CLR[i%CLR.length]},itemStyle:{color:CLR[i%CLR.length]}};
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
    const out = {
      name:s.name, type:s.type||'line', xAxisIndex:lower?1:0, yAxisIndex:ax,
      data:dataOf(s), smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
      lineStyle:{width:2,color:CLR[i%CLR.length]}, itemStyle:{color:CLR[i%CLR.length]},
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
      {type:'value',gridIndex:1,position:'right',name:'基差 (点)',scale:true,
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
  const srcSeries = chart.series || [];
  const idxSeries = srcSeries.find(s=>s.y_axis_index===1) || null;
  const idxName = idxSeries?.name || chart.y_axes?.[1]?.name?.replace(/\s*\(点\)$/,'') || '指数';
  const pctSeries = srcSeries.filter(s=>s.y_axis_index!==1 && s.name!==idxName);
  const PCT_CLR = ['#5b9bff','#35c98b','#f5b85c','#c084fc','#f472b6','#22d3ee'];
  const mapped = (s)=> {
    const m = new Map(s.data||[]);
    return categories.map(c=>m.has(c)?m.get(c):null);
  };
  const seriesList = pctSeries.map((s, i)=>{
    const data = mapped(s);
    const isAll = s.name==='全部';
    const color = PCT_CLR[i % PCT_CLR.length];
    return {
      name: s.name, type: 'line', data, smooth: false, showSymbol: false, connectNulls: true,
      lineStyle: {width: isAll ? 2.8 : 1.7, color, opacity: isAll ? 1 : .9},
      itemStyle: {color},
      ...(i===0 ? {markLine:{silent:true,symbol:'none',data:[
        {yAxis:80,lineStyle:{color:CLR[4],type:'dashed',width:1},label:{formatter:'80% 高估区',position:'insideEndTop',color:'#c5282d',fontSize:10}},
        {yAxis:20,lineStyle:{color:CLR[3],type:'dashed',width:1},label:{formatter:'20% 低估区',position:'insideEndTop',color:'#8056d8',fontSize:10}},
      ]}} : {}),
    };
  });
  if(idxSeries && (idxSeries.data||[]).length){
    seriesList.push({
      name: idxSeries.name, type: 'line', data: mapped(idxSeries), yAxisIndex: 1,
      smooth: true, showSymbol: false, connectNulls: true,
      lineStyle: {width: 1.5, color: '#e8b339', opacity: .8}, itemStyle: {color: '#e8b339'},
    });
  }
  const rightName = chart.y_axes?.[1]?.name || `${idxName} (点)`;
  ins.setOption({animation:false,color:PCT_CLR,
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true,
      formatter: params => {
        const rows = Array.isArray(params) ? params : (params ? [params] : []);
        if(!rows.length) return '';
        const title = esc(rows[0]?.axisValueLabel ?? rows[0]?.name ?? '');
        const body = rows.map(p=>{
          const nm = esc(p.seriesName ?? '');
          const isIdx = nm === esc(idxName);
          const raw = p.value;
          const val = (raw==null||raw==='') ? '—'
            : isIdx
              ? Number(raw).toLocaleString('zh-CN',{maximumFractionDigits:0}) + ' 点'
              : fmtNum(raw) + '%';
          return `<div style="display:flex;justify-content:space-between;gap:18px;align-items:center;margin-top:3px">`
            + `<span style="display:inline-flex;align-items:center;gap:5px">${p.marker||''}${nm}</span>`
            + `<b style="color:#fff;margin-left:auto">${val}</b></div>`;
        }).join('');
        return `<div style="min-width:185px"><div style="font-weight:600;margin-bottom:4px">${title}</div>${body}</div>`;
      }},
    legend:{top:2,type:'scroll',textStyle:{fontSize:10}},
    grid:{left:58,right:(idxSeries && (idxSeries.data||[]).length)?62:38,top:44,bottom:64},
    xAxis:{type:'category',data:categories,axisLabel:{fontSize:9,hideOverlap:true,rotate:categories.length>18?30:0},axisLine:{lineStyle:{color:'#e3e9f2'}}},
    yAxis:[
      {type:'value',min:0,max:100,name:'历史百分位 (%)',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:'{value}%'},splitLine:{lineStyle:{color:'#edf1f7'}}},
      {type:'value',scale:true,name:rightName,position:'right',nameTextStyle:{fontSize:9,color:'#8a97ac'},
        axisLabel:{fontSize:9,color:'#8a97ac',formatter:v=>Number(v).toFixed(0)},splitLine:{show:false}},
    ],
    dataZoom:[{type:'inside'},{type:'slider',height:16,bottom:6,brushSelect:false}],
    series:seriesList,
  },{notMerge:true});
  return ins;
}
function renderValuationSummary(){
  const box=$('.view.active [data-val-summary]'); if(!box) return;
  const s=State.DB.valuation?.summary||{};
  const pct=s.percentile;
  const pctCls = pct==null?'neutral':(pct>=80?'down':pct<=20?'up':'neutral');
  const pctTag = pct==null?'—':(pct>=80?'高估区（股票偏贵）':pct<=20?'低估区（股票便宜）':'中性区间');
  box.innerHTML =
    statCard('gauge','ic-blue', s.risk_premium==null?'—':fmtNum(s.risk_premium)+'%', `当前沪深300风险溢价率 · ${s.date||'—'}`, s.avg==null?'':`均值 ${fmtNum(s.avg)}%`, 't-blue')+
    statCard('percent','ic-green', pct==null?'—':fmtNum(pct)+'%', '沪深300风险溢价 · 全历史百分位', pctTag, pctCls)+
    statCard('trending-up','ic-orange', s.upper1std==null?'—':`${fmtNum(s.lower1std)}% ~ ${fmtNum(s.upper1std)}%`, '均值 ±1σ 区间', s.upper2std==null?'':`±2σ ${fmtNum(s.lower2std)}% ~ ${fmtNum(s.upper2std)}%`, 't-orange')+
    statCard('calendar','ic-purple', fmt(s.total_days||0), '历史交易日样本', s.close==null?'':`沪深300收盘 ${fmtNum(s.close)}`, 't-blue');

  // 4 指标 × 6 窗口最新百分位矩阵（悬浮单元格显示样本数）
  const host = $('.view.active [data-val-pct-summary]'); if(!host) return;
  const prem = s.premiums || [];
  if(!prem.length){ host.innerHTML = ''; return; }
  const wins = [['6m','近半年'],['1y','近1年'],['3y','近3年'],['5y','近5年'],['10y','近10年'],['all','全部']];
  const cols = ['指标','当日溢价率(%)', ...wins.map(w=>w[1])];
  const rows = prem.map(p=>[
    esc(p.series_name || p.series_code),
    p.value==null ? '—' : fmtNum(p.value) + '%',
    ...wins.map(([k])=>premiumPctCell(p.windows?.[k], p.samples?.[k])),
  ]);
  host.innerHTML = `<div class="card"><div class="card-header"><h3><i class="ti ti-list-check" style="color:var(--blue)"></i> 权益溢价 · 最新交易日多窗口百分位</h3>`
    + `<span class="sub">${esc(prem[0]?.date || s.date || '')} · 4 指标 × 6 窗口 · 悬浮查看各窗口样本数</span></div>`
    + `<div class="card-body">${tbl(cols, rows)}</div></div>`;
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
