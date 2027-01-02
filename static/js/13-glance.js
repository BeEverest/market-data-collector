/* ===== 13-glance.js · 日交易看板「市场速览」 =====
 * 数据来自后端 /api/dashboard/glance 的 glance（固定最新快照）：
 *   指数表现条（8 行：A 股 5 指数 + 纳斯达克100 / 美元指数 / COMEX黄金）
 *   + 5 张观察角度卡 + 4 组指标表（各行：最新值/较前日/较5日/较20日/近3年分位/近5年分位/近60日走势/观察要点）
 *   + 股指期货矩阵 + 口径注释。
 * 文案片段（read_html / note_html / lines_html / foot_html）由后端按真实数据生成，
 * 本文件只负责按结构拼装 HTML 与渲染迷你走势。 */
function glNum(v){
  const n = (v == null || v === '') ? NaN : Number(v);
  return Number.isFinite(n) ? n : null;
}
function glFmt(v, dp){
  const n = glNum(v);
  if(n == null) return '—';
  const d = dp == null ? 2 : dp;
  return n.toLocaleString('en-US', {minimumFractionDigits:d, maximumFractionDigits:d});
}
function glChg(delta, dp, pp){
  const n = glNum(delta);
  if(n == null) return '<span class="gl-chg gl-flat">—</span>';
  const d = dp == null ? 2 : dp;
  const eps = d ? 0.5 * Math.pow(10, -d) : 0.5;
  const suffix = pp ? ' pp' : '';
  if(Math.abs(n) < eps) return `<span class="gl-chg gl-flat">0.00${suffix}</span>`;
  const up = n > 0;
  const abs = Math.abs(n).toLocaleString('en-US', {minimumFractionDigits:d, maximumFractionDigits:d});
  return `<span class="gl-chg ${up ? 'gl-up' : 'gl-down'}">${up ? '▲' : '▼'} ${up ? '+' : '−'}${abs}${suffix}</span>`;
}
function glRet(r){
  const n = glNum(r);
  if(n == null) return '<span class="gl-chg gl-flat">—</span>';
  if(Math.abs(n) < 0.005) return '<span class="gl-chg gl-flat">0.00%</span>';
  const up = n > 0;
  return `<span class="gl-chg ${up ? 'gl-up' : 'gl-down'}">${up ? '▲' : '▼'} ${up ? '+' : '−'}${Math.abs(n).toFixed(2)}%</span>`;
}
function glSpark(spark, w, h){
  const raw = (spark && Array.isArray(spark.points)) ? spark.points : [];
  const pts = raw.map(Number).filter(Number.isFinite);
  const color = (spark && spark.color) || '#5b9bff';
  if(pts.length < 2) return `<svg class="gl-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"></svg>`;
  const mn = Math.min(...pts), mx = Math.max(...pts);
  const span = mx === mn ? 1 : mx - mn;
  const pad = 2, n = pts.length;
  const xy = pts.map((v, i)=>[
    pad + (w - 2 * pad) * i / (n - 1),
    pad + (h - 2 * pad) * (1 - (v - mn) / span),
  ]);
  const line = xy.map(p=>`${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
  const area = `${xy[0][0].toFixed(1)},${h} ${line} ${xy[n - 1][0].toFixed(1)},${h}`;
  const lx = xy[n - 1][0].toFixed(1), ly = xy[n - 1][1].toFixed(1);
  return `<svg class="gl-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">`
    + `<polygon points="${area}" fill="${esc(color)}" opacity="0.10"/>`
    + `<polyline points="${line}" fill="none" stroke="${esc(color)}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>`
    + `<circle cx="${lx}" cy="${ly}" r="2.3" fill="${esc(color)}"/></svg>`;
}
function glPctCell(info){
  const p = info ? glNum(info.pct) : null;
  if(p == null) return '<td class="gl-pct"><span class="gl-na">—</span></td>';
  const cls = p <= 20 ? 'lo' : (p >= 80 ? 'hi' : 'mid');
  const color = {lo:'#22d3ee', hi:'#f5b85c', mid:'#5b9bff'}[cls];
  const short = !!info.short;
  const label = info.label || '';
  let tip = `${label}分位 ${p.toFixed(1)}% · 样本 ${info.n} 天（${info.start} ~ 最新）`;
  if(short) tip += ' · 窗口样本不足，按已有样本计算';
  const flag = short
    ? `<sup class="gl-short" title="${esc(label)}窗口样本不足（${info.n} 天，自 ${esc(info.start)} 起），按已有样本计算">*</sup>`
    : '';
  return `<td class="gl-pct" title="${esc(tip)}"><div class="gl-pct-wrap">`
    + `<div class="gl-pct-track"><i style="width:${Math.max(2, Math.min(100, p)).toFixed(1)}%;background:${color}"></i></div>`
    + `<span class="gl-pct-num" style="color:${color}">${p.toFixed(1)}%${flag}</span></div></td>`;
}
function glIndexCard(strip){
  const rows = (strip && strip.rows) || [];
  const body = rows.map(r=>{
    const cls = [r.sep ? 'gl-idx-sep' : '', r.highlight ? 'gl-idx-hl' : ''].filter(Boolean).join(' ');
    const star = r.highlight ? '<span class="gl-hl-star">★</span>' : '';
    const close = glNum(r.close) == null
      ? '<span class="gl-na">—</span>'
      : `${glFmt(r.close, r.dp)}<span class="unit">${esc(r.unit || '')}</span>`;
    const hover = [r.t5, r.t20].filter(Boolean).join('；');
    return `<tr class="${cls}"${hover ? ` title="${esc(hover)}"` : ''} data-gl-idx="${esc(r.name)}">`
      + `<td class="gl-idx-name-td">${star}<i style="background:${esc(r.color)}"></i>`
      + `<span class="gl-idx-name">${esc(r.name)}</span></td>`
      + `<td class="gl-idx-close-td">${close}</td>`
      + `<td class="gl-idx-ret-td"${r.t1 ? ` title="${esc(r.t1)}"` : ''}>${glRet(r.r1)}</td>`
      + `<td class="gl-idx-ret-td"${r.t5 ? ` title="${esc(r.t5)}"` : ''}>${glRet(r.r5)}</td>`
      + `<td class="gl-idx-ret-td"${r.t20 ? ` title="${esc(r.t20)}"` : ''}>${glRet(r.r20)}</td>`
      + `<td class="gl-idx-date-td">${esc(r.date || '—')}</td></tr>`;
  }).join('');
  const hlNames = (strip && strip.highlight_names) || [];
  const hlTag = hlNames.length
    ? `<span class="gl-idx-hl-tag"><span class="gl-hl-star" style="font-size:10.5px;margin-right:0">★</span> 重点突出：${esc(hlNames.join('、'))}</span>`
    : '';
  return `<div class="gl-idx-card" data-gl-index-card>`
    + `<div class="gl-idx-head"><h3>指数表现</h3>${hlTag}`
    + `<span class="gl-idx-sub">${(strip && strip.sub_html) || ''}</span></div>`
    + `<table class="gl-idx-table"><colgroup>`
    + `<col style="width:22%"><col style="width:16%"><col style="width:15%">`
    + `<col style="width:15%"><col style="width:15%"><col style="width:17%"></colgroup>`
    + `<thead><tr><th>指数</th><th style="text-align:left">收盘</th><th>最新涨幅</th>`
    + `<th>近一周</th><th>近一个月</th><th>数据日期</th></tr></thead>`
    + `<tbody>${body}</tbody></table></div>`;
}
function glToolbar(){
  return `<div class="gl-toolbar">`
    + `<span>观察框架：<b>① 量能</b> → <b>② 杠杆资金</b> → <b>③ 市场宽度</b> → `
    + `<b>④ 出清与情绪</b> → <b>⑤ 期指定价</b> · <b>固定最新快照</b>，不随日期区间变化 · `
    + `较前日 / 较5日 / 较20日 = 最新值 − N 个交易日前值 · 近3年 / 近5年分位 = 中位秩百分位</span>`
    + `<span class="gl-sp"></span><span class="gl-legend">`
    + `<span class="gl-lg"><span class="gl-chg gl-up">▲ 涨</span> / <span class="gl-chg gl-down">▼ 跌</span></span>`
    + `<span class="gl-lg"><i style="background:#22d3ee"></i>≤20% 区间低位</span>`
    + `<span class="gl-lg"><i style="background:#5b9bff"></i>中间</span>`
    + `<span class="gl-lg"><i style="background:#f5b85c"></i>≥80% 区间高位</span></span></div>`;
}
function glFocusBar(names){
  if(!names || !names.length) return '';
  const items = names.map(n=>`<b>${esc(n)}</b>`).join('<span class="gl-sep">·</span>');
  return `<div class="gl-focus-bar"><span class="gl-hl-star" style="font-size:12.5px">★</span>`
    + `<b>重点观察指标（金色高亮行）：</b>${items}</div>`;
}
function glCard(c){
  const tagCls = esc(c.tag_class || 'info');
  const head = `<div class="gl-ac-top glc-head">`
    + `<span class="gl-ac-no glc-no" style="color:${esc(c.accent)}">${esc(c.no)}</span>`
    + `<span class="gl-ac-title glc-title">${esc(c.title)}</span>`
    + `<span class="gl-ac-tag gl-ac-tag-${tagCls} glc-tag glc-tag-${tagCls}">${esc(c.tag)}</span></div>`;
  // 新结构：左指标 / 右指标值，主读数 + 变化 + 结构化明细 + 底部走势
  if(Array.isArray(c.details)){
    const mainStar = c.main_hl ? '<span class="gl-hl-star">★</span>' : '';
    const mainRow = `<div class="glc-main-row">`
      + `<span class="glc-main-label">${mainStar}${esc(c.main_label || c.label || '')}</span>`
      + `<span class="glc-main-val">${esc(c.main)}`
      + (c.unit ? `<span class="glc-main-unit">${esc(c.unit)}</span>` : '') + `</span></div>`;
    const chgRow = `<div class="glc-main-chg">`
      + `<span class="glc-main-chg-lbl">${esc(c.chg_label || '较前日')}</span>`
      + `<span class="glc-main-chg-val">${c.chg_html || ''}</span></div>`;
    const details = (c.details || []).map(d=>{
      const vstr = d.value == null ? '—' : String(d.value);
      const stack = vstr.length > 13;
      const cls = 'glc-detail' + (d.hl ? ' glc-hl' : '') + (stack ? ' glc-stack' : '');
      const star = d.hl ? '<span class="gl-hl-star">★</span>' : '';
      const valCls = 'glc-d-val' + (d.val_cls === 'gold' ? ' glc-gold' : '');
      const pills = (Array.isArray(d.pills) && d.pills.length)
        ? `<div class="glc-pills">` + d.pills.map(p=>
            `<span class="glc-pill ${esc(p.tone || 'mid')}">${esc(p.k)} <b>${esc(p.v)}</b></span>`).join('') + `</div>`
        : '';
      const sub = d.sub ? `<div class="glc-d-sub">${esc(d.sub)}</div>` : '';
      return `<div class="${cls}"><div class="glc-d-top">`
        + `<span class="glc-d-lbl">${star}${esc(d.label || '')}</span>`
        + `<span class="${valCls}">${esc(vstr)}</span></div>`
        + pills + sub + `</div>`;
    }).join('');
    return `<div class="gl-acard glc-card" style="--ac:${esc(c.accent)}" data-gl-card="${esc(c.title)}">`
      + head
      + `<div class="glc-main">${mainRow}${chgRow}</div>`
      + `<div class="glc-details">${details}</div>`
      + `<div class="glc-spark-box">${glSpark(c.spark, 232, 30)}</div></div>`;
  }
  // 兜底：旧结构
  const lines = (c.lines_html || []).map(ln=>`<div>${ln}</div>`).join('');
  const label = (c.label_hl ? '<span class="gl-hl-star">★</span>' : '') + esc(c.label || '');
  return `<div class="gl-acard" style="border-top-color:${esc(c.accent)}" data-gl-card="${esc(c.title)}">`
    + `<div class="gl-ac-top"><span class="gl-ac-no" style="color:${esc(c.accent)}">${esc(c.no)}</span>`
    + `<span class="gl-ac-title">${esc(c.title)}</span>`
    + `<span class="gl-ac-tag gl-ac-tag-${tagCls}">${esc(c.tag)}</span></div>`
    + `<div class="gl-ac-main"><span class="gl-ac-val">${esc(c.main)}</span>`
    + `<span class="gl-ac-unit">${esc(c.unit || '')}</span></div>`
    + `<div class="gl-ac-label">${label}</div>`
    + `<div class="gl-ac-sub">${c.sub_html || ''}</div>`
    + `<div class="gl-ac-lines">${lines}</div>`
    + glSpark(c.spark, 240, 36) + `</div>`;
}
function glRow(r){
  const star = r.hl ? '<span class="gl-hl-star">★</span>' : '';
  const val = glNum(r.value) == null
    ? '<span class="gl-na">—</span>'
    : `${glFmt(r.value, r.dp)}<span class="unit">${esc(r.unit || '')}</span>`;
  return `<tr class="gl-body-row${r.hl ? ' gl-hl-row' : ''}" data-gl-row="${esc(r.label)}">`
    + `<td class="gl-ind-td">${star}${esc(r.label)}</td>`
    + `<td class="gl-val-td">${val}</td>`
    + `<td class="gl-chg-td">${glChg(r.d1, r.dp, r.pp)}</td>`
    + `<td class="gl-chg-td">${glChg(r.d5, r.dp, r.pp)}</td>`
    + `<td class="gl-chg-td">${glChg(r.d20, r.dp, r.pp)}</td>`
    + glPctCell(r.pct3) + glPctCell(r.pct5)
    + `<td class="gl-spark-td">${glSpark(r.spark, 120, 26)}</td>`
    + `<td class="gl-note-td">${r.note_html || ''}</td></tr>`;
}
function glSecBand(s){
  const main = s.main_title || s.title || '';
  const subtitle = s.subtitle || '';
  const sep = (main && subtitle) ? '<span class="gl-sec-sep">/</span>' : '';
  const subEl = subtitle ? `<span class="gl-sec-subtitle">${esc(subtitle)}</span>` : '';
  const desc = s.sub ? `<span class="gl-sec-desc">${esc(s.sub)}</span>` : '';
  const map = s.map ? `<span class="gl-sec-map">${esc(s.map)}</span>` : '';
  return `<div class="gl-sec-band">`
    + `<span class="gl-sec-no">${esc(s.no)}</span>`
    + `<span class="gl-sec-main">${esc(main)}</span>${sep}${subEl}${desc}${map}</div>`;
}
function glSection(sec){
  const cols = (sec.columns || []).map(w=>`<col style="width:${esc(w)}">`).join('');
  const body = (sec.rows || []).map(glRow).join('');
  return `<div class="gl-sec" style="--gl-ac:${esc(sec.accent)};--ac:${esc(sec.accent)}" data-gl-sec="${esc(sec.no)}">`
    + glSecBand(sec)
    + `<div class="gl-read">${sec.read_html || ''}</div>`
    + `<div class="gl-tbl-wrap"><table class="gl-table"><colgroup>${cols}</colgroup>`
    + `<thead><tr><th class="l">指标</th><th class="l">最新值</th><th>较前日</th><th>较5日</th><th>较20日</th>`
    + `<th>近3年分位</th><th>近5年分位</th><th>近60日走势</th><th class="l">观察要点</th></tr></thead>`
    + `<tbody>${body}</tbody></table></div>`
    + `<div class="gl-foot">${sec.foot_html || ''}</div></div>`;
}
function glFutures(f){
  const rows = (f.rows || []).map((r, i)=>{
    const cls = 'gl-body-row' + (i % 2 === 1 ? ' gl-band-alt' : '');
    const rate = glNum(r.basis_rate);
    let basis = glNum(r.basis) == null
      ? '<span class="gl-na">—</span>'
      : `${glFmt(r.basis, 2)}<span class="unit">点</span>`;
    if(rate != null){
      const word = rate > 0 ? '贴水' : (rate < 0 ? '升水' : '平水');
      basis += `<span class="gl-sub-rate">${rate.toFixed(2)}% ${word}</span>`;
    }
    return `<tr class="${cls}" data-gl-fut="${esc(r.code)}">`
      + `<td class="gl-fut-name"><b>${esc(r.code)}</b><span class="gl-fut-idx">${esc(r.idx_name)}</span>`
      + (r.contract ? `<span class="gl-fut-contract">${esc(r.contract)}</span>` : '') + `</td>`
      + `<td class="gl-val-td">${glFmt(r.settle, 2)}</td>`
      + `<td class="gl-val-td">${basis}</td>`
      + `<td class="gl-val-td">${glFmt(r.net, 0)}</td>`
      + `<td class="gl-chg-td">${glChg(r.net_d1, 0)}</td>`
      + `<td class="gl-chg-td">${glChg(r.net_d5, 0)}</td>`
      + `<td class="gl-chg-td">${glChg(r.net_d20, 0)}</td>`
      + `<td class="gl-val-td">${glFmt(r.ratio, 2)}</td>`
      + `<td class="gl-spark-td">${glSpark(r.spark, 126, 26)}</td>`
      + `<td class="gl-date-td">${esc(r.date || '—')}</td></tr>`;
  }).join('');
  const cols = (f.columns || []).map(w=>`<col style="width:${esc(w)}">`).join('');
  return `<div class="gl-sec" style="--gl-ac:${esc(f.accent)};--ac:${esc(f.accent)}" data-gl-sec="futures">`
    + glSecBand(f)
    + `<div class="gl-read">${f.read_html || ''}</div>`
    + `<div class="gl-tbl-wrap"><table class="gl-table"><colgroup>${cols}</colgroup><thead><tr>`
    + `<th class="l">品种 / 主力合约</th><th>期指结算价</th><th>基差 / 基差率</th><th>净仓位(手)</th>`
    + `<th>较前日</th><th>较5日</th><th>较20日</th><th>多空比</th><th>近60日净仓位走势</th><th>数据日期</th>`
    + `</tr></thead><tbody>${rows}</tbody></table></div>`
    + `<div class="gl-foot">${f.foot_html || ''}</div></div>`;
}
function glNotes(notes){
  if(!notes || !notes.length) return '';
  const rows = notes.map(n=>`<div class="gl-note-row"><span class="no">${esc(n.no)}</span>`
    + `<span>${n.html || ''}</span></div>`).join('');
  return `<div class="gl-notes">${rows}</div>`;
}
function glanceHtml(g){
  if(!g){
    return '<div class="gl-empty" style="padding:42px 12px;text-align:center;color:var(--muted);font-size:13px">暂无市场速览数据</div>';
  }
  return `<div class="gl-wrap" data-glance>`
    + glIndexCard(g.index_strip)
    + glToolbar()
    + glFocusBar(g.focus_names)
    + `<div class="gl-cards">${(g.cards || []).map(glCard).join('')}</div>`
    + (g.sections || []).map(glSection).join('')
    + (g.futures ? glFutures(g.futures) : '')
    + glNotes(g.notes)
    + `</div>`;
}
