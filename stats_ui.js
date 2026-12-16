// Statistics page, dashboard and the small chart kit they share.
// ---------- numbers ----------
const uzs=v=>fmt(v/100);
function short(v){let a=Math.abs(v);return a>=1e9?fmt(v/1e9)+' '+t('n_bln'):a>=1e6?fmt(v/1e6)+' '+t('n_mln'):fmt(v)}
const axisShort=v=>{let a=Math.abs(v);return a>=1e9?`${+(v/1e9).toFixed(1)} ${t('n_bln')}`:a>=1e6?`${+(v/1e6).toFixed(1)} ${t('n_mln')}`:a>=1e4?`${+(v/1e3).toFixed(1)} ${t('n_k')}`:fmt(v)};
const dayLabel=k=>k.length===7?`${k.slice(5)}.${k.slice(0,4)}`:`${k.slice(8)}.${k.slice(5,7)}`;
const fullDate=k=>k.split('-').reverse().join('.');
const pct=(a,b)=>b?100*a/b:null;
// ---------- charts ----------
// spec: {type:'line'|'stack', labels, series:[{name,color,values}], unit}; values are in the display unit.
let charts={},chartSeq=0;
function chart(spec){
 if(!spec.series.some(s=>s.values.some(v=>v)))return `<div class="empty">${esc(t('empty'))}</div>`;
 let id='chart'+(++chartSeq);charts[id]=spec;
 let legend=spec.series.length>1?`<div class="legendrow">${spec.series.map(s=>`<span><i class="${spec.type}" style="background:${s.color}"></i>${esc(s.name)}</span>`).join('')}</div>`:'';
 return `${legend}<div class="chart" id="${id}" data-chart tabindex="0" role="img" aria-label="${esc(spec.title)}"></div><details class="charttable"><summary>${esc(t('st_table'))}</summary><div class="tablewrap"><table><thead><tr><th>${esc(t('b_period'))}</th>${spec.series.map(s=>`<th>${esc(s.name)}</th>`).join('')}</tr></thead><tbody>${spec.labels.map((l,i)=>`<tr><td>${esc(l)}</td>${spec.series.map(s=>`<td class="num">${fmt(s.values[i])}</td>`).join('')}</tr>`).join('')}</tbody></table></div></details>`}
