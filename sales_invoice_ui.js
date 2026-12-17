// Sales from electronic invoices: upload, match lines to stock, approve.
let inv=null,invQuote=null,invSeq=0,invUploads=[];
const som=v=>fmt((v||0)/100)+' UZS';
function invoicePage(){
 if(inv)return invoiceReview();
 let list=state.sinv||[],open=list.filter(x=>x.status==='draft'),done=list.filter(x=>x.status!=='draft');
 return panel('si_title',`<div class="drop" ondragover="event.preventDefault();this.classList.add('over')" ondragleave="this.classList.remove('over')" ondrop="event.preventDefault();this.classList.remove('over');run(()=>uploadInvoices(event.dataTransfer.files))">${icon('docs')}<p><b>${esc(t('si_drop'))}</b></p><p>${esc(t('si_hint'))}</p>${btn('si_pick',"$('invFile').click()")}</div><input hidden id="invFile" type="file" accept=".json,.zip,.xlsx,.xls,.pdf" multiple onchange="run(()=>uploadInvoices(this.files))"><div id="invUploads">${invUploadList()}</div>`)
 +(open.length?panel('si_drafts',table(['si_number','si_date','si_buyer','si_total','details'],open.map(x=>[esc(x.number||'—'),esc(x.date||'—'),esc(x.buyer.name||x.buyer.tin||'—'),fmt(x.total/100),`<div class="row">${btn('open_draft',`loadInvoice(${x.id})`)}${btn('u_discard',`discardInvoice(${x.id})`,true)}</div>`]))):'')
 +panel('si_done',table(['si_number','si_date','si_buyer','si_total','si_vat','si_net_sum','sl_cost','sl_tax','sl_net','status','details'],done.map(x=>[esc(x.number),esc(x.date),esc(x.buyer.name||x.buyer.tin||'—'),...['total','vat','revenue','cost','tax','net'].map(k=>fmt(x[k]/100)),`<span class="badge ${x.status==='active'?'available':'archived'}">${esc(t(x.status==='active'?'si_sold':'cancelled'))}</span>`,`<div class="row">${btn('details',`invoiceDetails(${x.id})`,true)}${x.status==='active'?btn('sale_cancel',`cancelInvoice(${x.id})`,true):''}</div>`])))}
function invUploadList(){return invUploads.length?table(['u_file','status'],invUploads.map(u=>[esc(u.name),`<span class="badge ${u.status}">${esc(u.text||t('u_'+u.status))}</span>`])):''}
// One bad file does not stop the others.
async function uploadInvoices(files){
 let list=[...files],last=null;if(!list.length)return;
 invUploads=list.map(f=>({name:f.name,status:'wait'}));let show=()=>{if($('invUploads'))$('invUploads').innerHTML=invUploadList()};show();
 for(let [i,f] of list.entries()){try{last=await api('sinv_upload',{name:f.name,data:await readFile(f)});Object.assign(invUploads[i],{status:'ok',text:`№ ${last.number||'—'} · ${last.rows.length} ${t('u_items')}`})}catch(e){Object.assign(invUploads[i],{status:'error',text:e.message})}show()}
 await refresh();if(list.length===1&&last)await openInvoice(last)}
async function openInvoice(x){inv={...x,expense:'0'};invQuote=null;page='sinvoice';render();await quoteInvoice()}
async function loadInvoice(id){await openInvoice(await api('sinv_load',{id}))}
async function discardInvoice(id){if(!confirm(t('check')))return;await api('sinv_discard',{id});if(inv?.id===id)inv=null;await refresh()}
function closeInvoice(){inv=null;render()}
const invProduct=l=>state.stock.find(p=>p.id===l.product);
function invoiceReview(){
 let sure=(v,id,k,type)=>v?`<div><dt>${esc(t(k))}</dt><dd>${esc(v)}</dd></div>`:`<div><dt>${esc(t(k))}</dt><dd><input id="${id}" type="${type}" value="${esc(inv[id]||'')}" onchange="inv['${id}']=this.value"></dd></div>`;
 return panel('si_review',`${inv.warnings.map(([k,x])=>`<div class="warning">${esc(t(k).replace('{x}',x))}</div>`).join('')}
 <dl class="facts">${sure(inv.number,'inv_number','si_number','text')}${sure(inv.date,'inv_date','si_date','date')}${[['si_buyer',[inv.buyer.name,inv.buyer.tin].filter(Boolean).join(' · ')],['si_contract',inv.contract],['u_file',inv.source]].map(([k,v])=>`<div><dt>${esc(t(k))}</dt><dd>${esc(v||'—')}</dd></div>`).join('')}</dl>
 <p>${esc(t('si_match'))}</p><br>
 ${table(['si_item','qty','si_price','si_net_sum','si_vat','si_stock','sl_cost','sl_profit'],inv.rows.map((r,i)=>[`<span class="pname">${esc(r.name)}</span>${r.code?`<br><small>${esc(r.code)}</small>`:''}`,`${fmt(r.qty)} ${esc(un(r.unit))}`,fmt(r.price/100),fmt(r.net/100),fmt(r.vat/100),
  `<select aria-label="${esc(t('si_stock'))}" onchange="matchLine(${i},this.value)"><option value="">${esc(t('si_choose'))}</option><option value="0" ${inv.lines[i].product===0?'selected':''}>${esc(t('si_service'))}</option>${state.stock.map(p=>`<option value="${p.id}" ${inv.lines[i].product===p.id?'selected':''}>${esc(`${tn(p.name)} · ${fmt(p.q/1e6)} ${un(p.unit)} · ${p.sku}`)}</option>`).join('')}</select><div id="lf${i}">${factorField(i)}</div><div id="le${i}" class="lineerror"></div>`,`<span id="lc${i}">—</span>`,`<span id="lp${i}">—</span>`]))}
 <br><div class="fields"><label>${esc(t('sl_expense'))}<input id="invExpense" type="number" step="any" min="0" value="${esc(inv.expense)}" oninput="inv.expense=this.value;invoiceLater()"></label></div>
 <div id="invCalc"></div>
 <label class="check"><input id="invReviewed" type="checkbox" onchange="invoiceReady()">${esc(t('si_checked'))}</label><br><div class="actions"><button id="invApprove" disabled onclick="run(()=>approveInvoice())">${esc(t('si_approve'))}</button>${btn('u_later','closeInvoice()',true)}${btn('u_discard',`discardInvoice(${inv.id})`,true)}</div>`)}
