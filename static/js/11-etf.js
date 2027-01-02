/* ===== 11-etf.js · ETF 明细交互（按天 / 单 ETF / 总份额） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---- ETF 明细交互（按天 / 单 ETF / 总份额） ---- */
// 宽基 Top5 每图独立保存明细状态，避免六组图之间串页/串标的
const ETF_RANK_PAGE_SIZE = 10;
const etfBroadRankStateOf = chartId => {
  if(!State.etfBroadRankStates.has(chartId)){
    State.etfBroadRankStates.set(chartId,{code:'',page:1,start:'',end:'',seq:0});
  }
  return State.etfBroadRankStates.get(chartId);
};
function etfCloseBroadRankDetail(chartId){
  const st=etfBroadRankStateOf(chartId);
  st.seq++; st.code=''; st.page=1;
  const panel=$(`[data-detail-for="${chartId}"]`);
  if(panel){ panel.hidden=true; panel.innerHTML=''; }
}
function etfCloseOtherBroadRankDetails(chartId){
  document.querySelectorAll('[data-detail-for]').forEach(panel=>{
    const id=panel.dataset.detailFor;
    if(id && id!==chartId && id.endsWith('_top5') && !panel.hidden) etfCloseBroadRankDetail(id);
  });
}

async function etfLoadDailyDetail(){
  const seq = ++State.etfDailySeq;
  let tableBox = byId('etfDailyTable'), totalBox = byId('etfDailyTotal');
  if(!tableBox||!totalBox) return;
  const p = ETF_RANGE();
  const qs = new URLSearchParams({months:String(p.months||12)});
  if(p.start) qs.set('start',p.start); if(p.end) qs.set('end',p.end);
  try{
    const res = await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq !== State.etfDailySeq) return;  // 已有更新的加载请求，丢弃本次结果
    // DOM 可能在 await 期间被重建，重新取当前文档中的节点
    totalBox = byId('etfDailyTotal') || totalBox;
    tableBox = byId('etfDailyTable') || tableBox;
    const t=res.total||{share:0,cap:0,net:0,days:0};
    totalBox.innerHTML=`
      <div class="etf-daily-total-card"><span>区间合计申赎净流入</span><b class="${t.net>=0?'up':'down'}">${t.net>=0?'+':''}${fmtNum(t.net)} <small>亿元</small></b></div>
      <div class="etf-daily-total-card"><span>区间合计流通份额变化</span><b class="${t.share>=0?'up':'down'}">${t.share>=0?'+':''}${fmtNum(t.share)} <small>亿份</small></b></div>
      <div class="etf-daily-total-card"><span>统计范围</span><b class="neutral">${t.days} 个交易日 · ${esc(res.range||'')}</b></div>`;
    const rows=res.rows||[];
    tableBox.innerHTML=`<table><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>流通份额变化(亿份)</th><th>ETF数</th><th style="width:72px">当日明细</th></tr></thead>
      <tbody>${rows.map(r=>`<tr class="etf-day-row" data-date="${esc(r.date)}">
        <td>${esc(r.date)}</td><td class="num"><span class="${(r.net||0)>=0?'up':'down'}">${r.net==null?'—':((r.net>=0?'+':'')+fmtNum(r.net))}</span></td>
        <td class="num"><span class="${(r.share||0)>=0?'up':'down'}">${r.share>=0?'+':''}${fmtNum(r.share)}</span></td><td class="num">${r.count}</td>
        <td><button type="button" class="btn btn-sm etf-day-toggle" data-date="${esc(r.date)}">展开</button></td></tr>
        <tr class="etf-day-detail-row" data-detail-date="${esc(r.date)}" hidden><td colspan="5"></td></tr>`).join('')}</tbody></table>`;
    tableBox.querySelectorAll('.etf-day-toggle').forEach(b=>b.addEventListener('click',()=>etfToggleDayDetail(b.dataset.date)));
  }catch(e){ tableBox.innerHTML=`<div class="hint">按天明细加载失败：${esc(e.message||e)}</div>`; }
}
async function etfToggleDayDetail(date){
  const row=$(`.etf-day-row[data-date="${date}"]`), detail=$(`.etf-day-detail-row[data-detail-date="${date}"]`);
  if(!row||!detail) return;
  const btn=row.querySelector('.etf-day-toggle');
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  detail.hidden=false; btn.textContent='收起';
  const cell=detail.querySelector('td'); cell.innerHTML='<div class="hint">加载当日明细…</div>';
  try{
    const p=ETF_RANGE(), qs=new URLSearchParams({months:String(p.months||12),date});
    if(p.start)qs.set('start',p.start); if(p.end)qs.set('end',p.end);
    const res=await api('/api/dashboard/etf-daily?'+qs.toString());
    const rows=res.rows||[];
    cell.innerHTML=`<div class="etf-day-detail-title">${esc(date)} 当日各 ETF 明细（按申赎净流入降序，共 ${rows.length} 只）· 申赎净流入=份额变化×当日净值，剔除市值波动与份额折算</div>
      <table class="etf-day-detail-table"><thead><tr><th>ETF 名称</th><th>代码</th><th>申赎净流入(亿元)</th><th>份额变化(亿份)</th><th>变化率</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.code)}</td>
        <td class="num"><span class="${(r.net||0)>=0?'up':'down'}">${r.net==null?'折算日':((r.net>=0?'+':'')+fmtNum(r.net))}</span></td>
        <td class="num"><span class="${(r.share||0)>=0?'up':'down'}">${r.share>=0?'+':''}${fmtNum(r.share)}</span></td>
        <td class="num">${r.share_rate==null?'—':fmtNum(r.share_rate)+'%'}</td></tr>`).join('')}</tbody></table>`;
  }catch(e){ cell.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)}</div>`; }
}
async function etfOpenRankDetail(chart, meta){
  const panel=$(`[data-detail-for="${chart.id}"]`); if(!panel) return;
  if(!panel.hidden && State.etfDetailState.code===meta.code){ panel.hidden=true; State.etfDetailState.code=''; return; }
  State.etfDetailState.code=meta.code; State.etfDetailState.page=1;
  State.etfDetailState.start=chart.detail_start||''; State.etfDetailState.end=chart.detail_end||'';
  panel.hidden=false; panel.innerHTML='<div class="hint">加载每日明细…</div>';
  await etfRenderRankPage(panel, chart, meta);
}
async function etfRenderRankPage(panel, chart, meta){
  const qs=new URLSearchParams({code:meta.code,page:String(State.etfDetailState.page),page_size:'100',order:'desc'});
  if(State.etfDetailState.start)qs.set('start',State.etfDetailState.start); if(State.etfDetailState.end)qs.set('end',State.etfDetailState.end);
  try{
    const res=await api('/api/data/etf?'+qs.toString());
    if(State.etfDetailState.code!==meta.code) return;
    const rows=res.rows||[];
    const netCell=v=>v==null?'<span class="muted-inline">折算日</span>':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${fmtNum(v)} <small>亿元</small></span>`;
    panel.innerHTML=`<div class="etf-day-detail-title">${esc(meta.name)}（${esc(meta.code)}）· 每日申赎明细（共 ${fmtNum(res.total)} 条，第 ${res.page} 页）</div>
      <table class="etf-day-detail-table"><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>份额(亿份)</th><th>份额变化(亿份)</th><th>变化率(%)</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r['交易日期'])}</td><td class="num">${netCell(r['净流入(亿元)'])}</td>
        <td class="num">${fmtNum(r['份额(亿份)'])}</td><td class="num">${signed(r['份额变化(亿份)'],'亿份')}</td>
        <td class="num">${r['份额变化率(%)']==null?'—':fmtNum(r['份额变化率(%)'])+'%'}</td></tr>`).join('')}</tbody></table>
      <div class="pager" style="margin-top:8px">${res.page>1?`<button class="btn btn-sm" data-act="etf-rank-prev">上一页</button>`:''}<span class="hint"> 第 ${res.page}/${res.pages} 页 </span>${res.page<res.pages?`<button class="btn btn-sm" data-act="etf-rank-next">下一页</button>`:''}</div>`;
    panel.querySelector('[data-act="etf-rank-prev"]')?.addEventListener('click',()=>{State.etfDetailState.page--;etfRenderRankPage(panel,chart,meta);});
    panel.querySelector('[data-act="etf-rank-next"]')?.addEventListener('click',()=>{State.etfDetailState.page++;etfRenderRankPage(panel,chart,meta);});
  }catch(e){ panel.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)}</div>`; }
}
async function etfOpenBroadRankDetail(chart, meta){
  const panel=$(`[data-detail-for="${chart.id}"]`); if(!panel||!meta?.code) return;
  const st=etfBroadRankStateOf(chart.id);
  // 同一根柱子再次点击即收起；不同柱子/不同宽基图则替换当前明细
  if(!panel.hidden && st.code===meta.code){ etfCloseBroadRankDetail(chart.id); return; }
  etfCloseOtherBroadRankDetails(chart.id);
  st.code=meta.code; st.page=1; st.start=chart.detail_start||''; st.end=chart.detail_end||''; st.seq++;
  panel.hidden=false; panel.innerHTML='<div class="hint">加载每日明细…</div>';
  await etfRenderBroadRankPage(panel, chart, meta);
}
async function etfRenderBroadRankPage(panel, chart, meta){
  const st=etfBroadRankStateOf(chart.id);
  const seq=++st.seq;
  const qs=new URLSearchParams({code:meta.code,page:String(st.page),page_size:String(ETF_RANK_PAGE_SIZE),order:'desc'});
  if(st.start) qs.set('start',st.start); if(st.end) qs.set('end',st.end);
  const bindClose=()=>panel.querySelector('[data-act="etf-rank-close"]')?.addEventListener('click',()=>etfCloseBroadRankDetail(chart.id));
  try{
    const res=await api('/api/data/etf?'+qs.toString());
    if(seq!==st.seq || panel.hidden || st.code!==meta.code) return;
    const rows=res.rows||[];
    const netCell=v=>v==null?'<span class="muted-inline">折算日</span>':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${fmtNum(v)} <small>亿元</small></span>`;
    panel.innerHTML=`<div class="etf-rank-detail-head">
        <div class="etf-day-detail-title">${esc(meta.name)}（${esc(meta.code)}）· 每日申赎明细（共 ${fmtNum(res.total)} 条，第 ${res.page}/${res.pages} 页 · 每页 ${ETF_RANK_PAGE_SIZE} 行）</div>
        <button type="button" class="btn btn-sm etf-rank-close" data-act="etf-rank-close" title="收起每日明细">收起</button>
      </div>
      <div class="etf-rank-detail-scroll"><table class="etf-day-detail-table"><thead><tr><th>交易日期</th><th>申赎净流入(亿元)</th><th>份额(亿份)</th><th>份额变化(亿份)</th><th>变化率(%)</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r['交易日期'])}</td><td class="num">${netCell(r['净流入(亿元)'])}</td>
        <td class="num">${fmtNum(r['份额(亿份)'])}</td><td class="num">${signed(r['份额变化(亿份)'],'亿份')}</td>
        <td class="num">${r['份额变化率(%)']==null?'—':fmtNum(r['份额变化率(%)'])+'%'}</td></tr>`).join('')}</tbody></table></div>
      <div class="pager etf-rank-pager">${res.page>1?`<button class="btn btn-sm" data-act="etf-rank-prev">上一页</button>`:''}<span class="hint"> 第 ${res.page}/${res.pages} 页 · 每页 ${ETF_RANK_PAGE_SIZE} 行 </span>${res.page<res.pages?`<button class="btn btn-sm" data-act="etf-rank-next">下一页</button>`:''}</div>`;
    bindClose();
    panel.querySelector('[data-act="etf-rank-prev"]')?.addEventListener('click',()=>{st.page=Math.max(1,(res.page||st.page)-1);etfRenderBroadRankPage(panel,chart,meta);});
    panel.querySelector('[data-act="etf-rank-next"]')?.addEventListener('click',()=>{st.page=Math.min(res.pages||st.page+1,(res.page||st.page)+1);etfRenderBroadRankPage(panel,chart,meta);});
  }catch(e){
    if(seq!==st.seq||panel.hidden) return;
    panel.innerHTML=`<div class="etf-rank-detail-head"><div class="hint">加载失败：${esc(e.message||e)}</div><button type="button" class="btn btn-sm etf-rank-close" data-act="etf-rank-close">收起</button></div>`;
    bindClose();
  }
}
function etfRenderSharesBlock(totalBox, tableBox, res, rangeParams){
  const t=res.total||{shares:0,days:0};
  const calcMode = !!State.ETF_CALC_TABLES.shares.calcMode;
  const asc=[...(res.rows||[])].sort((a,b)=>String(a.date).localeCompare(String(b.date)));
  let running=0;
  asc.forEach(r=>{
    // 后端已在全量历史上算好累计值；无 cum_share 的旧接口回退为窗口内累加
    if(r.cum_share==null){ running+=(r.change||0); r._cum=Number(running.toFixed(4)); }
    else { running=Number(r.cum_share)||0; r._cum=running; }
  });
  const cum=Number(running.toFixed(4));
  const cards=[`<div class="etf-daily-total-card"><span>最新交易日总份额</span><b class="neutral">${fmtNum(t.shares)} <small>亿份</small></b></div>`];
  if(calcMode){
    cards.push(`<div class="etf-daily-total-card"><span>最新交易日总规模</span><b class="neutral">${fmtNum(t.cap)} <small>亿元</small></b></div>`);
  }
  cards.push(`<div class="etf-daily-total-card"><span>区间累计份额变化</span><b class="${cum>=0?'up':'down'}">${cum>=0?'+':''}${fmtNum(cum)} <small>亿份</small></b></div>`);
  if(calcMode){
    const cumNet=Number(t.cum_net||0);
    cards.push(`<div class="etf-daily-total-card"><span>区间累计申赎净流入</span><b class="${cumNet>=0?'up':'down'}">${cumNet>=0?'+':''}${fmtNum(cumNet)} <small>亿元</small></b></div>`);
  }
  cards.push(`<div class="etf-daily-total-card"><span>统计交易日数</span><b class="neutral">${t.days} 个交易日 · ${esc(res.range||'')}</b></div>`);
  totalBox.innerHTML=cards.join('');
  const desc=[...asc].reverse();
  Object.assign(State.ETF_CALC_TABLES.shares,{rows:desc,page:1,total:desc.length,rangeParams});
  // 看板卡片自带 #etfSharesTable 容器，必须直接写它：renderEtfCalcTable('shares')
  // 只找数据处理页的 [data-etfcalc-shares-body]，在看板上找不到容器会静默 return，
  // 表格就永远停在「加载中…」（表现为「加载失败 / 无数据」）。
  if(tableBox){
    tableBox.innerHTML = etfSharesTableHtml(desc, calcMode);
    tableBox.querySelectorAll('.etf-shares-toggle').forEach(b=>b.addEventListener(
      'click',()=>etfToggleSharesDayDetail(b.dataset.date, tableBox, rangeParams)));
  }
  return {asc,cum};
}
async function etfLoadSharesDetail(){
  const seq = ++State.etfSharesSeq;
  let tableBox=byId('etfSharesTable'), totalBox=byId('etfSharesTotal');
  if(!tableBox||!totalBox) return;
  const p=ETF_RANGE(); const rangeParams={months:p.months||12};
  if(p.start)rangeParams.start=p.start; if(p.end)rangeParams.end=p.end;
  try{
    const qs=new URLSearchParams({...rangeParams,view:'total'});
    const res=await apiRetry('/api/dashboard/etf-daily?'+qs.toString());
    if(seq !== State.etfSharesSeq) return;  // 已有更新的加载请求，丢弃本次结果
    // DOM 可能在 await 期间被重建，重新取当前文档中的节点
    totalBox = byId('etfSharesTotal') || totalBox;
    tableBox = byId('etfSharesTable') || tableBox;
    State.ETF_CALC_TABLES.shares.calcMode = false;  // 看板汇金卡片保持原列，不带入数据处理页新增字段
    const {asc}=etfRenderSharesBlock(totalBox,tableBox,res,rangeParams);
    const box=byId('etfSharesCumChart');
    if(box){
      const ins=initChart(box);
      ins.setOption({animation:false,color:CLR,
        grid:{left:62,right:44,top:30,bottom:70},
        legend:{top:2,type:'scroll',textStyle:{fontSize:9}},tooltip:{trigger:'axis',axisPointer:{type:'shadow'},confine:true},
        xAxis:{type:'category',data:asc.map(r=>r.date),axisLabel:{fontSize:9,hideOverlap:true,rotate:30,margin:12}},
        yAxis:[{type:'value',name:'总份额 (亿份)',position:'left',axisLabel:{fontSize:9},nameTextStyle:{fontSize:9},splitLine:{show:true,lineStyle:{color:'#e6eaf0'}}},
               {type:'value',name:'累计变化 (亿份)',position:'right',axisLabel:{fontSize:9},nameTextStyle:{fontSize:9},splitLine:{show:false}}],
        series:[{name:'汇金总份额',type:'bar',data:asc.map(r=>r.shares),yAxisIndex:0,itemStyle:{color:CLR[0]}},
                {name:'累计份额变化',type:'line',data:asc.map(r=>r._cum),yAxisIndex:1,smooth:true,showSymbol:false,lineStyle:{width:2,color:CLR[1]},itemStyle:{color:CLR[1]}}],
      },{notMerge:true});
      ins.off('click');
      ins.on('click',pp=>{
        if(pp.componentType!=='series'||pp.seriesType!=='bar'||pp.dataIndex==null) return;
        const date=asc[pp.dataIndex]?.date; if(!date) return;
        const st=State.ETF_CALC_TABLES.shares, idx=st.rows.findIndex(r=>r.date===date);
        if(idx>=0){ st.page=Math.floor(idx/st.size)+1; renderEtfCalcTable('shares'); }
        etfToggleSharesDayDetail(date,tableBox,rangeParams);
        const row=tableBox.querySelector(`.etf-shares-row[data-date="${date}"]`);
        if(row) row.scrollIntoView({behavior:'smooth',block:'center'});
      });
    }
  }catch(e){ tableBox.innerHTML=`<div class="hint">总份额明细加载失败：${esc(e.message||e)}</div>`; }
}
async function etfToggleSharesDayDetail(date, tableBox, rangeParams){
  const row=tableBox.querySelector(`.etf-shares-row[data-date="${date}"]`), detail=tableBox.querySelector(`.etf-shares-detail-row[data-detail-date="${date}"]`);
  if(!row||!detail) return;
  const btn=row.querySelector('.etf-shares-toggle');
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  detail.hidden=false; btn.textContent='收起';
  const calcMode = !!State.ETF_CALC_TABLES.shares.calcMode;
  const cell=detail.querySelector('td'); cell.innerHTML='<div class="hint">加载当日明细…</div>';
  try{
    const qs=new URLSearchParams({...(rangeParams||{}),view:'total',dim:'huijin',date});
    ['start','end'].forEach(k=>{if(!qs.get(k))qs.delete(k);});
    const res=await api('/api/dashboard/etf-daily?'+qs.toString());
    const rows=res.rows||[];
    const extra = calcMode
      ? ` · 总规模 ${fmtNum(res.total_cap||0)} 亿元 · 当日净流入 ${signed(res.total_net||0,'亿元')}`
      : '';
    const head = calcMode
      ? ['ETF 名称','代码','份额(亿份)','规模(亿元)','占比','较上日变化(亿份)','申赎净流入(亿元)']
      : ['ETF 名称','代码','份额(亿份)','占比','较上日变化(亿份)'];
    const body = rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.code)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td>${
      calcMode?`<td class="num">${fmtNum(r.cap)}</td>`:''
    }<td class="num">${fmtNum(r.pct)}%</td><td class="num"><span class="${(r.change||0)>=0?'up':'down'}">${r.change==null?'—':((r.change>=0?'+':'')+fmtNum(r.change))}</span></td>${
      calcMode?`<td class="num">${r.net==null?'<span class="muted-inline">折算日</span>':signed(r.net,'')}</td>`:''
    }</tr>`).join('');
    cell.innerHTML=`<div class="etf-day-detail-title">${esc(date)} 当日各 ETF 份额明细（按份额降序，共 ${rows.length} 只 · 合计 ${fmtNum(res.total_shares||0)} 亿份${extra}）· 占比=该 ETF 份额 / 汇金总份额</div>
      <table class="etf-day-detail-table"><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>`;
  }catch(e){ cell.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)}</div>`; }
}
function etfCloseCalcDayDetails(tableBox, kind, exceptDate){
  const c = ETF_CALC_DETAIL_CFG[kind];
  tableBox.querySelectorAll('.'+c.detail).forEach(d=>{
    const dDate = d.dataset.calcDetailDate;
    if(dDate===exceptDate || d.hidden) return;
    d.hidden = true;
    const row = tableBox.querySelector(`.${c.row}[data-date="${dDate}"]`);
    const btn = row?.querySelector('.'+c.toggle);
    if(btn) btn.textContent = '展开';
  });
}
async function etfToggleCalcDayDetail(date, tableBox, rangeParams, kind){
  const c = ETF_CALC_DETAIL_CFG[kind];
  const row=tableBox.querySelector(`.${c.row}[data-date="${date}"]`);
  const detail=tableBox.querySelector(`.${c.detail}[data-calc-detail-date="${date}"]`);
  if(!row||!detail) return;
  const btn=row.querySelector('.'+c.toggle);
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  etfCloseCalcDayDetails(tableBox, kind, date);
  detail.hidden=false; btn.textContent='收起';
  const st=State.ETF_CALC_DETAIL[kind].get(date)||{page:1,size:10};
  State.ETF_CALC_DETAIL[kind].set(date,st);
  await etfRenderCalcDetailPage(date, tableBox, rangeParams, st, kind);
}
async function etfRenderCalcDetailPage(date, tableBox, rangeParams, st, kind){
  const c = ETF_CALC_DETAIL_CFG[kind];
  const detail=tableBox.querySelector(`.${c.detail}[data-calc-detail-date="${date}"]`);
  if(!detail) return;
  const cell=detail.querySelector('td'); cell.innerHTML='<div class="hint">加载当日明细…</div>';
  try{
    const qs=new URLSearchParams({...(rangeParams||{}),view:'total',dim:c.dim,date,
                                  page:String(st.page||1),page_size:String(st.size||10)});
    ['start','end'].forEach(k=>{if(!qs.get(k))qs.delete(k);});
    const res=await api('/api/dashboard/etf-daily?'+qs.toString());
    st.page=Number(res.page||st.page||1);
    const rows=res.rows||[];
    const head=['ETF 名称','代码','份额(亿份)','规模(亿元)','占比','份额变化(亿份)','申赎净流入(亿元)'];
    const body=rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.code)}</td><td class="num"><b>${fmtNum(r.shares)}</b></td><td class="num">${fmtNum(r.cap)}</td><td class="num">${fmtNum(r.pct)}%</td><td class="num">${r.change==null?'—':signed(r.change,'')}</td><td class="num">${r.net==null?'<span class="muted-inline">折算日</span>':signed(r.net,'')}</td></tr>`).join('');
    cell.innerHTML=`<div class="etf-rank-detail-head"><div class="hint">${esc(date)} 当日各 ETF 明细 · 共 ${res.total||rows.length} 只 · 合计份额 ${fmtNum(res.total_shares||0)} 亿份 · 合计规模 ${fmtNum(res.total_cap||0)} 亿元 · 净流入 ${signed(res.total_net||0,'亿元')} · 第 ${res.page||1}/${res.pages||1} 页</div>
        <button type="button" class="btn btn-sm ${c.close}">收起</button></div>
      <table class="etf-day-detail-table"><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>
      <div class="pager etf-rank-pager">${(res.page||1)>1?`<button type="button" class="btn btn-sm ${c.prev}">上一页</button>`:''}<span class="hint"> 每页 ${st.size} 行 </span>${(res.page||1)<(res.pages||1)?`<button type="button" class="btn btn-sm ${c.next}">下一页</button>`:''}</div>`;
    const close=()=>{ const row=tableBox.querySelector(`.${c.row}[data-date="${date}"]`); const b=row?.querySelector('.'+c.toggle); if(b)b.textContent='展开'; detail.hidden=true; };
    cell.querySelector('.'+c.close)?.addEventListener('click',close);
    cell.querySelector('.'+c.prev)?.addEventListener('click',()=>{ st.page=Math.max(1,(res.page||st.page)-1); etfRenderCalcDetailPage(date,tableBox,rangeParams,st,kind); });
    cell.querySelector('.'+c.next)?.addEventListener('click',()=>{ st.page=Math.min(res.pages||st.page+1,(res.page||st.page)+1); etfRenderCalcDetailPage(date,tableBox,rangeParams,st,kind); });
  }catch(e){ cell.innerHTML=`<div class="hint">加载失败：${esc(e.message||e)} <button type="button" class="btn btn-sm ${c.close}">收起</button></div>`;
    cell.querySelector('.'+c.close)?.addEventListener('click',()=>{ detail.hidden=true; const row=tableBox.querySelector(`.${c.row}[data-date="${date}"]`); const b=row?.querySelector('.'+c.toggle); if(b)b.textContent='展开'; });
  }
}

