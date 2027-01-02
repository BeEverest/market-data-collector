/* ===== 12-breadth.js · 日交易看板「市场宽度与出清度」Tab 图表渲染 =====
 * 5 张图均为上下双图（上：指数叠加 / 下：宽度或出清指标）：
 *   图1/图2：20/60/120日新高、新低家数 + 上证指数（区间 90/50 分位线 + 当前分位）
 *   图3：5/20/60日均线以上比例 + 上证指数（50% 分界虚线）
 *   图4：5/20/60日均线以上家数（分组柱状）+ 上证指数
 *   图5：沪深300回撤超50%占比 + 沪深300 收盘（20% 阈值虚线）
 * 上下两图共用横轴，底部滑块 / 滚轮缩放，纵轴自适应且下方留白。
 * 注：项目精简版 ECharts 不渲染 markPoint / scatter，指数极值改用 graphic 叠加。
 */
const BREADTH_COLORS = ['#5b9bff', '#f5b85c', '#35c98b'];
const BREADTH_INDEX_COLOR = '#ffe066';
const BREADTH_FG_COLOR = '#22d3ee';
/* 恐贪指数情绪五档（官方阈值与配色；后端 chart.fear_greed.moods 提供时优先） */
const BREADTH_MOODS = [
  {lo:0, hi:10, label:'极度恐惧', color:'#00b070', band:'rgba(0,176,112,.08)'},
  {lo:10, hi:30, label:'恐惧', color:'#5fb87a', band:'rgba(95,184,122,.07)'},
  {lo:30, hi:70, label:'中立', color:'#f4c430', band:'rgba(244,196,48,.05)'},
  {lo:70, hi:90, label:'贪婪', color:'#f97316', band:'rgba(249,115,22,.07)'},
  {lo:90, hi:100, label:'极度贪婪', color:'#ef4444', band:'rgba(239,68,68,.09)'},
];
function breadthMoodOf(v, moods){
  const n = breadthNum(v);
  if(n == null) return null;
  const list = (Array.isArray(moods) && moods.length) ? moods : BREADTH_MOODS;
  return list.find(m=>n >= m.lo && n < m.hi) || list[list.length - 1];
}
/* 按数值或档位名称取情绪档位元数据（预览表沿用同一套阈值与配色） */
function breadthMoodMeta(v, moods){
  const list = (Array.isArray(moods) && moods.length) ? moods : BREADTH_MOODS;
  if(typeof v === 'string' && v.trim() !== '' && !Number.isFinite(Number(v))){
    return list.find(m=>m.label === v.trim()) || null;
  }
  return breadthMoodOf(v, moods);
}
function breadthMoodBadgeHtml(label, moods){
  const text = esc(String(label == null || label === '' ? '—' : label));
  const m = breadthMoodMeta(label, moods);
  if(!m) return text;
  return `<span class="mood-pill" style="color:${m.color};background:${m.color}22;border:1px solid ${m.color}66">${text}</span>`;
}