function ticks(lo,hi){let raw=(hi-lo)/4||1,p=10**Math.floor(Math.log10(raw)),step=[1,2,2.5,5,10].map(m=>m*p).find(x=>x>=raw),out=[];for(let v=Math.floor(lo/step)*step;v<hi+step*.999;v+=step)out.push(v);return out}
function drawChart(el){
 let c=charts[el.id];if(!c||!el.clientWidth)return;
 let n=c.labels.length,stack=c.type==='stack',W=el.clientWidth,H=250,L=66,R=14,top=12,bottom=28;
 let sums=c.labels.map((_,i)=>c.series.reduce((a,s)=>a+s.values[i],0)),all=stack?sums:c.series.flatMap(s=>s.values);
 let tk=ticks(Math.min(0,...all),Math.max(0,...all)),lo=tk[0],hi=tk[tk.length-1],band=(W-L-R)/n;
 let x=i=>L+band*(i+.5),y=v=>top+(hi-v)/(hi-lo)*(H-top-bottom);
 let svg=tk.map(v=>`<line x1="${L}" x2="${W-R}" y1="${y(v)}" y2="${y(v)}" class="${v===0?'base':'grid'}"/><text x="${L-8}" y="${y(v)+4}" text-anchor="end">${esc(axisShort(v))}</text>`).join('');
 let every=Math.ceil(n/Math.max(1,Math.floor((W-L-R)/62)));
 svg+=c.labels.map((l,i)=>i%every?'':`<text x="${x(i)}" y="${H-8}" text-anchor="middle">${esc(l)}</text>`).join('')+`<line class="cross" y1="${top}" y2="${H-bottom}" x1="0" x2="0" visibility="hidden"/>`;
 if(stack){let w=Math.min(24,band*.62);c.labels.forEach((_,i)=>{let sum=0,last=c.series.reduce((a,s,j)=>s.values[i]>0?j:a,-1);c.series.forEach((s,j)=>{let v=s.values[i];if(!(v>0))return;let y1=y(sum+v),y0=y(sum)-(sum?2:0);sum+=v;let h=Math.max(.5,y0-y1),r=j===last?Math.min(4,h,w/2):0,X=x(i)-w/2;svg+=`<path class="mark" data-i="${i}" fill="${s.color}" d="M${X},${y0}V${y0-h+r}q0,${-r} ${r},${-r}h${w-2*r}q${r},0 ${r},${r}V${y0}z"/>`})})}
 else c.series.forEach((s,j)=>{let p=s.values.map((v,i)=>`${x(i)},${y(v)}`).join(' ');if(!j)svg+=`<polygon points="${x(0)},${y(0)} ${p} ${x(n-1)},${y(0)}" fill="${s.color}" opacity=".1"/>`;svg+=`<polyline points="${p}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/><circle class="dot" data-s="${j}" r="4.5" fill="${s.color}" cx="${x(n-1)}" cy="${y(s.values[n-1])}" data-cx="${x(n-1)}" data-cy="${y(s.values[n-1])}"/>`});
 el.innerHTML=`<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${svg}</svg>`;
 let tip=$('tip'),cross=el.querySelector('.cross'),cur=n-1;
 let show=i=>{cur=i;cross.setAttribute('x1',x(i));cross.setAttribute('x2',x(i));if(!stack)cross.setAttribute('visibility','visible');
  el.querySelectorAll('.mark').forEach(m=>m.classList.toggle('dim',Number(m.dataset.i)!==i));
  el.querySelectorAll('.dot').forEach(d=>{d.setAttribute('cx',x(i));d.setAttribute('cy',y(c.series[d.dataset.s].values[i]))});
  tip.replaceChildren();let add=(p,tag,text,cls)=>{let e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;p.append(e);return e};
  add(tip,'div',c.labels[i],'tiphead');
  for(let s of c.series){let row=add(tip,'div',undefined,'tiprow');add(row,'i').style.background=s.color;add(row,'b',`${fmt(s.values[i])} ${c.unit}`);add(row,'span',s.name)}
  if(stack){let row=add(tip,'div',undefined,'tiprow sum');add(row,'i');add(row,'b',`${fmt(sums[i])} ${c.unit}`);add(row,'span',t('lifetime'))}
  let b=el.getBoundingClientRect();tip.classList.add('show');let left=b.left+x(i)+14;if(left+tip.offsetWidth>innerWidth-8)left=b.left+x(i)-tip.offsetWidth-14;tip.style.left=Math.max(8,left)+'px';tip.style.top=Math.max(8,b.top+14)+'px'};
 let hide=()=>{tip.classList.remove('show');cross.setAttribute('visibility','hidden');el.querySelectorAll('.dim').forEach(m=>m.classList.remove('dim'));el.querySelectorAll('.dot').forEach(d=>{d.setAttribute('cx',d.dataset.cx);d.setAttribute('cy',d.dataset.cy)})};
 el.onpointermove=e=>show(Math.max(0,Math.min(n-1,Math.floor((e.clientX-el.getBoundingClientRect().left-L)/band))));
 el.onpointerleave=hide;el.onfocus=()=>{if(el.matches(':focus-visible'))show(cur)};el.onblur=hide;
 el.onkeydown=e=>{let d={ArrowLeft:-1,ArrowRight:1}[e.key];if(d){e.preventDefault();show(Math.max(0,Math.min(n-1,cur+d)))}}}
