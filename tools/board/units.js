// 两份网页共用：首页的十个单元、五条阻断、同案顶栏和没有归到指标的故障。
// 哪个节点归哪个单元、要交什么、主指标的目标写在 indicators.toml，随模板走。状态一律现取，这里不另判，也不合成总分。
// seen：indicators、nodes、lines、works、risks、stages、runs、records、checks、stray（本机才有）、commit、now()、known()、state、name、four、chip、esc、when、to、local。
const Units=(UNITS,BLOCKS,FRESH,seen)=>{
  const {indicators:I,nodes:N,runs:R,records:REC,state,four,chip,esc,when,to}=seen,byI=Object.fromEntries(I.map(i=>[i.id,i])),byN=Object.fromEntries(N.map(n=>[n.id,n]));
  const ORDER=['fail','part','none','work','void','pass','na'],FACES=[['build','工程实现'],['test','测试验证'],['review','独立审查'],['worth','专业效力'],['final','最终验收']],WORD={pass:'通过',part:'部分',work:'进行中',none:'待验证',fail:'未通过',void:'未建设',na:'不适用'};
  const unitOf=node=>UNITS.find(u=>u.nodes.includes(node)),own=u=>I.filter(i=>u.nodes.includes(i.node)),sha=v=>(v||'').slice(0,7),a=(h,t)=>`<a href="${h}">${esc(t)}</a>`;

  // ---- 查询角度。只决定看哪几项，不改结论和分母 ----
  const F={line:'',node:'',work:'',risk:'',state:''},open=new Set();
  let spot=null,run=[...R].sort((x,y)=>y.opened-x.opened)[0]||null;
  const active=()=>Object.values(F).some(Boolean);
  const hit=i=>(!F.line||(i.lines||[]).includes(+F.line))&&(!F.node||i.node===F.node)&&(!F.work||(i.works||[]).includes(+F.work))&&(!F.risk||seen.risks.find(r=>r.id===F.risk).items.includes(i.id))&&(!F.state||state(i.id).state===F.state);

  // ---- 五条阻断。点到指标的取那项指标的证据；工作台自己的取标题写着“阻断④”的登记记录 ----
  // 私有页上没有获准带出的标题只写“说明只在本机”，认不出是哪一条，就说请看本机，不说没有登记。
  const dark=!seen.local&&REC.some(r=>/只在本机/.test(r.title||''));
  const version=r=>sha(r.version||r.commit),tagged=(r,b)=>(r.title||'').includes(`阻断${b.mark}`);
  const block=b=>{
    const found=REC.find(r=>r.title===b.found),was=found&&found.result==='fail'?{s:'fail',why:`${version(found)} 独立审查未通过，记录 ${found.no}`}:{s:'none',why:dark?'请看本机':'没有找到那次审查的记录'};
    let now,review;
    if(b.items.length){
      const f=b.items.map(id=>four.of(byI[id])),t=f.map(x=>x.test),q=f.map(x=>x.review),bad=t.filter(x=>x.s==='fail');
      now=q.some(x=>x.s==='fail'&&/还没有改/.test(x.why))||bad.some(x=>x.next!=='复验')?{s:'fail',why:'还没有修好'}:bad.length?{s:'part',why:'代码改过，还没有复验'}:t.every(x=>x.s==='pass')?{s:'pass',why:`已修，${b.items.join('、')} 在这一版测过`}:{s:'none',why:'缺这一版的证据'};
      review=[...q].sort((x,y)=>ORDER.indexOf(x.s)-ORDER.indexOf(y.s))[0];
    }else{
      const l=REC.filter(r=>tagged(r,b)&&r.at>(found?found.at:0)).sort((x,y)=>x.at-y.at),mine=l.filter(r=>r.kind!=='独立审查').pop(),his=l.filter(r=>r.kind==='独立审查').pop();
      const far=r=>!seen.local&&version(r)!==sha(seen.commit)?'，之后有没有再改请看本机':'';
      now=!mine?dark?{s:'none',why:'请看本机'}:{s:'fail',why:'还没有登记修复和复验'}:mine.result!=='pass'?{s:'fail',why:`还没有修好，记录 ${mine.no}`}:mine.moved?{s:'none',why:`${version(mine)} 上核过，之后工作台又改过，要再核`}:{s:'pass',why:`已修，${version(mine)} 自验通过，记录 ${mine.no}${far(mine)}`};
      review=his&&his.result==='pass'&&!his.moved?{s:'pass',why:`独立审查确认，记录 ${his.no}${far(his)}`}:his&&his.result==='fail'?{s:'fail',why:`独立审查仍未通过，记录 ${his.no}`}:now.s==='pass'?{s:'part',why:'已修待独审'}:{s:'none',why:dark?'请看本机':'还没有送复核'};
    }
    const closed=now.s==='pass'&&review.s==='pass';
    return {b,was,now,review,closed,mark:closed?'已关闭':now.s==='pass'?'已修待独审':now.s==='part'?'已改待复验':'未关闭'};
  };
  const tone=x=>x.closed?'pass':x.mark==='未关闭'?'fail':'part';
  const blocks=()=>{
    const l=BLOCKS.map(block),causes=[...new Set(BLOCKS.map(b=>b.cause))],n=f=>l.filter(f).length;
    return `<h2>差异复核的五条阻断</h2><p>共 ${l.length} 条，未关闭 <b>${n(x=>!x.closed)}</b> 条，其中已修待独审 <b>${n(x=>!x.closed&&x.now.s==='pass')}</b> 条。${new Set(BLOCKS.flatMap(b=>b.items)).size} 项业务指标受影响，另有 ${BLOCKS.filter(b=>!b.items.length).length} 条是工作台自己的缺陷。</p>
    <div class="blocks">${l.map(x=>`<div data-block="${x.b.id}"><p><b>${x.b.mark} ${esc(x.b.name)}</b><br>${chip(tone(x),x.mark)} <small>${x.b.units.map(u=>a(to.unit(u),u)).join('、')||'工作台'}${x.b.items.length?`，指标 ${x.b.items.map(id=>a(to.item(id),id)).join('、')}`:''}</small></p>${[['原来',x.was],['现在',x.now],['独立审查',x.review]].map(([t,y])=>`<p><small>${t}</small><br>${esc(y.why)}</p>`).join('')}</div>`).join('')}</div>
    <h3 style="margin:14px 0 6px">按三处共同原因看</h3><ul>${causes.map(c=>`<li>${esc(c)}：${l.filter(x=>x.b.cause===c).map(x=>`${x.b.mark}${x.mark}`).join('，')}</li>`).join('')}</ul>`;
  };

  // ---- 没有归到任何指标的故障。同一题目后来重新核过的，以新的为准 ----
  const loose=()=>{
    const linked=new Set(I.flatMap(i=>(state(i.id).proof||[]).map(p=>p.no))),last={},check=seen.checks[seen.checks.length-1];
    REC.filter(r=>r.kind!=='独立审查').forEach(r=>{if(!last[r.title]||last[r.title].at<r.at)last[r.title]=r});
    const bad=Object.values(last).filter(r=>r.result==='fail'&&!linked.has(r.no)&&!BLOCKS.some(b=>!b.items.length&&tagged(r,b)));
    const cases=seen.stray?seen.stray.map(t=>[check.id,`用例 ${t} 不符`,to.record(check.id)]):check&&check.bad?[[check.no,`最近一次统一检查有 ${check.bad} 条不符，归不归得到指标请看本机`,to.record(check.no)]]:[];
    return [...bad.map(r=>[r.no,`${r.title}，${r.kind}，${version(r)}。同一题目还没有复验通过的记录`,to.record(r.no)]),...cases];
  };
  const stray=()=>{
    if(!seen.now())return '';
    const l=loose();
    return `<h2>没有归到指标的故障</h2>${l.length?`<ul>${l.map(([no,t,h])=>`<li>${h?a(h,no):`<code>${esc(no)}</code>`}　${esc(t)}</li>`).join('')}</ul>`:'<p class="dim">没有。查实的不符都已经挂在某项指标或某条阻断上。</p>'}`;
  };

  // ---- 实测只取选定那次运行里有据的 ----
  const FACT={sent:'必带和附图逐字送到',isolated:'禁带没有混进来',once:'没有重复首发',fields:'原返逐字入档',drawn:'送拍带着同版的决定和条件',blind:'独立观察没有看到答案',given:'实交对得上清单',version:'图、条件和 CEA 同版',cost:'实耗'};
  const measured=u=>!run?[]:u.seen.map(k=>{
    const [from,name]=k.split('.');
    if(from==='funnel')return [name,run.funnel[name]==null?'未知':String(run.funnel[name])];
    if(from==='facts'){const f=run.facts[name];return f?[FACT[name]||f.expect,name==='cost'?f.actual:`${{pass:'符合',fail:'不符',none:'缺证'}[f.result]}，${f.actual}`]:[name,'未知']}
    return [name,seen.local?(run.own[name]||{}).text||'未知':'看本机'];
  });
  const reading=u=>{
    const m=measured(u);
    if(!run||!m.length)return '<b>未知</b>';
    return `${esc(run.no)}（${esc(run.nature)}，${sha(run.commit)||'版本未写'}${sha(run.commit)===sha(seen.commit)?'':'，不是现在这版'}）：${m.map(([k,v])=>`${esc(k)} <b>${esc(v)}</b>`).join('；')}`;
  };
  const todo=i=>{const f=four.of(i);return ['test','build','review','worth'].map(k=>f[k].next).find(Boolean)||''};
  const focus=u=>{
    const l=own(u),say=[],on=BLOCKS.filter(b=>b.units.includes(u.id)).map(block).filter(x=>!x.closed),of=i=>state(i.id).state;
    const bad=l.filter(i=>of(i)==='fail'),fresh=l.filter(i=>FRESH[i.id]&&of(i)==='none'),rest=l.filter(i=>!fresh.includes(i)&&!['pass','na','fail'].includes(of(i))).sort((x,y)=>ORDER.indexOf(of(x))-ORDER.indexOf(of(y)));
    on.forEach(x=>say.push(`阻断${x.b.mark}${x.mark}：${x.b.name}`));
    if(bad.length)say.push(`${bad.length} 项实测不符，先看 ${bad[0].id} ${bad[0].title}`);
    if(fresh.length)say.push(`新增要求待验证 ${fresh.length} 项：${fresh.map(i=>i.id).join('、')}`);
    if(rest.length)say.push(`另有 ${rest.length} 项没有过，先看 ${rest[0].id}：${todo(rest[0])||state(rest[0].id).why}`);
    const i=bad[0]||fresh[0]||rest[0],stop=on.find(x=>x.now.s==='fail');
    return {say,next:stop?`修阻断${stop.b.mark}，在同一版复验`:i?`${i.id}：${i===fresh[0]&&!bad.length?'定用例，在现在的版本上跑一遍':todo(i)||'补证'}`:'不用再做'};
  };

  // ---- 点开以后的四组 ----
  const rows=i=>(state(i.id).proof||[]).filter(p=>!p.past&&p.kind!=='代码').flatMap(p=>p.count?Object.entries(p.count).map(([result,n])=>({...p,result,n})):[{...p,n:1}]);
  const count=(l,kinds,...res)=>l.filter(p=>kinds.includes(p.kind)&&(!res.length||res.includes(p.result))).reduce((x,p)=>x+p.n,0);
  const fresh=i=>FRESH[i.id]?' <span class="fresh">新增要求</span>':'';
  const running=u=>{
    const keep=run?run.things.filter(t=>t.mark!=='没有选中'):[],at=seen.stages.map((s,n)=>[s,n]).filter(([s])=>s[0].split('–').some(k=>u.nodes.includes(k)));
    const kind={计算:'这一段主要是程序计算，不给模型组包，只看用了哪些字段和依据。',组包:'这一段要给专家或判断的一方组包。必带、可带和禁带看“取材与隔离”。',评测:'只读结果，独立评价，不参与生产。'}[u.kind];
    return `<section><h3>一　输入与运行</h3><p>${kind}</p>${u.nodes.map(k=>byN[k]).filter(Boolean).map(n=>`<h4>${a(to.node(n.id),`${n.id} ${n.name}`)}</h4><dl>${[['输入',n.input],['处理',n.work],['取材与隔离',n.context],['输出',n.output]].map(([t,v])=>`<dt>${t}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`).join('')}<p>下一位使用者：${esc(u.user)}</p>
      ${run?`<h4>同案 ${esc(run.no)}</h4><ul>${at.map(([s,n])=>`<li>${esc(s[1])}：${keep.length} 项里 ${keep.filter(t=>t.have[n]).length} 项有原件</li>`).join('')||'<li>这一段没有单独的原件</li>'}</ul><p>${to.views(u.id,run).map(([h,t])=>a(h,t)).join('　')}</p>`:'<p>还没有登记运行。</p>'}</section>`;
  };
  const metrics=l=>`<section><h3>二　指标与验证</h3>${l.map(i=>{
    const r=state(i.id),f=four.of(i),p=rows(i),how=[['可控','自动用例'],['真实','真实运行'],['独立评价','独立评价'],['用户决定','用户决定']].map(([k,t])=>count(p,[k])?`${t} ${count(p,[k])} 条`:'').filter(Boolean).join('，');
    return `<div class="metric" data-item="${i.id}"><p><b>${a(to.item(i.id),`${i.id} ${i.title}`)}</b> ${chip(r.state)}${fresh(i)}</p><p>通过条件：${esc(i.expect)}</p><p>怎么验：${how||(i.layer==='value'?'专业方或用户本人看':'还没有定')}。预期来自 ${esc(i.clause)}</p><p>实测：${esc(r.why)}</p><p><small>${FACES.map(([k,t])=>`${t} ${WORD[f[k].s]}`).join('　')}</small></p>${todo(i)?`<p>下一步：${esc(todo(i))}</p>`:''}</div>`;
  }).join('')}</section>`;
  const tests=l=>`<section><h3>三　测试与验收</h3><p><small>登记的条数和这次有效通过的条数分开写。没有登记用例，不等于零条不符。同一条用例可能支持几项，不相加。</small></p>${l.map(i=>{
    const p=rows(i),auto=count(p,['可控']),real=count(p,['真实']),good=count(p,['可控'],'pass','handled'),off=[['fail','不符'],['stale','原证失效'],['none','没有结果']].map(([k,t])=>count(p,['可控'],k)?`${t} ${count(p,['可控'],k)}`:'').filter(Boolean).join('，');
    const bad=p.filter(q=>q.kind==='可控'&&!['pass','handled'].includes(q.result)).flatMap(q=>q.cases||[q.what]),last=p.filter(q=>q.at).sort((m,n)=>n.at-m.at)[0];
    return `<div class="metric" data-tests="${i.id}"><p><b>${esc(i.id)}</b>${fresh(i)}　${!seen.known()?'这个版本没有带明细，请看本机':auto?`登记 ${auto} 条用例，这次有效通过 <b>${good}</b> 条${off?`，${off}`:''}`:'<b>没有登记用例</b>，不算通过'}${real?`。真实运行 ${count(p,['真实'],'pass')}/${real} 条有效`:''}</p>${last?`<p><small>最近的依据 ${esc(last.no||'没有编号')}，版本 ${sha(last.version)||'未写'}，${when(last.at)}</small></p>`:''}${bad.length?`<details><summary><small>没有通过的 ${bad.length} 条</small></summary><p><small>${bad.slice(0,40).map(esc).join('<br>')}</small></p></details>`:''}</div>`;
  }).join('')}</section>`;
  const spots=i=>{const f=i.fault||{};return `<dl><dt>最后一致处</dt><dd>${esc(f.last||'还没有定位')}</dd><dt>首处可证差异</dt><dd>${esc(f.first||'还没有定位')}</dd><dt>原因</dt><dd>${esc(f.cause||'未知')}</dd></dl>`};
  const evidence=(u,l)=>{
    const on=BLOCKS.filter(b=>b.units.includes(u.id)).map(block),bad=l.filter(i=>state(i.id).state==='fail'),past=l.filter(i=>i.fault&&!bad.includes(i)),down=[...new Set(l.filter(i=>!['pass','na'].includes(state(i.id).state)).flatMap(i=>i.down||[]).map(unitOf).filter(Boolean))],nos=[...new Set(l.flatMap(i=>rows(i).map(p=>p.no).filter(Boolean)))];
    return `<section><h3>四　证据与处置</h3>${on.map(x=>`<p>${chip(tone(x),`阻断${x.b.mark}${x.mark}`)} ${esc(x.b.name)}。原来：${esc(x.was.why)}。现在：${esc(x.now.why)}。独立审查：${esc(x.review.why)}</p>`).join('')}${bad.map(i=>`<h4>${a(to.item(i.id),`${i.id} ${i.title}`)}</h4>${spots(i)}`).join('')||'<p>现在没有实测不符的指标。</p>'}
      ${past.length?`<details><summary>以前查明、现在不再复现的 ${past.length} 处</summary>${past.map(i=>`<h4>${esc(i.id)}</h4>${spots(i)}`).join('')}</details>`:''}<p>没有过的几项影响到：${down.map(d=>a(to.unit(d.id),d.id==='13'?d.name:`${d.id} ${d.name}`)).join('、')||'没有'}</p><p>证据编号：${nos.map(no=>to.record(no)?a(to.record(no),no):`<code>${esc(no)}</code>`).join('　')||'还没有'}</p></section>`;
  };
  const body=u=>{const all=own(u),l=all.filter(hit);return `<div class="in">${u.id==='M1'&&seen.m1?seen.m1():''}${active()?`<p>筛选后看其中 ${l.length} 项，本单元共 ${all.length} 项。</p>`:''}${running(u)}${metrics(l)}${tests(l)}${evidence(u,l)}</div>`};

  // ---- 首页的十行 ----
  const row=u=>{
    const l=own(u),k=l.filter(hit).length,f=focus(u);
    if(active()&&!k)return '';
    return `<details class="unit" id="unit-${u.id}" data-unit="${u.id}" ${open.has(u.id)?'open':''}><summary><div class="who"><b>${esc(`${u.id} ${u.name}`)}</b>${u.now?`<p><span class="fresh">${esc(u.now)}</span></p>`:''}<p>要交：${esc(u.give)}</p>${active()?`<p><small>命中 ${k} 项，本单元 ${l.length} 项</small></p>`:''}</div>
      <div><p><small>主指标目标</small><br>${esc(u.goal)}</p><p><small>有据实测</small><br>${reading(u)}</p><p><small>还缺：${esc(u.lack)}</small></p></div>
      <div class="five">${FACES.map(([id,t])=>`<span><small>${t}</small>${four.show(four.cell(l,id))}</span>`).join('')}</div>
      <div><p><small>差在哪里</small><br>${f.say.map(esc).join('<br>')||'没有'}</p><p><small>下一步</small><br>${esc(f.next)}</p></div></summary>${open.has(u.id)?body(u):''}</details>`;
  };
  const list=()=>{
    const shown=UNITS.filter(u=>u.id!=='13').map(row),off=shown.filter(x=>!x).length,one=UNITS.find(u=>u.id==='13');
    return `<div class="units">${shown.join('')}</div>${off?`<p><small>${off} 个单元没有命中，收起来了。清掉筛选就回来，各单元的结论没有变。</small></p>`:''}${one?`<h3 style="margin:18px 0 8px">独立评测，单独看，不占上面十行</h3><div class="units">${row(one)||'<p style="padding:10px 15px"><small>没有命中</small></p>'}</div>`:''}`;
  };
  const pick=(k,t,l)=>`<label>${t}<select data-u="${k}"><option value="">全部</option>${l.map(([v,x])=>`<option value="${esc(v)}" ${F[k]===String(v)?'selected':''}>${esc(x)}</option>`).join('')}</select></label>`;
  const pickers=()=>`<div class="pickers">${pick('line','主线',Object.entries(seen.lines).map(([k,v])=>[k,`${k} ${v}`]))}${pick('node','节点',N.map(n=>[n.id,`${n.id} ${n.name}`]))}${pick('work','工作',seen.works.map(w=>[w.id,`${w.id} ${w.name}`]))}${pick('risk','风险',seen.risks.map(r=>[r.id,`${r.id} ${r.name}`]))}${pick('state','最终验收',ORDER.map(s=>[s,seen.name(s)]))}<button data-clear="units" ${active()?'':'disabled'}>清掉筛选</button></div>`;

  // ---- 同案顶栏。五个数各有各的单位，不相加 ----
  const bar=still=>{
    if(!run)return '<h2>同案</h2><p class="dim">还没有登记运行，目标、格数、产量、独立份数和实交都是未知。</p>';
    const f=run.funnel,g=run.goal,n=(v,t)=>v==null?'未知':`${v} ${t}`,box=(t,v,w)=>`<div><small>${t}</small><b>${v}</b><small>${w}</small></div>`;
    return `<div class="row"><h2 style="margin:0">同案</h2>${still?`<b>${esc(run.no)}　${esc(run.key||'')}　${when(run.opened)}</b>`:`<select data-run aria-label="选一次运行">${R.map(r=>`<option value="${esc(r.no)}" ${r===run?'selected':''}>${esc(r.no)}　${esc(r.key||'')}　${when(r.opened)}</option>`).join('')}</select>`}<small>${esc(run.nature)}，程序 ${sha(run.commit)||'未写'}${run.continues?'，接续自更早的运行':''}${run.rehearsal?'，选定和确认是演练':''}</small></div>
    <div class="goalbar">${box('用户目标',!g?'看本机':g.distinct?`${g.distinct} 份彼此不同的`:'没有写份数',!g?'原话只在本机':`${g.quotes.length?`原话“${g.quotes.map(esc).join('”“')}”。`:''}强度：账本没有记`)}${box('规划格数',n(f['排上'],'格'),g&&g.planned!=null?`请求 ${g.planned} 格`:'现行计划的行数')}${box('专家完整产量',n(f['成方案'],'份'),run.continues?'含接续带来的':'入档的完整方案')}${box('合格且彼此不同','未知',`合格 ${n(f['合格'],'份')}。彼此是不是不同，账本没有记成数目`)}${box('实际交达',n(f['实际交出'],'份'),esc((run.facts.given||{}).actual||''))}</div>
    <details><summary><small>八类事实各看各的</small></summary><p><small>计划 ${n(f['排上'],'格')}；尝试 ${run.asked==null?'未知':`${run.asked} 笔请求，含出图和判断`}；生成 ${n(f['成方案'],'份')}；合格 ${n(f['合格'],'份')}；展示 ${n(f['列过清单'],'份')}；交达 ${n(f['实际交出'],'份')}；查看 未知，没有可靠的查看记录；选择 ${run.chosen==null?'看本机':`${run.chosen} 份`}。</small></p></details>`;
  };
  const fill=()=>[['u-bar',()=>bar()],['u-pick',pickers],['u-list',list]].forEach(([id,f])=>{const e=document.getElementById(id);if(e)e.innerHTML=f()});
  const bind=root=>{
    root.addEventListener('toggle',e=>{const d=e.target,id=d.dataset&&d.dataset.unit;if(!id)return;if(!d.open)return open.delete(id);open.add(id);if(!d.querySelector('.in'))d.insertAdjacentHTML('beforeend',body(UNITS.find(u=>u.id===id)))},true);
    root.addEventListener('change',e=>{const k=e.target.dataset||{};if('run' in k){run=R.find(r=>r.no===e.target.value);fill()}else if(k.u){if(!active())spot=scrollY;F[k.u]=e.target.value;fill()}});
    root.addEventListener('click',e=>{if(!e.target.closest||!e.target.closest('[data-clear=units]'))return;Object.keys(F).forEach(k=>F[k]='');fill();if(spot!=null)scrollTo({top:spot,behavior:'instant'});spot=null});
  };
  return {bar:still=>`<div id="u-bar">${bar(still)}</div>`,list:()=>`<div id="u-pick">${pickers()}</div><div id="u-list">${list()}</div>`,blocks,stray,bind,block,focus,own,unitOf,loose,measured,body,
    open:id=>UNITS.some(u=>u.id===id)&&!!open.add(id),filter:f=>Object.assign(F,f),choose:no=>{run=R.find(r=>r.no===no)||run},
    find:t=>{const m=t.trim().match(/^M(\d{1,2})$/i),id=m&&`M${+m[1]}`;return id&&UNITS.some(u=>u.id===id)?id:null}};
};
