/* ===== 14-assets.js · 数据资产：表清单 / 采集指标 / 数据质量 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State.ASSETS。
 *
 * 三个视图共用一份取数逻辑：进入视图时按需拉取，结果缓存在 State.ASSETS 里，
 * 再次切换不重复请求；「刷新」按钮带 refresh=1 让后端丢缓存重算。
 * 视图函数通过 Object.assign 挂到 VIEWS（09-views.js 先加载，对象已存在）。
 */
const ASSET_KIND_LABEL = {business:'业务数据', runtime:'运行数据'};
const ASSET_LOADING = {tables:false, metrics:false, quality:false};
/* 进行中的请求 Promise：并发调用（如切换窗口/刷新）复用同一请求，
 * force=true 时等上一次完成后再补发一次，避免被 `if(loading) return` 静默丢弃导致
 * 调用方的 .then() 立即执行却拿到旧数据。 */
const ASSET_INFLIGHT = {tables:null, metrics:null, quality:null};

/* ---------------- 取数 ---------------- */
function _assetLoad(kind, force, url, apply){
  if(ASSET_INFLIGHT[kind]){
    return force ? ASSET_INFLIGHT[kind].then(()=>_assetLoad(kind, true, url, apply))
                 : ASSET_INFLIGHT[kind];
  }
  ASSET_LOADING[kind] = true;
  const p = (async()=>{
    try{
      apply(await api(url));
      State.ASSETS.ERR[kind] = '';
    }catch(e){
      State.ASSETS.ERR[kind] = e.message || String(e);
    }finally{
      ASSET_LOADING[kind] = false;
      ASSET_INFLIGHT[kind] = null;
    }
  })();
  ASSET_INFLIGHT[kind] = p;
  return p;
}
function loadAssetsTables(force){
  if(State.ASSETS.TABLES && !force) return Promise.resolve();
  return _assetLoad('tables', !!force,
    '/api/assets/tables' + (force?'?refresh=1':''),
    d=>{ State.ASSETS.TABLES = d; });
}
function loadAssetsMetrics(force){
  if(State.ASSETS.METRICS && !force) return Promise.resolve();
  const q = `?days=${State.ASSETS.MDAYS}${force?'&refresh=1':''}`;
  return _assetLoad('metrics', !!force, '/api/assets/metrics' + q,
    d=>{ State.ASSETS.METRICS = d; });
}
function loadAssetsQuality(force){
  if(State.ASSETS.QUALITY && !force) return Promise.resolve();
  const q = `?days=${State.ASSETS.QDAYS}${force?'&refresh=1':''}`;
  return _assetLoad('quality', !!force, '/api/assets/quality' + q,
    d=>{ State.ASSETS.QUALITY = d; });
}
function loadAssetView(id){
  const map = {
    'assets-tables': [loadAssetsTables, 'tables'],
    'assets-metrics': [loadAssetsMetrics, 'metrics'],
    'assets-quality': [loadAssetsQuality, 'quality'],
  };
  const hit = map[id];
  if(!hit) return;
  hit[0]().then(()=>{ if(State.curView === id) rerenderView(id); });
}

/* ---------------- 小工具 ---------------- */
function assetMib(bytes){
  if(!bytes) return '—';
  if(bytes >= 1073741824) return (bytes/1073741824).toFixed(2) + ' GiB';
  if(bytes >= 1048576) return (bytes/1048576).toFixed(2) + ' MiB';
  return Math.round(bytes/1024) + ' KiB';
}
function assetColor(score){
  if(score >= 90) return 'var(--tblr-green)';
  if(score >= 75) return 'var(--tblr-orange)';
  return 'var(--tblr-red)';
}
function assetBar(score){
  const w = Math.max(0, Math.min(100, Number(score) || 0));
  return `<div style="height:6px;border-radius:3px;background:var(--line);overflow:hidden">`
       + `<div style="height:100%;width:${w}%;background:${assetColor(score)}"></div></div>`;
}
function assetStatusPill(status){
  const map = {ok:['正常','var(--tblr-green)'], warn:['关注','var(--tblr-orange)'], error:['异常','var(--tblr-red)'], info:['说明','var(--muted)']};
  const [txt, color] = map[status] || ['—','var(--muted)'];
  return `<span style="font-size:11px;color:${color}">● ${txt}</span>`;
}
function assetPlaceholder(kind, title, err){
  if(err) return `<div class="card"><div class="card-header"><h3>${esc(title)}</h3></div><div class="card-body"><div class="hint">加载失败：${esc(err)}　<button class="btn btn-sm" data-asset-refresh="${kind}">重试</button></div></div></div>`;
  return `<div class="card"><div class="card-header"><h3>${esc(title)}</h3><span class="sub">加载中…</span></div><div class="card-body"><div class="hint">正在汇总表结构与统计，通常 1 秒内完成…</div></div></div>`;
}
const assetRefreshBtn = kind => `<button class="btn btn-sm" data-asset-refresh="${kind}" style="margin-left:auto"><i class="ti ti-refresh"></i> 重新汇总</button>`;

