// 两份网页共用：把一项指标拆成四个维度分别判，再加最终验收。判法只写在这里，不合成总分。
// 依据行本机是逐条的（result），私有页和历史版本是并好的（count），两种都认。最终验收原样取 state，这里不另判。
// FRESH：后来才定的要求。还没有用例和证据时，不拿“代码在”说它做到了。
// LATER：用户已定后置的指标。它自己照常待验证，所在环节的最终验收不等它。写在 indicators.toml，随模板走。
const FACETS=[['build','工程实现'],['test','测试验证'],['review','独立审查'],['worth','专业效力'],['final','最终验收']];
const facets=(i,r,LATER={},FRESH={})=>{
  const rows=(r.proof||r.rows||[]).filter(p=>!p.past).flatMap(p=>p.count?Object.entries(p.count).map(([result,n])=>({kind:p.kind,result,n})):[{kind:p.kind,result:p.result,n:1}]);
  const n=(kinds,...res)=>rows.filter(p=>kinds.includes(p.kind)&&(!res.length||res.includes(p.result))).reduce((a,p)=>a+p.n,0);
  const REAL=['真实'],AUTO=['可控'],JUDGED=['独立评价','用户决定'],value=i.layer==='value',say=(s,why,next='')=>({s,why,next}),out={},told=!!(r.proof||r.rows)||r.state==='void';
  if(r.state==='na'){FACETS.forEach(([k])=>out[k]=say('na',r.why));return out}
  // 工程实现：代码在、从正常入口走得到、跑出过结果、没有已确认的缺口。没有审过不影响它。
  const landed=n(['代码']),ran=n([...AUTO,...REAL],'pass','stale','handled'),broken=n([...AUTO,...REAL],'fail');
  out.build=r.state==='void'?say('void',r.why,'建出来'):!landed?say('na','只看成果，不涉及代码')
    :n(['代码'],'none')?say('part','代码还没有齐，或正常入口走不到','接上正常入口'):broken?say('part','代码接上了，有已经查实的不符，必要的实现还有缺口','修复')
    :!ran?say('part',n(['作者自验'],'pass')?'代码接上了，只有作者自己走过，还没有约定的用例或真实运行作证':'代码接上了，还没有跑出过结果',n(['作者自验'],'pass')?'补证':'跑一遍'):say('pass','代码在，从正常入口走得到，跑出过结果');
  // 测试验证：约定的用例和真实运行都要过。专业效果的那一层只看用例，真实运行归专业效力。
  const T=value?AUTO:[...AUTO,...REAL],all=n(T),good=n(T,'pass','handled'),old=n(T,'stale'),part=(kinds,name)=>n(kinds)?`${name} ${n(kinds,'pass','handled')}/${n(kinds)}`:'',split=[part(AUTO,'自动用例'),value?'':part(REAL,'真实运行')].filter(Boolean).join('，');
  out.test=!all?(value?say('na','没有约定用例，看专业效力'):say('none','还没有定下怎么测','定标准'))
    :n(T,'fail')?say('fail',`${split} 通过。${r.state==='fail'?r.why:'有实测不符'}`,/还没有复验/.test(r.why)&&!/条实测不符/.test(r.why)?'复验':'修复')
    :good===all?say('pass',`${split} 通过`):good?say('part',`${split} 有效，${old?`${old} 条原证失效`:''}${old&&all-good-old?'，':''}${all-good-old?`${all-good-old} 条缺证`:''}`,'补证')
    :old?say('none',`证据失效，不是功能坏了。${split} 有效，之后代码改过`,'在现在的版本上再核'):say('none','还没有结果','补证');
  // 独立审查：只认审查方和用户的结论。
  const q=(r.review&&r.review.result)||r.review||'na',code=typeof q==='string'?q:'na';
  out.review={na:say('na','不涉及代码'),pass:say('pass','独立审查通过，代码还是审过的样子'),waived:say('pass','用户明确免审'),open:say('work','已经送审，等结论','等结论'),
    fail:say('fail','独立审查点了这一项，还没有改','修复后复核'),redo:out.test.s==='pass'?say('part','审查点过这一项，已经修复，测试通过，等复核','等复核'):out.test.s==='part'?say('part','审查点过这一项，已经修复，现有的测试没有不符，另有旧证据要补，等复核','等复核'):say('fail','审查点过这一项，改了代码，还没有测试说明改好了','修复'),
    cleared:say('part','审查点过这一项，改过以后又审了一次，没有再点它，但那次整体没有通过','等整体通过'),
    unsure:say('none','那次审查没有通过，没有点这一项，有没有受影响待核','等复核'),unformed:say('none','审过，没有形成有效结论','重新送审'),lapsed:say('none','审过，之后代码改了，原来的结论不再算数','送审'),none:say('none','还没有独立审查','送审')}[code]||say('none','审查结论读不出来');
  // 专业效力：工程对不对不算。证据支持到哪一层就写到哪一层。
  const W=[...REAL,...JUDGED],cases=n(REAL,'pass'),judged=n(JUDGED,'pass'),bad=n(W,'fail'),worn=n(W,'stale'),need=n(W);
  out.worth=!value?say('na','这一项只管工程'):bad?say('fail','真实结果或独立评价不成立','修复')
    :judged&&judged+cases===need?say('pass',`独立评价或用户本人确认 ${judged} 条成立`):cases?say('part',`只有 ${cases} 个真实案例成立，不能推到别的委托，也不说明比别的做法好`,'等独立评价')
    :worn?say('none','证据失效，之后代码改过','在现在的版本上再核'):say('none',LATER[i.id]?`还没有证据。${LATER[i.id]}`:'还没有证据',LATER[i.id]?'':'等专业评价');
  if(FRESH[i.id]&&told&&!n([...AUTO,...REAL,...JUDGED,'作者自验'])){out.build=say('none','新增要求，还没有核过现在的实现做到没有','补证');if(!value)out.test=say('none','新增要求，还没有定用例','定用例')}
  if(!told)['build','test','worth'].forEach(k=>out[k]=say('none','这个版本没有带明细，请看本机工作台'));
  out.final=say(r.state,r.why);return out};