/* 单张看板卡片的 HTML：ETF 宽基子维度按需追加时也要复用同一套模板，
 * 因此从 renderDash 内部提为顶层函数（无闭包依赖）。 */
function dashCardHtml(c){
  // pair 图由外层 chart-row-pair 并排承载，自身不再跨整行
  const wide = !!c.wide || (!c.pair && (c.layout==='etf_overlay' || c.layout==='etf_rank' || c.layout==='valuation_stats' || c.layout==='trade_margin_split' || c.layout==='trade_market_split' || c.layout==='trade_futures_split' || c.layout==='trade_bond_yield' || c.layout==='breadth_split'));
  const tall = c.layout==='trade_margin_split' || c.layout==='trade_market_split' || c.layout==='trade_futures_split' || c.layout==='breadth_split' || c.layout==='etf_rank' || c.tall;
  // 汇金专属明细卡片只挂在汇金主图，避免其他维度重复出现汇金明细。
  // 只按 id 判断，不要求 layout=etf_overlay：叠加指数取不到数据（或用户选「无」）时
  // 主图会退化成普通双柱，但「按天明细 / 每日总份额」与叠加指数无关，仍应展示。
  const extra = c.id==='etf_huijin' ? `<div class="card extra-detail-card" data-extra="daily">
      <div class="card-header"><h3 style="font-size:12.5px">汇金维度 · 按天流通份额 / 申赎净流入明细</h3><span class="hint" style="margin-left:auto">点击某天展开当日各 ETF 明细</span></div>
      <div class="card-body"><div class="etf-daily-total" id="etfDailyTotal"></div><div class="table-wrap" id="etfDailyTable"><div class="hint">加载中…</div></div></div></div>
    <div class="card extra-detail-card" data-extra="shares">
      <div class="card-header"><h3 style="font-size:12.5px">汇金维度 · 每日总份额（含累计变化）</h3><span class="hint" style="margin-left:auto">柱子=每日份额存量，折线=累计变化，点击柱子展开当日 ETF 明细</span></div>
      <div class="card-body"><div class="chart-box" id="etfSharesCumChart" style="height:300px"></div><div class="etf-daily-total" id="etfSharesTotal"></div><div class="table-wrap" id="etfSharesTable"><div class="hint">加载中…</div></div></div></div>` : '';
  const rankDetail = c.layout==='etf_rank' ? `<div class="etf-daily-detail" data-detail-for="${esc(c.id)}" hidden></div>` : '';
  const subtitle = c.subtitle
    ? `<span class="futures-subtitle" title="${esc(c.subtitle)}">${esc(c.subtitle)}${c.fallback?' · 主力表同合约兜底':''}</span>` : '';
  const breadthKpi = c.layout==='breadth_split'
    ? `<span class="breadth-kpi" data-breadth-kpi="${esc(c.id)}"></span>` : '';
  const breadthRef = (c.layout==='breadth_split' && c.pct_lines)
    ? `<div class="breadth-pct-ref" data-breadth-ref="${esc(c.id)}"></div>` : '';
  const macroKpi = macroKpiHtml(c);
  const pctKpi = (c.id==='trade_turnover'||c.id==='trade_financing_pct') ? tradePctKpiHtml(c) : '';
  const valKpi = c.layout==='valuation_stats' ? valuationKpiHtml(c) : '';
  // 利差图顶部「最新利差」小条（按已选期限展示区间最后有效值，随重绘由 paintBondSpreadLatest 填充）
  const spreadLatest = c.id==='trade_bond_spread'
    ? `<div class="bond-spread-latest" data-bond-spread-latest></div>` : '';
  return `<div class="card ${wide?'wide-card':''}" data-chart-card="${esc(c.id)}" data-pair="${esc(c.pair||'')}"><div class="card-header" style="padding:9px 13px"><h3 style="font-size:12.5px">${esc(c.title)}</h3>${breadthKpi}${macroKpi}${pctKpi}${subtitle}${c.note?`<i class="ti ti-info-circle" style="margin-left:auto;color:#8fa6c4" title="${esc(c.note)}"></i>`:''}</div>
    <div class="card-body" style="padding:6px">${valKpi}${spreadLatest}${breadthRef}<div class="chart-box ${tall?'tall':''} ${c.layout==='etf_overlay'?'overlay':''} ${c.layout==='valuation_stats'?'val-chart':''} ${(c.layout==='trade_market_split'||c.layout==='trade_futures_split')?'tm-tall':''} ${c.layout==='breadth_split'?'breadth-tall':''}"></div>${rankDetail}</div></div>${extra}`;
}