/* 词典里的释义是 Markdown 风格（反引号包字段名），弹窗里是纯文本，先剥掉反引号再转义 */
const _plain = s => esc(String(s||'').replace(/`/g,''));
function assetCell(k, v){ return `<div class="asset-meta-cell"><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`; }

/* 表明细：字段 / 索引 / 触发器的完整元数据，数据来自 GET /api/assets/tables */
function assetTableModal(name){
  const D = State.ASSETS.TABLES;
  const t = (D && D.tables || []).find(x=>x.name===name);
  if(!t) return;
  const cols = t.columns || [], idxs = t.indexes || [], trgs = t.triggers || [];
  const commented = cols.filter(c=>c.comment).length;

  const colRows = cols.map(c=>[
    `<code style="font-size:11.5px">${esc(c.name)}</code>`,
    `<span class="hint">${esc(c.type||'—')}</span>`,
    [c.pk?'PK':'', c.notnull?'NOT NULL':''].filter(Boolean).map(x=>`<span style="font-size:11px">${x}</span>`).join(' · ') || '<span class="hint">—</span>',
    c.comment ? _plain(c.comment) : '<span class="hint">未收录释义</span>',
  ]);
  const idxRows = idxs.map(x=>[
    `<code style="font-size:11px">${esc(x.name)}</code>`,
    x.unique ? '<span style="color:var(--tblr-green)">唯一</span>' : '<span class="hint">普通</span>',
    `<span style="font-size:11.5px">${esc((x.columns||[]).join(', ')||'—')}</span>`,
    x.purpose ? _plain(x.purpose) : '<span class="hint">—</span>',
  ]);
  const trgRows = trgs.map(x=>[`<code style="font-size:11px">${esc(x.name)}</code>`,
    '<span class="hint">AFTER INSERT 向 new_row_log 写一条新增流水</span>']);

  const summary = `<div class="asset-meta-grid">`
    + assetCell('分组', esc(t.group_name||'—'))
    + assetCell('行数', fmt(t.rows))
    + assetCell('体积', `${assetMib(t.size_bytes)}<span class="hint" style="font-weight:400"> · 含索引</span>`)
    + assetCell('字段 / 索引 / 触发器', `${cols.length} / ${idxs.length} / ${trgs.length}`)
    + assetCell('数据范围', t.span ? `${esc(t.span.oldest)} → ${esc(t.span.latest)}` : '无数据')
    + `</div>`;

  const html = summary
    + (t.purpose ? `<div class="asset-meta-note">${_plain(t.purpose)}</div>` : '')
    + (t.note ? `<div class="asset-meta-note" style="border-left-color:rgba(245,159,0,.5)">${_plain(t.note)}</div>` : '')
    + `<div class="asset-meta-sec"><i class="ti ti-list-details" style="color:var(--blue)"></i> 字段（${cols.length}）`
      + `<span class="hint" style="font-weight:400">${commented} 个有释义</span></div>`
    + tbl(['字段','类型','约束','释义'], colRows)
    + (idxs.length ? `<div class="asset-meta-sec"><i class="ti ti-binary-tree" style="color:var(--tblr-teal)"></i> 索引（${idxs.length}）</div>`
        + tbl(['索引','类型','字段','用途'], idxRows) : '')
    + (trgs.length ? `<div class="asset-meta-sec"><i class="ti ti-bolt" style="color:var(--orange)"></i> 触发器（${trgs.length}）</div>`
        + tbl(['触发器','作用'], trgRows) : '')
    + `<div class="hint" style="margin-top:12px">释义来自 <code>market_data/schema_catalog.py</code>，与《数据字典》同源；行数、体积、数据范围为现场统计（60 秒缓存）。</div>`;

  byId('modalRoot').innerHTML = `<div class="modal-mask" data-asset-mask><div class="modal-box" style="width:min(920px,100%)">
    <div class="modal-head"><i class="ti ti-table" style="color:var(--blue)"></i>${esc(t.name)}
      <span class="hint" style="font-weight:400;margin-left:auto">${esc(t.kind==='runtime'?'运行支撑表':'业务数据表')}</span></div>
    <div class="modal-body">${html}</div>
    <div class="modal-foot"><button class="btn btn-sm" data-asset-modal-close>关闭</button></div>
  </div></div>`;
}
function closeAssetModal(){ byId('modalRoot').innerHTML = ''; }

/* ---------------- 待处理问题：点击查看明细 ---------------- */
const ASSET_ISSUE_KIND = {
  empty:'表无数据', freshness:'新鲜度', null_rate:'字段空值率', continuity:'交易日缺口',
  consistency:'一致性对账', non_trading:'非交易日说明', interface_fail:'接口失败',
  task_fail:'任务失败',
};
const ASSET_ISSUE_LEVEL_COLOR = {error:'var(--tblr-red)', warn:'var(--tblr-orange)', info:'var(--muted)'};
const ASSET_CONSISTENCY_MODE = {row_count:'行数一致', date_cover:'日期覆盖', version_sync:'版本同步'};
const assetIssueKind = it => ASSET_ISSUE_KIND[it.kind] || '数据质量';

function assetDateChips(dates, opts){
  const list = (dates || []).map(String);
  if(!list.length) return '<div class="hint">接口未返回具体日期</div>';
  const shown = list.slice(0, 120);
  const tips = [];
  const total = opts && opts.total;
  if(total != null && Number(total) > shown.length) tips.push(`共 ${_n(total)} 天`);
  if(opts && opts.note) tips.push(opts.note);
  return `<div class="asset-date-chips">${shown.map(d=>`<code>${esc(d)}</code>`).join('')}</div>`
    + (tips.length ? `<div class="hint" style="margin-top:6px">${tips.join(' · ')}</div>` : '');
}

function assetIssueDetailHtml(it){
  const d = it.detail || {};
  const kind = it.kind || '';
  const grid = cells => `<div class="asset-meta-grid">${cells.filter(Boolean).join('')}</div>`;

  if(kind === 'empty'){
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('基准日', esc(d.expected || '—')),
    ]) + `<div class="asset-meta-note">该表尚无数据行，未参与新鲜度评分；请确认对应采集任务已执行成功，采集入库后重新查看即可。</div>`;
  }

  if(kind === 'freshness'){
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('最新日期', esc(d.latest || '—')),
      assetCell('基准日', esc(d.expected || '—')),
      assetCell('落后', `${esc(String(d.gap ?? '—'))} ${esc(d.unit || '')}`),
      assetCell('容差', `${esc(String(d.tol ?? '—'))} ${esc(d.unit || '')}`),
    ]) + `<div class="asset-meta-note">最新日期落后基准日 ${esc(String(d.gap ?? '—'))} ${esc(d.unit || '')}，超出容差 ${esc(String(d.tol ?? '—'))} ${esc(d.unit || '')}。</div>`;
  }

  if(kind === 'null_rate'){
    const w = d.window_from || d.window_to
      ? `${esc(d.window_from || '—')} ~ ${esc(d.window_to || '—')}${d.window_days ? `（${d.window_days} 个交易日）` : ''}`
      : '—';
    const dates = d.dates || [];
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('字段', `<code>${esc(d.column || '—')}</code>`),
      assetCell('空值率', `<span style="color:${d.null_pct >= 20 ? 'var(--tblr-red)' : 'var(--tblr-orange)'}">${esc(String(d.null_pct ?? '—'))}%</span>`),
      assetCell('空值 / 样本行数', `${_n(d.nulls)} / ${_n(d.total)}`),
      assetCell('统计窗口', w),
    ]) + `<div class="asset-meta-sec"><i class="ti ti-calendar-event" style="color:var(--tblr-orange)"></i> 空值出现的日期（${dates.length} 天）</div>`
      + assetDateChips(dates, {total: dates.length})
      + `<div class="hint" style="margin-top:8px">空值指该字段为 NULL 或空字符串；空值率 = 窗口内空值行数 / 窗口内样本行数。</div>`;
  }

  if(kind === 'continuity'){
    const missing = d.missing_dates || [];
    const w = d.window_from
      ? `${esc(d.window_from)} ~ ${esc(d.window_to)}（${_n(d.window_days)} 个交易日）`
      : `${_n(d.window_days)} 个交易日`;
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('检查窗口', w),
      assetCell('实有 / 应有', `${_n(d.actual_days)} / ${_n(d.window_days)} 天`),
      assetCell('缺口', `<span style="color:var(--tblr-orange)">${_n(d.missing_days)} 天</span>`),
    ]) + `<div class="asset-meta-sec"><i class="ti ti-calendar-stats" style="color:var(--tblr-orange)"></i> 缺失的交易日（${_n(d.missing_days)} 天）</div>`
      + assetDateChips(missing, {total: d.missing_days})
      + `<div class="hint" style="margin-top:8px">窗口以 A 股交易日历为全集，只列出该表应有但未入库的日期。</div>`;
  }

  if(kind === 'consistency'){
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('检查项', esc(d.label || '—')),
      assetCell('左表', `<code>${esc(d.left || it.table || '—')}</code>`),
      assetCell('右表', `<code>${esc(d.right || '—')}</code>`),
      assetCell('对账方式', esc(ASSET_CONSISTENCY_MODE[d.mode] || d.mode || '—')),
    ]) + `<div class="asset-meta-note">${esc(d.detail || it.msg || '')}</div>`;
  }

  if(kind === 'non_trading'){
    const dates = d.dates || [];
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('涉及表', `<code>${esc(it.table || '—')}</code>`),
      assetCell('数据类', esc(d.label || '—')),
      assetCell('非 A 股交易日', `${_n(d.non_trading_days)} 天`),
    ]) + `<div class="asset-meta-sec"><i class="ti ti-calendar-event" style="color:var(--muted)"></i> 非 A 股交易日日期</div>`
      + assetDateChips(dates, {note: (d.non_trading_days || 0) > dates.length
          ? `共 ${_n(d.non_trading_days)} 天，此处显示最近 ${dates.length} 天` : ''})
      + `<div class="asset-meta-note">美债等海外源在 A 股休市日仍更新，汇合表会多出这些日期，属预期口径，不是脏数据。</div>`;
  }

  if(kind === 'interface_fail'){
    const by = d.by_interface || [];
    const recs = d.records || [];
    const rate = d.success_rate;
    const rateColor = rate >= 99 ? 'var(--tblr-green)' : rate >= 90 ? 'var(--tblr-orange)' : 'var(--tblr-red)';
    const byRows = by.map(x=>[
      esc(x.category || '—'),
      `<code style="font-size:11px">${esc(x.key || '—')}</code>`,
      esc(x.name || '—'),
      `<span style="color:${x.failed ? 'var(--tblr-orange)' : 'var(--ink)'}">${_n(x.failed)}</span>`,
      esc((x.last_run || '').slice(0,19) || '—'),
    ]);
    const recRows = recs.map(r=>[
      esc((r.run_time || '').slice(0,19) || '—'),
      esc(r.category || '—'),
      esc(r.name || r.key || '—'),
      `<div class="asset-issue-err">${esc(r.error || '—')}</div>`,
    ]);
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('统计窗口', `近 ${esc(String(d.window_days ?? '—'))} 天`),
      assetCell('调用 / 失败', `${_n(d.calls)} / ${_n(d.failed)}`),
      assetCell('成功率', `<span style="color:${rateColor}">${esc(String(rate ?? '—'))}%</span>`),
    ])
      + (byRows.length ? `<div class="asset-meta-sec"><i class="ti ti-plug" style="color:var(--tblr-orange)"></i> 失败接口汇总（${byRows.length} 个）</div>`
          + `<div class="asset-issue-scroll">${tbl(['分类','接口','名称','失败次数','最近失败'], byRows)}</div>` : '')
      + (recRows.length ? `<div class="asset-meta-sec"><i class="ti ti-list" style="color:var(--tblr-orange)"></i> 失败调用明细（最近 ${recRows.length} 条，共 ${_n(d.records_total ?? recRows.length)} 次）</div>`
          + `<div class="asset-issue-scroll">${tbl(['调用时间','分类','接口名称','错误信息'], recRows)}</div>` : '');
  }

  if(kind === 'task_fail'){
    const tasks = d.tasks || [];
    const rows = tasks.map(t=>{
      const param = t.params == null ? '' : (typeof t.params === 'string' ? t.params : JSON.stringify(t.params));
      const meta = [t.kind, t.category].filter(Boolean).join(' / ');
      const time = [t.queued_at, t.end_at].filter(Boolean).join(' → ');
      return [
        `<div style="font-weight:600;color:var(--ink)">${esc(t.name || '未命名任务')}</div>`
          + `<div class="hint"><code>${esc(t.id || '—')}</code>${meta ? ` · ${esc(meta)}` : ''}${t.trigger_type ? ` · 触发 ${esc(t.trigger_type)}` : ''}</div>`,
        `<span style="font-size:11.5px">${esc(time || '—')}</span>`,
        param ? `<code class="asset-issue-code">${esc(param)}</code>` : '<span class="hint">—</span>',
        `<div class="asset-issue-err">${esc(t.error || '—')}</div>`,
      ];
    });
    const names = d.task_name_counts || [];
    const nameSummary = names.length
      ? `<div class="asset-meta-sec"><i class="ti ti-list-check" style="color:var(--tblr-orange)"></i> 失败任务汇总</div>`
        + `<div class="asset-date-chips">${names.map(x=>`<code>${esc(x.name || '未命名任务')} × ${_n(x.count)}</code>`).join('')}</div>`
      : '';
    return grid([
      assetCell('问题类型', esc(assetIssueKind(it))),
      assetCell('统计窗口', `近 ${esc(String(d.window_days ?? '—'))} 天`),
      assetCell('任务总数', _n(d.total)),
      assetCell('失败数', `<span style="color:var(--tblr-orange)">${_n(d.failed)}</span>`),
    ])
      + nameSummary
      + (rows.length
          ? `<div class="asset-meta-sec"><i class="ti ti-alert-triangle" style="color:var(--tblr-red)"></i> 失败任务明细（${rows.length} 条${(d.tasks_total || 0) > rows.length ? `，共 ${_n(d.tasks_total)} 条` : ''}）</div>`
            + `<div class="asset-issue-scroll">${tbl(['任务名称 / ID','入队 → 结束','参数','错误信息'], rows)}</div>`
          : '<div class="hint">未查询到具体失败任务记录。</div>');
  }

  return `<div class="asset-meta-note">${esc(it.msg || '')}</div>`;
}

function assetIssueModal(idx){
  const Q = State.ASSETS.QUALITY;
  const it = (Q && Q.issues || [])[idx];
  if(!it) return;
  const color = ASSET_ISSUE_LEVEL_COLOR[it.level] || 'var(--muted)';
  byId('modalRoot').innerHTML = `<div class="modal-mask" data-asset-mask><div class="modal-box" style="width:min(980px,100%)">
    <div class="modal-head"><i class="ti ti-alert-triangle" style="color:${color}"></i>待处理问题明细
      <span class="hint" style="font-weight:400;margin-left:10px">${esc(assetIssueKind(it))}</span>
      <span class="hint" style="font-weight:400;margin-left:auto">${esc(it.table || '')}</span></div>
    <div class="modal-body">
      <div class="asset-meta-note" style="border-left-color:${color}">${assetStatusPill(it.level)}　${esc(it.msg || '')}</div>
      ${assetIssueDetailHtml(it)}
    </div>
    <div class="modal-foot"><button class="btn btn-sm" data-asset-modal-close>关闭</button></div>
  </div></div>`;
}

/* ==========================================================================
 * 视图一：数据表
 * ========================================================================== */
function assetTablesView(){
  const S = State.ASSETS, D = S.TABLES;
  if(!D) return assetPlaceholder('tables', '数据表', S.ERR.tables);
  const T = D.totals, G = D.groups;
  const head = statRow(
    statCard('table','ic-blue',fmt(T.table_count),'数据表','业务 + 运维','t-blue')+
    statCard('rows','ic-green',fmt(T.row_count),'总行数','现场 COUNT 统计','t-blue')+
    statCard('database','ic-purple',assetMib(T.size_bytes),'占用体积','表 + 索引','t-blue')+
    statCard('binary-tree','ic-orange',fmt(T.index_count)+' / '+fmt(T.trigger_count),'索引 / 触发器','显式索引，不含主键自动索引','t-blue')
  );

  // 分组概览：每组的行数与体积占比
  const totalBytes = Math.max(1, T.size_bytes);
  const groupCards = G.map(g=>{
    const share = Math.round(g.size_bytes*1000/totalBytes)/10;
    return `<div style="border:1px solid var(--line);border-radius:9px;padding:11px 13px;background:var(--card)">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px">
        <b style="font-size:12.5px;color:var(--ink);font-weight:600">${esc(g.name)}</b>
        <span class="hint" style="margin-left:auto">${g.table_count} 表</span>
      </div>
      <div style="font-size:17px;font-weight:700;color:var(--ink);line-height:1.2">${fmt(g.row_count)} <span style="font-size:11px;font-weight:400;color:var(--muted)">行</span></div>
      <div class="hint" style="margin:3px 0 6px">${assetMib(g.size_bytes)} · 占 ${share}%</div>
      ${assetBar(share)}
    </div>`;
  }).join('');

  // 筛选与排序
  const opts = G.map(g=>`<option value="${g.key}" ${S.GROUP===g.key?'selected':''}>${esc(g.name)}（${g.table_count}）</option>`).join('');
  const bar = `<div class="ctl-params" style="margin-bottom:12px;flex-wrap:wrap">
    <label class="prec-field">分组</label>
    <select class="form-select" style="width:190px" data-asset-group><option value="">全部分组（${T.table_count}）</option>${opts}</select>
    <label class="prec-field">排序</label>
    <select class="form-select" style="width:130px" data-asset-sort>
      <option value="size" ${S.SORT==='size'?'selected':''}>按体积</option>
      <option value="rows" ${S.SORT==='rows'?'selected':''}>按行数</option>
      <option value="name" ${S.SORT==='name'?'selected':''}>按表名</option>
    </select>
    <span class="hint">体积含该表索引；点表名查看字段、索引与触发器</span>
    ${assetRefreshBtn('tables')}
  </div>`;

  const list = D.tables.filter(t=>!S.GROUP || t.group===S.GROUP).sort((a,b)=>{
    if(S.SORT==='rows') return b.rows - a.rows;
    if(S.SORT==='name') return a.name.localeCompare(b.name);
    return b.size_bytes - a.size_bytes;
  });
  const rows = list.map(t=>[
    `<code class="asset-tbl-link" data-asset-table="${esc(t.name)}" title="查看字段、索引与触发器">${esc(t.name)}</code>`,
    esc(t.group_name),
    fmt(t.rows),
    assetMib(t.size_bytes),
    String(t.column_count),
    String(t.index_count),
    t.trigger_count ? String(t.trigger_count) : '—',
    t.span ? `${esc(t.span.oldest)} → ${esc(t.span.latest)}` : '—',
    `<span class="hint">${esc(t.purpose||'')}</span>`,
  ]);
  const table = tbl(['表名','分组','行数','体积','列','索引','触发器','数据范围','用途'], rows);

  return head
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-layers-intersect" style="color:var(--blue)"></i> 分层概览</h3>`
      + `<span class="sub">${G.length} 个分组 · 共 ${_n(T.row_count)} 行 / ${assetMib(T.size_bytes)}</span></div>`
      + `<div class="card-body"><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px">${groupCards}</div></div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-table" style="color:var(--blue)"></i> 表清单</h3>`
      + `<span class="sub">共 ${list.length} 张 · 页 ${D.database.page_count.toLocaleString()} 个 · 空闲 ${D.database.freelist_pages.toLocaleString()} · 日志 ${esc(D.database.journal_mode)}</span>`
      + `<span class="hint" style="margin-left:auto">生成于 ${esc(D.generated_at)}</span></div>`
      + `<div class="card-body">${bar}${table}</div></div>`;
}
const _n = n => Number(n||0).toLocaleString('zh-CN');

/* ==========================================================================
 * 视图二：采集指标
 * ========================================================================== */
function assetMetricsView(){
  const S = State.ASSETS, D = S.METRICS;
  if(!D) return assetPlaceholder('metrics', '采集指标', S.ERR.metrics);
  const M = D.macro, V = D.derived, E = D.etf, I = D.index;

  const head = statRow(
    statCard('chart-area','ic-blue',fmt(M.count),'宏观采集值',`${_n(M.periods)} 期 · 最新 ${esc(M.latest||'—')}`,'t-blue')+
    statCard('calculator','ic-green',fmt(V.count),'宏观指标',`${_n(V.periods)} 期`,'t-blue')+
    statCard('coins','ic-purple',fmt(E.code_count),'ETF 标的',`${_n(E.day_count)} 交易日 · 最新 ${esc(E.latest||'—')}`,'t-blue')+
    statCard('chart-dots','ic-orange',fmt(I.code_count),'指数标的',`${_n(I.day_count)} 交易日 · 最新 ${esc(I.latest||'—')}`,'t-blue')
  );

  const macroRows = (M.indicators||[]).map(x=>[
    `<code style="font-size:11.5px">${esc(x.code)}</code>`, esc(x.name||''), esc(x.unit||'—'),
    String(x.periods), `${esc(x.oldest||'—')} → ${esc(x.latest||'—')}`, esc((x.updated||'').slice(0,16)),
  ]);
  const derivedRows = (V.indicators||[]).map(x=>[
    `<code style="font-size:11.5px">${esc(x.code)}</code>`, esc(x.name||''), esc(x.grp||'—'),
    esc(x.unit||'—'), String(x.periods), `${esc(x.oldest||'—')} → ${esc(x.latest||'—')}`,
  ]);

  /* 备注只对口径特殊的源给一句说明，其余留空——表格里塞满「—」反而看不清重点 */
  const TRADE_NOTE = {
    margin: 'T+1 披露，晚一个交易日属正常',
    snapshot: '18:00 单独采集，仅保留近期交易日',
  };
  const tradeRows = (D.trade||[]).map(x=>[
    esc(x.name), `<code style="font-size:11.5px">${esc(x.table)}</code>`,
    fmt(x.rows), String(x.days), `${esc(x.oldest||'—')} → ${esc(x.latest||'—')}`,
    TRADE_NOTE[x.code] ? `<span class="hint">${TRADE_NOTE[x.code]}</span>` : '',
  ]);

  const staleTip = E.stale_count
    ? `<span class="hint" style="color:var(--tblr-orange)">${E.stale_count} 只标的落后于最新交易日：${esc(E.stale_codes.map(c=>c.code).join('、'))}</span>`
    : `<span class="hint">全部标的已跟上最新交易日</span>`;

  const ifaceRows = (D.interfaces||[]).map(x=>[
    esc(x.category), `<code style="font-size:11px">${esc(x.key)}</code>`, esc(x.name||''),
    fmt(x.calls), fmt(x.success), fmt(x.failed),
    `<span style="color:${x.success_rate>=99?'var(--tblr-green)':x.success_rate>=90?'var(--tblr-orange)':'var(--tblr-red)'}">${x.success_rate}%</span>`,
    (x.avg_sec||0).toFixed(3)+' s', esc((x.last_run||'').slice(0,16)),
  ]);

  return head
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-coins" style="color:var(--blue)"></i> ETF 与指数覆盖</h3>`
      + `${assetRefreshBtn('metrics')}</div><div class="card-body"><div class="grid-2">`
      + `<div><div class="hint" style="margin-bottom:6px">ETF：${E.code_count} 只 · ${_n(E.row_count)} 行 · ${esc(E.oldest||'—')} 起</div>${staleTip}</div>`
      + `<div><div class="hint" style="margin-bottom:6px">指数：${I.code_count} 个 · ${_n(I.row_count)} 行 · ${esc(I.oldest||'—')} 起</div>`
      + `<span class="hint">最新 ${esc(I.latest||'—')}，${I.stale_count?'<span style="color:var(--tblr-orange)">'+I.stale_count+' 个标的落后</span>':'全部标的已跟上'}</span></div>`
      + `</div></div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-scale" style="color:var(--orange)"></i> 交易各源覆盖</h3>`
      + `<span class="sub">按表聚合 · ${(D.trade||[]).length} 张交易表</span></div>`
      + `<div class="card-body">${tbl(['数据源','表','行数','交易日','覆盖区间','备注'], tradeRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-chart-area" style="color:var(--blue)"></i> 宏观采集值（${M.count}）</h3>`
      + `<span class="sub">接口直接采集的原始值 · 一行一个指标 · 期数即覆盖的统计期个数</span></div>`
      + `<div class="card-body" style="max-height:420px;overflow:auto">${tbl(['代码','名称','单位','期数','统计期范围','最近采集'], macroRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-calculator" style="color:var(--ok)"></i> 宏观指标（${V.count}）</h3>`
      + `<span class="sub">由宏观采集值按公式算出，与采集值分表存放；公式口径见数据处理模块</span></div>`
      + `<div class="card-body">${tbl(['代码','名称','分组','单位','期数','统计期范围'], derivedRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-plug" style="color:var(--blue)"></i> 接口健康（近 ${D.window_days} 天）</h3>`
      + `<span class="sub">${(D.interfaces||[]).length} 个接口 · 成功率与平均耗时</span></div>`
      + `<div class="card-body" style="max-height:420px;overflow:auto">${tbl(['分类','接口','名称','调用','成功','失败','成功率','平均耗时','最近调用'], ifaceRows)}</div></div>`;
}

/* ==========================================================================
 * 视图三：数据质量
 * ========================================================================== */
function assetQualityView(){
  const S = State.ASSETS, Q = S.QUALITY;
  if(!Q) return assetPlaceholder('quality', '数据质量', S.ERR.quality);

  const gradeColor = assetColor(Q.score);
  const hero = `<div class="card"><div class="card-header">
      <h3><i class="ti ti-shield-check" style="color:${gradeColor}"></i> 数据质量总评</h3>
      <span class="sub">基准日 ${esc(Q.as_of)} · 交易日历${Q.calendar_ready?'已就绪':'不可用（退回自然日）'} · 生成于 ${esc(Q.generated_at)}</span>
      <span class="hint" style="margin-left:auto">采集健康窗口</span>
      <select class="form-select" style="width:96px" data-asset-qdays>
        ${[7,30,90].map(d=>`<option value="${d}" ${S.QDAYS===d?'selected':''}>${d} 天</option>`).join('')}
      </select>
      ${assetRefreshBtn('quality')}
    </div>
    <div class="card-body">
      <div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap">
        <div style="min-width:120px">
          <div style="font-size:38px;font-weight:700;color:${gradeColor};line-height:1">${Q.score.toFixed(1)}</div>
          <div class="hint" style="margin-top:4px">综合得分 · 等级 ${esc(Q.grade)}</div>
        </div>
        <div style="flex:1;min-width:320px;display:grid;gap:9px">
          ${Q.dimensions.map(d=>`<div>
            <div style="display:flex;align-items:baseline;gap:8px;font-size:12px">
              <b style="color:var(--ink);font-weight:600">${esc(d.name)}</b>
              <span class="hint">权重 ${Math.round(d.weight*100)}%</span>
              <span style="margin-left:auto;color:${assetColor(d.score)};font-weight:600">${d.score.toFixed(1)}</span>
            </div>
            <div style="margin:3px 0 2px">${assetBar(d.score)}</div>
            <div class="hint">${esc(d.hint)}</div>
          </div>`).join('')}
        </div>
      </div>
    </div></div>`;

  const issueCard = Q.issues.length
    ? `<div class="card"><div class="card-header"><h3><i class="ti ti-alert-triangle" style="color:var(--tblr-orange)"></i> 待处理问题（${Q.issues.length}）</h3>`
      + `<span class="sub">按严重程度排序 · 说明项不扣分 · 点击问题查看具体明细</span></div><div class="card-body" style="padding:6px 14px">`
      + Q.issues.map((i,idx)=>`<div class="asset-issue-row" data-asset-issue="${idx}" role="button" tabindex="0" title="点击查看具体明细">`
        + `<span class="asset-issue-lvl">${assetStatusPill(i.level)}</span>`
        + `<code class="asset-issue-tbl">${esc(i.table || '—')}</code>`
        + `<span class="asset-issue-msg">${esc(i.msg)}</span>`
        + `<span class="asset-issue-more">明细 <i class="ti ti-chevron-right"></i></span></div>`).join('')
      + `</div></div>`
    : `<div class="card"><div class="card-body"><div class="hint">未发现数据质量问题，五个维度全部达标。</div></div></div>`;

  const freshRows = Q.freshness.map(f=>[
    esc(f.label), `<code style="font-size:11.5px">${esc(f.table)}</code>`,
    esc(f.latest||'—'), esc(f.expected),
    `<span style="color:${assetColor(f.score)}">${f.gap==null?'—':f.gap+' '+f.unit}</span>`,
    `容差 ${f.tol} ${esc(f.unit)}`, assetStatusPill(f.status),
  ]);

  const completeRows = [];
  Q.completeness.forEach(c=>{
    c.columns.forEach((col,i)=>{
      completeRows.push([
        i===0 ? esc(c.label) : '', i===0 ? `<code style="font-size:11.5px">${esc(c.table)}</code>` : '',
        `<code style="font-size:11.5px">${esc(col.column)}</code>`,
        `${_n(c.rows)} 行（${esc(c.since)} 起）`,
        `<span style="color:${col.null_pct>=5?'var(--tblr-orange)':'var(--ink)'}">${col.null_pct}%</span>`,
        i===0 ? assetBar(c.score) : '',
      ]);
    });
  });

  const contRows = Q.continuity.map(c=>[
    esc(c.label), `<code style="font-size:11.5px">${esc(c.table)}</code>`,
    String(c.window_days), String(c.actual_days),
    `<span style="color:${c.missing_days?'var(--tblr-orange)':'var(--ink)'}">${c.missing_days}</span>`,
    `<span class="hint">${esc((c.missing_sample||[]).join('、')||'—')}</span>`,
    assetBar(c.score),
  ]);

  const consRows = Q.consistency.map(c=>[
    esc(c.label), `<code style="font-size:11.5px">${esc(c.left)}</code>`,
    esc(c.right), assetStatusPill(c.ok?'ok':'warn'), esc(c.detail),
  ]);

  const P = Q.pipeline;
  const pipelineCard = `<div class="card"><div class="card-header"><h3><i class="ti ti-activity" style="color:var(--blue)"></i> 采集健康（近 ${P.window_days} 天）</h3></div>`
    + `<div class="card-body"><div style="display:flex;gap:26px;flex-wrap:wrap;font-size:12px">`
    + `<div><div class="hint">接口调用</div><div style="font-size:18px;font-weight:600;color:var(--ink)">${_n(P.calls)}</div></div>`
    + `<div><div class="hint">失败</div><div style="font-size:18px;font-weight:600;color:${P.failed?'var(--tblr-orange)':'var(--ink)'}">${_n(P.failed)}</div></div>`
    + `<div><div class="hint">成功率</div><div style="font-size:18px;font-weight:600;color:${assetColor(P.success_rate)}">${P.success_rate}%</div></div>`
    + `<div><div class="hint">任务执行 / 失败</div><div style="font-size:18px;font-weight:600;color:var(--ink)">${_n(P.task_total)} / ${_n(P.task_failed)}</div></div>`
    + `</div></div></div>`;

  return hero
    + issueCard
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-clock" style="color:var(--blue)"></i> 新鲜度</h3>`
      + `<span class="sub">最新日期与基准日的差距</span></div>`
      + `<div class="card-body">${tbl(['数据类','表','最新','基准日','落后','容差','状态'], freshRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-circle-check" style="color:var(--ok)"></i> 完整性</h3>`
      + `<span class="sub">关键字段空值率 · 仅统计近 60 个 A 股交易日</span></div>`
      + `<div class="card-body">${tbl(['数据类','表','字段','样本','空值率','该表评分'], completeRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-calendar-stats" style="color:var(--blue)"></i> 连续性</h3>`
      + `<span class="sub">近 250 个交易日里的缺口</span></div>`
      + `<div class="card-body">${tbl(['数据类','表','应有','实有','缺口','缺口样例','评分'], contRows)}</div></div>`
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-git-compare" style="color:var(--purple, #7c5cff)"></i> 一致性</h3>`
      + `<span class="sub">汇总表与源表对账</span></div>`
      + `<div class="card-body">${tbl(['检查项','左表','右表','结果','详情'], consRows)}</div></div>`
    + pipelineCard
    + `<div class="card"><div class="card-header"><h3><i class="ti ti-info-circle" style="color:var(--muted)"></i> 口径说明</h3></div>`
      + `<div class="card-body"><div class="hint" style="line-height:1.8">`
      + `新鲜度按「交易日」计差，非自然日；基准日取磁盘交易日历中最近一个已收盘交易日，15:30 前不把当天算作应收。<br>`
      + `完整性只统计近 60 个 A 股交易日——美债等海外源在 A 股休市日仍更新，汇合表里的非交易日行必然缺列，计入会误判。<br>`
      + `连续性以 A 股交易日历为全集；两融 T+1 披露，容差为 1 个交易日。<br>`
      + `一致性对账行数、日期覆盖与看板快照版本；快照落后不算数据错误，只说明看板会重算一次。`
      + `</div></div></div>`;
}

/* 挂到 VIEWS：09-views.js 先加载，此处追加三个视图 */
Object.assign(VIEWS, {
  'assets-tables': assetTablesView,
  'assets-metrics': assetMetricsView,
  'assets-quality': assetQualityView,
});

/* ==========================================================================
 * 交互：用 data-asset-* 独立绑定，避免与主委托的 data-act 冲突
 * ========================================================================== */
document.addEventListener('change', e=>{
  const t = e.target;
  if(t.matches('[data-asset-group]')){
    State.ASSETS.GROUP = t.value;
    rerenderView('assets-tables');
  }else if(t.matches('[data-asset-sort]')){
    State.ASSETS.SORT = t.value;
    rerenderView('assets-tables');
  }else if(t.matches('[data-asset-qdays]')){
    State.ASSETS.QDAYS = Number(t.value) || 7;
    // 不先清空 QUALITY：旧数据保留到新数据返回，避免加载期间点击问题行读不到明细
    loadAssetsQuality(true).then(()=>{
      if(State.curView === 'assets-quality') rerenderView('assets-quality');
    });
  }
});

document.addEventListener('click', e=>{
  // 问题明细弹窗：点击问题行打开，弹窗内复用遮罩/关闭按钮收起
  const issue = e.target.closest('[data-asset-issue]');
  if(issue){ assetIssueModal(Number(issue.dataset.assetIssue)); return; }
  // 表明细弹窗：点表名打开，点遮罩/关闭按钮收起
  const link = e.target.closest('[data-asset-table]');
  if(link){ assetTableModal(link.dataset.assetTable); return; }
  if(e.target.closest('[data-asset-modal-close]') || e.target.matches('[data-asset-mask]')){ closeAssetModal(); return; }

  const btn = e.target.closest('[data-asset-refresh]');
  if(!btn) return;
  const kind = btn.dataset.assetRefresh;
  if(kind==='tables') loadAssetsTables(true).then(()=>rerenderView('assets-tables'));
  else if(kind==='metrics') loadAssetsMetrics(true).then(()=>rerenderView('assets-metrics'));
  else if(kind==='quality') loadAssetsQuality(true).then(()=>rerenderView('assets-quality'));
  else loadAssetView('assets-'+kind);
});

document.addEventListener('keydown', e=>{
  const row = e.target.closest ? e.target.closest('[data-asset-issue]') : null;
  if(row && (e.key === 'Enter' || e.key === ' ')){
    e.preventDefault();
    assetIssueModal(Number(row.dataset.assetIssue));
    return;
  }
  if(e.key === 'Escape' && byId('modalRoot')?.querySelector('[data-asset-mask]')) closeAssetModal();
});
