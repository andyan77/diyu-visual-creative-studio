// M1 验收的结果，只在本机页显示。全部取自验收命令写下的那一份，这里只排版，不另判。
const Accepted=(m,{esc,when,wrap})=>{
  const top='<h3>M1 前置验收</h3>',W={pass:'通过',fail:'未通过',lack:'证据不足'},DOT={pass:'pass',fail:'fail',lack:'none'},SIDE={pass:'所验范围内正确',fail:'有已确认的缺陷',lack:'证据不足'},ST=['输入','M1','交接','M2'],FORCE={must:'必须',forbid:'不许',prefer:'偏好',reference:'只作参考',open:'留给创作者定',differ:'几份之间怎样才算不同'};
  if(!m)return `<section id="m1">${top}<p>还没有收进验收结果。先跑 tools/m1.py --evidence，再重出这一页。</p></section>`;
  const row=l=>`<tr>${l.map(x=>/^[A-Z]\d+$/.test(x)?`<td style="white-space:nowrap">${x}</td>`:`<td>${x}</td>`).join('')}</tr>`,table=(h,l)=>wrap(`<table><thead><tr>${h.map(x=>`<th>${x}</th>`).join('')}</tr></thead><tbody>${l.map(row).join('')}</tbody></table>`),fold=(t,h)=>`<details><summary>${t}</summary>${h}</details>`,list=l=>l.length?`<ul>${l.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:'<p>没有。</p>';
  const mark=(s,t)=>`<span class="face"><i class="dot ${m.fresh?DOT[s]:'none'}"></i><span>${m.fresh?'':'已失效，当时是'}${t||W[s]}</span></span>`;
  const past=fold(`历次结果，共 ${m.times} 次`,table(['时间','代码','结果','当时的前置结论'],m.past.map(p=>[when(p.at),`<code>${p.commit.slice(0,7)}</code>`,`<code>${p.mark}</code>`,p.withdrawn?`旧判据的作者自验写的“${W[p.A]}”，判据已被反证，不再算数`:W[p.A]])))+((m.unread||[]).length?`<p>有 ${m.unread.length} 份读不出来，没有算进来：${esc(m.unread.join('、'))}</p>`:'');
  const only=m.public_only?`<p>只看公开案例的那一组另算：${W[m.public_only.A]}${m.public_only.fresh?'':'，已失效'}，${when(m.public_only.at)}，结果 <code>${m.public_only.mark}</code>。它不能代替上面的结论。</p>`:'';
  if(m.withdrawn)return `<section id="m1">${top}<p><b>还没有用现在的判据跑过。</b>最近一次是旧判据写的，已被反证，不再算数。先跑 tools/m1.py --evidence，再重出这一页。</p>${only}${past}</section>`;
  const first=c=>ST.find(s=>c.stages[s].length),says=l=>list(l.map(x=>`${x.sure?'':'说不准：'}${x.say}`));
  const one=c=>{const g=c.intake,at=first(c),r=c.replayed||{times:0,characters:0};return fold(`<b>${esc(c.name)}</b>　路径 ${c.path}　${esc(c.kind)}　${c.crash?mark('fail','跑断了'):mark(at?'fail':'pass',at?`先错在 ${at}`:'各段都对')}　<small>${c.seconds} 秒，本次重放 ${r.times} 次 ${r.characters} 字，不是新请求</small>`,
    `${[c.stale,c.crash].filter(Boolean).map(x=>`<p><b>${esc(x)}</b></p>`).join('')}${(c.prefilled||[]).length?`<p>事实里另有预填的约定，会一起送给模型，所以读出来的开放范围不能算是从原话读的：${esc(c.prefilled.join('；'))}</p>`:''}${ST.map(s=>c.stages[s].length?`<p>${s}：</p>${says(c.stages[s])}`:'').join('')}${g?`<p>原话：${esc(g.commission.text)}</p><p>要交 ${g.goal?`${g.goal.count} 套（${g.goal.rule}），原话“${esc(g.goal.quote||'用户写成字段')}”`:'没有说清'}。能不能分开交：${g.separate?`${g.separate.apart?'可以':'须一起'}，原话“${esc(g.separate.quote)}”`:g.commission.separate==null?'没有写明':g.commission.separate?'可以，用户写成字段':'须一起，用户写成字段'}。</p>
    ${table(['编号','原话','读成什么','强度','范围'],g.requirements.map(r=>[r.id,esc(r.quote),esc(r.text)+(r.alone?'<br><small>只有一次列出</small>':''),FORCE[r.force]||'没有定',r.each==null?'没有定':r.each?'每份都要':'整批里有就行']))}
    <p>还没有澄清的：</p>${list(g.points.map(p=>p.text))}${(g.changes||[]).length?`<p>比上一版变了：</p>${list(g.changes.map(x=>`${x.what}：${x.was==null?'新增':x.now==null?'撤掉':`${x.was} → ${x.now}`}`))}`:''}
    <p>数目从哪来：${g.origins.map(o=>`${o.field} ${{user:'用户写的',words:'原话读出',none:'没有说'}[o.by]}`).join('，')}</p>`:''}${(c.trail||[]).map(t=>fold(`${esc(t.position)} 实发全文和原返`,`<pre>${esc(t.sent_text||'没有留下')}</pre><pre>${esc(t.raw||'没有留下')}</pre>`)).join('')||'<p>没有请模型，全由程序读写。</p>'}`)};
  const spent=Object.entries(m.spent),sum=k=>spent.reduce((n,[,v])=>n+v[k],0),miss=m.lost.map(x=>`${x.pending?'待取证':'缺'}：${x.case} 的${x.part}，${x.why}`);
  return `<section id="m1">${top}<p>结果 <code>${m.mark}</code>，${when(m.at)}，代码 <code>${m.commit.slice(0,7)}</code>${m.changed.length?'，当时另有没提交的改动':''}，原件 <code>${esc(m.path)}</code>。${m.fresh?'代码、案例、规则和私有原件都与现在一致。':`<b>之后有 ${m.moved.length} 件依据变了，下面的结论不再算数，要重跑：</b>${esc(m.moved.slice(0,8).join('、'))}${m.moved.length>8?' 等':''}`}</p>
    <p>A 前置验收能力 ${mark(m.A)}　B 业务实现 ${mark(m.B.state,SIDE[m.B.state])}　C 交给 M2 ${mark(m.C.state,SIDE[m.C.state])}</p><p><small>四项各自成立，不互相代签。D 见下面的六条主线。</small></p>${only}
    <h4>A 的两个来源，分开记</h4>${table(['谁验的','针对哪一版','结论'],[['作者自验，就是这一次',`<code>${m.commit.slice(0,7)}</code>`,mark(m.own)],...(m.review.past||[]).slice().reverse().map(r=>['独立复验',`<code>${r.commit.slice(0,7)}</code>${r.same?'，就是这一版判据':'，之后判据改过'}`,`${W[r.result]||'没有结论'}　${esc(r.title)}`])])}<p>${mark(m.review.state)}　${esc(m.review.why)}</p>
    ${miss.length?`<h4>还缺的证据</h4>${list(miss)}`:''}
    <h4>八项必要交付</h4>${table(['交付','判定','依据'],Object.entries(m.needs).map(([k,v])=>k.startsWith('P8')?[esc(k),'看终端','这一页就是被核的对象，由验收命令读这一页来判']:[esc(k),mark(v.state),esc(v.why)]))}
    <h4>九项指标</h4>${table(['指标','实测','判定'],Object.entries(m.metrics).map(([k,v])=>[esc(k),`${v.top}/${v.all} <small>${esc(v.unit)}</small>`,mark(v.state)]))}
    <h4>已确认的缺陷和下一步</h4>${table(['编号','在哪一段','缺陷','这次','下一步'],m.known.filter(k=>k.open).map(k=>[k.id,esc(k.where),esc(k.text),esc(k.status),esc(k.next)]))}
    <h4>逐案：原话、生效字段、首次偏差和原件</h4>${m.cases.map(one).join('')}
    <h4>真实实发</h4>${table(['案例','次数','逐次累计','去重以后','可证实收','Token'],[...spent.map(([k,v])=>[esc(k),v.times,`${v.characters} 字`,`${v.distinct} 字`,v.received,v.tokens==null?'未知':v.tokens]),['合计',sum('times'),`${sum('characters')} 字`,`${sum('distinct')} 字`,sum('received'),spent.some(([,v])=>v.tokens==null)?'未知':sum('tokens')]])}<p><small>从历史账本逐次算。验收只回放，没有发新请求。费用没有计价依据，未知。</small></p>
    <h4>怎样处理</h4>${table(['谁来做','做什么'],m.work.map(([a,b])=>[esc(a),esc(b)]))}
    <h4>交出哪些字段，谁读</h4>${table(['字段','是什么','谁读'],m.contract.map(([a,b,c])=>[`<code>${esc(a)}</code>`,esc(b),esc(c)]))}
    <h4>六条主线，数的是要求有没有验到，不是效果</h4>${table(['主线','有效验证','对应要求','没有证到的'],Object.entries(m.lines).map(([k,v])=>[esc(k),`${v.top}/${v.all}`,v.requirements.join('、'),esc(v.limit)]))}
    ${fold('必验集合',table(['编号','路径','职责','证据种类','案例'],m.duties.map(d=>[d.id,d.path,esc(d.text),esc(d.by),d.cases.map(esc).join('、')])))}
    ${fold('必要要求和怎样验',table(['编号','要求','有效验证','用例','反例'],m.requirements.map(r=>[r.id,esc(r.text),mark(m.covered[r.id]),r.tests.length,r.errors.join('、')])))}
    ${fold('故意改坏的反例和陷阱',table(['编号','改坏什么','真的变了什么','应在','先看出来的','看见了什么'],[...m.errors.map(e=>[e.id,`${esc(e.kind)}：${esc(e.text)}`,esc(e.moved||'没有变'),`${esc(e.at)} <code>${esc(e.target.field)}</code> ${esc(e.target.object)}`,e.located?'是它':esc(e.lead?e.lead.join(' '):'没有'),e.verdict==='hit'?esc(e.said):`${esc(e.verdict)}：${esc(e.said)}`]),...m.traps.map(e=>[e.id,`陷阱：${esc(e.text)}`,esc(e.moved||''),`应判${esc(e.expect)}`,'',`判成${esc(e.verdict)}`])]))}
    ${fold('改写说明，看核对脚本认不认得',table(['说法','该不该报','判得对不对','头一个报的是不是它','报了什么'],m.wordings.map(w=>[esc(w.text),`${w.bad?'意思变了，该报':'意思没变，不该报错'}${w.rare?'，少见说法':''}`,!w.ran?'没有跑':w.right?'对':'不对',!w.bad?'':w.located?'是':w.rare?'不要求':'不是',esc(w.said)])))}
    ${fold('输入和版本',table(['案例','路径','证明范围','委托','预期','资料','声明'],Object.entries(m.inputs).map(([k,v])=>[esc(k),v.path,`${esc(v.kind)}${v.plain?'':'，带预填'}`,v.commission,v.expected,esc(v.material),v.declared||'无'])))}
    ${past}
    <p><small>没有验证：真实模型每次都读得对，专业上是否合适，创意有没有增益。</small></p></section>`};