/* 渲染单张 ETF 图（含排名图的柱子点击展开明细）。renderDash 与宽基子维度增量
 * 追加共用，避免两处各写一遍点击绑定逻辑。 */
function paintEtfChart(box, c, renderMonths){
  const card = box.querySelector(`[data-chart-card="${c.id}"]`);
  const target = card?.querySelector('.chart-box');
  if(!target) return;
  const ins = renderEtfChartNode(target, c, renderMonths);
  if(c.layout==='etf_rank' && ins){
    target.style.cursor='pointer';
    target.title = c.dim==='broad'
      ? '点击 ETF 柱子展开每日明细；再次点击柱子或点「收起」关闭'
      : '点击任意 ETF 柱子，展开该 ETF 每日明细';
    ins.off('click');
    ins.on('click', p=>{
      if(p.componentType!=='series'||p.dataIndex==null) return;
      const m=(c.rank_meta||[])[p.dataIndex]; if(!m?.code) return;
      if(c.dim==='broad') etfOpenBroadRankDetail(c,m);
      else etfOpenRankDetail(c,m);
    });
  }
  return ins;
}

/* ===== 图表按需绘制 =====
 * 宽基一屏 14 张图，全部 init+setOption 会产生 13 次长任务、合计 1454ms（实测），
 * 而用户一屏只看得到 2–3 张。这里用 IntersectionObserver 只画视口内（含 250px 预读），
 * 滚动到再画；ECharts 只在首次绘制时建实例，后续 resize 复用。
 * 不用 requestIdleCallback：它会在主线程空闲时才跑，滚动时反而更晚出图。 */
let _chartObserver = null;
function scheduleChartPaint(box, charts, months){
  const list = (charts||[]).filter(Boolean);
  if(!list.length) return;
  const draw = (chart, target) => {
    if(!chart || !target || target.dataset.painted === '1') return;
    target.dataset.painted = '1';
    paintEtfChart(box, chart, months);
  };
  if(!('IntersectionObserver' in window)){
    setTimeout(()=>list.forEach(c=>{
      const t = box.querySelector(`[data-chart-card="${c.id}"] .chart-box`);
      draw(c, t);
    }), 30);
    return;
  }
  if(!_chartObserver){
    _chartObserver = new IntersectionObserver(entries=>{
      entries.forEach(en=>{
        if(!en.isIntersecting) return;
        const target = en.target;
        _chartObserver.unobserve(target);
        const host = target.closest('[data-dash-charts]');
        const id = target.closest('[data-chart-card]')?.dataset.chartCard;
        const chart = (State.DB.etf?.charts||[]).find(c=>c.id===id);
        if(host && chart && target.dataset.painted !== '1'){
          target.dataset.painted = '1';
          paintEtfChart(host, chart, readQuickMonths($('.view.active'), 12));
        }
      });
    }, {rootMargin:'250px 0px'});
  }
  list.forEach(c=>{
    const t = box.querySelector(`[data-chart-card="${c.id}"] .chart-box`);
    if(!t || t.dataset.painted === '1') return;
    _chartObserver.observe(t);
  });
}

