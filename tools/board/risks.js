// 两份网页共用：换十二种问法看同一批指标，和从“值得探索”走到“用户实得选择”的九步。
// 查什么、看哪几项写在 indicators.toml。状态由网页给的 state 现取，这里不另算分，也不当放行关卡。
// seen：indicators、nodes、state(编号)、chip、lines、card（一块区域）、note（一行小字）、to（各种链接）、back（回到来处）。
const Risks=(RISKS,PATH,seen)=>{
  const {indicators:I,nodes:N,state,chip,lines,card,note,esc,to}=seen,name=id=>N.find(n=>n.id===id).name,place=Object.fromEntries(I.map((i,n)=>[i.id,n]));
  const items=r=>r.items.map(id=>I.find(i=>i.id===id)).sort((a,b)=>place[a.id]-place[b.id]),ok=i=>['pass','na'].includes(state(i.id).state);
  const ORDER=['fail','part','none','work','void','pass','na'],worst=l=>ORDER.find(s=>l.some(i=>state(i.id).state===s))||'none';
  const dots=l=>l.map(i=>`<i class="dot ${state(i.id).state}" title="${esc(i.id+' '+i.title)}"></i>`).join('');
  // 沿环节先后找：最早不符的一项。没有不符的，找最早还没有过的一项。
  const where=l=>{const bad=l.findIndex(i=>state(i.id).state==='fail'),at=bad<0?l.findIndex(i=>!ok(i)):bad,i=l[at];if(!i)return null;
    return {i,bad:bad>=0,last:bad>=0&&i.fault?i.fault.last:l.slice(0,at).filter(ok).map(x=>`${x.id} ${x.title}`).pop()}};
  const link=(k,t)=>`<a href="${k}">${esc(t)}</a>`;
  const tile=(href,no,title,l,ask)=>`<a class="item" href="${href}"><span>${chip(worst(l))}</span><span><b>${esc(title)}</b> <small>${esc(no)}</small> <span class="dots">${dots(l)}</span></span>${note(esc(ask))}</a>`;
  const list=()=>card(`<h1>十二项创意风险</h1><p class="dim">每一项都是换个问法看同一批指标，不另外打分，也不是放行关卡。绿色只说明工程上核过，不说明创意变好了。</p><div class="list">${RISKS.map(r=>tile(to.risk(r.id),`风险 ${r.id}`,r.name,items(r),r.ask)).join('')}</div>`);
  const path=()=>card(`<h2>从值得探索到用户实得的选择</h2><p class="dim">哪一步先断，后面的好坏就说明不了前面。点开看那一步的指标，要追到原件用编号在本机找。</p><div class="list">${PATH.map((p,n)=>tile(to.step(n+1),`第 ${n+1} 步`,p.name,items(p),(w=>w?`${w.bad?'最早不符':'最早还差'}：${w.i.id} ${w.i.title}`:'这一步都过了')(where(items(p))))).join('')}</div>`);
  const body=(head,ask,l,nodes,ways)=>{const w=where(l),past=l.filter(i=>i.fault&&state(i.id).state!=='fail'),open=l.filter(i=>!ok(i)),down=[...new Set(open.filter(i=>!w.bad||state(i.id).state==='fail').flatMap(i=>i.down||[]))].sort();
    return card(`${ways}<h1>${esc(head)}</h1><p>${esc(ask)}</p><dl>${[
      [w&&w.bad?'最早不符的一项':'最早还差的一项',w?`${link(to.item(w.i.id),`${w.i.id} ${w.i.title}`)} ${chip(state(w.i.id).state)}`:'没有，都过了'],
      ['最后一致处',esc(w?w.last||'在它之前没有已经过的一项':'最后一步')],
      ['首次可证偏差',esc(w&&w.bad?w.i.fault?w.i.fault.first:'还没有定位':'现在没有实测不符')],
      [w&&w.bad?'受影响的下游':'补齐之前牵涉的下游',down.map(k=>link(to.node(k),`${k} ${name(k)}`)).join('　')||'没有'],
      ['下一步',w?esc(state(w.i.id).why):'不用再做'],
      ['先看哪几个节点',nodes.map(k=>link(to.node(k),`${k} ${name(k)}`)).join('　')]].map(([a,b])=>`<dt>${a}</dt><dd>${b}</dd>`).join('')}</dl>`)
    +card(`<h2>按环节先后看各项</h2>${lines(l,'')}`)
    +(past.length?card(`<h2>以前查明、现在不再复现的偏差</h2><p class="dim">这些是历史记录，不是现在的故障。</p><div class="list">${past.map(i=>`<a class="item" href="${to.item(i.id)}"><span class="chip">历史</span><span><b>${esc(i.fault.first)}</b> <small>${i.id}</small></span>${note(`原因：${esc(i.fault.cause)}`)}</a>`).join('')}</div>`):'')};
  return {list,path,risk:id=>{const r=RISKS.find(x=>x.id===id);return r?body(`风险 ${r.id}　${r.name}`,r.ask,items(r),r.nodes,link(to.risks,'返回十二项风险')):null},
    step:n=>{const p=PATH[n-1];return p?body(`第 ${n} 步　${p.name}`,`${n>1?`上一步是“${PATH[n-2].name}”。`:''}${PATH[n]?`下一步是“${PATH[n].name}”。`:'这是最后一步。'}`,items(p),[...new Set(items(p).map(i=>i.node))],link(to.home,'返回首页')):null},
    find:t=>{const m=t.trim().match(/^风险\s*(\d{1,2})$/);return m&&RISKS.some(r=>r.id===m[1].padStart(2,'0'))?m[1].padStart(2,'0'):null}};
};
