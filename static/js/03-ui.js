/* ===== 03-ui.js · 反馈组件：toast / modal / 通用交互 =====
 * 传统 script 顺序加载，共享 window 作用域；运行期状态见 00-state.js 的 State。
 */
/* ---------------- 反馈组件 ---------------- */
function toast(msg, type='info'){
  const box = byId('toastBox');
  const ic = {info:'info-circle', ok:'circle-check', warn:'alert-triangle', err:'circle-x'}[type] || 'info-circle';
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `<i class="ti ti-${ic}"></i><div>${esc(msg)}</div>`;
  box.appendChild(el);
  setTimeout(()=>{ el.style.opacity='0'; el.style.transform='translateX(16px)'; setTimeout(()=>el.remove(), 260); }, 3400);
}
function modal(title, body, onOk, okText='确认'){
  const root = byId('modalRoot');
  root.innerHTML = `<div class="modal-mask"><div class="modal-box">
    <div class="modal-head"><i class="ti ti-help-circle" style="color:var(--blue)"></i>${esc(title)}</div>
    <div class="modal-body">${body}</div>
    <div class="modal-foot"><button class="btn btn-sm" data-act="modal-cancel">取消</button><button class="btn btn-primary btn-sm" data-act="modal-ok">${esc(okText)}</button></div>
  </div></div>`;
  root._onOk = onOk;
}
function closeModal(){
  if(typeof stopTaskDetailTimer === 'function') stopTaskDetailTimer();
  byId('modalRoot').innerHTML = '';
}

/* ETF 分组标签：可多选枚举（与后端 /api/etf/config 的 tag_options 保持一致，作为回退） */
const ETF_TAG_OPTIONS = ["汇金", "上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板", "黄金", "宽基"];
function openEtfTagEditor(idx){
  const item = (State.ETF_CFG.items||[])[idx]; if(!item) return;
  const opts = State.ETF_CFG.tag_options||ETF_TAG_OPTIONS;
  const cur = item.tags||[];
  const curSet = new Set(cur);
  // 配置中已有的非枚举标签也一并展示，避免编辑其它标的时静默丢失
  const extra = cur.filter(t=>!opts.includes(t));
  const all = [...opts, ...extra];
  State.ETF_TAG_EDIT_PICK = cur.slice();
  const body = `<div class="etf-tag-picker" style="display:flex;flex-wrap:wrap;gap:9px 16px;padding:4px 0">
    ${all.map(t=>`<label style="display:inline-flex;align-items:center;gap:5px;font-size:13px;cursor:pointer"><input type="checkbox" value="${esc(t)}" ${curSet.has(t)?'checked':''} style="width:auto"> ${esc(t)}${extra.includes(t)?' <small style="color:#8fa6c4">(历史)</small>':''}</label>`).join('')}
  </div><p class="hint" style="margin-top:10px">可多选，保存后立即写入配置；看板「汇金」「黄金」「宽基」维度按此标签归类。</p>`;
  modal(`配置标签 · ${item.code}${item.name?' '+item.name:''}`, body, ()=>{
    item.tags = State.ETF_TAG_EDIT_PICK.slice();
    saveEtfConfigUI(byId('v-etfcfg'), true).then(ok=>{
      if(ok){ rerenderView('etfcfg'); toast(`已更新 ${item.code} 的标签`,'ok'); }
    });
  }, '保存标签');
  byId('modalRoot').querySelectorAll('.etf-tag-picker input').forEach(el=>{
    el.addEventListener('change', ()=>{
      State.ETF_TAG_EDIT_PICK = [...byId('modalRoot').querySelectorAll('.etf-tag-picker input:checked')].map(x=>x.value);
    });
  });
}