function renderDash(){
  const grp = State.curView==='dashval' ? 'valuation'
            : State.curView==='dashmacro_us' ? 'macro_us'
            : State.curView.replace('dash','');
  if(!State.DB[grp]) return;
  const view = $('.view.active'); if(!view) return;
  const box = view.querySelector('[data-dash-charts]'); if(!box) return;
  // 市场速览：固定最新快照（指数表现 + 5 观察角度卡 + 5 组指标表 + 对照附表），非 ECharts 图表
  if(grp==='glance'){
    const g = State.DB.glance?.glance || null;
    box.innerHTML = glanceHtml(g);
    const meta = view.querySelector('[data-dash-meta]');
    if(meta){
      const u = (g && g.updated) || {};
      const dates = Object.values(u).filter(Boolean).sort();
      meta.textContent = dates.length
        ? `固定最新快照 · 5 个观察角度 · 数据日 ${dates[0]} ~ ${dates[dates.length - 1]}`
        : '暂无市场速览数据';
    }
    syncTradeDimTabs(view);
    return;
  }
  // 估值总览：固定近3/5/10年窗口的汇总表格（非图表）；隐藏日期区间工具栏与旧口径说明
  if(grp==='valuation'){
    const vdim = VAL_DIMS.some(x=>x[0]===State.valDim) ? State.valDim : 'overview';
    const ctl = view.querySelector('.ctl-params');
    const valNotes = view.querySelector('[data-val-notes]');
    if(vdim==='overview'){
      if(ctl) ctl.style.display = 'none';
      if(valNotes) valNotes.style.display = 'none';
      box.classList.add('val-overview-mode');
      const ov = State.DB[grp].overview;
      box.innerHTML = valuationOverviewHtml(ov);
      const vmeta = view.querySelector('[data-dash-meta]');
      if(vmeta){
        const u = (ov && ov.updated) || {};
        vmeta.textContent = (u.pe_pb || u.premium)
          ? `数据截至 PE/PB ${u.pe_pb || '—'} · 溢价/股息 ${u.premium || '—'} · 固定窗口 近3/5/10年`
          : '暂无估值总览数据';
      }
      syncValDimTabs(view);
      return;
    }
    if(ctl) ctl.style.display = '';
    if(valNotes) valNotes.style.display = '';
    box.classList.remove('val-overview-mode');
  }
  const months = readQuickMonths(view, 12);
  // 宏观 / ETF / 交易统一用日期框的绝对区间过滤（快捷范围会写入日期框）；融资回报按年度全量展示
  const range = grp==='financing' ? {start:'', end:''} : chartRange(view);
  const hasRange = range && (range.start || range.end);
  let allCharts = State.DB[grp].charts||[];
  // ETF 维度：严格按顶部标签（汇金/黄金/宽基）过滤，图表不得跨维度泄漏
  if(grp==='etf') allCharts = allCharts.filter(c=>c.dim===State.etfDim);
  // 估值顶部指数标签：只显示当前指数 Tab 的图表，并按 Tab 内顺序重编「图N」
  if(grp==='valuation'){
    const dim = VAL_DIMS.some(x=>x[0]===State.valDim) ? State.valDim : 'overview';
    const picked = allCharts.filter(c=>valChartDim(c)===dim || valChartDim(c)==='all');
    if(picked.length || allCharts.some(c=>valChartDim(c))) allCharts = picked;
    allCharts = allCharts.map((c,i)=>({...c,
      title:String(c.title||'').replace(/^图\d+：/, `图${i+1}：`)}));
    // 日期框保留用户/快捷选择的区间，不再被改写成数据首末交易日：
    // 实际覆盖范围由响应 meta.actual 显示在图卡头部说明里。
  }
  // 股指期货双口径：默认当前主力单合约（current），可切滚动主力（rolling）；
  // 两口径同批返回，切换只重渲染本地图表，不重新请求/不丢日期筛选。
  if(grp==='futures'){
    const mode = State.futuresMode==='rolling' ? 'rolling' : 'current';
    const picked = allCharts.filter(c=>(c.mode||'current')===mode);
    if(picked.length) allCharts = picked;
    else allCharts = allCharts.filter(c=>(c.mode||'current')==='current');
  }
  // 债券维度：后端一次给全 10 条收益率序列 + 5 条同期限利差序列，前端按多选只保留勾选的（副本，不污染 DB 原数据）。
  // 利差图（第三张）与顶部期限多选共用：任一国家勾选该期限（如 cn_5y 或 us_5y）即展示对应利差线。
  // 第四张美债 10Y−2Y 利差固定展示，不随期限多选隐藏（series 名未出现在 BOND_TERM_OPTIONS 中 → 保留）。
  if(grp==='bond') allCharts = allCharts.map(c=>{
    if(c.id==='trade_bond_spread'){
      return {...c, series:(c.series||[]).filter(s=>{
        const term = String(s.term||'');
        return !!term && State.bondTerms.some(code=>String(code).endsWith('_'+term));
      })};
    }
    return {...c, series:(c.series||[]).filter(s=>{
      const term = BOND_TERM_OPTIONS.find(t=>t[1]===s.name);
      return !term || State.bondTerms.includes(term[0]);
    })};
  });
  // 基金行业图2：后端一次给全 7 类 × 净值/份额，前端按 fund_type 只保留勾选类型（副本）
  if(grp==='fund') allCharts = allCharts.map(c=> c.id==='amac_fund_class' ? {...c,
    series:(c.series||[]).filter(s=>!s.fund_type || State.fundTypes.includes(s.fund_type))} : c);
  // 估值页的后端响应已按当前区间切好 series 与 stats，前端不再二次 rangeChart/filteredData，
  // 避免图形与 KPI 来自两套筛选；其它看板保持原有前端过滤逻辑。
  const list = (grp==='valuation' || !hasRange)
    ? allCharts
    : allCharts.map(c=>rangeChart(c, range, months));
  // 有绝对区间时不再让渲染函数按 months 二次裁剪；融资回报年度序列始终全量展示
  const renderMonths = (hasRange || grp==='financing' || grp==='valuation') ? null : months;
  const valEmpty = grp==='valuation' &&
    !list.some(c=>(c.series||[]).some(s=>(s.data||[]).length));
  // 用户显式选定时间区间（快捷范围写入/手填日期框）时，债券图横轴默认铺满整个区间，
  // 不再被「近 250 交易日」窗口截断；区间为空时才回落到近一年窗口。
  const explicitRange = !!(range.start || (range.end && range.end !== State.LAST));
  const cardHtml = dashCardHtml;
  // 相邻且同 pair 的两张图包进一个整行两列容器，实现「并作一排」
  let cardsHtml = '', openPair = '';
  list.forEach(c=>{
    const card = cardHtml(c);
    if(c.pair){
      if(openPair !== c.pair){
        if(openPair) cardsHtml += '</div>';
        cardsHtml += '<div class="chart-row-pair">';
        openPair = c.pair;
      }
      cardsHtml += card;
    }else{
      if(openPair){ cardsHtml += '</div>'; openPair=''; }
      cardsHtml += card;
    }
  });
  if(openPair) cardsHtml += '</div>';
  box.innerHTML = valEmpty
    ? '<div class="val-empty" data-val-empty style="padding:42px 12px;text-align:center;color:var(--muted);font-size:13px">该区间无数据，请调整日期范围</div>'
    : cardsHtml;
  // 宏观三个 Tab 顶部「最近两期速览」卡片：按当前区间筛选后的图表序列动态生成
  if(grp==='macro'||grp==='macro_us'||grp==='fund'){
    renderMacroSnap(view.querySelector('[data-macro-snap]'), list, grp);
  }
  const meta = view.querySelector('[data-dash-meta]');
  const dimLabel = ETF_DIMS.find(x=>x[0]===State.etfDim)?.[1]||'';
  const periodLabel = ETF_PERIODS.find(x=>x[0]===State.etfPeriod)?.[1]||'日';
  if(grp==='valuation' && meta){
    const m = State.DB.valuation?.meta || {};
    const a = m.actual || {};
    meta.textContent = a.days
      ? `实际数据 ${a.start} ~ ${a.end} · ${a.days} 个交易日`
      : '所选区间无数据';
  }else if(meta) meta.textContent = grp==='financing'
    ? ''
    : grp==='etf' ? `当前维度：${dimLabel} · 时间维度：${periodLabel} · 已渲染 ${list.length} 图`
    : grp==='bond' ? `已选 ${State.bondTerms.length} 项期限（${bondTermLabel()}）· 中美各 1 图 + 中美利差 1 图 + 美债 10Y−2Y 1 图 · ${list.reduce((n,c)=>n+(c.series?.length||0),0)} 条曲线`
    : grp==='futures' ? `${State.futuresMode==='rolling'?'滚动主力':'当前主力单合约'} · 4 品种 · 每图上下双 grid · 多空单量/净仓位 + 结算价/基准指数/基差 · 已渲染 ${list.length} 图`
    : grp==='breadth' ? `上：指数 / 下：指标 · 5 张图 · 上下双图共横轴 · 已渲染 ${list.length} 图`
    : `已渲染 ${list.length} 图`;
  // ETF 顶部标签的点击由全局事件委托统一处理（见 bindEvents），
  // 避免数据尚未加载、renderDash 尚未执行时点击无效而停留在汇金维度。
  if(grp==='etf'){ syncEtfDimTabs(view); syncEtfPeriodBtns(view); syncEtfFlowCards(view); }
  if(grp==='macro'||grp==='macro_us'||grp==='fund') syncMacroDimTabs(view);
  if(grp==='valuation') syncValDimTabs(view);
  if(grp==='trade'||grp==='futures'||grp==='breadth') syncTradeDimTabs(view);
  if(grp==='futures') syncFuturesModeBtns(view);
  setTimeout(()=>{
    if(valEmpty) return;
    // ETF 一屏图多：交给视口调度；其余维度只有 2–3 张，直接画
    if(grp==='etf'){
      scheduleChartPaint(box, list, renderMonths);
    }else{
      list.forEach((c,idx)=>{
        const card = box.querySelector(`[data-chart-card="${c.id}"]`);
        const target = card?.querySelector('.chart-box');
        if(!target) return;
        let ins;
        if(c.layout==='valuation_stats') ins = renderValuationStatsNode(target,c,renderMonths);
        else if(c.layout==='trade_margin_split') ins = renderMarginSplitNode(target,c,renderMonths);
        else if(c.layout==='trade_market_split') ins = renderTradeMarketSplitNode(target,c,renderMonths);
        else if(c.layout==='trade_futures_split') ins = renderTradeFuturesSplitNode(target,c,renderMonths);
        else if(c.layout==='breadth_split') ins = renderBreadthSplitNode(target,c,renderMonths);
        else ins = renderChartNode(target,c,renderMonths,{fullRange:explicitRange, group:grp});
        if(c.id==='trade_bond_spread') paintBondSpreadLatest(card, c);
      });
    }
    // ETF 明细数据加载（防抖：快速切换/连续筛选时合并为一次，避免请求风暴）。
    // 必须放在上面分支之外：旧写法在 ETF 分支里直接 return，这两块明细的请求根本
    // 发不出去，卡片永远停在「加载中…」（表现为「加载失败 / 无数据」）。
    if(grp==='etf') scheduleEtfDetailLoad();
  },40);
}
function scheduleEtfDetailLoad(){
  clearTimeout(State.etfDetailTimer);
  State.etfDetailTimer = setTimeout(()=>{
    if(State.curView!=='dashetf') return;
    if(byId('etfDailyTable')) etfLoadDailyDetail();
    if(byId('etfSharesTable')) etfLoadSharesDetail();
  }, 180);
}
function renderOverview(){
  // DOM 重建后若已有窗口数据，立即回填卡片（取数由 loadOverviewFlow 独立负责）
  if(State.OV_FLOW_DATA) paintOverviewFlow(State.OV_FLOW_DATA);
  if(State.OV_MW_DATA) paintOverviewMarketWatch(State.OV_MW_DATA);
  const node=byId('ovAssetChart'); if(!node) return;
  const cats=State.OV_SUMMARY?.categories||[], rows=[];
  cats.forEach(c=>(c.subs||[]).forEach(s=>rows.push({
    cat:c.name, key:c.key, name:s.name, value:s.rows,
  })));
  const ins=initChart(node);
  ins.setOption({
    animation:false,
    tooltip:{trigger:'item',formatter:p=>`${esc(p.data.cat)} · ${esc(p.data.name)}<br/>存量 ${fmt(p.value)} 行`},
    grid:{left:162,right:54,top:12,bottom:26},
    xAxis:{type:'value',axisLabel:{fontSize:9,color:'#8a97ac'},splitLine:{lineStyle:{color:'#edf1f7'}}},
    yAxis:{type:'category',data:rows.map(r=>`${r.cat} · ${r.name}`),
           axisLabel:{fontSize:9,color:'#51627e',interval:0}},
    series:[{
      type:'bar', barWidth:12,
      data:rows.map(r=>({value:r.value,cat:r.cat,name:r.name,key:r.key})),
      itemStyle:{color:p=>OV_CAT_COLORS[p.data?.key]||CLR[0],borderRadius:[0,4,4,0]},
      label:{show:true,position:'right',fontSize:9,color:'#51627e',formatter:p=>fmt(p.value)},
    }],
  },{notMerge:true});
}
function toggleOvDailyDetail(date, btn){
  const view=byId('v-ovCollect'); if(!view) return;
  const detail=view.querySelector(`.ov-daily-detail-row[data-ov-detail="${date}"]`);
  if(!detail) return;
  if(!detail.hidden){ detail.hidden=true; btn.textContent='展开'; return; }
  detail.hidden=false; btn.textContent='收起';
  detail.querySelector('td').innerHTML=ovDailyDetailHtml(date);
}
function fillDerived(){
  const box = $('.view.active [data-derived-body]'); if(!box || box.dataset.filled) return;
  const groups=[
    ['A. 市场成交',[['TOTAL_AMOUNT','全A成交额','亿元','沪+深成交额'],['CONCENTRATION5','成交集中度(前5%)','%','个股成交额前5%占比'],['MARGIN_RATIO','平均维持担保比例','%','两融账户直取'],['MARGIN_FINANCING_RATIO','融资保证金比例','%','政策阶梯常量']]],
    ['B. 两融核心',[['MARGIN_BALANCE','两融余额','亿元','融资+融券'],['FINANCING_TO_FLOAT_MV','融资余额占流通市值比','%','融资÷流通市值'],['FINANCING_BUY_PCT','融资买入额占比','%','融资买入÷全A成交'],['TURNOVER_RATE','自由流通换手率','%','全A成交额÷(沪+深自由流通市值)'],['ACTIVE_INVESTORS','参与交易投资者数','万名','直取（人→万名）']]],
    ['C. 国债收益率',[['CN_BOND_1Y','中国国债收益率1年','%','中债国债曲线直取'],['CN_BOND_5Y','中国国债收益率5年','%','中债国债曲线直取'],['CN_BOND_10Y','中国国债收益率10年','%','中债国债曲线直取'],['CN_BOND_30Y','中国国债收益率30年','%','中债国债曲线直取'],['US_BOND_1Y','美国国债收益率1年','%','直取（2023-01 起）'],['US_BOND_5Y','美国国债收益率5年','%','直取'],['US_BOND_10Y','美国国债收益率10年','%','直取'],['US_BOND_30Y','美国国债收益率30年','%','直取']]],
    ['D. 市场宽度',[['UP_COUNT','上涨家数','家','快照涨跌幅>0'],['DOWN_COUNT','下跌家数','家','快照涨跌幅<0']]],
  ];
  box.innerHTML = groups.map(([title,items])=>`<div class="ind-group"><h4>${title}</h4>${items.map(x=>`<div class="ind-item"><span class="code">${x[0]}</span><span class="nm">${x[1]}</span><span class="mini_tag">${x[2]}</span><span class="formula">${x[3]}</span></div>`).join('')}</div>`).join('');
  box.dataset.filled='1';
}
function fillStatic(){
  fillDerived();
}

/* ==========================================================================
 * 通用交互工具
 * ========================================================================== */
