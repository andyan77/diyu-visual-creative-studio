// M1 验收的结果，只在本机页显示。全部取自验收命令写下的那一份，这里只排版，不另判。
const Accepted=(m,{esc,when,wrap})=>{
  if(!m)return '<section id="m1"><h3>M1 前置准备验收</h3><p>还没有收进验收结果。先跑 tools/m1.py --evidence，再重出这一页。</p></section>';
  const W={pass:'通过',fail:'未通过',lack:'证据不足'},DOT={pass:'pass',fail:'fail',lack:'none'},ST=['输入','M1','交接','M2'],FORCE={must:'必须',forbid:'不许',prefer:'偏好',reference:'只作参考',open:'留给创作者定',differ:'几份之间怎样才算不同'};
  const mark=(s,t)=>`<span class="face"><i class="dot ${m.fresh?DOT[s]:'none'}"></i><span>${t||W[s]}</span></span>`,row=l=>`<tr>${l.map(x=>`<td>${x}</td>`).join('')}</tr>`,table=(h,l)=>wrap(`<table><thead><tr>${h.map(x=>`<th>${x}</th>`).join('')}</tr></thead><tbody>${l.map(row).join('')}</tbody></table>`);
  const first=c=>ST.find(s=>c.stages[s].length),fold=(t,h)=>`<details><summary>${t}</summary>${h}</details>`,list=l=>l.length?`<ul>${l.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:'<p>没有。</p>';
  const said={B:{pass:'所验范围内正确',fail:'有已确认的缺陷',lack:'证据不足'},C:{pass:'所验范围内正确',fail:'有已确认的缺陷',lack:'证据不足'}};
  const one=c=>{const g=c.intake,at=first(c);return fold(`<b>${esc(c.name)}</b>　路径 ${c.path}　${esc(c.kind)}　${mark(at?'fail':'pass',at?`先错在 ${at}`:'各段都对')}　<small>${c.seconds} 秒，提问 ${c.asked||0} 次，实发 ${c.characters||0} 字</small>`,
    `${c.stale?`<p><b>${esc(c.stale)}</b></p>`:''}${ST.map(s=>c.stages[s].length?`<p>${s}：</p>${list(c.stages[s])}`:'').join('')}${g?`<p>原话：${esc(g.commission.text)}</p><p>要交 ${g.goal?`${g.goal.count} 套（${g.goal.rule}），原话“${esc(g.goal.quote||'用户写成字段')}”`:'没有说清'}。能不能分开交：${g.separate?`${g.separate.apart?'可以':'须一起'}，原话“${esc(g.separate.quote)}”`:g.commission.separate==null?'没有写明':g.commission.separate?'可以，用户写成字段':'须一起，用户写成字段'}。</p>
    ${table(['编号','原话','读成什么','强度','范围'],g.requirements.map(r=>[r.id,esc(r.quote),esc(r.text)+(r.alone?'<br><small>只有一次列出</small>':''),FORCE[r.force]||'没有定',r.each==null?'没有定':r.each?'每份都要':'整批里有就行']))}
    <p>还没有澄清的：</p>${list(g.points.map(p=>p.text))}${(g.changes||[]).length?`<p>比上一版变了：</p>${list(g.changes.map(x=>`${x.what}：${x.was==null?'新增':x.now==null?'撤掉':`${x.was} → ${x.now}`}`))}`:''}
    <p>数目从哪来：${g.origins.map(o=>`${o.field} ${{user:'用户写的',words:'原话读出',none:'没有说'}[o.by]}`).join('，')}</p>`:''}${(c.trail||[]).map(t=>fold(`${esc(t.position)} 实发全文和原返`,`<pre>${esc(t.sent_text||'没有留下')}</pre><pre>${esc(t.raw||'没有留下')}</pre>`)).join('')||'<p>没有请模型，全由程序读写。</p>'}`)};
  return `<section id="m1"><h3>M1 前置准备验收</h3><p>结果 <code>${m.mark}</code>，${when(m.at)}，代码 <code>${m.commit.slice(0,7)}</code>${m.changed.length?'，当时另有没提交的改动':''}。${m.fresh?'代码、案例和规则与现在一致。':'<b>之后代码、案例或规则改过，下面的结论不再算数，要重跑。</b>'}共跑过 ${m.times} 次，原件 <code>${esc(m.path)}</code></p>
    <p>A 前置准备 ${mark(m.A)}　B 业务实现 ${mark(m.B.state,said.B[m.B.state])}　C 交给 M2 ${mark(m.C.state,said.C[m.C.state])}</p><p><small>四项各自成立，不互相代签。D 见下面的六条主线。</small></p>
    <h4>八项必要交付</h4>${table(['交付','判定','依据'],Object.entries(m.needs).map(([k,v])=>k.startsWith('P8')?[esc(k),'看终端','这一页就是被核的对象，由验收命令读这一页来判']:[esc(k),mark(v.state),esc(v.why)]))}
    <h4>九项指标</h4>${table(['指标','实测','判定'],Object.entries(m.metrics).map(([k,v])=>[esc(k),`${v.top}/${v.all} <small>${esc(v.unit)}</small>`,mark(v.state)]))}
    <h4>已确认的缺陷和下一步</h4>${table(['编号','在哪一段','缺陷','下一步'],m.known.filter(k=>k.open).map(k=>[k.id,esc(k.where),esc(k.text),esc(k.next)]))}
    <h4>逐案：原话、生效字段、首次偏差和原件</h4>${m.cases.map(one).join('')}
    <h4>怎样处理</h4>${table(['谁来做','做什么'],m.work.map(([a,b])=>[esc(a),esc(b)]))}
    <h4>交出哪些字段，谁读</h4>${table(['字段','是什么','谁读'],m.contract.map(([a,b,c])=>[`<code>${esc(a)}</code>`,esc(b),esc(c)]))}
    <h4>六条主线，只算 M1 范围</h4>${table(['主线','有效验证','对应要求'],Object.entries(m.lines).map(([k,v])=>[esc(k),`${v.top}/${v.all}`,v.requirements.join('、')]))}
    ${fold('必要要求和怎样验',table(['编号','要求','有效验证','用例','反例'],m.requirements.map(r=>[r.id,esc(r.text),mark(m.covered[r.id]?'pass':'lack'),r.tests.length,r.errors.join('、')])))}
    ${fold('故意改坏的反例',table(['编号','哪一类','改坏什么','应在','认出在','看见了什么'],m.errors.map(e=>[e.id,esc(e.kind),esc(e.text),esc(e.at),esc(e.found||'没有认出'),esc(e.said)])))}
    ${fold('输入和版本',table(['案例','路径','证明范围','委托','预期','资料','声明'],Object.entries(m.inputs).map(([k,v])=>[esc(k),v.path,esc(v.kind),v.commission,v.expected,esc(v.material),v.declared||'无'])))}
    <p><small>没有验证：真实模型每次都读得对，专业上是否合适，创意有没有增益。</small></p></section>`};
