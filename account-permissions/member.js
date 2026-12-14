const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const titles={'direct-messages':'直营门店消息复盘','direct-daily':'直营店日报','direct-reviews':'直营店评价',overview:'加盟店实时数据',daily:'加盟店日报',reviews:'加盟店评价',budget:'推广预算',bidding:'推广出价',balances:'推广余额',ordering:'订货管理',inventory:'门店货流','floor-plan':'平面图设计','sales-receipts':'销售单生成器','franchise-contract':'加盟合同生成器',accounts:'账号与权限'};
const labels={store:'门店',store_id:'门店编号',date:'日期',platform:'平台',orders:'单量',income:'营业额',total_orders:'总单量',total_income:'总营业额',total_impressions:'曝光',balance:'余额',status:'状态',targetBudget:'目标预算',period:'时段',time:'时间',sku:'商品编码',name:'品名',quantity:'数量',unit:'单位',outbound_quantity:'出库数量',order_id:'订单编号',submitted_at:'提交时间',avg_rating:'平均评分'};
Object.assign(labels,{
 total_customer_paid:'顾客实付',customer_paid:'顾客实付',visit_conversion:'进店转化率',order_conversion:'下单转化率',
 impressions:'曝光量',rating:'当前评分',review_count:'评价数',negative_count:'差评数',pending_count:'待回复数',
 total_reviews:'总评价数',total_negative:'总差评数',suggested_bid:'建议出价',current_bid:'当前出价',
 stock:'库存',available_qty:'可用数量',warning_threshold:'预警值',product_name:'商品名称',stock_quantity:'库存数量',
 current_stock:'当前库存',created_at:'创建时间',total_quantity:'总数量',amount:'金额',product:'商品'
});
const number=(value,digits=0)=>Number(value).toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});
function display(key,value){
 if(value==null||value==='')return '—';
 if(key==='platform'&&value==='饿了么')return '淘宝闪购';
 if(key.endsWith('_conversion'))return number(value*100,2)+'%';
 if(['income','customer_paid','total_customer_paid','total_income'].includes(key))return '¥'+number(value,2);
 if(['orders','total_orders','impressions','total_impressions'].includes(key))return number(value);
 return value;
}
function renderReport(data){
 const daily=module.endsWith('daily'),reviews=module.endsWith('reviews');
 const rows=data.rows;
 $('dateField').hidden=!daily||!data.dates?.length;
 $('reportDate').replaceChildren(...(data.dates||[]).map(day=>new Option(day,day,false,day===data.report_date)));
 $('panelTitle').textContent=daily?'门店经营明细':reviews?'各平台门店评价':'授权门店数据';
 $('updated').textContent='更新于 '+(data.generated_at||'暂无');
 const metrics=daily?[
  ['订单量',number(data.summary.orders)+' 单'],['营业额','¥'+number(data.summary.income,2)],
  ['有数据的门店',new Set(rows.map(r=>r.store_id)).size+' 家']
 ]:[];
 $('summary').innerHTML=!rows.length?'':daily?metrics.map(([label,value])=>`<div><span>${label}</span><strong>${value}</strong></div>`).join(''):
  reviews?'共 '+rows.length+' 条门店平台记录':`记录 ${data.summary.row_count} 条 · 单量 ${number(data.summary.orders)} · 营业额 ¥${number(data.summary.income,2)}`;
 const keys=daily?['store','platform','orders','income','customer_paid','impressions','visit_conversion','order_conversion']:
  reviews?['store','platform','date','rating','review_count','negative_count','pending_count']:
  [...new Set(['store',...rows.flatMap(r=>Object.keys(r))])].filter(k=>k!=='store_id'&&labels[k]);
 $('head').innerHTML='<tr>'+keys.map(k=>`<th>${labels[k]}</th>`).join('')+'</tr>';
 $('rows').innerHTML=rows.map(r=>'<tr>'+keys.map(k=>`<td>${esc(display(k,r[k]))}</td>`).join('')+'</tr>').join('');
 $('empty').hidden=rows.length>0;
 $('scopeNote').textContent=daily?'仅汇总所选日期有数据的授权门店。横线表示未提供数据。':reviews?'横线表示该平台未提供相应数据。':'仅显示已授权门店的数据。';
}
let loadId=0;
let actor,module;
async function api(path,payload){const r=await fetch('/api/access/'+path,payload===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const data=await r.json();if(r.status===401){location.assign('/login?next='+encodeURIComponent(location.pathname));throw new Error('需要重新登录')}if(!r.ok)throw new Error(data.detail||'请求失败');return data}
function fail(e){$('error').textContent=e.message;$('error').hidden=false}
async function load(date=''){
 const id=++loadId;
 $('dataPanel').hidden=true;
 $('answer').textContent='';
 $('ask').disabled=true;
 $('ask').closest('section').hidden=module==='direct-messages';
 $('requestForm').hidden=true;
 $('error').hidden=true;
 const requestedModule=module;
 try{
  const messages=requestedModule==='direct-messages';
  $('messagesFrame').hidden=!messages;
  if(messages){$('moduleTitle').textContent=titles[requestedModule];$('messagesFrame').src='/api/access/messages/page';return;}
  $('messagesFrame').removeAttribute('src');
  const data=await api('data/'+encodeURIComponent(requestedModule)+(date?'?date='+encodeURIComponent(date):''));
  if(id!==loadId)return;
  $('moduleTitle').textContent=titles[module];
  renderReport(data);
  $('dataPanel').hidden=false;
  $('ask').disabled=false;
  const actions=actor.permissions[module]||[];
  $('export').hidden=!actions.includes('export');$('export').href='/api/access/data/'+encodeURIComponent(module)+'?export=true'+(data.report_date?'&date='+encodeURIComponent(data.report_date):'');
  $('requestForm').hidden=!actions.includes('edit');
  $('requestStore').innerHTML=actor.stores.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');
  const isTool=['floor-plan','sales-receipts','franchise-contract'].includes(module);
  $('toolLink').hidden=!isTool||!['view','edit','export'].every(a=>actions.includes(a));
  $('toolLink').href='/api/access/tools/'+module+'/index.html';
  $('answer').textContent='';await requests();
 }catch(e){if(id===loadId)fail(e)}
}
async function requests(){const data=await api('requests');const items=data.items.filter(r=>r.module===module);$('requests').innerHTML=items.map(r=>`<article class="request-row"><strong>${esc(actor.stores.find(s=>s.id===r.store_id)?.name||'')} · ${esc({pending:'待审批',approved:'已批准，待正式执行',rejected:'已拒绝'}[r.status])}</strong><p>${esc(r.body)}</p>${r.status==='pending'&&r.account_id!==actor.id&&actor.permissions[module]?.includes('approve')?`<div class="buttons"><button data-review="${esc(r.id)}" data-decision="approved">批准申请</button><button data-review="${esc(r.id)}" data-decision="rejected">拒绝申请</button></div>`:''}</article>`).join('')||'<p class="muted">当前没有你有权查看的申请。</p>'}
$('reportDate').addEventListener('change',()=>load($('reportDate').value));
$('refresh').addEventListener('click',()=>load());
$('logout').addEventListener('click',async()=>{try{await api('logout',{});location.assign('/login')}catch(e){fail(e)}});
$('requestForm').addEventListener('submit',async e=>{e.preventDefault();const button=e.target.querySelector('button');button.disabled=true;try{await api('requests',{module,store_id:$('requestStore').value,body:$('requestBody').value});$('requestBody').value='';await requests()}catch(e){fail(e)}finally{button.disabled=false}});
$('requests').addEventListener('click',async e=>{const b=e.target.closest('[data-review]');if(!b)return;b.disabled=true;try{await api('requests/'+b.dataset.review+'/review',{decision:b.dataset.decision});await requests()}catch(e){fail(e);b.disabled=false}});
$('ask').addEventListener('click',async()=>{try{const id=loadId;const result=await api('ask',{module,date:$('reportDate').value,question:$('question').value});if(id===loadId)$('answer').textContent=result.answer}catch(e){fail(e)}});
const sharedPages=['direct-daily','direct-reviews','direct-messages','daily','reviews'];
async function openWorkbench(allowed,active){
 const {html}=await api('views/shell');
 const shell=document.createElement('template');
 shell.innerHTML=html;
 const root=shell.content;
 const all=selector=>[...root.querySelectorAll(selector)];
 const admin=!$('adminLink').hidden;
 for(const link of all('a[href^="#"]')){
  const key=link.hash.slice(1);
  if(key==='account-permissions'&&admin)link.href='./';
  else if(!allowed.includes(key))link.remove();
 }
 const tools=root.querySelector('[data-nav-group="tools"] .nav-subgroup');
 if(allowed.includes('franchise-contract'))tools.insertAdjacentHTML('beforeend','<a href="#franchise-contract">加盟合同生成器</a>');
 for(const group of all('.nav-section'))if(!group.querySelector('a'))group.remove();
 for(const section of all('.center-section'))if(!allowed.includes(section.id))section.remove();
 const css=document.createElement('link');
 css.rel='stylesheet';css.href='/api/access/views/css';
 const ready=new Promise((resolve,reject)=>{css.onload=resolve;css.onerror=()=>reject(new Error('看板样式加载失败'));});
 document.head.append(css);
 await ready;
 const error=$('error');
 const requestPanel=$('requestForm').closest('section');
 root.querySelector('.main').append(error,requestPanel);
 requestPanel.hidden=true;
 document.head.querySelectorAll('style,link[href="./styles.css"]').forEach(el=>el.remove());
 document.body.replaceChildren(root);
 const ui=await import('/api/access/views/script');
 $('accountLogout').onclick=async()=>{try{await api('logout',{});location.assign('/login')}catch(e){fail(e)}};
 const main=document.querySelector('.main');
 main.classList.add('is-detail');
 async function route(){
  const key=active();
  if(!sharedPages.includes(key)){location.reload();return}
  module=key;
  const id=++loadId;
  const section=$(key);
  const link=document.querySelector('.nav a[href="#'+key+'"]');
  const group=link.closest('.nav-section');
  group.classList.remove('is-collapsed');
  group.querySelector('button').setAttribute('aria-expanded','true');
  document.querySelectorAll('.nav a').forEach(a=>a.classList.toggle('active',a===link));
  document.querySelectorAll('.center-section').forEach(s=>s.hidden=s!==section);
  $('topbarTitle').textContent=link.textContent;
  document.title=link.textContent+' · 熊小小AI管理系统';
  $('topbarBreadcrumb').textContent='熊小小 AI 管理 / '+group.querySelector('button span').textContent;
  $('generatedAt').textContent=actor.name;
  $('error').hidden=true;
  ui.renderSubNavForLink(link,key);
  ui.closeMobileSidebar();
  window.scrollTo(0,0);
  const frame=section.querySelector('iframe');
  const actions=actor.permissions[key];
  requestPanel.hidden=!actions.some(a=>['edit','approve'].includes(a));
  if(!requestPanel.hidden){
   $('requestForm').hidden=!actions.includes('edit');
   $('requestStore').innerHTML=actor.stores.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');
   requests().catch(fail);
  }
  if(actions.includes('export')&&!section.querySelector('[download]')){
   const download=document.createElement('a');
   download.className='chip-link';download.download='';download.textContent='导出本范围 CSV';
   download.href='/api/access/data/'+key+'?export=true';
   section.querySelector('.section-head').append(download);
  }
  if(frame){
   if(!frame.hasAttribute('src')){
    frame.onload=()=>{
     const doc=frame.contentDocument;
     if(!doc)return;
     const stamp=doc.querySelector('header .muted,.subtitle')?.textContent.match(/\d{4}-\d\d-\d\d[T ]\d\d:\d\d/);
     if(stamp)frame.dataset.updated=stamp[0].slice(5).replace('T',' ');
     if(key===module&&frame.dataset.updated)$('generatedAt').textContent='更新于 '+frame.dataset.updated;
     const picker=doc.getElementById('dateSelect'),download=section.querySelector('[download]');
     if(picker&&download){
      const sync=()=>download.href='/api/access/data/'+key+'?export=true&date='+encodeURIComponent(picker.value);
      picker.addEventListener('change',sync);sync();
     }
    };
    frame.src=key==='direct-messages'?'/api/access/messages/page':'/api/access/views/'+key;
   }
   if(frame.dataset.updated)$('generatedAt').textContent='更新于 '+frame.dataset.updated;
  }else{
   const review=await api('views/'+key);
   if(id!==loadId)return;
   const prefix=key==='direct-reviews'?'directReview':'review';
   if(review.generated_at)$('generatedAt').textContent='更新于 '+review.generated_at.slice(5,16);
   ui.renderPageReviews({review,sectionId:key,statusId:prefix+'Status',countId:prefix+'Count',summaryId:prefix+'Summary',commandRowsId:prefix+'CommandRows',weeklyRowsId:'',rowsId:prefix+'Rows'});
  }
 }
 window.addEventListener('hashchange',()=>route().catch(fail));
 await route();
}
try{
 actor=await api('me');$('me').textContent=actor.name+' · '+actor.username;
 $('scope').textContent='可见门店：'+actor.stores.map(s=>s.name).join('、');
 const allowed=Object.keys(titles).filter(m=>m!=='accounts'&&actor.permissions[m]?.includes('view'));
 $('moduleNav').innerHTML=allowed.map(m=>`<a class="module-link" href="#${m}" data-module="${m}">${titles[m]}</a>`).join('');
 $('adminLink').hidden=!(actor.owner||(actor.role==='admin'&&actor.permissions.accounts?.includes('view')));
 const active=()=>allowed.includes(location.hash.slice(1))?location.hash.slice(1):allowed.includes('direct-daily')?'direct-daily':allowed[0];
 if(sharedPages.includes(active()))await openWorkbench(allowed,active);
 else{
 function route(){module=active();if(sharedPages.includes(module)){location.reload();return;}document.querySelectorAll('[data-module]').forEach(a=>a.classList.toggle('active',a.dataset.module===module));if(module)load();else{$('moduleTitle').textContent='暂无已授权业务功能';$('empty').hidden=false}}
 window.addEventListener('hashchange',route);route();
 }
}catch(e){fail(e)}
