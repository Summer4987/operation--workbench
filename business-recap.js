(() => {
  const host = document.getElementById('businessRecap');
  if (!host) return;
  const esc = x => String(x).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = x => x == null ? '—' : x.toLocaleString('zh-CN',{maximumFractionDigits:2});
  const sign = x => (x>0?'+':'')+num(x);
  const color = x => x>0?'br-up':x<0?'br-down':'';
  const delta = x => `<b class="${color(x)}">${sign(x)}</b>`;
  const rate = k => /conversion|repurchase/.test(k);
  const value = (k,x) => x == null ? '—' : rate(k) ? num(x*100)+'%' : num(x);
  let data, index=0, filter='重点', openStore='';
  const tip = r => esc(r.tip || data.actions[r.action]);
  const label = r => r.day.slice(5)+' '+r.period+(r.stamp?' '+r.stamp:'');
  function explain(r) {
    const p=r.parts.find(x=>r.summary.startsWith(x.platform));
    if(r.diff===0)return '总单量持平，留意平台间的增减。';
    if(!p)return '缺少完整的同店同期记录，暂不判断涨跌原因。';
    const a=p.now,b=p.base, notes=[];
    const change=k=>a[k]!=null&&b[k]!=null?a[k]-b[k]:null;
    if(p.driver)notes.push(p.driver+'变化估算贡献 '+sign(p.impacts[p.driver])+' 单');
    for(const [key,title] of [['new_customer_orders','新客'],['old_customer_orders','老客']]){
      const d=change(key);
      if(d!=null)notes.push(title+' '+sign(d)+' 单');
    }
    if(change('roi')!=null)notes.push('估算推广回报 '+num(b.roi)+' → '+num(a.roi));
    if(change('profit')!=null)notes.push('毛利 '+sign(change('profit'))+' 元');
    if(a.negative)notes.push('样本差评 '+num(a.negative)+' 条');
    if(a.complaints)notes.push('客诉 '+num(a.complaints)+' 次');
    if(!notes.length)return '暂无可比的转化和客群明细，具体原因待核实。';
    return esc(p.platform)+' · '+notes.join('，')+'。';
  }
  function evidence(p) {
    const a=p.now,b=p.base;
    const rows=Object.entries(data.fields).filter(([k])=>a[k]!=null||b[k]!=null).map(([k,title])=>{
      const diff = a[k]!=null && b[k]!=null ? a[k]-b[k] : null;
      const change = diff==null?'—':rate(k)?sign(diff*100)+'点':sign(diff);
      return `<tr><td>${esc(title)}</td><td>${value(k,b[k])}</td><td>${value(k,a[k])}</td><td>${change}</td></tr>`;
    }).join('');
    return `<article><strong>${esc(p.platform)}　${delta(p.diff)} 单</strong>
      ${rows?`<table><thead><tr><th>指标</th><th>上周</th><th>本期</th><th>变化</th></tr></thead><tbody>${rows}</tbody></table>`:'<p>暂无记录</p>'}
      ${Object.keys(p.impacts).length?`<p>估算单量贡献 · ${Object.entries(p.impacts).map(([k,v])=>esc(k)+' '+sign(v)).join(' / ')}</p>`:''}
      ${a.samples||b.samples?`<p>评价样本 · 上周 ${num(b.samples)} 条，本期 ${num(a.samples)} 条</p>`:''}</article>`;
  }
  function candidate(r){
    return r.diff>0 && r.parts.some(p=>r.summary.startsWith(p.platform)&&p.diff>0&&p.driver)
      && r.parts.every(p=>p.now.profit!=null&&p.base.profit!=null)
      && r.parts.reduce((sum,p)=>sum+p.now.profit-p.base.profit,0)>0;
  }
  function library(){
    const days=data.reports.slice(index).filter(x=>x.period==='全天').slice(0,7);
    const history=new Map();
    for(const day of days){
      for(const s of day.stores.filter(candidate)){
        const group=history.get(s.store)||[];
        group.push({s,day});
        history.set(s.store,group);
      }
    }
    const entries=[...history.values()].sort((a,b)=>b.length-a.length).map(group=>{
      const {s,day}=group[0];
      const profit=s.parts.reduce((sum,p)=>sum+p.now.profit-p.base.profit,0);
      return `<button data-day="${data.reports.indexOf(day)}" data-store="${esc(s.store)}">
        <strong>${esc(s.store)} · ${group.length} 次入选</strong>　${label(day)}　${delta(s.diff)} 单　毛利 +¥${num(profit)}
        <div>${esc(s.summary)} · ${tip(s)}</div></button>`;
    });
    return `<p>近 ${days.length} 期全天复盘中，订单和毛利同时增长且主要平台有可比漏斗数据的门店。展示最近一次入选。先核实动作，再选相似店验证。</p>
      <div class="br-library">${entries.join('')||'暂无符合条件的案例'}</div>`;
  }
  function store(r,report,previous) {
    const old=previous?.stores.find(s=>s.store===r.store);
    const k='recap:'+report.day+report.period+r.store;
    let saved='';
    try {saved=localStorage.getItem(k);} catch {}
    return `<details ${openStore===r.store?'open':''}>
      <summary><strong>${esc(r.store)}</strong><span>${num(r.orders)} 单</span><span>${delta(r.diff)} 单</span><span>${esc(r.summary)}</span></summary>
      <div class="br-body"><p>${explain(r)}</p><div class="br-tip"><strong>建议 · ${esc(r.action)}</strong>　${tip(r)}</div>
      <p>昨日 ${num(r.yesterday)} 单　近四周同日中位数 ${num(r.median)} 单　近七天 ${num(r.week)} 单 / 前七天 ${num(r.lastWeek)} 单</p>
      <div class="br-pair">${r.parts.map(evidence).join('')}</div>
      ${old?`<p>上次同类复盘（${label(previous)}）· ${tip(old)}。当时较上周 ${sign(old.diff)} 单，本次 ${sign(r.diff)} 单。</p>`:''}
      <label>跟进状态（仅本机） <select data-track="${esc(k)}">${['待跟进','已处理','继续观察','暂不处理'].map(t=>`<option ${saved===t?'selected':''}>${t}</option>`).join('')}</select></label></div></details>`;
  }
  function render(){
    const r=data.reports[index], all=r.stores;
    const previous=data.reports.slice(index+1).find(x=>x.period===r.period);
    const [orders,diff]=r.metrics.orders, base=orders-diff;
    const up=all.filter(x=>x.diff>0),down=all.filter(x=>x.diff<0);
    const cases=up.filter(candidate);
    const dailyIndex=data.reports.findIndex((x,i)=>i>=index&&x.period==='全天');
    const focus=(title,s)=>s?`<button class="br-focus" data-store="${esc(s.store)}"><small>${title}　</small><strong>${esc(s.store)} ${delta(s.diff)} 单</strong><div>${esc(s.summary)}</div><span>${tip(s)}</span></button>`:'';
    const choices={'重点':all.slice(0,3),'下降':down,'增长':up,'全部':all};
    const overview=Object.entries(r.metrics).map(([k,[v,d,count]])=>`<div><small>${esc(data.fields[k])} · ${count}/${all.length*2} 组</small><strong>${k==='orders'?'':'¥'}${num(v)}</strong><span>${k==='spend'?sign(d):delta(d)}</span></div>`).join('');
    host.innerHTML=`<header><div><strong>AI 经营复盘</strong> <small>${esc(r.provider)}</small></div>
      <select aria-label="复盘日期和时段" id="brPeriod">${data.reports.map((x,i)=>`<option value="${i}" ${i===index?'selected':''}>${label(x)}</option>`).join('')}</select></header>
      <h2>${r.count} 家可比店${diff===0?'持平':diff>0?'多':'少'}${diff===0?'':num(Math.abs(diff))+' 单'}${base?'（'+sign(diff/base*100)+'%）':''} · ${Object.entries(r.platforms).map(([p,v])=>esc(p)+' '+sign(v)).join('，')}</h2>
      <p>${r.day} ${r.stamp} 对比 ${r.base} ${r.baseStamp}　${all.length} 家双平台共 ${num(r.orders)} 单　增长 ${up.length} · 下降 ${down.length} · 持平 ${r.count-up.length-down.length} · 缺基准 ${all.length-r.count}</p>
      <div class="br-metrics">${overview}</div>
      <div class="br-pair">${focus('优先排查',down[0])}${focus(cases.length?'值得验证':'增长观察',cases[0]||up[0])}</div>
      <div class="br-tabs">${Object.entries(choices).map(([k,v])=>`<button data-filter="${k}" aria-pressed="${filter===k}">${k} ${v.length}</button>`).join('')}
        <button data-filter="案例库" aria-pressed="${filter==='案例库'}">案例库</button>
        ${r.stamp&&dailyIndex>=0?`<button data-day="${dailyIndex}">看 ${data.reports[dailyIndex].day.slice(5)} 全天诊断 →</button>`:''}
      </div>
      ${filter==='案例库'?library():choices[filter].map(s=>store(s,r,previous)).join('')||'<p>本期暂无符合条件的门店</p>'}
      <footer>只计美团和淘宝闪购，每组为一家店的一个平台，仅汇总两期都有的指标。— 表示资料不足。${r.stamp?'快报取整点后五分钟内的快照，转化与客群见全天复盘。':'推广与毛利取各自晚间快照。样本均分不代表门店评分，客诉仅覆盖已分析会话。漏斗贡献为估算，口径差为未解释部分。'}</footer>`;
    host.hidden=false;
  }
  host.addEventListener('change',e=>{
    if(e.target.id==='brPeriod'){index=+e.target.value;filter='重点';openStore='';render();}
    if(e.target.dataset.track)try {localStorage.setItem(e.target.dataset.track,e.target.value);} catch {e.target.value='待跟进';}
  });
  host.addEventListener('click',e=>{
    const b=e.target.closest('button');
    if(!b)return;
    openStore=b.dataset.store||'';
    if(b.dataset.day!=null)index=Number(b.dataset.day);
    filter=b.dataset.filter||(openStore?'全部':'重点');render();
    if(!openStore&&b.dataset.day!=null)host.scrollIntoView({block:'start'});
    if(openStore)host.querySelector('details[open]')?.scrollIntoView({block:'center'});
  });
  async function loadPage(){
    if(location.hash !== '#business-recap') return;
    try {
      const res=await fetch('./business-recap.json',{cache:'no-store'});
      if(!res.ok) throw new Error();
      const current=data?.reports[index];
      data=await res.json();
      index=Math.max(0,data.reports.findIndex(x=>x.day===current?.day && x.period===current?.period));
      render();
    } catch {
      host.textContent='经营复盘暂不可用，请稍后刷新。';
    }
  }
  window.addEventListener('hashchange',loadPage);
  loadPage();
})();