// 几项合起来：有一项没过就是没过，都不适用才是不适用，有的成立、有的还缺就是部分成立。
const together=l=>{const u=l.filter(s=>s!=='na');return !u.length?'na':u.includes('fail')?'fail':u.every(s=>s===u[0])?u[0]:u.some(s=>['pass','part'].includes(s))?'part':u.includes('work')?'work':'none'};
const Facets=(seen,LATER,FRESH={})=>{
  const {indicators:I,state,chip,esc,wrap,link}=seen,of=i=>facets(i,state(i.id),LATER,FRESH),SHORT={pass:'通过',part:'部分',work:'进行中',none:'待验证',fail:'未通过',void:'未建设',na:'不适用'};
  const cell=(l,k)=>{const counted=k==='final'?l.filter(i=>!LATER[i.id]):l,s=counted.map(i=>of(i)[k].s),need=s.filter(x=>x!=='na');return {s:together(s),ok:s.filter(x=>x==='pass').length,need:need.length}};
  const show=c=>`<span class="face"><i class="dot ${c.s}"></i><span>${SHORT[c.s]}${c.need>1&&c.s!=='pass'?`<small> ${c.ok}/${c.need}</small>`:''}</span></span>`;
  // groups：[链接, 名字, 指标]。后置的写在名字下面，不悄悄拿掉。
  const table=(what,groups)=>wrap(`<table class="faces"><thead><tr><th>${what}</th>${FACETS.map(f=>`<th>${f[1]}</th>`).join('')}</tr></thead><tbody>${groups.map(([href,name,l])=>{const later=l.filter(i=>LATER[i.id]).length;
    return `<tr><th>${href?link(href,name):esc(name)}${later?`<br><small>最终验收不等 ${later} 项已定后置的</small>`:''}</th>${FACETS.map(([k,t])=>`<td data-f="${t}">${show(cell(l,k))}</td>`).join('')}</tr>`}).join('')}</tbody></table>`);
  // 顶部：每个维度各有各的分母，不合成一个完成度。
  const top=()=>{const all=I.map(i=>[i,of(i)]),c=k=>{const u=all.map(([,f])=>f[k].s).filter(s=>s!=='na');return [u.filter(s=>s==='pass').length,u.length]},word={build:'工程已经实现',test:'必要测试已经通过',review:'独立审查已经通过',worth:'专业效力已经验证',final:'最终验收已经通过'};
    const stop=all.filter(([,f])=>f.test.s==='fail'||f.review.s==='fail'||f.worth.s==='fail').length,going=all.filter(([,f])=>f.review.s==='work').length,redo=all.filter(([,f])=>f.review.s==='part'&&f.review.next==='等复核').length,unsure=all.filter(([,f])=>/受影响待核/.test(f.review.why)).length,worn=all.filter(([,f])=>/失效/.test(f.test.why)&&f.test.s!=='pass'||/失效/.test(f.worth.why)).length;
    return {rows:FACETS.map(([k])=>[k,word[k],...c(k)]),stop,going,redo,unsure,worn,total:I.length}};
  const head=()=>{const t=top();return `<div class="tops">${t.rows.map(([k,w,a,b])=>`<div data-top="${k}"><b>${a}<small> / ${b}</small></b><span>${w}</span></div>`).join('')}</div><p>已经查实、还没有关闭的不符 <b>${t.stop}</b> 项，正在独立审查 <b>${t.going}</b> 项，已经修复等复核 <b>${t.redo}</b> 项，审查没有点名、有没有受影响待核 <b>${t.unsure}</b> 项，证据失效 <b>${t.worn}</b> 项。</p><p class="dim">共 ${t.total} 项指标。分母只算适用的，不适用的不算。五个数各看各的，不加成一个完成度。</p>`};
  const card=i=>{const f=of(i);return `<div class="fours">${FACETS.map(([k,t])=>`<div data-face="${k}"><h3>${t}</h3>${chip(f[k].s,k==='review'&&f[k].why.startsWith('用户明确免审')?'用户免审':SHORT[f[k].s])}<p>${esc(f[k].why)}</p>${f[k].next?`<small>下一步：${esc(f[k].next)}</small>`:''}</div>`).join('')}</div>`};
  return {of,table,head,card,top,cell,show}};
