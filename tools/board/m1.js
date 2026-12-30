// M1 验收的结果，只在本机页显示。内容由 tools/m1.py 的 sheets 算好，这里只排版，不另算、不另判。验收时浏览器把每一格读回去对。
const Accepted=(m,{esc,when,wrap})=>{
  const top='<h3>M1 前置验收</h3>',W={pass:'通过',fail:'未通过',lack:'证据不足'},DOT={通过:'pass',所验范围内正确:'pass',未通过:'fail',有已确认的缺陷:'fail',证据不足:'none'};
  if(!m)return `<section id="m1">${top}<p>还没有收进验收结果。先跑 tools/m1.py --evidence，再重出这一页。</p></section>`;
  const live=m.fresh&&!m.interrupted,cell=x=>DOT[x]?`<span class="face"><i class="dot ${live?DOT[x]:'none'}"></i><span>${live?'':m.interrupted?'上次是':'已失效，当时是'}${x}</span></span>`:esc(x).replaceAll('\n','<br>');
  const fold=(t,h)=>`<details><summary>${t}</summary>${h}</details>`,grid=(id,head,rows)=>rows.length?wrap(`<table data-sheet="${esc(id)}"><thead><tr>${head.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(x=>`<td>${cell(x)}</td>`).join('')}</tr>`).join('')}</tbody></table>`):`<table data-sheet="${esc(id)}"><thead><tr>${head.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody></tbody></table><p>没有。</p>`;
  const sheet=t=>t.fold?`<details><summary><b id="t:${esc(t.id)}">${esc(t.title)}</b></summary>${grid(t.id,t.head,t.rows)}</details>`:`<h4 id="t:${esc(t.id)}">${esc(t.title)}</h4>${grid(t.id,t.head,t.rows)}`;
  const past=fold(`历次结果，共 ${m.times} 次`,wrap(`<table><thead><tr><th>时间</th><th>代码</th><th>结果</th><th>当时的前置结论</th></tr></thead><tbody>${m.past.map(p=>`<tr><td>${when(p.at)}</td><td>${p.commit.slice(0,7)}</td><td>${p.mark}</td><td>${p.withdrawn?`旧判据写的“${W[p.A]}”，判据已被反证，不再算数`:W[p.A]}</td></tr>`).join('')}</tbody></table>`))+((m.unread||[]).length?`<p>有 ${m.unread.length} 份读不出来，没有算进来：${esc(m.unread.join('、'))}</p>`:'');
  const only=m.public_only?`<p>只看公开案例的那一组另算：${W[m.public_only.A]}${m.public_only.fresh?'':'，已失效'}，${when(m.public_only.at)}，结果 <code>${m.public_only.mark}</code>。它不能代替下面的结论。</p>`:'';
  if(m.withdrawn)return `<section id="m1">${top}<p><b>还没有用现在的判据跑过。</b>最近一次是旧判据写的，已被反证，不再算数。先跑 tools/m1.py --evidence，再重出这一页。</p>${only}${past}</section>`;
  return `<section id="m1">${top}${m.interrupted?'<p><b>本次结果不可核。以下是上次成功读到的记录。</b></p>':''}<p>结果 <code>${m.mark}</code>，${when(m.at)}，代码 <code>${m.commit.slice(0,7)}</code>${m.changed.length?'，当时另有没提交的改动':''}，原件 <code data-source>${esc(m.path)}</code>。${m.fresh?'代码、案例、规则和私有原件都与现在一致。':`<b>之后有 ${m.moved.length} 件依据变了，下面的结论不再算数，要重跑：</b>${esc(m.moved.slice(0,8).join('、'))}${m.moved.length>8?' 等':''}`}</p>${only}
    ${m.sheets.tables.map(sheet).join('')}
    <h4>逐案：原话、生效字段、首次偏差和原件</h4>${m.sheets.cases.map(c=>`<article data-case="${esc(c.name)}">${fold(`<b>${esc(c.title)}</b>`,c.tables.map(sheet).join('')+c.texts.map(([k,v])=>fold(esc(k),`<pre data-text>${esc(v)}</pre>`)).join(''))}</article>`).join('')}
    ${past}<p><small>没有验证：真实模型每次都读得对，专业上是否合适，创意有没有增益。</small></p></section>`};
