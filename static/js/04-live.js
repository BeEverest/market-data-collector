/* ===== 04-live.js · 实时监控日志（/api/live-logs + /api/jobs） =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 实时监控日志（真实 /api/live-logs + /api/jobs） ---------------- */
/* 日志时间戳统一「日期 + 时间」：新日志后端已带完整日期；旧日志只有 HH:MM:SS，按当天补齐显示。 */
function logTimeText(ts){
  const raw = String(ts||'').trim();
  if(/^\d{2}:\d{2}:\d{2}$/.test(raw)){
    const d = new Date();
    return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${raw}`;
  }
  return raw || nowStamp();
}
function logLineHtml(text, level, ts){
  return `<div class="log-line"><span class="t">${esc(logTimeText(ts))}</span> <span class="${level}">${esc(text)}</span></div>`;
}
function appendLog(text, level='INFO', logTime){
  // 优先用日志记录时间（后端落库时刻），仅本地事件无记录时间时才回退到浏览器当前时间
  const ts = logTimeText(logTime || nowStamp());
  // 先入内存缓冲（含未落盘的本地事件），视图重建后可原样回放
  State.LIVE_LOG_BUFFER.push({text, level, ts});
  if(State.LIVE_LOG_BUFFER.length > LIVE_DOM_LIMIT) State.LIVE_LOG_BUFFER.splice(0, State.LIVE_LOG_BUFFER.length - LIVE_DOM_LIMIT);
  const body = byId('logBody'); if(!body) return;
  body.insertAdjacentHTML('beforeend', logLineHtml(text, level, ts));
  const strip = byId('logMarquee'); if(strip){ strip.className = level; strip.textContent = text; }
  const wrap = byId('logBodyWrap'); if(wrap && byId('logAutoScroll')?.checked) wrap.scrollTop = wrap.scrollHeight;
}
/* renderViews() 重建 DOM 后把缓冲中的日志一次性回放，避免面板空白。 */
function replayLiveLogs(){
  const body = byId('logBody'); if(!body) return;
  body.innerHTML = State.LIVE_LOG_BUFFER.map(e=>logLineHtml(e.text, e.level, e.ts)).join('');
  const last = State.LIVE_LOG_BUFFER[State.LIVE_LOG_BUFFER.length - 1];
  const strip = byId('logMarquee'); if(strip && last){ strip.className = last.level; strip.textContent = last.text; }
  const wrap = byId('logBodyWrap'); if(wrap && byId('logAutoScroll')?.checked) wrap.scrollTop = wrap.scrollHeight;
}
/* 前端面板最多保留 10000 行，与后端文件/缓冲上限一致 */
function trimLogBody(){
  const body = byId('logBody'); if(!body) return;
  const lines = body.querySelectorAll('.log-line');
  const excess = lines.length - LIVE_DOM_LIMIT;
  for(let i=0; i<excess; i++) lines[i].remove();
}
function setBusy(busy, label){
  const badge = $('#hdStatus'); if(!badge) return;
  badge.textContent = busy ? '任务正在运行' : '系统正常';
  badge.parentElement.classList.toggle('busy', !!busy);
}
/* 轮询 live-logs 增量写入日志面板 */
async function pollLiveOnce(){
  try {
    const res = await api('/api/live-logs?after=' + State.liveLogSeq);
    const lines = res.logs || [];
    // 服务重启后可能一次取回上万行，只渲染最近 500 行，序号仍推进到最新
    const render = lines.length > 500 ? lines.slice(-500) : lines;
    render.forEach(l=>{
      const lv = String(l.level||'INFO').toUpperCase();
      appendLog(l.text || l.message || '', ['INFO','OK','WARN','ERROR'].includes(lv)?lv:'INFO', l.time);
    });
    if(lines.length) State.liveLogSeq = lines[lines.length-1].seq || State.liveLogSeq;
    trimLogBody();
  } catch {}
}
/* 任务终态：取消也必须结束轮询，否则顶部状态会一直停在「任务正在运行」。 */
const JOB_TERMINAL_STATUSES = new Set(['done','success','finished','failed','error','completed','cancelled']);
function isJobTerminal(st){ return JOB_TERMINAL_STATUSES.has(String(st||'').toLowerCase()); }
/* 提交任务并轮询 job 直到完成 */
async function submitJob(url, payload, label){
  setBusy(true, label);
  appendLog(`[${label}] 任务已提交`, 'INFO');
  try {
    const res = await postJSON(url, payload);
    // 异步数据处理任务返回 task_id，采集任务返回 job_id，两者都按任务轮询
    const jobId = res.task_id || res.job_id;
    appendLog(`[${label}] 已生成 job_id=${jobId||'—'}`, 'INFO');
    await pollLiveOnce();
    if(!jobId){ setBusy(false); toast(`${label}已提交（无任务句柄）`,'ok'); loadStatus(); return; }
    const timer = setInterval(async ()=>{
      try {
        const job = await api('/api/jobs/' + encodeURIComponent(jobId));
        await pollLiveOnce();
        const st = String(job.status||'');
        if(isJobTerminal(st)){
          clearInterval(timer); setBusy(false);
          const cancelled = /cancel/i.test(st);
          const ok = !cancelled && !/fail|error/i.test(st);
          const word = cancelled ? '已取消' : (ok ? '完成' : '失败');
          appendLog(`[${label}] 任务${word}（status=${st}）`, ok?'OK':'ERROR');
          toast(`${label}${word}`, ok?'ok':'err');
          await Promise.allSettled([loadStatus(), loadMonitor(), loadDashboard(true)]);
          // 交易计算完成后，刷新本页权益溢价百分位表与A股总市值（沪深）明细表
          if(State.curView==='tradecalc'){
            const mst = State.PREVIEW_STATE.mktcap || {};
            Promise.all([
              loadPreview('tradepct'),
              loadPreview('mktcap',{page:mst.page||1,page_size:mst.size||25,start:mst.start||'',end:mst.end||'',order:mst.order||'desc'}),
            ]).then(()=>{
              renderPreviewTable('tradepct'); renderPreviewPager('tradepct');
              renderPreviewTable('mktcap'); renderPreviewPager('mktcap');
            });
          }
        }
      } catch(e){ clearInterval(timer); setBusy(false); toast(`${label}查询失败：${e.message}`,'err'); }
    }, 1200);
  } catch(e){ setBusy(false); toast(`${label}提交失败：${e.message}`,'err'); appendLog(`[${label}] 提交失败：${e.message}`,'ERROR'); }
}