function activeView(){ return $('.view.active'); }
function readQuickMonths(view, def=12){
  const b = view?.querySelector('.seg-btn.active[data-months]');
  return b ? Number(b.dataset.months) : def;
}
function applyQuickRange(btn){
  const view = activeView(); if(!view) return;
  const months = Number(btn.dataset.months||12);
  $$('.seg-btn[data-months]',view).forEach(x=>x.classList.toggle('active',x===btn));
  // 快捷区间以当前看板已加载数据的实际末日为基准（而非系统交易日历 State.LAST），
  // 与后端「最新数据日往前滚动 N 个自然月」同口径；无日频数据时回落到 State.LAST
  const group = DASH_GROUP_BY_VIEW[State.curView];
  const span = group ? dataSpanFromCharts(State.DB[group]?.charts || [], true) : null;
  // 估值响应带全历史可用末日（不受当前自定义区间截断影响），优先作为快捷区间终点
  const availEnd = group==='valuation' ? (State.DB.valuation?.meta?.available?.end || '') : '';
  const hi = availEnd || span?.end || State.LAST;
  const lo = shiftMonthDate(hi, months>=999 ? -240 : -months);
  // 看板视图：data-range-start/end，直接重绘
  const s = view.querySelector('[data-range-start]'), e = view.querySelector('[data-range-end]');
  if(s && e){
    s.value = lo; e.value = hi;
    const hint = view.querySelector('[data-range-hint]');
    if(hint) hint.textContent = `已回显 ${lo} ~ ${hi}（快捷范围）`;
    // 看板与 ETF 计算都需要按新范围重新请求后端，否则只能拿到默认近一年数据
    if(State.curView.startsWith('dash')) loadDashboard();
    if(State.curView==='etfcalc') loadEtfCalc();
    toast(`已切换范围：${btn.textContent.trim()}`, 'info');
    return;
  }
  // 预览视图：data-filter-start/end，写入状态并真实重载
  const fs = view.querySelector('[data-filter-start]'), fe = view.querySelector('[data-filter-end]');
  const bar = view.querySelector('[data-preview-filter]');
  if(fs && fe && bar){
    fs.value = lo; fe.value = hi;
    const kind = bar.dataset.kind||State.curView.replace('prev-','');
    const st = State.PREVIEW_STATE[kind]; if(!st) return;
    st.start = lo; st.end = hi; st.page = 1;
    loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety})
      .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); });
    toast(`已切换范围：${btn.textContent.trim()}（${lo} ~ ${hi}）`, 'info');
    return;
  }
  toast(`已切换范围：${btn.textContent.trim()}`, 'info');
}
function setPagerActive(btn){
  const bar = btn.closest('[data-pager]'); if(!bar) return;
  const [scope,kind] = String(bar.dataset.scope||'').split(':');
  const st = scope==='mon' ? State.MONITOR_STATE[kind] : scope==='prev' ? State.PREVIEW_STATE[kind] : scope==='calc' ? State.ETF_CALC_TABLES[kind] : scope==='cfg' ? State.ETF_CFG_STATE : null;
  if(!st && scope!=='timing') return;
  const act = btn.dataset.act;
  const pages = scope==='timing' ? (Number(State.TIMING_DATA.pages)||1) : scope==='mon'
    ? Math.max(1,Math.ceil(monitorFilteredRows(kind).length/(Number(st.size)||25)))
    : (Number(st.pages)||1);
  let page = Number(st.page)||1;
  if(act==='page-go') page = Number(btn.dataset.p)||1;
  else if(act==='page-first') page = 1;
  else if(act==='page-last') page = pages;
  else if(act==='page-prev') page = Math.max(1,page-1);
  else if(act==='page-next') page = Math.min(pages,page+1);
  if(scope==='timing') timingGo(page);
  else if(scope==='mon') monitorGo(kind,page);
  else if(scope==='calc'){ st.page=page; renderEtfCalcTable(kind); }
  else if(scope==='cfg') etfCfgGo(page);
  else previewGo(kind,page);
}
function handleTableAction(act, btn){
  const view = activeView(); if(!view) return;
  const row = btn.closest('tr');
  if(act==='monitor-expand'){
    let next=row?.nextElementSibling;
    if(next?.hasAttribute('data-monitor-detail') && !next.hidden){
      next.hidden=true; btn.textContent='▸'; return;
    }
    const runId=btn.dataset.runId||'';
    if(!next?.hasAttribute('data-monitor-detail')){
      next=document.createElement('tr');
      next.className='etf-day-detail-row';
      next.setAttribute('data-monitor-detail',runId);
      next.innerHTML=`<td colspan="${row?.children.length||10}"></td>`;
      row?.after(next);
    }
    const details=(State.MONITOR_RAW.detail||[]).filter(d=>String(d['运行ID']||'')===runId);
    const cols=['运行时间','接口名称','类别','状态','数据行数','失败原因','耗时(秒)'];
    const head=`<div class="etf-day-detail-title">运行 ${esc(runId)} · 接口调用明细（${details.length} 条）</div>`+
      `<table class="etf-day-detail-table"><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>`;
    const body=details.map(d=>'<tr>'+cols.map(c=>{
      const v=d[c]==null?'':String(d[c]);
      if(c==='状态') return `<td><span class="tag ${v==='success'?'success':'failed'}">${v==='success'?'成功':'失败'}</span></td>`;
      return `<td>${v?esc(v):'—'}</td>`;
    }).join('')+'</tr>').join('');
    const td=next?.querySelector('td');
    if(td){ td.innerHTML=details.length?head+body+'</tbody></table>':`<div class="hint">运行 ${esc(runId)} 无接口调用明细</div>`; next.hidden=false; btn.textContent='▾'; }
    return;
  }
  if(act==='retry-one'){
    const cells = row?.querySelectorAll('td');
    const taskId = btn.dataset.taskId || cells?.[0]?.textContent?.trim()||'';
    if(!taskId){ toast('缺少任务ID','warn'); return; }
    btn.textContent='重跑中…'; btn.disabled=true;
    submitJob('/api/retry/task', {task_id:taskId}, `重跑任务 ${taskId}`).then(()=>{
      btn.textContent='再次重跑'; btn.disabled=false;
    });
    return;
  }
  if(act==='etf-share-detail'){
    const next = row?.nextElementSibling;
    if(next?.classList.contains('log-detail')){ next.remove(); btn.textContent='展开 ▸'; return; }
    const tr=document.createElement('tr'); tr.className='log-detail';
    tr.innerHTML=`<td colspan="4"><div class="log-detail" style="margin:0">汇金 ETF 每日份额明细读取自 etf_observation；点击看板「汇金维度」图可展开每日明细。</div></td>`;
    row?.after(tr); btn.textContent='收起 ▾'; return;
  }
  if(act==='download'){
    const link = row?.querySelector('a[href]') || btn.closest('td')?.querySelector('a[href]');
    if(link){ window.location.href = link.href; } else toast('该文件无下载链接','warn');
    return;
  }
}

/* ==========================================================================
 * 动作分派
 * ========================================================================== */