function breadthNum(v){
  if(v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}
function breadthIntText(v){
  const n = breadthNum(v);
  return n == null ? '—' : Math.round(n).toLocaleString('zh-CN');
}
function breadthValText(v, unit, dp){
  const n = breadthNum(v);
  if(n == null) return '—';
  if(unit === '%') return n.toFixed(dp == null ? 2 : dp) + '%';
  if(dp === 0 || (dp == null && Number.isInteger(n))) return Math.round(n).toLocaleString('zh-CN');
  return n.toFixed(dp == null ? 2 : dp);
}
function breadthIndexText(v){
  const n = breadthNum(v);
  return n == null ? '—' : n.toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
}
function breadthSeriesOf(chart){
  return ((chart && chart.series) || []).filter(s=>s && !s.aux);
}
function breadthShortName(s){
  return s.short || (String(s.name || '').match(/^\d+日/) || [s.name || ''])[0];
}

/* 区间分位统计（与生产口径一致）：
 * 样本 = 所选区间全部有效交易日；50/90 分位线性插值；
 * 当前分位 = 中位秩 (低于数 + 0.5×等于数) ÷ 样本数 × 100。 */
function breadthQuantile(sorted, q){
  const n = sorted.length;
  if(!n) return null;
  const pos = (n - 1) * q;
  const lo = Math.floor(pos), hi = Math.ceil(pos);
  if(lo === hi) return sorted[lo];
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}
function breadthRangeStats(vals){
  const arr = [];
  let cur = null;
  (vals || []).forEach(raw=>{
    const n = breadthNum(raw);
    if(n == null) return;
    arr.push(n);
    cur = n;
  });
  const n = arr.length;
  if(!n || cur == null) return null;
  const sorted = arr.slice().sort((a, b)=>a - b);
  let lt = 0, eq = 0;
  for(let i = 0; i < n; i++){
    if(sorted[i] < cur) lt++;
    else if(sorted[i] === cur) eq++;
    else break;
  }
  return {n, cur, p50:breadthQuantile(sorted, 0.5), p90:breadthQuantile(sorted, 0.9),
          pct:(lt + 0.5 * eq) / n * 100};
}

/* 纵轴自适应：非 0 起点，下限下方留 12% 波幅空白，下限<0 截到 0，边界对齐整齐步长 */
function breadthNiceStep(span, split){
  const raw = Math.max(span / split, 1e-9);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / mag;
  const f = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return f * mag;
}
function breadthPadAxis(floorZero){
  return {min:v=>{
    const lo = Number(v.min), hi = Number(v.max);
    if(!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
    const span = Math.max(hi - lo, Math.abs(hi) * 0.02, 1e-6);
    let padLo = lo - span * 0.12;
    if(floorZero && lo >= 0) padLo = Math.max(0, padLo);
    const step = breadthNiceStep((hi + span * 0.06) - padLo, 5);
    let mn = Math.floor(padLo / step) * step;
    if(floorZero && lo >= 0) mn = Math.max(0, mn);
    return +mn.toFixed(6);
  }};
}

function breadthKpiHtml(chart, cats, visible, idxVals, seriesData, statsMap, auxMap, fgInfo){
  const lastIdx = cats.length - 1;
  const lastDate = cats[lastIdx];
  let idxLatest = null;
  for(let i = idxVals.length - 1; i >= 0; i--){
    if(breadthNum(idxVals[i]) != null){ idxLatest = idxVals[i]; break; }
  }
  let html = `<span class="bk-date">${esc(lastDate)}</span>`;
  if(idxLatest != null){
    html += `<span class="bk-item"><i style="background:${BREADTH_INDEX_COLOR}"></i>${esc(chart.index_name || '指数')} `
      + `<b>${breadthIndexText(idxLatest)}</b> 点</span><span class="bk-sep">|</span>`;
  }
  if(fgInfo){
    let fgLatest = null;
    for(let i = fgInfo.vals.length - 1; i >= 0; i--){
      if(breadthNum(fgInfo.vals[i]) != null){ fgLatest = fgInfo.vals[i]; break; }
    }
    if(fgLatest != null){
      const mood = breadthMoodOf(fgLatest, fgInfo.moods);
      html += `<span class="bk-item"><i style="background:${BREADTH_FG_COLOR}"></i>恐贪指数 `
        + `<b>${Number(fgLatest).toFixed(2)}</b></span>`;
      if(mood){
        html += `<span class="bk-mood" style="color:${mood.color};background:${mood.band};border:1px solid ${mood.color}66" `
          + `title="恐贪指数 0–100：越低越恐惧、越高越贪婪，50 为中立">${esc(mood.label)}</span>`;
      }
      html += `<span class="bk-sep">|</span>`;
    }
  }
  visible.forEach((s, si)=>{
    const m = seriesData[si];
    let val = null;
    if(m && m.has(lastDate)) val = m.get(lastDate);
    else if(m){ // 末点缺失时向前找最近有效值
      for(let i = cats.length - 1; i >= 0; i--){ if(m.has(cats[i])){ val = m.get(cats[i]); break; } }
    }
    const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
    let extra = '';
    if(chart.id === 'breadth_hs300_dd50' && auxMap){
      const cntMap = auxMap['dd50_count'], validMap = auxMap['valid_count'];
      const cnt = cntMap ? cntMap.get(lastDate) : null;
      const valid = validMap ? validMap.get(lastDate) : null;
      if(breadthNum(cnt) != null && breadthNum(valid) != null){
        extra = `<span class="bk-extra">（${breadthIntText(cnt)} / ${breadthIntText(valid)} 只）</span>`;
      }
    }
    let pct = '';
    if(chart.pct_lines && statsMap && statsMap[si]){
      pct = `<span class="bk-pct" title="最新值在所选时间区间内的百分位（中位秩口径）">分位 ${statsMap[si].pct.toFixed(1)}%</span>`;
    }
    html += `<span class="bk-item"><i style="background:${color}"></i>${esc(s.name)} `
      + `<b>${breadthValText(val, chart.unit, chart.dp)}</b>${extra}${pct}</span>`;
  });
  return html;
}

function breadthRefHtml(chart, visible, statsMap){
  if(!chart.pct_lines || !statsMap) return '';
  const items = visible.map((s, si)=>{
    const st = statsMap[si];
    if(!st) return '';
    const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
    const short = breadthShortName(s);
    return `<span class="bp-ref-item" title="${esc(s.name)}：区间样本 ${st.n} 个交易日">`
      + `<i class="bp-dot" style="background:${color}"></i><span class="bp-nm">${esc(short)}</span>`
      + `<span class="bp-sw"><i class="bp-line d90" style="color:${color}"></i>P90 <b>${breadthIntText(st.p90)}</b></span>`
      + `<span class="bp-sw"><i class="bp-line d50" style="color:${color}"></i>P50 <b>${breadthIntText(st.p50)}</b></span>`
      + `</span>`;
  }).join('');
  return `<span class="bp-ref-title">区间分位参考（虚线=90分位 · 点线=50分位）</span>${items}`;
}

/* 指数极值标注（graphic 叠加）：标记当前可视区间最高点 / 最低点 */
function breadthVisibleRange(ins, n){
  const dzs = ins.getOption().dataZoom || [];
  const z = dzs.find(x=>x.type === 'slider') || dzs[0] || {};
  const s = Number.isFinite(Number(z.start)) ? Number(z.start) : 0;
  const e = Number.isFinite(Number(z.end)) ? Number(z.end) : 100;
  const i0 = Math.max(0, Math.floor((n - 1) * s / 100));
  const i1 = Math.min(n - 1, Math.ceil((n - 1) * e / 100));
  return [i0, Math.max(i0, i1)];
}
function drawBreadthOverlay(ins){
  const st = ins.__breadthState;
  if(!ins || !st || !st.cats || !st.cats.length) return;
  const w = ins.getWidth(), h = ins.getHeight();
  if(!(w > 0) || !(h > 0)) return;
  const cats = st.cats, vals = st.idxVals;
  const [i0, i1] = breadthVisibleRange(ins, cats.length);
  let maxI = -1, minI = -1, maxV = -Infinity, minV = Infinity;
  for(let i = i0; i <= i1; i++){
    const v = breadthNum(vals[i]);
    if(v == null) continue;
    if(v > maxV){ maxV = v; maxI = i; }
    if(v < minV){ minV = v; minI = i; }
  }
  const plotBottom = 44 + 0.32 * h + 10; // 上网格底边（top=44, height=32%）
  const items = [];
  const pushItem = (idx, isMax)=>{
    if(idx < 0) return;
    const val = vals[idx];
    const p = ins.convertToPixel({xAxisIndex:0, yAxisIndex:0}, [cats[idx], val]);
    if(!Array.isArray(p) || !p.every(Number.isFinite)) return;
    const px = p[0], py = p[1];
    if(px < 52 || px > w - 20 || py < 40 || py > plotBottom) return;
    items.push({isMax, px, py,
      text:`${isMax ? '最高' : '最低'} ${breadthIndexText(val)} · ${String(cats[idx]).slice(5)}`});
  };
  if(maxI >= 0){
    pushItem(maxI, true);
    if(minI !== maxI) pushItem(minI, false);
  }
  const placed = [], graphics = [];
  items.forEach(it=>{
    const tw = it.text.length * 6.6 + 12, th = 16;
    let x = Math.min(Math.max(it.px - tw / 2, 68), w - tw - 6);
    let y = it.isMax ? it.py - th - 9 : it.py + 9;
    if(y < 26) y = it.py + 9;
    if(y + th > plotBottom) y = it.py - th - 9;
    for(let k = 0; k < 6; k++){
      const hit = placed.some(r=>!(x + tw + 4 < r.x || r.x + r.tw + 4 < x
        || y + th + 2 < r.y || r.y + r.th + 2 < y));
      if(!hit) break;
      y += (it.isMax ? -1 : 1) * 18;
    }
    placed.push({x, y, tw, th});
    graphics.push(
      {type:'circle', shape:{cx:it.px, cy:it.py, r:4},
       style:{fill:BREADTH_INDEX_COLOR, stroke:'#0d1d33', lineWidth:1.5}, silent:true, z:100},
      {type:'text', style:{
        text:it.text, x, y, fill:BREADTH_INDEX_COLOR, fontSize:9.5, fontWeight:600,
        backgroundColor:'rgba(13,29,51,.92)', borderColor:'rgba(255,224,102,.5)', borderWidth:1,
        borderRadius:4, padding:[2,5]}, silent:true, z:101}
    );
  });
  ins.setOption({graphic: graphics}, {replaceMerge:['graphic']});
}

function renderBreadthSplitNode(node, chart, months){
  if(!node) return null;
  const visible = breadthSeriesOf(chart);
  const card = node.closest('[data-chart-card]');
  const kpiEl = card ? card.querySelector('[data-breadth-kpi]') : null;
  const refEl = card ? card.querySelector('[data-breadth-ref]') : null;

  // 横轴日期：取可见序列日期并集；若未走日期框区间（months 传入）再按近 N 个月裁剪
  let cats = [];
  const seen = new Set();
  const fg = (chart.fear_greed && typeof chart.fear_greed === 'object') ? chart.fear_greed : null;
  const fgData = fg && Array.isArray(fg.data) ? fg.data : [];
  const fgMoods = fg && Array.isArray(fg.moods) && fg.moods.length ? fg.moods : BREADTH_MOODS;
  visible.forEach(s=>(s.data || []).forEach(p=>{
    if(Array.isArray(p) && p[0] != null){
      const d = String(p[0]);
      if(!seen.has(d)){ seen.add(d); cats.push(d); }
    }
  }));
  // 图1 叠加恐贪指数：其日期并入横轴（与新高/指数按日期并集对齐，缺值不插值）
  fgData.forEach(p=>{
    if(Array.isArray(p) && p[0] != null){
      const d = String(p[0]);
      if(!seen.has(d)){ seen.add(d); cats.push(d); }
    }
  });
  // 指数日线日期并入横轴：图1 上证指数直接取指数日线，可比新高/恐贪覆盖更长区间
  (chart.index_data || []).forEach(p=>{
    if(Array.isArray(p) && p[0] != null){
      const d = String(p[0]);
      if(!seen.has(d)){ seen.add(d); cats.push(d); }
    }
  });
  cats.sort();
  if(months && months < 999 && cats.length){
    const end = new Date(cats[cats.length - 1] || State.LAST);
    if(!isNaN(end.getTime())){
      const st = new Date(end); st.setMonth(st.getMonth() - months);
      const lo = st.toISOString().slice(0, 10);
      cats = cats.filter(d=>d >= lo);
    }
  }
  if(!cats.length){
    const old = (typeof echarts !== 'undefined') ? echarts.getInstanceByDom(node) : null;
    if(old) old.dispose();
    node.innerHTML = '<div class="hint" style="height:100%;display:flex;align-items:center;justify-content:center;font-size:12px">该区间暂无数据，请调整日期范围</div>';
    if(kpiEl) kpiEl.innerHTML = '<span class="bk-date">所选区间暂无数据</span>';
    if(refEl) refEl.innerHTML = '';
    return null;
  }
  const catSet = new Set(cats);
  const idxMap = new Map();
  (chart.index_data || []).forEach(p=>{ if(Array.isArray(p) && p[0] != null) idxMap.set(String(p[0]), p[1]); });
  const idxVals = cats.map(d=>idxMap.has(d) ? idxMap.get(d) : null);

  const seriesData = {};
  const statsMap = {};
  visible.forEach((s, si)=>{
    const m = new Map();
    (s.data || []).forEach(p=>{
      if(Array.isArray(p) && p[0] != null && catSet.has(String(p[0]))) m.set(String(p[0]), p[1]);
    });
    seriesData[si] = m;
    if(chart.pct_lines) statsMap[si] = breadthRangeStats(cats.map(d=>m.has(d) ? m.get(d) : null));
  });
  const auxMap = {};
  ((chart.series || []).filter(s=>s && s.aux)).forEach(s=>{
    const m = new Map();
    (s.data || []).forEach(p=>{ if(Array.isArray(p) && p[0] != null) m.set(String(p[0]), p[1]); });
    auxMap[s.key || s.name] = m;
  });
  const hasFg = !!(fg && fgData.length);
  const fgMap = new Map();
  if(hasFg) fgData.forEach(p=>{ if(Array.isArray(p) && p[0] != null) fgMap.set(String(p[0]), p[1]); });
  const fgVals = hasFg ? cats.map(d=>fgMap.has(d) ? fgMap.get(d) : null) : [];
  const fgInfo = hasFg ? {vals:fgVals, moods:fgMoods} : null;

  if(kpiEl){
    kpiEl.innerHTML = breadthKpiHtml(chart, cats, visible, idxVals, seriesData, statsMap, auxMap, fgInfo);
    kpiEl.style.display = '';
  }
  if(refEl){
    refEl.innerHTML = breadthRefHtml(chart, visible, statsMap);
    refEl.style.display = chart.pct_lines ? '' : 'none';
  }

  const ins = initChart(node);
  const axisStyle = {fontSize:9.5, color:'#9fb3d1'};
  const gridLine = {color:'#223852'};
  const isBar = !!chart.bar;
  const thresholdSeries = (chart.mark_lines || []).map((l, i)=>({
    id:'brthr_' + i, name:'__brthr_' + i, type:'line', xAxisIndex:1, yAxisIndex:1,
    data:cats.map(()=> (breadthNum(l.y) || 0) * 1.08), showSymbol:false, silent:true,
    animation:false, lineStyle:{opacity:0}, itemStyle:{opacity:0},
    emphasis:{disabled:true}, tooltip:{show:false}, legendHoverLink:false, z:-5,
  }));

  const indSeries = visible.map((s, si)=>{
    const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
    const vals = cats.map(d=> seriesData[si].has(d) ? seriesData[si].get(d) : null);
    let out;
    if(isBar){
      out = {id:'brm_' + (s.key || si), name:s.name, type:'bar', xAxisIndex:1, yAxisIndex:1,
        data:vals, barMaxWidth:7, barGap:'25%', itemStyle:{color, opacity:.92}, z:3};
    }else{
      out = {id:'brm_' + (s.key || si), name:s.name, type:'line', xAxisIndex:1, yAxisIndex:1,
        data:vals, smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
        lineStyle:{width:1.9, color}, itemStyle:{color}, z:3};
      if(s.area){
        out.lineStyle = {width:2, color};
        out.areaStyle = {color:new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          {offset:0, color:'rgba(255,91,82,.30)'}, {offset:1, color:'rgba(255,91,82,.02)'}])};
      }
    }
    const mlData = [];
    if(si === 0 && (chart.mark_lines || []).length){
      chart.mark_lines.forEach(l=>{
        mlData.push({
          yAxis:l.y,
          lineStyle:{color:l.color || '#ff9f43', type:'dashed', width:1.4, opacity:.92},
          label:{show:true, formatter:l.label || '', position:'insideEndTop',
            color:l.color || '#ff9f43', fontSize:10,
            backgroundColor:'rgba(13,29,51,.78)', padding:[2, 5], borderRadius:3},
        });
      });
    }
    if(chart.pct_lines && statsMap[si]){
      const st = statsMap[si];
      if(st.p90 != null){
        mlData.push({yAxis:st.p90,
          lineStyle:{color, type:[7, 3], width:1.7, opacity:1,
            shadowBlur:4, shadowColor:'rgba(0,0,0,.45)'}, label:{show:false}});
      }
      if(st.p50 != null){
        mlData.push({yAxis:st.p50,
          lineStyle:{color, type:[2.5, 2.5], width:1.6, opacity:.95,
            shadowBlur:3, shadowColor:'rgba(0,0,0,.35)'}, label:{show:false}});
      }
    }
    if(mlData.length){
      out.markLine = {silent:true, symbol:'none', animation:false, data:mlData};
    }
    return out;
  });

  const indexSeries = [{
    id:'brm_idx', name:chart.index_name || '上证指数', type:'line',
    xAxisIndex:0, yAxisIndex:0, data:idxVals,
    smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
    lineStyle:{width:1.8, color:BREADTH_INDEX_COLOR}, itemStyle:{color:BREADTH_INDEX_COLOR},
    areaStyle:{color:new echarts.graphic.LinearGradient(0, 0, 0, 1, [
      {offset:0, color:'rgba(255,224,102,.14)'}, {offset:1, color:'rgba(255,224,102,.01)'}])},
    z:3,
  }];
  // 图1 上图右侧叠加恐贪指数（0–100 固定刻度、从 0 开始）+ 情绪五档背景色带 + 30/70 分界 + 50 中立线
  const fgSeries = hasFg ? [{
    id:'brm_fg', name:'恐贪指数', type:'line', xAxisIndex:0, yAxisIndex:2, data:fgVals,
    smooth:true, showSymbol:false, symbolSize:5, connectNulls:true,
    lineStyle:{width:2, color:BREADTH_FG_COLOR}, itemStyle:{color:BREADTH_FG_COLOR},
    markArea:{silent:true, animation:false,
      data:fgMoods.map(m=>[{yAxis:m.lo, itemStyle:{color:m.band}}, {yAxis:m.hi}])},
    markLine:{silent:true, symbol:'none', animation:false, data:[
      {yAxis:30, lineStyle:{color:'#f4c430', type:'dashed', width:1.2, opacity:.75}, label:{show:false}},
      {yAxis:70, lineStyle:{color:'#f97316', type:'dashed', width:1.2, opacity:.75}, label:{show:false}},
      {yAxis:50, lineStyle:{color:'#93a9c6', type:'dotted', width:1.1, opacity:.6}, label:{show:false}},
    ]},
    z:4,
  }] : [];

  const unit = chart.unit || '家';
  const dp = chart.dp;
  const idxUnit = chart.index_unit || '点';
  const fmtUnitVal = v=>{
    const n = breadthNum(v);
    if(n == null) return '—';
    if(unit === '%') return n.toFixed(dp == null ? 2 : dp) + ' %';
    if(dp === 0 || (dp == null && Number.isInteger(n))) return Math.round(n).toLocaleString('zh-CN') + ' ' + unit;
    return n.toFixed(dp == null ? 2 : dp) + ' ' + unit;
  };
  const ttFormatter = params =>{
    const arr = Array.isArray(params) ? params : (params ? [params] : []);
    const p0 = arr.find(p=>p && p.axisValue != null) || arr[0] || {};
    let i = cats.indexOf(String(p0.axisValue));
    if(i < 0) i = (p0.dataIndex != null ? p0.dataIndex : 0);
    const dt = cats[i];
    let html = `<div style="font-weight:650;margin-bottom:4px">${esc(dt)}</div>`;
    html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center">`
      + `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${BREADTH_INDEX_COLOR};display:inline-block"></i>${esc(chart.index_name || '上证指数')}</span>`
      + `<b style="margin-left:auto;color:#fff">${breadthIndexText(idxVals[i])} ${idxUnit}</b></div>`;
    if(hasFg){
      const fv = fgVals[i];
      const mood = breadthMoodOf(fv, fgMoods);
      html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center;margin-top:3px">`
        + `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${BREADTH_FG_COLOR};display:inline-block"></i>恐贪指数</span>`
        + `<b style="margin-left:auto;color:#fff">${fv == null ? '—' : Number(fv).toFixed(2) + (mood ? ' · ' + mood.label : '')}</b></div>`;
    }
    html += `<div style="margin-top:5px;border-top:1px solid rgba(155,176,204,.18);padding-top:2px"></div>`;
    visible.forEach((s, si)=>{
      const color = s.color || BREADTH_COLORS[si % BREADTH_COLORS.length];
      const val = seriesData[si].has(dt) ? seriesData[si].get(dt) : null;
      html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center;margin-top:3px">`
        + `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${color};display:inline-block"></i>${esc(s.name)}</span>`
        + `<b style="margin-left:auto;color:#fff">${fmtUnitVal(val)}</b></div>`;
    });
    if(chart.id === 'breadth_hs300_dd50'){
      const cnt = auxMap['dd50_count'] ? auxMap['dd50_count'].get(dt) : null;
      const valid = auxMap['valid_count'] ? auxMap['valid_count'].get(dt) : null;
      if(breadthNum(cnt) != null || breadthNum(valid) != null){
        html += `<div style="display:flex;justify-content:space-between;gap:22px;align-items:center;margin-top:3px;color:#9fb3d1">`
          + `<span>回撤超50%只数 / 有效样本</span><b style="margin-left:auto;color:#dfe9f7;font-weight:500">${breadthIntText(cnt)} / ${breadthIntText(valid)} 只</b></div>`;
      }
    }
    return html;
  };

  const pad = breadthPadAxis(true);
  ins.setOption({
    animation:false,
    backgroundColor:'transparent',
    textStyle:{color:'#e8f0fb'},
    grid:[
      {left:64, right:hasFg ? 56 : 28, top:44, height:'32%'},
      {left:64, right:hasFg ? 56 : 28, top:'55%', bottom:88},
    ],
    axisPointer:{link:[{xAxisIndex:'all'}], lineStyle:{color:'#4a6b96', width:1}},
    legend:{
      top:4, left:'center', type:'scroll', itemWidth:15, itemHeight:8, itemGap:16,
      textStyle:{fontSize:10.5, color:'#a8bad4'},
      data:visible.map(s=>s.name).concat(hasFg ? ['恐贪指数'] : []),
    },
    tooltip:{
      trigger:'axis', axisPointer:{type:'cross', crossStyle:{color:'#4a6b96'}},
      confine:true, transitionDuration:0,
      backgroundColor:'#0d1d33', borderColor:'#2b4467', borderWidth:1,
      textStyle:{color:'#eaf1fb', fontSize:11},
      extraCssText:'box-shadow:0 8px 24px rgba(0,0,0,.45);border-radius:6px;',
      formatter:ttFormatter,
    },
    xAxis:[
      {type:'category', gridIndex:0, data:cats, boundaryGap:isBar,
       axisLabel:{show:false}, axisTick:{show:false}, axisLine:{lineStyle:{color:'#2b4467'}},
       splitLine:{show:true, lineStyle:{color:gridLine, type:'dashed'}}},
      {type:'category', gridIndex:1, data:cats, boundaryGap:isBar,
       axisTick:{show:false}, axisLine:{lineStyle:{color:'#2b4467'}},
       splitLine:{show:true, lineStyle:{color:gridLine, type:'dashed'}},
       axisLabel:{fontSize:10, color:'#9fb3d1', hideOverlap:true, margin:12,
         formatter:v=>String(v).slice(5)}},
    ],
    yAxis:[
      {type:'value', gridIndex:0, position:'left', name:(chart.index_name || '上证指数') + ' (点)',
       scale:true, min:pad.min,
       nameTextStyle:{...axisStyle},
       axisLabel:{...axisStyle, formatter:v=>Number(v).toLocaleString('zh-CN', {maximumFractionDigits:2})},
       axisLine:{show:false}, axisTick:{show:false},
       splitLine:{show:true, lineStyle:{color:gridLine}}},
      {type:'value', gridIndex:1, position:'left',
       name: (unit === '%' ? (chart.id === 'breadth_hs300_dd50' ? '回撤超50%占比 (%)' : '均线上方占比 (%)')
                           : (chart.id === 'breadth_ma_cnt' ? '均线上方家数 (家)' : '新高/新低家数 (家)')),
       scale:true, min:isBar ? 0 : pad.min,
       nameTextStyle:{...axisStyle},
       axisLabel:{...axisStyle, formatter:v=>Number(v).toLocaleString('zh-CN', {maximumFractionDigits:unit === '%' ? 2 : 0})},
       axisLine:{show:false}, axisTick:{show:false},
       splitLine:{show:true, lineStyle:{color:gridLine}}},
      ...(hasFg ? [{
        type:'value', gridIndex:0, position:'right', name:'恐贪指数 (0–100)',
        min: breadthNum(fg.min) == null ? 0 : fg.min,
        max: breadthNum(fg.max) == null ? 100 : fg.max,
        interval:20,
        nameTextStyle:{...axisStyle, color:BREADTH_FG_COLOR},
        axisLabel:{...axisStyle, color:BREADTH_FG_COLOR, formatter:v=>Number(v).toFixed(0)},
        axisLine:{show:false}, axisTick:{show:false}, splitLine:{show:false},
      }] : []),
    ],
    dataZoom:[
      {type:'inside', xAxisIndex:[0, 1], start:0, end:100, zoomOnMouseWheel:true, moveOnMouseMove:true},
      {type:'slider', xAxisIndex:[0, 1], start:0, end:100, height:18, bottom:10,
       brushSelect:false, showDetail:true, handleSize:'110%',
       backgroundColor:'#10243d', fillerColor:'rgba(91,155,255,.18)', borderColor:'#2b4467',
       textStyle:{color:'#9fb3d1', fontSize:9.5},
       dataBackground:{lineStyle:{color:'#3a5a82', opacity:.5}, areaStyle:{color:'rgba(91,155,255,.12)'}}},
    ],
    series:[...indSeries, ...thresholdSeries, ...indexSeries, ...fgSeries],
  }, {notMerge:true});

  ins.__breadthState = {cats, idxVals, chartId:chart.id};
  if(!ins.__breadthBound){
    ins.__breadthBound = true;
    const rawResize = ins.resize.bind(ins);
    ins.resize = (...args)=>{
      rawResize(...args);
      drawBreadthOverlay(ins);
    };
    ins.on('dataZoom', ()=>{
      if(ins.__breadthRaf) cancelAnimationFrame(ins.__breadthRaf);
      ins.__breadthRaf = requestAnimationFrame(()=>{
        ins.__breadthRaf = 0;
        drawBreadthOverlay(ins);
      });
    });
  }
  drawBreadthOverlay(ins);
  return ins;
}