function drawCharts(){$('tip')?.classList.remove('show');for(let id in charts)if(!$(id))delete charts[id];document.querySelectorAll('[data-chart]').forEach(drawChart)}
addEventListener('resize',()=>{clearTimeout(window.rz);window.rz=setTimeout(drawCharts,120)});
// Horizontal bars; rows: {name,value,label,title}
function hbars(rows){let max=Math.max(...rows.map(r=>r.value),1);return rows.some(r=>r.value)?`<div class="hbars">${rows.map(r=>`<div class="hbar" title="${esc(r.title||r.name)}"><span>${esc(r.name)}</span><b>${esc(r.label)}</b><div>${r.value>0?`<i style="width:${100*r.value/max}%"></i>`:""}</div></div>`).join('')}</div>`:`<div class="empty">${esc(t('empty'))}</div>`}
// KPI tile. good: is growth good (true), bad (false) or neutral (null)
function tile(k,value,{full='',delta=null,good=true,note='',ico='value'}={}){let d=delta===null?'':`<span class="delta ${good===null||!delta?'':(delta>0)===good?'up':'down'}">${delta>0?'▲':delta<0?'▼':'•'} ${fmt(Math.abs(Math.round(delta*10)/10))}%</span> <small>${esc(t('st_vs'))}</small>`;return `<div class="card"><div class="metricicon">${icon(ico)}</div><div class="metricbody"><div class="muted">${esc(t(k))}</div><div class="metric" title="${esc(full)}">${esc(value)}</div><p>${d||esc(note)}</p>${d&&note?`<p>${esc(note)}</p>`:''}</div></div>`}
const change=(d,k)=>d.previous&&d.previous[k]?100*(d.now[k]-d.previous[k])/Math.abs(d.previous[k]):null;
const money=(k,d,o)=>tile(o.label||k,short(d.now[k]/100)+' UZS',{full:uzs(d.now[k])+' UZS',delta:change(d,k),...o});
function salesChart(d){return chart({title:t('st_sales'),type:'line',unit:'UZS',labels:d.trend.map(x=>dayLabel(x.key)),series:[{name:t('sale'),color:'var(--c1)',values:d.trend.map(x=>x.revenue/100)},{name:t('profit'),color:'var(--c2)',values:d.trend.map(x=>x.gross/100)}]})}
// ---------- data ----------
const iso=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
let statsRange='year',statsFrom='',statsTo='',statsCache={},statsBusy={};
function period(range){let now=new Date(),end=iso(now);if(range==='all')return {};if(range==='custom')return {start:statsFrom,end:statsTo};if(range==='year')return {start:end.slice(0,4)+'-01-01',end};now.setDate(now.getDate()-Number(range)+1);return {start:iso(now),end}}
function statsGet(range){let a=period(range),key=JSON.stringify(a);if(!statsCache[key]&&!statsBusy[key]){statsBusy[key]=true;api('stats',a).then(d=>{statsCache[key]={d}},e=>{statsCache[key]={error:e.message}}).finally(()=>{delete statsBusy[key];if(page==='stats'||page==='dash')render()})}return statsCache[key]}
const refreshBeforeStats=refresh;refresh=async function(){statsCache={};return refreshBeforeStats()};
// ---------- statistics page ----------
let statsShown=null;
function statsSet(range){statsRange=range;render()}
function statsCustom(){if(!val('stFrom')&&!val('stTo'))throw Error(t('BAD_PERIOD'));statsFrom=val('stFrom');statsTo=val('stTo');statsRange='custom';render()}
function statsPage(){
 let got=statsGet(statsRange),p=period(statsRange);if(got?.d)statsShown=got.d;let d=statsShown;
 let head=`<div class="filterbar"><div class="segmented">${['30','90','year','all'].map(k=>`<button class="${statsRange===k?'active':''}" aria-pressed="${statsRange===k}" onclick="statsSet('${k}')">${esc(t('st_r'+k))}</button>`).join('')}</div><label>${esc(t('b_from'))}<input type="date" id="stFrom" value="${esc(p.start||d?.start||'')}"></label><label>${esc(t('b_to'))}<input type="date" id="stTo" value="${esc(p.end||d?.end||'')}"></label>${btn('b_filter','statsCustom()',true)}<span class="grow"></span>${btn('export',"api('stats_export',{...period(statsRange),lang},true)",true)}</div>`;
 if(got?.error)return head+`<div class="warning">${esc(got.error)}</div>`;
 if(!d)return head+`<div class="panel">${esc(t('b_loading'))}</div>`;
 let n=d.now,margin=pct(n.gross,n.revenue),burden=pct(n.customs,n.goods),ages=d.ages.map(a=>({name:`${a.lo}${a.hi===null?'+':'–'+a.hi} ${t('st_days')}`,value:a.value,label:short(a.value/100),title:uzs(a.value)+' UZS'}));
 let top=d.stock.slice(0,7),rest=d.stock.slice(7),stock=top.map(s=>({name:tn(s.name),value:s.value,label:fmt(pct(s.value,d.stock_value)||0)+'%',title:`${s.name} · ${fmt(s.qty)} ${un(s.unit)} · ${uzs(s.value)} UZS`}));
 if(rest.length){let v=rest.reduce((a,s)=>a+s.value,0);stock.push({name:`${t('st_other')} (${rest.length})`,value:v,label:fmt(pct(v,d.stock_value)||0)+'%',title:uzs(v)+' UZS'})}
 let percent=v=>v===null?'—':fmt(Math.round(v*10)/10)+'%',num=v=>`<span class="num">${v}</span>`;
 return head+`<div class="${got?'':'stale'}"><p class="periodnote">${esc(fullDate(d.start))} – ${esc(fullDate(d.end))}</p>
 <div class="cards six">
 ${money('revenue',d,{label:'st_revenue',ico:'sale',note:`${t('p_sales_count')}: ${n.sales}`})}
 ${money('gross',d,{label:'profit',ico:'profit',note:`${t('p_margin')}: ${percent(margin)}`})}
 ${money('tax',d,{label:'sl_tax',good:null,ico:'docs',note:n.untaxed?t('st_untaxed').replace('{x}',n.untaxed):''})}
 ${money('net',d,{label:'st_net',ico:'profit',note:`${t('sl_expense')}: ${short(n.expense/100)} UZS`})}
 ${tile('st_stock',short(d.stock_value/100)+' UZS',{full:uzs(d.stock_value)+' UZS',ico:'stock',note:d.cover===null?t('st_nocover'):t('st_cover').replace('{x}',fmt(d.cover))})}
 ${tile('st_import',short(n.usd/100)+' USD',{full:uzs(n.usd)+' USD',delta:change(d,'usd'),good:null,ico:'import',note:`${t('st_decl')}: ${n.declarations}`})}
 ${money('customs',d,{label:'tax_total',good:null,ico:'docs',note:`${t('st_burden')}: ${percent(burden)}`})}
 ${money('exempt',d,{label:'st_exempt',good:null,ico:'value'})}
 </div>
 <div class="two">${panel('st_sales',salesChart(d))}${panel('st_imports',chart({title:t('st_imports'),type:'stack',unit:'UZS',labels:d.trend.map(x=>dayLabel(x.key)),series:[['st_goods','goods','--c1'],['duty','duty','--c2'],['vat','vat','--c3'],['fee','fee','--c4']].map(([k,f,c])=>({name:t(k),color:`var(${c})`,values:d.trend.map(x=>x[f]/100)}))}))}</div>
 <div class="two">${panel('st_stockby',hbars(stock))}${panel('st_ages',`<p>${esc(t('st_ages_hint'))}</p><br>`+hbars(ages))}</div>
 ${panel('st_prices',`<p>${esc(t('st_prices_hint'))}</p><br>`+table(['name','unit','qty','st_usd','st_first','st_last','st_change','cost'],d.prices.map(r=>{let c=r.n>1&&r.first?100*(r.last-r.first)/r.first:null;return [pname(r.name),esc(un(r.unit)),num(fmt(r.qty)),num(uzs(r.usd)),num(fmt(r.first)),num(fmt(r.last)),c===null?'—':`<span class="delta ${Math.abs(c)<.05?'':c<0?'up':'down'}">${c>0.05?'▲':c<-.05?'▼':'•'} ${fmt(Math.abs(Math.round(c*10)/10))}%</span>`,num(fmt(r.cost))]})))}
 <div class="two">${panel('st_top',table(['name','qty','st_revenue','profit','p_margin'],d.top.slice(0,15).map(r=>[pname(r.name),num(fmt(r.qty)+' '+esc(un(r.unit))),num(uzs(r.revenue)),num(uzs(r.gross)),num(percent(pct(r.gross,r.revenue)))])))}${panel('st_hs',table(['hs','st_goods','duty','vat','exempt','st_burden'],d.burden.map(r=>[esc(r.hs),num(uzs(r.goods)),num(uzs(r.duty)),num(uzs(r.vat)),num(uzs(r.exempt)),num(percent(pct(r.duty+r.vat+r.fee,r.goods)))])))}</div></div>`}