/* ---------------- 融资回报：新增 / 编辑年度行弹窗（写入 00_数据导入模板 长表） ---------------- */
function openFinancingRowModal(mode, year){
  const st = State.PREVIEW_STATE.financing; if(!st) return;
  const cols = (st.columns||[]).filter(c=>c.kind==='base');
  if(!cols.length){ toast('数据尚未加载完成，请稍候重试','warn'); return; }
  const row = mode==='edit' ? (st.rows||[]).find(r=>r.year===year) : null;
  if(mode==='edit' && !row){ toast('未找到该年度数据，请刷新后重试','warn'); return; }
  const tableLabel = (st.tables||[]).find(t=>t.id===st.table)?.label || '';
  const modalTitle = mode==='add' ? '新增年度行' : `编辑 ${year} 年度行`;
  const fields = cols.map(col=>{
    const raw = row?.values ? row.values[col.key] : null;
    const val = (raw===null || raw===undefined) ? '' : String(raw);
    const hint = col.unit==='%' ? '数值（0–100，不带 %）' : (col.unit ? `单位：${col.unit}` : '');
    return `<div class="fin-field"><label>${esc(col.label)}</label>
      <input class="prec-input" data-fin-col="${esc(col.key)}" data-fin-unit="${esc(col.unit||'')}" value="${esc(val)}" placeholder="${col.unit==='%'?'如 90.8':'请输入数值'}" autocomplete="off">
      <span class="fin-field-hint">${esc(hint)}</span></div>`;
  }).join('');
  const calcNote = (st.columns||[]).some(c=>c.kind==='calc')
    ? '<div class="fin-form-note">融资规模 / 回报规模为自动计算列，由源指标自动求和，无需填写。</div>' : '';
  byId('modalRoot').innerHTML = `<div class="modal-mask"><div class="modal-box fin-modal-box" data-fin-mode="${esc(mode)}" data-fin-year="${esc(year||'')}" data-fin-table="${esc(st.table||'')}">
    <div class="modal-head"><i class="ti ti-table" style="color:var(--blue)"></i>${esc(modalTitle)} <span class="fin-modal-tag">${esc(tableLabel)}</span></div>
    <div class="modal-body">
      <div class="fin-form-grid">
        <div class="fin-field"><label>年份</label><input class="prec-input" id="fin-row-year" value="${esc(year||'')}" placeholder="如 2027 或 2027*" ${mode==='edit'?'disabled':''} autocomplete="off"><span class="fin-field-hint">${mode==='edit'?'年份不可修改':'4 位年份，初步值可带 *'}</span></div>
        ${fields}
      </div>
      ${calcNote}
      <div class="fin-form-err" data-fin-form-err></div>
    </div>
    <div class="modal-foot">
      <span class="fin-modal-tip">${mode==='add'?'保存后该年度同步出现在所有表格中，未填指标显示 —':'修改会同步到其他表同一指标'}</span>
      <button class="btn btn-sm" data-act="financing-row-cancel">取消</button>
      <button class="btn btn-primary btn-sm" data-act="financing-row-save">保存</button>
    </div>
  </div></div>`;
  if(mode==='add') setTimeout(()=>{ const el=byId('fin-row-year'); if(el) el.focus(); }, 30);
}
function saveFinancingRowModal(){
  const box = byId('modalRoot')?.querySelector('.fin-modal-box'); if(!box) return;
  const mode = box.dataset.finMode || 'add';
  const table = box.dataset.finTable || '';
  const st = State.PREVIEW_STATE.financing; if(!st) return;
  const errEl = box.querySelector('[data-fin-form-err]');
  const inputs = [...box.querySelectorAll('.prec-input')];
  inputs.forEach(el=>el.classList.remove('invalid'));
  if(errEl) errEl.textContent = '';
  const fail = (msg, el) => { if(el) el.classList.add('invalid'); if(errEl) errEl.textContent = msg; return false; };
  let year = '';
  const yearEl = box.querySelector('#fin-row-year');
  if(mode==='add'){
    year = (yearEl?.value||'').trim();
    if(!/^\d{4}\*?$/.test(year)) return fail('年份格式应为 4 位年份（可带 *，如 2027 或 2027*）', yearEl);
    if((st.years||[]).includes(year)) return fail(`年度 ${year} 已存在，请直接编辑该行`, yearEl);
  } else {
    year = box.dataset.finYear || '';
  }
  const values = {};
  let hasValue = false;
  for(const el of box.querySelectorAll('[data-fin-col]')){
    const key = el.dataset.finCol || '';
    const unit = el.dataset.finUnit || '';
    const label = el.closest('.fin-field')?.querySelector('label')?.textContent || key;
    const raw = (el.value||'').trim();
    if(raw === ''){ values[key] = null; continue; }
    const num = Number(raw);
    if(!isFinite(num)) return fail(`「${label}」请输入数字`, el);
    if(unit === '%' && (num < 0 || num > 100)) return fail(`「${label}」百分比应在 0–100 之间`, el);
    values[key] = num; hasValue = true;
  }
  if(mode==='add' && !hasValue) return fail('至少填写一个指标数值', null);
  const saveBtn = box.querySelector('[data-act="financing-row-save"]');
  if(saveBtn) saveBtn.disabled = true;
  const payload = {table, year, values};
  const req = mode==='add'
    ? postJSON('/api/data/financing/rows', payload)
    : api('/api/data/financing/rows', {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  req.then(()=>{
    closeModal();
    if(mode==='add'){ st.startYear=''; st.endYear=''; st.page=1; }
    toast(mode==='add' ? `已新增 ${year} 年度行（5 张表同步）` : `已保存 ${year} 年度行修改（关联指标已同步）`, 'ok');
    return loadPreview('financing',{table:st.table, page:st.page, page_size:st.size,
      start_year:st.startYear, end_year:st.endYear})
      .then(()=>rerenderView(State.curView));
  }).catch(err=>{
    if(saveBtn) saveBtn.disabled = false;
    if(errEl) errEl.textContent = err.message || String(err);
    toast('保存失败：'+err.message,'err');
  });
  return false;
}

function handleAction(act, btn, e){
  const view = activeView();
  switch(act){
    case 'sidebar-toggle': { toggleSidebarCollapsed(); break; }
    /* 债券看板 · 期限多选 */
    case 'bond-term-toggle': {
      const menu = btn.closest('[data-bond-picker]')?.querySelector('[data-bond-menu]');
      if(menu){
        menu.hidden = !menu.hidden;
        btn.setAttribute('aria-expanded', String(!menu.hidden));
      }
      break;
    }
    case 'bond-term-reset': {
      State.bondTerms = [...BOND_DEFAULT_TERMS];
      saveBondTerms();
      syncBondTermUi();
      renderDash();
      break;
    }
    /* 基金行业 · 基金类型多选 */
    case 'fund-type-toggle': {
      const menu = btn.closest('[data-fund-picker]')?.querySelector('[data-fund-menu]');
      if(menu){
        menu.hidden = !menu.hidden;
        btn.setAttribute('aria-expanded', String(!menu.hidden));
      }
      break;
    }
    case 'fund-type-reset': {
      State.fundTypes = [...FUND_DEFAULT_TYPES];
      saveFundTypes();
      syncFundTypeUi();
      renderDash();
      break;
    }
    /* 采集控制台 */
    case 'collect-full': {
      const row = btn.closest('.ctl-row');
      const dates = row?.querySelectorAll('input[type="date"]');
      const start = dates?.[0]?.value||'', end = dates?.[1]?.value||'';
      submitJob('/api/collect', {macro_only:false,etf_only:false,index_only:false,start,end}, '全量采集');
      break;
    }
    case 'collect-prec': {
      const row = btn.closest('.ctl-row');
      const cat = row?.querySelector('[data-act="prec-cat"]')?.value || 'macro';
      const code = row?.querySelector('[data-prec-code]')?.value || '';
      let codes = code ? [code] : [];
      let label = `精确采集(${cat}${code?'·'+code:'·全部'})`;
      if(cat==='macro' && code==='AMAC_FUND_GROUP'){
        // 聚合项「公募基金行业」展开为全部 AMAC 指标代码，避免后端收到展示用占位符
        codes = (State.CATALOG.macro||[]).filter(x=>x.category==='公募基金行业').map(x=>x.code);
        if(!codes.length){ toast('未加载到公募基金指标目录，请刷新页面重试','warn'); break; }
        label = `精确采集(宏观·公募基金行业·${codes.length}项)`;
      }
      const start = row?.querySelector('[data-prec-start]')?.value||'';
      const end = row?.querySelector('[data-prec-end]')?.value||'';
      const payload = {category:cat,codes,start,end};
      if(cat==='trade' && code==='risk_premium'){
        const panel = precRowPanel(row);
        const picked = precSelectedCodes(panel);
        if(panel && !picked.length){ toast('请至少勾选 1 项权益溢价/指数估值指标','warn'); break; }
        if(picked.length){ payload.series_codes = picked; label = `精确采集(交易·权益溢价与指数估值·${picked.length}项)`; }
      }
      submitJob('/api/collect/interface', payload, label);
      break;
    }
    case 'prec-one': {
      const panel = btn.closest('[data-prec-series-panel]');
      const row = panel?.previousElementSibling;
      const code = btn.dataset.code || '';
      if(!code || !row) break;
      panel.querySelectorAll('[data-prec-series]').forEach(x=>{ x.checked = (x.value===code); });
      syncPrecSeriesPanel(row);
      const start = row?.querySelector('[data-prec-start]')?.value||'';
      const end = row?.querySelector('[data-prec-end]')?.value||'';
      const meta = PREMIUM_PICK_SERIES.find(x=>x.code===code);
      submitJob('/api/collect/interface', {category:'trade',codes:['risk_premium'],series_codes:[code],start,end},
        `精确采集(交易·${meta?.name||code}单采)`);
      break;
    }
    case 'date-default': {
      const row = btn.closest('.ctl-row');
      const dates = row?.querySelectorAll('input[type="date"]');
      if(dates?.length===2){ dates[0].value=State.LAST; dates[1].value=State.LAST; }
      toast('日期已恢复为默认交易日','info'); break;
    }
    case 'import': {
      const f = view?.querySelector('[data-import-file]');
      if(!f?.files?.length){ toast('请先选择文件','warn'); break; }
      const form = new FormData();
      Array.from(f.files).forEach(x=>form.append('files', x));
      setBusy(true,'文件导入'); appendLog(`[导入] 上传 ${f.files.length} 个文件`, 'INFO');
      api('/api/import/etf', {method:'POST', body:form}).then(res=>{
        setBusy(false);
        const errs = res.errors||[];
        if(errs.length){
          appendLog(`[导入] 完成：成功 ${(res.imported||[]).length} / 失败 ${errs.length}`,'WARN');
          errs.forEach(e=>appendLog(`[导入] 拒绝 ${e.file||'未知文件'}：${e.error||''}`,'ERR'));
          toast(`导入完成，${errs.length} 个文件被拒绝：${errs[0].error||''}`,'warn');
        } else {
          appendLog(`[导入] 完成：${res.total_rows||0} 行全部成功`,'OK');
          toast('文件导入完成','ok');
        }
        loadStatus();
      }).catch(err=>{ setBusy(false); appendLog(`[导入] 失败：${err.message}`,'ERR'); toast('导入失败：'+err.message,'err'); });
      break;
    }
    case 'retry-all': modal('批量重跑失败','将重跑最近一次失败批次的全部接口。此操作不可撤销。',()=>{
      submitJob('/api/retry', {}, '批量重跑失败');
    },'确认重跑'); break;
    case 'log-bottom': { const w=byId('logBodyWrap'); if(w) w.scrollTop=w.scrollHeight; break; }
    case 'log-toggle': {
      const p = byId('logBodyWrap')?.closest('.log-panel');
      if(p){ p.classList.toggle('collapsed'); btn.textContent = p.classList.contains('collapsed')?'收起':'展开'; }
      break;
    }
    /* 配置 */
    /* 交易参数配置：新增弹窗填写，删除后统一保存 */
    case 'trade-add': { openTradeAddModal(); break; }
    case 'trade-src-remove': {
      const code = btn?.dataset?.code||'';
      if(!code) break;
      State.TRADE_CFG.sources = (State.TRADE_CFG.sources||[]).filter(x=>x!==code);
      rerenderView('tradecfg');
      toast(`已移除交易源：${code}（保存配置后生效）`,'info');
      break;
    }
    case 'save-trade-config': {
      saveTradeConfigUI({
        sources: State.TRADE_CFG.sources||[],
        start_date: '',
        end_date: '',
      });
      break;
    }
    case 'save-config': {
      if(State.curView==='etfcfg') { saveEtfConfigUI(view); }
      else if(State.curView==='idxcfg') { saveIndexConfigUI(view); }
      else if(State.curView==='maccfg') { saveMacroConfigUI(view); }
      else toast('配置已保存','ok');
      break;
    }
    case 'save-sched': {
      const en = $('#dpSchedEnabled')?.checked ?? true;
      const tm = $('#dpSchedTime')?.value || State.S.scheduler?.time || '08:30';
      const rt = $('#dpSchedRunType')?.value || 'full';
      const lb = Number($('#dpSchedLookback')?.value ?? 2);
      const pl = $('#dpSchedPipeline')?.value || 'collect_process';
      const cu = Number($('#dpSchedCatchUp')?.value ?? 30);
      const rep = Number($('#dpSchedRepeat')?.value ?? 0);
      const payload = {enabled:en, time:tm, run_type:rt, catch_up_minutes:cu, repeat_minutes:rep, macro_lookback_months:lb};
      if(pl==='custom'){
        const flow = currentSchedFlow();
        if(!flow.length){ toast('自定义编排至少勾选 1 个步骤','err'); break; }
        payload.flow = flow;
      } else {
        payload.pipeline = pl;
      }
      postJSON('/api/scheduler', payload)
        .then(()=>{
          State.SCHED_UI = {pipeline:null, stages:null};   // 保存成功，回落服务端配置
          toast('调度配置已保存','ok');
          Promise.all([loadStatus(),loadScheduleWindows()]).then(()=>rerenderView('tasksched'));
        })
        .catch(err=>toast('保存失败：'+err.message,'err'));
      break;
    }
    case 'sched-pipeline': {
      // 切到「自定义编排」时才展开步骤勾选框；切回预设则折叠，避免误以为预设也能改
      State.SCHED_UI.pipeline = btn.value;
      if(btn.value==='custom' && !State.SCHED_UI.stages){
        // 首次进入自定义：以当前生效编排为起点，用户只改需要改的
        State.SCHED_UI.stages = (State.S.scheduler?.flow||[]).map(f=>f.stage);
      }
      const row = byId('dpSchedFlowRow');
      if(row) row.style.display = (btn.value==='custom') ? 'flex' : 'none';
      break;
    }
    case 'sched-step': {
      State.SCHED_UI.pipeline = 'custom';
      State.SCHED_UI.stages = $$('[data-sched-stage]').filter(x=>x.checked).map(x=>x.dataset.schedStage);
      const el = byId('dpSchedFlowRow');
      if(el) el.style.display = 'flex';
      const sel = $('#dpSchedPipeline'); if(sel) sel.value = 'custom';
      break;
    }
    case 'sched-run-now': {
      // 「立即触发一次」= 按当前编排跑一个编排任务，与定时触发走同一执行体
      const pl = $('#dpSchedPipeline')?.value || State.S.scheduler?.pipeline || 'collect_process';
      const rt = $('#dpSchedRunType')?.value || 'full';
      const params = {pipeline:pl, run_type:rt};
      if(pl==='custom'){
        const flow = currentSchedFlow();
        if(!flow.length){ toast('自定义编排至少勾选 1 个步骤','err'); break; }
        params.steps = flow;
      }
      postJSON('/api/tasks', {kind:'orchestration', params:params})
        .then(r=>{ toast('编排任务已提交：'+(r.task_id||''),'ok'); loadTasks(); })
        .catch(e=>toast('提交失败：'+e.message,'err'));
      break;
    }
    case 'schedtask-add': { openSchedTaskModal(null); break; }
    case 'schedtask-edit': {
      const t = (State.SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(t) openSchedTaskModal(t);
      break;
    }
    case 'schedtask-toggle': {
      const t = (State.SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(!t) break;
      api('/api/scheduled-tasks/'+encodeURIComponent(t.id),{method:'PUT',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:!t.enabled})})
        .then(()=>{ toast(t.enabled?'任务已停用':'任务已启用','ok');
          loadScheduledTasks().then(()=>rerenderView('tasksched')); })
        .catch(e=>toast('操作失败：'+e.message,'err'));
      break;
    }
    case 'schedtask-run': {
      postJSON('/api/scheduled-tasks/'+encodeURIComponent(btn.dataset.id)+'/run',{})
        .then(r=>{ toast('任务已提交：'+(r.task_id||''),'ok'); loadTasks(); })
        .catch(e=>toast('提交失败：'+e.message,'err'));
      break;
    }
    case 'schedtask-del': {
      const t = (State.SCHED_TASKS.tasks||[]).find(x=>x.id===btn.dataset.id);
      if(!t) break;
      modal('删除定时任务', `确认删除定时任务 <code>${esc(t.name)}</code>？仅删除定时器配置，不影响已采集数据与执行留痕，删除后不可恢复。`, ()=>{
        api('/api/scheduled-tasks/'+encodeURIComponent(t.id),{method:'DELETE'})
          .then(()=>{ toast('任务已删除','ok'); closeModal();
            loadScheduledTasks().then(()=>rerenderView('tasksched')); })
          .catch(e=>toast('删除失败：'+e.message,'err'));
      }, '删除');
      break;
    }
    case 'etf-add': { openEtfAddModal(); break; }
    case 'idx-add': { openIndexAddModal(); break; }
    case 'macro-add': { openMacroAddModal(); break; }
    case 'macro-remove': {
      const row = btn.closest('tr');
      const code = row?.querySelectorAll('td')[1]?.textContent?.trim();
      State.MACRO_INDS = (State.MACRO_INDS||[]).filter(r=>String(r[0]).trim()!==code);
      row?.remove(); toast('已从配置表删除宏观指标','info'); break;
    }
    case 'etf-tag-edit': {
      const code = btn?.dataset?.code;
      const idx = (State.ETF_CFG.items||[]).findIndex(x=>x.code===code);
      openEtfTagEditor(idx>=0?idx:Number(btn?.dataset?.i||0));
      break;
    }
    case 'etfcfg-filter': case 'etfcfg-reset': {
      if(act==='etfcfg-reset'){
        State.ETF_CFG_STATE.keyword=''; State.ETF_CFG_STATE.tag=''; State.ETF_CFG_STATE.page=1;
        const kwEl=view?.querySelector('[data-etfcfg-kw]'); if(kwEl) kwEl.value='';
        const tagEl=view?.querySelector('[data-etfcfg-tag]'); if(tagEl) tagEl.value='';
      } else {
        State.ETF_CFG_STATE.keyword=view?.querySelector('[data-etfcfg-kw]')?.value?.trim()||'';
        State.ETF_CFG_STATE.tag=view?.querySelector('[data-etfcfg-tag]')?.value||'';
        State.ETF_CFG_STATE.page=1;
      }
      renderEtfCfgTable();
      break;
    }
    case 'idx-row-remove': case 'etf-row-remove': {
      const isIdx=act==='idx-row-remove';
      const cfg=isIdx?State.INDEX_CFG:State.ETF_CFG;
      const row=btn.closest('tr');
      let code = btn?.dataset?.code;
      if(!code && btn.dataset.i!=null && cfg.items[Number(btn.dataset.i)]) code = cfg.items[Number(btn.dataset.i)].code;
      if(!code) code = row?.querySelector('td')?.textContent?.trim();
      cfg.items=cfg.items.filter(x=>x.code!==code);
      (isIdx?saveIndexConfigUI:saveEtfConfigUI)(view, true).then(()=>{
        if(act==='etf-row-remove') rerenderView('etfcfg');
        else if(isIdx) rerenderView('idxcfg');
        toast(`已删除标的 ${code}`,'ok');
      });
      break;
    }
    /* 预览 */
    case 'trade-tab': {
      // 日交易表名标签：切表只换 code 重取，不重建视图（保留滚动位置与筛选条件）
      const table = btn.dataset.table || 'exchange';
      const st = State.PREVIEW_STATE.trade; if(!st) break;
      st.code = table; st.page = 1; st.variety = ''; // 切表重置品种筛选（默认全部）
      document.querySelectorAll('[data-trade-tabs] .em-tab')
        .forEach(b=>b.classList.toggle('active', b.dataset.table===table));
      // 表头筛选条随表变化：仅股指期货表显示「品种」下拉
      const barHost = view?.querySelector('[data-preview-filter]');
      if(barHost) barHost.outerHTML = filterBar('trade');
      loadPreview('trade',{page:1,page_size:st.size,code:table,start:st.start,end:st.end,order:st.order,variety:''})
        .then(()=>{ renderPreviewTable('trade'); renderPreviewPager('trade'); });
      break;
    }
    case 'mktcap-filter': {
      const st = State.PREVIEW_STATE.mktcap; if(!st) break;
      const card = btn.closest('[data-trade-mktcap-card]');
      st.start = card?.querySelector('[data-mktcap-start]')?.value || '';
      st.end = card?.querySelector('[data-mktcap-end]')?.value || '';
      st.size = Number(card?.querySelector('[data-mktcap-size]')?.value) || st.size || 25;
      st.page = 1;
      loadPreview('mktcap',{page:1,page_size:st.size,start:st.start,end:st.end,order:st.order||'desc'})
        .then(()=>{ renderPreviewTable('mktcap'); renderPreviewPager('mktcap'); toast('筛选条件已应用','ok'); });
      break;
    }
    case 'mktcap-reset': {
      const st = State.PREVIEW_STATE.mktcap; if(!st) break;
      Object.assign(st,{page:1,start:'',end:'',order:'desc'});
      const card = btn.closest('[data-trade-mktcap-card]');
      if(card){
        const sEl=card.querySelector('[data-mktcap-start]'), eEl=card.querySelector('[data-mktcap-end]');
        if(sEl) sEl.value=''; if(eEl) eEl.value='';
        const szEl=card.querySelector('[data-mktcap-size]'); if(szEl) szEl.value=String(st.size||25);
      }
      loadPreview('mktcap',{page:1,page_size:st.size||25,start:'',end:'',order:'desc'})
        .then(()=>{ renderPreviewTable('mktcap'); renderPreviewPager('mktcap'); toast('已重置A股总市值筛选','info'); });
      break;
    }
    case 'financing-import': {
      const f = view?.querySelector('[data-financing-file]');
      if(!f?.files?.length){ toast('请先选择融资回报模板文件（.xlsx）','warn'); break; }
      const form = new FormData();
      form.append('file', f.files[0]);
      const btnEl = btn;
      if(btnEl) btnEl.disabled = true;
      setBusy(true,'融资回报导入'); appendLog(`[导入] 融资回报模板 ${f.files[0].name}`,'INFO');
      api('/api/import/financing',{method:'POST', body:form}).then(res=>{
        setBusy(false); if(btnEl) btnEl.disabled = false;
        appendLog(`[导入] 融资回报完成：新增 ${res.inserted} / 覆盖 ${res.updated} / 跳过合计 ${res.skipped_total}`,'OK');
        toast(`融资回报导入完成：新增 ${res.inserted} 行，覆盖 ${res.updated} 行，跳过合计 ${res.skipped_total} 行`,'ok');
        const fst = State.PREVIEW_STATE.financing;
        if(fst){
          fst.startYear=''; fst.endYear=''; fst.page=1; fst.table=fst.table||'market_total';
          loadPreview('financing',{table:fst.table, page:1, page_size:fst.size||25});
        }
      }).catch(err=>{
        setBusy(false); if(btnEl) btnEl.disabled = false;
        appendLog(`[导入] 融资回报失败：${err.message}`,'ERR');
        toast('导入失败：'+err.message,'err');
      });
      break;
    }
    /* 融资回报：页签切换 / 年份筛选重置 / 行增删改 */
    case 'financing-tab': {
      const st = State.PREVIEW_STATE.financing; if(!st) break;
      const table = btn.dataset.table || 'market_total';
      if(table === st.table) break;
      st.table = table; st.page = 1;
      loadPreview('financing',{table, page:1, page_size:st.size,
        start_year:st.startYear, end_year:st.endYear})
        .then(()=>rerenderView(State.curView));
      break;
    }
    case 'financing-reset': {
      const st = State.PREVIEW_STATE.financing; if(!st) break;
      st.startYear = ''; st.endYear = ''; st.page = 1;
      loadPreview('financing',{table:st.table, page:1, page_size:st.size})
        .then(()=>rerenderView(State.curView));
      toast('已重置年份区间','info');
      break;
    }
    case 'financing-add': openFinancingRowModal('add'); break;
    case 'financing-edit': openFinancingRowModal('edit', btn.dataset.year||''); break;
    case 'financing-row-cancel': closeModal(); break;
    case 'financing-row-save': saveFinancingRowModal(); break;
    case 'financing-delete': {
      const st = State.PREVIEW_STATE.financing; if(!st) break;
      const year = btn.dataset.year || '';
      const table = st.table;
      if(!year) break;
      const tabLabel = (st.tables||[]).find(t=>t.id===table)?.label || table;
      const wholeYear = table==='market_total';
      const msg = wholeYear
        ? `确认删除 <b>${esc(year)}</b> 整年数据？<br>市场总量汇总该年度全部指标，删除后 00_数据导入模板 中该年度全部指标一并移除，5 张表同步消失；此操作不可撤销。`
        : `确认删除 <b>${esc(year)}</b> 在「${esc(tabLabel)}」的数据？<br>仅移除本表展示的指标，其它表（如 IPO、定增、分红等）的数据不受影响；此操作不可撤销。`;
      modal('删除年度行', msg, ()=>{
        delJSON('/api/data/financing/rows', {table, year}).then(()=>{
          toast(wholeYear ? `已删除 ${year} 整年数据（5 张表同步）`
            : `已删除 ${year}「${tabLabel}」数据（其它表不受影响）`,'ok');
          if(st.startYear===year || st.endYear===year){ st.startYear=''; st.endYear=''; }
          st.page = 1;
          return loadPreview('financing',{table, page:1, page_size:st.size,
            start_year:st.startYear, end_year:st.endYear})
            .then(()=>rerenderView(State.curView));
        }).catch(e=>toast('删除失败：'+e.message,'err'));
      }, '确认删除');
      break;
    }
    case 'filter': {
      const bar=view?.querySelector('[data-preview-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('prev-','');
      const st=State.PREVIEW_STATE[kind]; if(!st) break;
      if(kind==='financing'){
        st.year = bar.querySelector('[data-filter-year]')?.value||'';
        st.category = bar.querySelector('[data-filter-category]')?.value||'';
        st.keyword = (bar.querySelector('[data-filter-keyword]')?.value||'').trim();
        st.size = Number(bar.querySelector('[data-filter-size]')?.value)||st.size;
        st.page = 1;
        loadPreview('financing',{page:1,page_size:st.size,year:st.year,category:st.category,keyword:st.keyword,order:st.order}).then(()=>{
          rerenderView(State.curView); toast('筛选条件已应用','ok');
        });
        break;
      }
      // 日交易没有代码输入框（表名由标签条切换），沿用当前表，别让「筛选」把表切回默认
      const codeEl=bar.querySelector('[data-filter-code]');
      st.code = codeEl ? (codeEl.value||'').trim() : (st.code||'exchange');
      st.variety = bar.querySelector('[data-filter-variety]')?.value||'';
      st.start=bar.querySelector('[data-filter-start]')?.value||'';
      st.end=bar.querySelector('[data-filter-end]')?.value||'';
      st.size=Number(bar.querySelector('[data-filter-size]')?.value)||st.size;
      st.page=1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety}).then(()=>{
        rerenderView(State.curView); toast('筛选条件已应用','ok');
      });
      break;
    }
    case 'filter-reset': {
      const bar=view?.querySelector('[data-preview-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('prev-','');
      const st=State.PREVIEW_STATE[kind]; if(!st) break;
      if(kind==='financing'){
        Object.assign(st,{page:1,year:'',category:'',keyword:'',order:'asc'});
        loadPreview('financing',{page:1,page_size:st.size,year:'',category:'',keyword:'',order:'asc'}).then(()=>{
          rerenderView(State.curView); toast('已重置融资回报筛选','info');
        });
        break;
      }
      if(kind==='tradepct'){
        // 交易计算页的权益溢价百分位：默认展示全部逐日历史，而不是只取最新交易日
        Object.assign(st,{page:1,code:'premium_percentile',variety:'',start:'',end:'',order:'desc'});
        loadPreview(kind,{page:1,page_size:st.size,code:'premium_percentile',start:'',end:'',order:'desc',variety:''}).then(()=>{
          rerenderView(State.curView); toast('已恢复全历史','info');
        });
        break;
      }
      Object.assign(st,{page:1,code:kind==='trade'?'exchange':'',variety:'',start:State.LAST,end:State.LAST});
      st.order='desc';
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:State.LAST,end:State.LAST,order:st.order,variety:''}).then(()=>{
        rerenderView(State.curView); toast('已恢复默认区间','info');
      });
      break;
    }
    case 'sort-date': {
      const kind = btn.dataset.kind || State.curView.replace('prev-','');
      const st = State.PREVIEW_STATE[kind]; if(!st) break;
      st.order = st.order==='asc' ? 'desc' : 'asc';
      st.page = 1;
      loadPreview(kind,{page:st.page,page_size:st.size,code:st.code,start:st.start,end:st.end,order:st.order,variety:st.variety})
        .then(()=>{ renderPreviewTable(kind); renderPreviewPager(kind); toast(`日期已切换为${st.order==='asc'?'升序':'降序'}`,'info'); });
      break;
    }
    /* 接口监控筛选 */
    case 'monitor-filter': {
      const bar=view?.querySelector('[data-monitor-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('mon-','');
      const st=State.MONITOR_STATE[kind]; if(!st) break;
      st.keyword=bar.querySelector('[data-mon-keyword]')?.value?.trim()||'';
      st.category=bar.querySelector('[data-mon-category]')?.value||'';
      st.subcode=bar.querySelector('[data-mon-subcode]')?.value||'';
      st.status=bar.querySelector('[data-mon-status]')?.value||'';
      st.start=bar.querySelector('[data-mon-start]')?.value||'';
      st.end=bar.querySelector('[data-mon-end]')?.value||'';
      st.size=Number(bar.querySelector('[data-mon-size]')?.value)||st.size;
      st.page=1;
      renderMonitorTable(kind); renderMonitorPager(kind);
      toast('筛选条件已应用','ok');
      break;
    }
    case 'monitor-reset': {
      const bar=view?.querySelector('[data-monitor-filter]'); if(!bar) break;
      const kind=bar.dataset.kind||State.curView.replace('mon-','');
      const st=State.MONITOR_STATE[kind]; if(!st) break;
      Object.assign(st,{page:1,keyword:'',run_type:'',category:'',subcode:'',start:State.WEEK_START,end:State.LAST});
      st.status='';
      rerenderView(State.curView); toast('已重置筛选（最近一周）','info');
      break;
    }
    case 'timing-filter': {
      const bar=view?.querySelector('[data-timing-filter]'); if(!bar) break;
      State.TIMING_STATE.keyword=bar.querySelector('[data-tm-keyword]')?.value?.trim()||'';
      State.TIMING_STATE.cache_status=bar.querySelector('[data-tm-cache]')?.value||'';
      State.TIMING_STATE.start=bar.querySelector('[data-tm-start]')?.value||'';
      State.TIMING_STATE.end=bar.querySelector('[data-tm-end]')?.value||'';
      State.TIMING_STATE.size=Number(bar.querySelector('[data-tm-size]')?.value)||25;
      State.TIMING_STATE.page=1;
      State.TIMING_SELECTED.clear();
      loadApiTiming().then(()=>{ renderTimingTable(); });
      toast('筛选条件已应用','ok');
      break;
    }
    case 'timing-reset': {
      Object.assign(State.TIMING_STATE,{page:1,size:25,keyword:'',cache_status:'',start:'',end:''});
      State.TIMING_SELECTED.clear();
      rerenderView(State.curView);
      loadApiTiming().then(()=>{ renderTimingTable(); });
      toast('已重置筛选','info');
      break;
    }
    case 'timing-delete': {
      deleteSelectedTiming();
      break;
    }
    case 'export': {
      const urls={macro:'/api/export/macro',etf:'/api/export/etf',index:'/api/export/index',full:'/api/export/full',monitor:'/api/export/monitor',apitiming:'/api/export/api-timing',derived:'/api/derived/export',etfcalc:'/api/export/etf'};
      const url=urls[btn.dataset.k];
      if(!url){ toast('未知导出类型','warn'); break; }
      toast('导出任务已提交，请稍后在输出文件查看','ok');
      let req;
      if(url.includes('derived/export')) req = api(url);
      else if(btn.dataset.k==='apitiming'){
        const qs=new URLSearchParams();
        const s=State.TIMING_STATE.start||TIMING_DEFAULT_START;
        if(s) qs.set('start',s);
        if(State.TIMING_STATE.end) qs.set('end',State.TIMING_STATE.end);
        req = postJSON(url+(qs.toString()?'?'+qs.toString():''), {});
      } else req = postJSON(url, {});
      req.then(()=>{ pollLiveOnce(); }).catch(err=>toast('导出失败：'+err.message,'err'));
      break;
    }
    case 'page-go': case 'page-first': case 'page-last': case 'page-prev': case 'page-next': setPagerActive(btn); break;
    /* 清理 */
    case 'clean-cat': {
      $$('[data-clean-cat] .seg-btn',view).forEach(x=>x.classList.toggle('active',x===btn));
      const sel=view?.querySelector('[data-clean-code]');
      const items = State.CATALOG[btn.dataset.cat]||[];
      if(sel) sel.innerHTML='<option value="">全部（该类别整体）</option>'+items.slice(0,80).map(x=>`<option value="${esc(x.code)}">${esc(x.name)}（${esc(x.code)}）</option>`).join('');
      break;
    }
    case 'clean-preview': {
      const p = cleanPayloadFrom(view);
      const r=view?.querySelector('[data-clean-result]');
      postJSON('/api/clean/preview', p).then(res=>{
        if(r) r.innerHTML=`预览结果：<b>将删除 ${res.matched} 行</b>（该类别当前共 ${res.total} 行）。此操作不可撤销。`;
        toast('已计算影响范围','warn');
      }).catch(err=>{ if(r) r.textContent='预览失败：'+err.message; });
      break;
    }
    case 'clean-exec': {
      const p = cleanPayloadFrom(view);
      postJSON('/api/clean/preview', p).then(pre=>{
        if(!pre.matched){ toast('无匹配数据，无需清理','info'); return; }
        modal('执行数据清理',`确认删除 ${pre.matched} 行数据？此操作不可撤销，且不影响配置、监控与导出记录。`,()=>{
          postJSON('/api/clean', {...p, confirm:true}).then(res=>{
            const r=activeView()?.querySelector('[data-clean-result]');
            if(r) r.innerHTML=`清理完成：<b>已删除 ${res.deleted} 行</b>，剩余 ${res.after} 行。`;
            toast(`数据清理完成 · 已删除 ${res.deleted} 行`,'ok');
            loadAllBase();
          }).catch(err=>toast('清理失败：'+err.message,'err'));
        },'确认清理');
      });
      break;
    }
    case 'clean-reset': {
      const r=view?.querySelector('[data-clean-result]');
      if(r) r.innerHTML='预览结果：<span class="hint">将删除 0 行（请先预览影响）。宏观指标计算表不在清理范围内。</span>';
      $$('input[type="date"]',view).forEach(x=>x.value=''); break;
    }
    /* 监控 */
    case 'monitor-clean-toggle': {
      const box=view?.querySelector('[data-monitor-clean]');
      if(box){ box.style.display = box.style.display==='none'?'block':'none'; toast(box.style.display==='none'?'已关闭清理面板':'已展开清理面板','info'); }
      break;
    }
    case 'mc-preview': {
      const p = monitorCleanPayload(view);
      const r=view?.querySelector('[data-mc-result]');
      postJSON('/api/monitor/clean/preview', p).then(res=>{
        if(r) r.innerHTML=`预览 <b>${res.matched}</b> 条接口监控记录将被删除（共 ${res.total||fmt(State.S.today_calls)} 条）。`;
        toast('已计算监控清理影响','warn');
      }).catch(err=>{ if(r) r.textContent='预览失败：'+err.message; });
      break;
    }
    case 'mc-exec': {
      const p = monitorCleanPayload(view);
      postJSON('/api/monitor/clean/preview', p).then(pre=>{
        modal('清理接口监控',`确认按当前口径删除 ${pre.matched} 条监控记录？`,()=>{
          postJSON('/api/monitor/clean', {...p, confirm:true}).then(res=>{
            const r=activeView()?.querySelector('[data-mc-result]');
            if(r) r.innerHTML=`已删除 <b>${res.deleted||pre.matched}</b> 条接口监控记录。`;
            toast('监控记录清理完成','ok'); loadAllBase();
          }).catch(err=>toast('清理失败：'+err.message,'err'));
        },'确认清理');
      });
      break;
    }
    case 'mc-reset': {
      const r=view?.querySelector('[data-mc-result]'); if(r){ r.className='clean-result'; r.textContent='—'; }
      break;
    }
    case 'range': applyQuickRange(btn); break;
    case 'dash-refresh': State.ETF_FLOW_CACHE.clear(); loadDashboard(true).then(()=>toast('图表已刷新','ok')); break;
    /* 宏观指标 / 交易计算 */
    case 'derived-month-step': case 'derived-month-now': {
      const inp = view?.querySelector('[data-derived-view-month]');
      let m = (inp?.value || State.DERIVED_MONTH || PREV_MONTH).slice(0,7);
      if(act==='derived-month-now') m = CURRENT_MONTH;
      else {
        const step = Number(btn.dataset.step||0);
        m = shiftMonth(m+'-01', step).slice(0,7);
      }
      if(inp) inp.value = m;
      State.DERIVED_MONTH = m;
      loadDerived(m);
      break;
    }
    case 'recalc-all': {
      // 全量重算可能耗时较久，异步提交后在任务中心跟踪进度
      submitJob('/api/derived/recompute', {month:'', code:'', async:true}, '宏观指标全量重算'); break;
    }
    /* 任务中心 */
    case 'task-refresh': loadTasks().then(()=>toast('任务列表已刷新','ok')); break;
    case 'task-filter': {
      State.TASK_STATE.filter = btn.dataset.filter || 'all';
      State.TASK_STATE.page = 1;   // 换筛选条件回到第一页，否则可能停在越界页
      loadTasks(); break;
    }
    case 'task-page': {
      const p = Number(btn.dataset.page||1);
      if(!Number.isFinite(p) || p<1 || p>State.TASK_STATE.pages) break;
      State.TASK_STATE.page = p; loadTasks(); break;
    }
    case 'task-pagesize': {
      State.TASK_STATE.pageSize = Number(btn.value||20);
      State.TASK_STATE.page = 1; loadTasks(); break;
    }
    case 'task-detail': openTaskDetail(btn.dataset.id); break;
    case 'task-cancel': {
      postJSON('/api/tasks/'+encodeURIComponent(btn.dataset.id)+'/cancel', {})
        .then(r=>{ toast(r.reason||'已请求取消','ok'); loadTasks(); })
        .catch(e=>toast('取消失败：'+e.message,'err'));
      break;
    }
    case 'task-force-stop': {
      const id = btn.dataset.id;
      // 详情弹窗打开时停掉 2s 自动刷新，避免把确认弹窗刷掉；确认后如需再打开详情
      const reopen = State.TASK_DETAIL_ID === id;
      stopTaskDetailTimer();
      modal('强制停止任务', `确认强制停止任务 <code>${esc(id)}</code>？<br>将立即把任务置为已取消并释放任务队列，后续排队任务可继续执行；已写入的数据不会回滚，正在阻塞的外部请求可能稍后才结束。`, ()=>{
        postJSON('/api/tasks/'+encodeURIComponent(id)+'/force-stop', {})
          .then(r=>{
            toast(r.reason||'已强制停止','ok'); loadTasks();
            if(reopen) openTaskDetail(id);
          })
          .catch(e=>toast('强制停止失败：'+e.message,'err'));
      }, '强制停止');
      break;
    }
    case 'exchange-cooldown-recover': {
      const market = btn.dataset.market || 'all';
      const label = market==='szse' ? '深交所' : (market==='sse' ? '上交所' : '交易所');
      const auto = market === 'szse';
      modal(auto ? '立即恢复采集' : '手动恢复采集',
        auto
          ? `确认提前解除${esc(label)}的采集失败冷却？<br>解除后下次采集（定时或手动）会重新请求${esc(label)}；<b>不会自动重跑本次失败任务</b>。若网络仍不可达，会再次失败并重新进入冷却。`
          : `确认解除${esc(label)}的采集失败冷却？<br>解除后下次采集（定时或手动）会重新请求${esc(label)}；若网络仍不可达，会再次失败并重新进入冷却。`,
        ()=>{
        postJSON('/api/tasks/exchange-cooldown/recover', {market})
          .then(r=>{ toast(r.reason||'已手动恢复','ok'); loadTasks(); })
          .catch(e=>toast('恢复失败：'+e.message,'err'));
      }, auto ? '立即恢复' : '手动恢复');
      break;
    }
    case 'task-retry': {
      const mode = btn.dataset.mode === 'resume' ? 'resume' : 'restart';
      postJSON('/api/tasks/'+encodeURIComponent(btn.dataset.id)+'/retry?mode='+mode, {})
        .then(r=>{
          if(mode==='resume'){
            const at = Number(r.resume_from ?? 0) + 1;
            toast(`已从第 ${at} 步续跑：${r.task_id||''}`,'ok');
          } else {
            toast('已重头重跑：'+(r.task_id||''),'ok');
          }
          loadTasks();
        })
        .catch(e=>toast((mode==='resume'?'续跑失败：':'重跑失败：')+e.message,'err'));
      break;
    }
    case 'task-delete': {
      if(btn.disabled) return;   // 最近一周任务置灰，后端也会兜底拒绝
      const id = btn.dataset.id;
      modal('删除任务记录', `确认删除任务 <code>${esc(id)}</code>？仅删除执行留痕，不改动任何采集原数据，删除后不可恢复。当天定时调度记录被删后，重启时冷却依据消失，可能重复触发一次。`, ()=>{
        postJSON('/api/tasks/'+encodeURIComponent(id)+'/delete', {})
          .then(()=>{ toast('任务记录已删除','ok'); loadTasks(); })
          .catch(e=>toast('删除失败：'+e.message,'err'));
      }, '删除');
      break;
    }
    case 'recalc-month': case 'recalc-code': {
      const m = view?.querySelector('[data-derived-recalc-month]')?.value||State.DERIVED_MONTH;
      const code = view?.querySelector('select')?.value||'';
      submitJob('/api/derived/recompute', {month:act==='recalc-month'?m:'', code:act==='recalc-code'?code:''}, act==='recalc-month'?'宏观指标按月重算':'宏观指标按指标重算');
      break;
    }
    case 'etfcalc-refresh': loadEtfCalc().then(()=>toast('ETF 计算已按当前日期范围刷新','ok')); break;
    case 'etfcalc-export': downloadEtfCalcCsv(); break;
    case 'trade-recalc-all': submitJob('/api/trade/recompute', {full:true, async:true}, '交易指标全量重算'); break;
    case 'trade-recalc-date': {
      const d = view?.querySelector('[data-trade-recalc-date]')?.value||State.LAST;
      submitJob('/api/trade/recompute', {trade_date:d, async:true}, `交易指标重算(${d})`); break;
    }
    /* 表格内操作 */
    case 'row-expand': case 'monitor-expand': case 'retry-one': case 'etf-share-detail': case 'download': handleTableAction(act,btn); break;
    /* 权限管理 */
    case 'auth-login': showLoginModal(); break;
    case 'auth-login-submit': submitLogin(); break;
    case 'auth-change-password': showChangePasswordModal(); break;
    case 'auth-change-password-submit': submitChangePassword(); break;
    case 'auth-logout':
      api('/api/auth/logout',{method:'POST'}).catch(()=>{}).finally(()=>location.reload());
      break;
    case 'user-add': showUserModal(); break;
    case 'user-edit': {
      const uid = Number(btn.dataset.id||0);
      showUserModal(State.AUTH_USERS.find(u=>u.id===uid));
      break;
    }
    case 'user-save': saveUser(btn); break;
    case 'user-reset': showResetModal(btn.dataset.id); break;
    case 'user-reset-save': resetUserPassword(btn); break;
    case 'user-delete': {
      const uid = Number(btn.dataset.id||0);
      const u = State.AUTH_USERS.find(x=>x.id===uid);
      modal('删除用户', `确定删除用户「${esc(u?.username||'')}」吗？此操作不可恢复。`, async ()=>{
        try{ await api('/api/users/'+uid,{method:'DELETE'}); toast('用户已删除','ok'); loadUsers(); }
        catch(e){ toast('删除失败：'+e.message,'err'); }
      }, '删除');
      break;
    }
    /* 弹窗 */
    case 'modal-cancel': closeModal(); break;
    case 'modal-ok': { const cb=byId('modalRoot')._onOk; closeModal(); if(cb) cb(); break; }
    default: toast(`操作已触发：${act}`,'info');
  }
}