// The invoice may count pairs while stock counts kilograms; the user states the ratio once.
function factorField(i){let l=inv.lines[i],p=invProduct(l),r=inv.rows[i];return p&&p.unit!==r.unit?`<label class="factor">1 ${esc(un(r.unit)||'?')} = <input type="number" step="any" min="0" value="${esc(l.factor)}" oninput="inv.lines[${i}].factor=this.value;invoiceLater()"> ${esc(un(p.unit))}</label>`:''}
function matchLine(i,v){let l=inv.lines[i];l.product=v===''?null:Number(v);let p=invProduct(l);l.factor=!p||p.unit===inv.rows[i].unit?'1':'';$('lf'+i).innerHTML=factorField(i);invoiceLater()}
function invoiceLater(){invQuote=null;invoiceReady();clearTimeout(window.iq);window.iq=setTimeout(()=>run(quoteInvoice),250)}
function invoiceReady(){if($('invApprove'))$('invApprove').disabled=!(invQuote?.ready&&$('invReviewed').checked)}
async function quoteInvoice(){
 let seq=++invSeq,q=await api('sinv_quote',{id:inv.id,lines:inv.lines,expense:inv.expense||'0'});if(seq!==invSeq||!inv||!$('invCalc'))return;
 invQuote=q;invoiceReady();
 q.lines.forEach((x,i)=>{let p=invProduct(inv.lines[i]);$('le'+i).textContent=x.error?t(x.error)+(x.error==='INSUFFICIENT_STOCK'?`: ${fmt(x.left/1e6)} / ${fmt(x.qty/1e6)} ${un(p.unit)}`:''):'';$('lc'+i).textContent=x.error?'—':fmt(x.cost/100);$('lp'+i).textContent=x.error?'—':fmt(x.profit/100)});
 let row=(k,v,c='')=>`<div class="${c}"><span>${esc(k)}</span><b>${esc(v)}</b></div>`,share=q.base?fmt(Math.round(1000*q.profit/q.base)/10):'—';
 $('invCalc').innerHTML=`<div class="calc">${row(t('si_total'),som(q.total))}${row('− '+t('si_vat'),som(q.vat))}${row('= '+t('si_net_sum'),som(q.revenue),'sum')}${q.ready?row('− '+t('sl_cost'),som(q.cost))+row('− '+t('sl_expense'),som(q.expense))+row(`= ${t('sl_profit')} (${share}%)`,som(q.profit),'sum')+row(`− ${t('sl_tax')} (${fmt(state.pricing.tax)}%)`,som(q.tax))+row('= '+t('sl_net'),som(q.net),'sum'):''}</div>${!q.ready?`<div class="warning">${esc(t('si_notready'))}</div>`:q.profit<0?`<div class="warning">${esc(t('sl_loss'))}</div>`:q.revenue<q.suggested?`<div class="warning">${esc(t('W_INV_LOW').replace('{x}',fmt(state.pricing.markup)).replace('{y}',som(q.suggested)))}</div>`:''}`}
async function approveInvoice(){
 if(!invQuote?.ready)throw Error(t('si_notready'));
 if(!confirm(`${t('si_total')}: ${som(invQuote.total)}\n${t('sl_tax')}: ${som(invQuote.tax)}\n${t('sl_net')}: ${som(invQuote.net)}\n\n${t('si_confirm')}`))return;
 await api('sinv_approve',{id:inv.id,lines:inv.lines,expense:inv.expense||'0',number:inv.inv_number||'',date:inv.inv_date||'',reviewed:true});inv=null;invUploads=[];await refresh();toast(t('ok'))}
async function cancelInvoice(id){let reason=prompt(t('reason'));if(!reason||!confirm(t('si_cancel')))return;await api('sinv_cancel',{id,reason});await refresh();toast(t('ok'))}
function invoiceDetails(id){let x=state.sinv.find(v=>v.id===id);$('modalbody').innerHTML=`<h2>№ ${esc(x.number)} · ${esc(x.date)}</h2><dl class="facts">${[['si_buyer',[x.buyer.name,x.buyer.tin].filter(Boolean).join(' · ')],['si_contract',x.contract],['sl_expense',fmt(x.expense/100)],['u_file',x.source],['si_reason',x.reason]].filter(v=>v[1]).map(([k,v])=>`<div><dt>${esc(t(k))}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`+table(['si_item','qty','si_price','si_net_sum','si_vat','si_total','sl_cost','sl_profit'],x.rows.map(r=>[`<span class="pname">${esc(r.name)}</span>`,`${fmt(r.qty)} ${esc(un(r.unit))}`,...['price','net','vat','total','cost','profit'].map(k=>fmt(r[k]/100))]));$('modal').showModal()}
