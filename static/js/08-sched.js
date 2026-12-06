/* ===== 08-sched.js · 定时任务清单（增删改查） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 定时任务清单（可增删改查） ---------------- */
/* 全部定时任务 = 主调度（整条流水线）+ 独立定时任务，统一按触发时刻排成一张表。
   主调度仍由上方卡片维护（它比独立任务多了编排/范围/回溯月数），这里只做入口，
   避免「同一条流水线在两处各配一遍」的口径分裂。 */
function mainSchedRow(){
  const S = State.S.scheduler||{};
  if(!S.time) return null;
  const preset = (S.presets||[]).find(p=>p.key===S.pipeline);
  const pipe = preset ? preset.label : (S.pipeline || 'collect_process');
  const scope = {full:'全量 full', macro:'仅宏观 macro', etf:'仅 ETF etf', index:'仅指数 index', trade:'仅交易 trade'}[S.run_type] || S.run_type || '—';
  const params = [pipe, scope].join(' · ');
  const lastRun = ((S.history||[])[0]||{}).run_time || '';
  return [
    `<b>整条流水线（主调度）</b><br><span class="hint" style="font-size:11px">采集 → 宏观指标 → 交易指标 → 数仓</span>`,
    '主调度（内置）', esc(S.time),
    `<span class="tag ${S.enabled?'success':'failed'}">${S.enabled?'启用':'停用'}</span>`,
    '<span class="tag">按数据类别</span>',
    esc(params), esc(S.next_run||'—'), esc(lastRun.slice(5) || '—'),
    `<button class="btn btn-sm" data-act="sched-main-focus">在上方配置</button>`,
  ];
}
function scheduledTaskTable(){
  const tasks = State.SCHED_TASKS.tasks||[];
  const kindName = k => (State.SCHED_TASKS.kinds||[]).find(x=>x.key===k)?.name || k;
  const main = mainSchedRow();
  const rows = tasks.map(t=>{
    const params = Object.keys(t.params||{}).length ? JSON.stringify(t.params) : '—';
    return { time: t.time, row: [
      esc(t.name), esc(kindName(t.kind)), esc(t.time),
      `<span class="tag ${t.enabled?'success':'failed'}">${t.enabled?'启用':'停用'}</span>`,
      `<span class="tag">${esc(t.window_desc||'默认 T-1')}</span>`,
      esc(params), esc(t.next_run||'—'), esc((t.last_trigger||'').slice(5) || '—'),
      `<button class="btn btn-sm" data-act="schedtask-edit" data-id="${esc(t.id)}">编辑</button>
       <button class="btn btn-sm" data-act="schedtask-toggle" data-id="${esc(t.id)}">${t.enabled?'停用':'启用'}</button>
       <button class="btn btn-sm" data-act="schedtask-run" data-id="${esc(t.id)}"><i class="ti ti-player-play"></i> 运行</button>
       <button class="btn btn-sm btn-danger" data-act="schedtask-del" data-id="${esc(t.id)}">删除</button>`,
    ]};
  });
  if(main) rows.push({ time: State.S.scheduler?.time || '00:00', row: main });
  rows.sort((a,b)=>String(a.time).localeCompare(String(b.time)));

  const total = rows.length;
  const note = `<div class="hint" style="margin-bottom:8px">共 <b>${total}</b> 个定时任务（主调度 1 个 + 独立任务 ${tasks.length} 个），已按触发时刻排序。`
    + `主调度一次跑完整条流水线，独立任务各自按自己的时刻/参数触发，两者并行；重复间隔 0=每天仅一次，补跑窗口内可触发。改动即时生效。</div>`;
  if(!total) return `<div class="hint">暂无定时任务。点击右上角「新建任务」添加，例如单独排程两融账户采集。</div>`;
  return note + tbl(['任务名称','类型','触发时刻','状态','采集窗口','参数','下次运行','最近触发','操作'], rows.map(r=>r.row));
}
function openSchedTaskModal(task){
  const isEdit = !!task;
  const kinds = State.SCHED_TASKS.kinds||[];
  const curKind = task?.kind || kinds[0]?.key || 'collect_trade';
  const hint = kinds.find(k=>k.key===curKind)?.params_hint || 'JSON 对象，如 {"sources":["margin"]}';
  // modal-ok 会先清空 DOM 再调回调，所以表单值必须实时同步到草稿对象
  const p0 = task?.params||{};
  const winMode = p0.window||'default';
  const draft = {name:task?.name||'', kind:curKind, time:task?.time||'09:00',
    params:JSON.stringify(task?.params||{},null,2),
    winMode, winStart:p0.start||'', winEnd:p0.end||'',
    catch_up_minutes:Number(task?.catch_up_minutes??30),
    repeat_minutes:Number(task?.repeat_minutes??0), enabled:task?.enabled!==false};
  const body = `
    <label class="prec-field">任务名称</label>
    <input class="prec-input" id="stName" style="width:100%" value="${esc(draft.name)}" placeholder="如：两融账户采集">
    <label class="prec-field" style="margin-top:8px">任务类型</label>
    <select class="form-select" id="stKind" style="width:100%" data-act="schedtask-kind">${kinds.map(k=>
      `<option value="${esc(k.key)}" ${k.key===curKind?'selected':''}>${esc(k.name)}（${esc(k.key)}）</option>`).join('')}</select>
    <label class="prec-field" style="margin-top:8px">触发时刻</label>
    <input class="prec-input" type="time" id="stTime" value="${esc(draft.time)}" style="width:120px">
    <label class="prec-field" style="margin-top:8px">采集窗口</label>
    <select class="form-select" id="stWindow" style="width:200px">
      ${[['default','默认（T-1 最近交易日）'],['today','当天（快照专用）'],['t1','T-1 最近一个交易日'],['t2','T-2 最近第二个交易日'],['t3','T-3 最近第三个交易日'],['custom','自定义日期区间']]
        .map(([v,l])=>`<option value="${v}" ${v===winMode?'selected':''}>${l}</option>`).join('')}
    </select>
    <span id="stCustomWin" style="display:${winMode==='custom'?'inline':'none'}">
      <input class="prec-input" type="date" id="stWinStart" value="${esc(draft.winStart)}" style="width:135px">
      <span class="hint">~</span>
      <input class="prec-input" type="date" id="stWinEnd" value="${esc(draft.winEnd)}" style="width:135px">
    </span>
    <div class="hint">采集类任务生效；T-2 = 最近第 2 个已结束交易日（两融默认）。自定义需填完整起止日期。</div>
    <label class="prec-field" style="margin-top:8px">参数（JSON）</label>
    <textarea class="prec-input" id="stParams" rows="3" style="width:100%;font-family:monospace">${esc(draft.params)}</textarea>
    <div class="hint" id="stHint">${esc(hint)}</div>
    <div class="tc-row" style="margin-top:8px"><label class="prec-field">补跑窗口</label>
      <input class="prec-input" type="number" id="stCatchUp" min="0" max="720" value="${draft.catch_up_minutes}" style="width:70px"><span class="hint">分钟</span>
      <label class="prec-field" style="margin-left:12px">重复间隔</label>
      <input class="prec-input" type="number" id="stRepeat" min="0" max="720" value="${draft.repeat_minutes}" style="width:70px"><span class="hint">分钟（0=每日一次）</span>
      <label class="switch-row" style="margin-left:12px"><input type="checkbox" id="stEnabled" ${draft.enabled?'checked':''}> 启用</label></div>`;
  const sync = ()=>{
    draft.name = byId('stName')?.value||'';
    draft.time = byId('stTime')?.value||'';
    draft.params = byId('stParams')?.value||'{}';
    draft.catch_up_minutes = Number(byId('stCatchUp')?.value||0);
    draft.repeat_minutes = Number(byId('stRepeat')?.value||0);
    draft.enabled = byId('stEnabled')?.checked ?? true;
  };
  // 窗口控件变化时把口径写回 params（textarea 手动编辑时不反向覆盖，避免光标跳动）
  const syncWindow = ()=>{
    sync();
    const mode = byId('stWindow')?.value||'default';
    draft.winMode = mode;
    draft.winStart = byId('stWinStart')?.value||'';
    draft.winEnd = byId('stWinEnd')?.value||'';
    const custom = byId('stCustomWin');
    if(custom) custom.style.display = mode==='custom'?'inline':'none';
    let obj = {};
    try { obj = JSON.parse(draft.params||'{}')||{}; } catch(e){ obj = {}; }
    if(typeof obj!=='object' || Array.isArray(obj)) obj = {};
    if(mode==='custom'){ obj.window='custom'; obj.start=draft.winStart; obj.end=draft.winEnd; }
    else if(mode==='default'){ delete obj.window; }
    else { obj.window=mode; delete obj.start; delete obj.end; }
    draft.params = JSON.stringify(obj,null,2);
    const ta = byId('stParams'); if(ta) ta.value = draft.params;
  };
  modal(isEdit?'编辑定时任务':'新建定时任务', body, ()=>{
    if(!draft.name.trim()){ toast('请填写任务名称','err'); return; }
    let params;
    try { params = JSON.parse(draft.params||'{}'); }
    catch(e){ toast('参数不是合法 JSON','err'); return; }
    if(!params || typeof params!=='object' || Array.isArray(params)){ toast('参数应为 JSON 对象','err'); return; }
    const payload = {name:draft.name.trim(), kind:draft.kind, time:draft.time, params,
      catch_up_minutes:draft.catch_up_minutes, repeat_minutes:draft.repeat_minutes,
      enabled:draft.enabled};
    const url = isEdit ? '/api/scheduled-tasks/'+encodeURIComponent(task.id) : '/api/scheduled-tasks';
    const req = isEdit ? api(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
                       : postJSON(url,payload);
    req.then(()=>{ toast(isEdit?'任务已更新':'任务已创建','ok');
      loadScheduledTasks().then(()=>rerenderView('tasksched')); })
      .catch(e=>toast('保存失败：'+e.message,'err'));
  }, isEdit?'保存':'创建');
  ['stName','stTime','stParams','stCatchUp','stRepeat','stEnabled'].forEach(id=>{
    const el=byId(id); if(el){ el.addEventListener('input',sync); el.addEventListener('change',sync); }
  });
  ['stWindow','stWinStart','stWinEnd'].forEach(id=>{
    const el=byId(id); if(el){ el.addEventListener('input',syncWindow); el.addEventListener('change',syncWindow); }
  });
  // 类型切换时同步草稿并更新参数提示
  const kindSel = byId('stKind');
  if(kindSel) kindSel.addEventListener('change', ()=>{
    draft.kind = kindSel.value;
    const hint = (State.SCHED_TASKS.kinds||[]).find(k=>k.key===draft.kind)?.params_hint || '';
    const h = byId('stHint'); if(h) h.textContent = hint;
  });
}

/* 清单里的「主调度」行是入口：滚到上方配置卡并高亮，配置仍只有一处 */
document.addEventListener('click', e=>{
  if(!e.target.closest('[data-act="sched-main-focus"]')) return;
  const card = document.querySelector('#v-tasksched .trigger-card') || document.querySelector('.trigger-card');
  if(!card) return;
  card.scrollIntoView({behavior:'smooth', block:'center'});
  card.classList.add('sched-hl');
  setTimeout(()=>card.classList.remove('sched-hl'), 1800);
});
