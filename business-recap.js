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
  const tip = r => esc(r.story.next);
  const words = x => x==null?'没有上周记录':x===0?'持平':(x>0?'多了':'少了')+num(Math.abs(x))+'单';
  const titles = {roi:'每花1元推广费带来的收入（估算）',rating:'已收集评价的平均分',complaints:'客诉次数',negative:'差评条数',new_customer_order_conversion:'新客进店后下单的比例',old_customer_order_conversion:'老客进店后下单的比例'};
  const label = r => r.day.slice(5)+' '+r.period+(r.stamp?' '+r.stamp:'');
  function evidence(p) {
    const a=p.now,b=p.base;
    const rows=Object.entries(data.fields).filter(([k])=>a[k]!=null||b[k]!=null).map(([k,title])=>{
      const diff = a[k]!=null && b[k]!=null ? a[k]-b[k] : null;
      const change = diff==null?'—':rate(k)?sign(diff*100)+'个百分点':sign(diff);
      return `<tr><td>${esc(titles[k]||title)}</td><td>${value(k,b[k])}</td><td>${value(k,a[k])}</td><td>${change}</td></tr>`;
    }).join('');
    return `<article><strong>${esc(p.platform)}　${delta(p.diff)} 单</strong>
      ${rows?`<table><thead><tr><th>指标</th><th>上周</th><th>本期</th><th>变化</th></tr></thead><tbody>${rows}</tbody></table>`:'<p>暂无记录</p>'}
      ${Object.keys(p.impacts).length?`<p>估算各项变化让订单多了或少了多少单（正数为增加）<br>${Object.entries(p.impacts).map(([k,v])=>(k==='口径差'?'暂时解释不了的部分':esc(k))+' '+sign(v)).join(' / ')}</p>`:''}
      ${a.samples||b.samples?`<p>收集到的评价 · 上周 ${num(b.samples)} 条，本期 ${num(a.samples)} 条</p>`:''}</article>`;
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
        <strong>${esc(s.store)} · ${group.length} 次上榜</strong>　${label(day)}　${delta(s.diff)} 单　毛利 +¥${num(profit)}
        <div>${esc(s.story.short)}。${tip(s)}</div></button>`;
    });
    return `<p>最近 ${days.length} 份日报里，这些店订单和毛利都比上周同一天高。下面是每家店最近一次上榜的表现。</p>
      <div class="br-library">${entries.join('')||'暂无符合条件的案例'}</div>`;
  }
  function store(r,report,previous) {
    const old=previous?.stores.find(s=>s.store===r.store);
    const k='recap:'+report.day+report.period+r.store;
    let saved='';
    try {saved=localStorage.getItem(k);} catch {}
    return `<details ${openStore===r.store?'open':''}>
      <summary><strong>${esc(r.store)}</strong><span>${num(r.orders)} 单</span><span>${delta(r.diff)} 单</span><span>${esc(r.story.short)}</span></summary>
      <div class="br-body"><p><strong>${esc(r.story.result)}</strong> ${esc(r.story.why)}</p>${r.story.detail?`<p>${esc(r.story.detail)}</p>`:""}<div class="br-tip"><strong>接下来</strong>　${tip(r)}</div>
      <p>前一天 ${num(r.yesterday)} 单　过去四周同一天的中位数 ${num(r.median)} 单　近七天 ${num(r.week)} 单 / 前七天 ${num(r.lastWeek)} 单</p>
      <div class="br-pair">${r.parts.map(evidence).join('')}</div>
      ${old?`<p>${label(previous)} 的建议是「${tip(old)}」 当时比上周${words(old.diff)}，这次${words(r.diff)}。</p>`:''}
      <label>跟进状态（仅本机） <select data-track="${esc(k)}">${['待跟进','已处理','继续观察','暂不处理'].map(t=>`<option ${saved===t?'selected':''}>${t}</option>`).join('')}</select></label></div></details>`;
  }
  function render(){
    const r=data.reports[index], all=r.stores;
    const previous=data.reports.slice(index+1).find(x=>x.period===r.period);
    const [orders,diff]=r.metrics.orders, base=orders-diff;
    const heading=base&&diff?r.headline.replace('。','（'+sign(diff/base*100)+'%）。'):r.headline;
    const up=all.filter(x=>x.diff>0),down=all.filter(x=>x.diff<0);
    const cases=up.filter(candidate);
    const dailyIndex=data.reports.findIndex((x,i)=>i>=index&&x.period==='全天');
    const focus=(title,s)=>s?`<button class="br-focus" data-store="${esc(s.store)}"><small>${title}　</small><strong>${esc(s.store)} <b class="${color(s.diff)}">${words(s.diff)}</b></strong><div>${esc(s.story.short)}。${esc(s.story.why)}</div><span>${tip(s)}</span></button>`:'';
    const choices={'重点':all.slice(0,3),'下降':down,'增长':up,'全部':all};
    const overview=Object.entries(r.metrics).map(([k,[v,d,count]])=>`<div><small>${esc(data.fields[k])} · ${count}/${all.length*2} 份记录</small><strong>${k==='orders'?'':'¥'}${num(v)}</strong><span>${k==='spend'?sign(d):delta(d)}</span></div>`).join('');
    host.innerHTML=`<header><div><strong>AI 经营复盘</strong> <small>${esc(r.provider)}</small></div>
      <select aria-label="复盘日期和时段" id="brPeriod">${data.reports.map((x,i)=>`<option value="${i}" ${i===index?'selected':''}>${label(x)}</option>`).join('')}</select></header>
      <h2>${esc(heading)}</h2>
      <p>${r.day} ${r.stamp} 对比 ${r.base} ${r.baseStamp}　${r.orders==null?'部分订单还没收齐':all.length+'家店共'+num(r.orders)+'单'}。${up.length}家增长，${down.length}家下降，${r.count-up.length-down.length}家持平。${all.length>r.count?'另有'+(all.length-r.count)+'家记录不全，没算进涨跌。':''}</p>
      <div class="br-metrics">${overview}</div>
      <div class="br-pair">${focus('先看这家',down[0])}${focus(cases.length?'值得其他店参考':'这家涨得多',cases[0]||up[0])}</div>
      <div class="br-tabs">${Object.entries(choices).map(([k,v])=>`<button data-filter="${k}" aria-pressed="${filter===k}">${k} ${v.length}</button>`).join('')}
        <button data-filter="案例库" aria-pressed="${filter==='案例库'}">案例库</button>
        ${r.stamp&&dailyIndex>=0?`<button data-day="${dailyIndex}">看 ${data.reports[dailyIndex].day.slice(5)} 全天诊断 →</button>`:''}
      </div>
      ${filter==='案例库'?library():choices[filter].map(s=>store(s,r,previous)).join('')||'<p>本期暂无符合条件的门店</p>'}
      <footer>只算美团和淘宝闪购。每家店每个平台各算一份记录，上周和这次都有数据才算进对比。横线表示没有数据。${r.stamp?'快报用整点后五分钟内的数据。进店、下单和新老客情况请看全天复盘。':'推广费和毛利用各自晚上统计的数字。评价均分只算收集到的评价，跟平台显示的店铺评分可能不同。客诉只算已分析的对话。'}</footer>`;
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