/* 新增 ETF：代码 / 名称 / 标签(多选) / 上市日期 一次填齐，全部写入 SQLite */
function openEtfAddModal(preCode=''){
  const opts = State.ETF_CFG.tag_options||ETF_TAG_OPTIONS;
  State.ETF_ADD_DRAFT = {code:preCode||'', name:'', listing:'', tags:[]};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:70px">基金代码</span><input class="prec-input" data-add-code maxlength="6" placeholder="6 位基金代码" value="${esc(preCode)}" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:70px">基金名称</span><input class="prec-input" data-add-name placeholder="如：沪深300ETF华泰" style="flex:1"></label>
    <div style="font-size:13px"><div style="margin-bottom:6px">分组标签 <span class="hint">（可多选）</span></div>
      <div class="etf-tag-picker" style="display:flex;flex-wrap:wrap;gap:8px 14px">
      ${opts.map(t=>`<label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer"><input type="checkbox" value="${esc(t)}" style="width:auto"> ${esc(t)}</label>`).join('')}
      </div></div>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:70px">上市日期</span><input class="prec-input" type="date" data-add-listing style="flex:1"><span class="hint">可留空</span></label>
  </div>`;
  modal('新增 ETF 标的', body, ()=>{
    const {code, name, listing, tags} = State.ETF_ADD_DRAFT;
    if(!/^\d{1,6}$/.test(code)){ toast('请输入 1~6 位数字的基金代码','warn'); return; }
    const normalized = code.padStart(6,'0');
    if((State.ETF_CFG.items||[]).some(x=>x.code===normalized)){ toast(`${normalized} 已存在`,'warn'); return; }
    if(!name){ toast('请填写基金名称','warn'); return; }
    // 一次性构造完整标的并整体提交，确保四项都落到 SQLite
    State.ETF_CFG.items = State.ETF_CFG.items||[];
    State.ETF_CFG.items.push({code:normalized, name, listing_date:listing, tags});
    saveEtfConfigUI(byId('v-etfcfg'), true).then(ok=>{
      if(ok){ rerenderView('etfcfg'); toast(`已新增 ${normalized} ${name}`,'ok'); }
      else { State.ETF_CFG.items = State.ETF_CFG.items.filter(x=>x.code!==normalized); rerenderView('etfcfg'); }
    });
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.ETF_ADD_DRAFT.code = (root.querySelector('[data-add-code]')?.value||'').trim();
    State.ETF_ADD_DRAFT.name = (root.querySelector('[data-add-name]')?.value||'').trim();
    State.ETF_ADD_DRAFT.listing = (root.querySelector('[data-add-listing]')?.value||'').trim();
    State.ETF_ADD_DRAFT.tags = [...root.querySelectorAll('.etf-tag-picker input:checked')].map(x=>x.value);
  };
  root.querySelectorAll('input').forEach(el=>{
    el.addEventListener('input', sync);
    el.addEventListener('change', sync);
  });
  root.querySelector('[data-add-code]')?.focus();
}

/* 新增宏观指标：代码/名称/类别/数据源/频率 弹窗填写 */
function openMacroAddModal(){
  State.MACRO_ADD_DRAFT = {code:'', name:'', cat:'', src:'', freq:''};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">指标代码</span><input class="prec-input" data-m-code placeholder="如：M1_YOY" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-m-name placeholder="如：M1 同比" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">类别</span><input class="prec-input" data-m-cat placeholder="如：金融/景气" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">数据源</span><input class="prec-input" data-m-src placeholder="如：央行/同花顺" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">频率</span><input class="prec-input" data-m-freq placeholder="月 / 季 / 日" value="月" style="flex:1"></label>
  </div>`;
  modal('新增宏观指标', body, ()=>{
    const d = State.MACRO_ADD_DRAFT;
    const code = (d.code||'').trim(), name = (d.name||'').trim();
    if(!code || !name){ toast('请填写指标代码与名称','warn'); return; }
    if((State.MACRO_INDS||[]).some(r=>String(r[0]).trim()===code)){ toast(`${code} 已存在`,'warn'); return; }
    State.MACRO_INDS.push([code, name, (d.cat||'').trim()||'自定义', (d.src||'').trim()||'手动', (d.freq||'').trim()||'月']);
    rerenderView('maccfg');
    toast(`已加入配置表：${name}`,'ok');
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.MACRO_ADD_DRAFT.code = (root.querySelector('[data-m-code]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.name = (root.querySelector('[data-m-name]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.cat = (root.querySelector('[data-m-cat]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.src = (root.querySelector('[data-m-src]')?.value||'').trim();
    State.MACRO_ADD_DRAFT.freq = (root.querySelector('[data-m-freq]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-m-code]')?.focus();
}

/* 新增指数标的：代码/名称 弹窗填写 */
const INDEX_PRESETS = [
  ['000001','上证指数'], ['000300','沪深300'], ['000688','科创50'], ['399006','创业板指'],
  ['000905','中证500'], ['000852','中证1000'], ['000016','上证50'],
  ['399001','深证成指'], ['399330','深证100'],
  ['990001','COMEX黄金'], ['990002','美元指数'],
];
function indexPresetOptions(){
  // 常用预设 + 后端目录里尚未配置的标的（如新增的 COMEX）；已配置的不再重复列出。
  // 目录外代码仍可手填，后端按 000/399 前缀推断交易所后即可采集。
  const used = new Set((State.INDEX_CFG.items||[]).map(x=>String(x.code).padStart(6,'0')));
  const seen = new Set();
  const out = [];
  (INDEX_PRESETS||[]).forEach(([c,n])=>{ if(!used.has(c)&&!seen.has(c)){ seen.add(c); out.push([c,n]); } });
  ((State.CATALOG&&State.CATALOG.index)||[]).forEach(x=>{
    const c = String(x.code||'').padStart(6,'0');
    if(c && !used.has(c) && !seen.has(c)){ seen.add(c); out.push([c, x.name||c]); }
  });
  return out.map(([c,n])=>`<option value="${c}|${n}">${c} ${n}</option>`).join('');
}
function openIndexAddModal(){
  State.INDEX_ADD_DRAFT = {code:'', name:''};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">常用</span>
      <select class="form-select" data-idx-preset style="flex:1"><option value="">— 自定义 —</option>${indexPresetOptions()}</select></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">指数代码</span><input class="prec-input" data-i-code placeholder="6 位代码，如 399330" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-i-name placeholder="如：深证100" style="flex:1"></label>
    <p class="hint" style="margin:0">支持 000 / 399 开头的 A 股指数（新浪日线），以及目录内标的（COMEX黄金 990001、美元指数 990002）；新增后到「采集控制台 · 精确采集」补历史，看板叠加下拉随数据出现。</p>
  </div>`;
  modal('新增指数标的', body, ()=>{
    const d = State.INDEX_ADD_DRAFT;
    const code = (d.code||'').trim(), name = (d.name||'').trim();
    if(!/^\d{1,6}$/.test(code)){ toast('请输入 1~6 位数字的指数代码','warn'); return; }
    const normalized = code.padStart(6,'0');
    const inCatalog = ((State.CATALOG&&State.CATALOG.index)||[]).some(
      x=>String(x.code||'').padStart(6,'0')===normalized);
    if(!inCatalog && !/^(000|399)/.test(normalized)){
      toast('仅支持 000 / 399 开头的 A 股指数，或目录内标的（COMEX黄金 990001 / 美元指数 990002）','warn'); return;
    }
    if((State.INDEX_CFG.items||[]).some(x=>x.code===normalized)){ toast(`${normalized} 已存在`,'warn'); return; }
    State.INDEX_CFG.items = State.INDEX_CFG.items||[];
    State.INDEX_CFG.items.push({code:normalized, name:name||normalized, tags:[]});
    State.INDEX_CFG.names = Object.assign({}, State.INDEX_CFG.names||{}, {[normalized]: name||''});
    // quiet=true 避免与「已新增」重复提示；失败用 onFail 单独弹后端原因，
    // 不能像以前那样静默回滚——用户只会看到列表没变，无从判断是代码不支持还是网络问题。
    saveIndexConfigUI(byId('v-idxcfg'), true, e=>toast('新增失败：'+e.message, 'err')).then(ok=>{
      if(ok){ rerenderView('idxcfg'); toast(`已新增 ${normalized} ${name||''}`,'ok'); }
      else {
        State.INDEX_CFG.items = State.INDEX_CFG.items.filter(x=>x.code!==normalized);
        delete State.INDEX_CFG.names?.[normalized];
        rerenderView('idxcfg');
      }
    });
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.INDEX_ADD_DRAFT.code = (root.querySelector('[data-i-code]')?.value||'').trim();
    State.INDEX_ADD_DRAFT.name = (root.querySelector('[data-i-name]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-idx-preset]')?.addEventListener('change', e=>{
    const [c,n] = String(e.target.value||'').split('|');
    if(c){ root.querySelector('[data-i-code]').value=c; root.querySelector('[data-i-name]').value=n||''; sync(); }
  });
  root.querySelector('[data-i-code]')?.focus();
}

/* 新增交易配置：代码 / 名称 / 接口 / 单位 / 粒度 弹窗填写，仅接受交易源目录内代码 */
function openTradeAddModal(){
  const cat = State.TRADE_CFG.catalog||[];
  const chosen = new Set(State.TRADE_CFG.sources||[]);
  const avail = cat.filter(x=>!chosen.has(x.code));
  State.TRADE_ADD_DRAFT = {code:avail[0]?.code||'', name:'', iface:'', unit:'', granularity:'交易日'};
  const body = `<div class="etf-add-form" style="display:grid;gap:10px;padding:2px 0">
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">选择源</span>
      <select class="form-select" data-t-preset style="flex:1"><option value="">— 自定义填写 —</option>${avail.map(x=>`<option value="${esc(x.code)}">${esc(x.code)} · ${esc(x.name)}</option>`).join('')}</select></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">源代码</span><input class="prec-input" data-t-code placeholder="如：breadth" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">名称</span><input class="prec-input" data-t-name placeholder="如：市场宽度（涨跌家数）" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">接口</span><input class="prec-input" data-t-iface placeholder="采集接口" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">单位</span><input class="prec-input" data-t-unit placeholder="如：家 / % / 亿元" style="flex:1"></label>
    <label style="display:flex;align-items:center;gap:8px;font-size:13px"><span style="width:64px">粒度</span><input class="prec-input" data-t-gran placeholder="交易日" value="交易日" style="flex:1"></label>
    <p class="hint" style="margin:0">仅支持交易源目录内的代码（${cat.map(x=>esc(x.code)).join(' / ')}）；描述字段供核对，最终按代码保存。</p>
  </div>`;
  modal('新增交易配置', body, ()=>{
    const d = State.TRADE_ADD_DRAFT;
    const code = (d.code||'').trim();
    const item = cat.find(x=>x.code===code);
    if(!code){ toast('请填写源代码','warn'); return; }
    if(!item){ toast(`未知交易源：${code}；可选 ${cat.map(x=>x.code).join('/')}`,'warn'); return; }
    if((State.TRADE_CFG.sources||[]).includes(code)){ toast(`${code} 已配置`,'warn'); return; }
    State.TRADE_CFG.sources = [...(State.TRADE_CFG.sources||[]), code];
    rerenderView('tradecfg');
    toast(`已添加交易配置：${code} ${item.name}（点「保存配置」后生效）`,'ok');
  }, '确认新增');
  const root = byId('modalRoot');
  const sync = ()=>{
    State.TRADE_ADD_DRAFT.code = (root.querySelector('[data-t-code]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.name = (root.querySelector('[data-t-name]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.iface = (root.querySelector('[data-t-iface]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.unit = (root.querySelector('[data-t-unit]')?.value||'').trim();
    State.TRADE_ADD_DRAFT.granularity = (root.querySelector('[data-t-gran]')?.value||'').trim();
  };
  root.querySelectorAll('input').forEach(el=>{ el.addEventListener('input',sync); el.addEventListener('change',sync); });
  root.querySelector('[data-t-preset]')?.addEventListener('change', e=>{
    const it = cat.find(x=>x.code===e.target.value);
    if(it){
      root.querySelector('[data-t-code]').value = it.code;
      root.querySelector('[data-t-name]').value = it.name||'';
      root.querySelector('[data-t-iface]').value = it.iface||'';
      root.querySelector('[data-t-unit]').value = it.unit||'';
      root.querySelector('[data-t-gran]').value = it.granularity||'';
    }
    sync();
  });
  root.querySelector('[data-t-code]')?.focus();
}