// ---------- dashboard ----------
function dashboard(){
 let d=statsGet('30')?.d,available=state.stock.filter(p=>p.q>0).length,total=state.stock.reduce((s,p)=>s+p.value,0),c=state.company||{};
 let todo=[[!c.tin,t('td_tin'),'settings'],[state.drafts.length,t('td_drafts').replace('{x}',state.drafts.length),'drafts']].filter(x=>x[0]).map(([,text,p])=>`<button class="todo" onclick="nav('${p}')">${icon(p==='settings'?'settings':'docs')}<span>${esc(text)}</span><b>→</b></button>`).join('');
 let wait='…';
 return `${todo}<div class="cards">${tile('warehouse_value',short(total/100)+' UZS',{full:uzs(total)+' UZS',note:`${t('count')}: ${state.stock.length} · ${t('available')}: ${available}`})}${d?money('revenue',d,{label:'st_revenue',ico:'sale',note:t('days30')}):tile('st_revenue',wait,{ico:'sale'})}${d?money('gross',d,{label:'profit',ico:'profit',note:t('days30')}):tile('profit',wait,{ico:'profit'})}${d?tile('st_import',short(d.now.usd/100)+' USD',{full:uzs(d.now.usd)+' USD',delta:change(d,'usd'),good:null,ico:'import',note:t('days30')}):tile('st_import',wait,{ico:'import'})}</div>
 <div class="quick">${[['new_import','import'],['sale','sale'],['process','process']].map(([k,n])=>`<button onclick="nav('${n}')">${icon(n)}${t(k)}</button>`).join('')}</div>
 <div class="dashgrid"><div class="panel"><div class="panelhead"><h2>${icon('stock')}${t('products_title')}</h2><div class="actions"><input aria-label="${t('search')}" placeholder="${t('search')}" oninput="$('stocktable').innerHTML=dashboardRows(this.value)"></div></div><div id="stocktable">${dashboardRows('')}</div><div class="tablefooter"><span>${t('count')}: ${state.stock.length}</span>${btn('all',"nav('stock')",true)}</div></div>
 <div class="panel"><div class="panelhead"><h2>${icon('profit')}${t('trend')}</h2><span class="muted">${t('days30')}</span></div>${d?salesChart(d):`<div class="empty">${esc(t('b_loading'))}</div>`}<div class="tablefooter"><span></span>${btn('stats',"nav('stats')",true)}</div></div></div>`}
