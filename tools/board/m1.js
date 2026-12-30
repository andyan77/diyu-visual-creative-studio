// M1 前置验收的结果。原样排版，不另算、不另判。验收时用浏览器打开，把结论、逐项状态和说明读回去和结果原件对。
const Accepted=(m,{esc,when,wrap})=>{
  const top='<h3>M1 前置验收</h3>',W={pass:'通过',fail:'未通过',lack:'证据不足'},DOT={pass:'pass',fail:'fail',lack:'none'},r=m&&m.result;
  const past=m&&m.past.length?`<details><summary>历次结果，共 ${m.past.length} 次</summary>${wrap(`<table><tr><th>时间</th><th>代码</th><th>当时的结论</th></tr>${m.past.map(p=>`<tr><td>${when(p.at)}</td><td>${esc(p.commit.slice(0,7))}</td><td>${p.old?'旧的验收范围，不再算数':W[p.state]}</td></tr>`).join('')}</table>`)}</details>`:'';
  if(!r)return `<section id="m1">${top}<p>还没有现在这套范围的结果。先跑 tools/m1.py，再重出这一页。</p>${past}</section>`;
  const live=!m.stale.length,face=s=>`<span class="face"><i class="dot ${live?DOT[s]:'none'}"></i><span>${W[s]}</span></span>`;
  const rows=r.rows.map(x=>`<tr data-row><td>${esc(x.kind)}</td><td>${esc(x.id)}</td><td>${esc(x.text)}</td><td>${face(x.state)}</td><td>${esc(x.why[0])}</td><td>${x.why.length>1||x.found.length?`<details><summary>展开</summary>${x.why.slice(1).map(w=>`<p>${esc(w)}</p>`).join('')}${x.found.map(f=>`<p>${esc(f.at)} · ${esc(f.object)}（${esc(f.field)}）<br>应为 ${esc(JSON.stringify(f.due))}<br>实为 ${esc(JSON.stringify(f.got))}</p>`).join('')}</details>`:''}</td></tr>`).join('');
  return `<section id="m1">${top}${live?'':`<p><b>之后有依据变了，下面的结论不再算数，要重跑：</b>${esc(m.stale.slice(0,6).join('、'))}</p>`}
    <p>构建方自验：<b data-state>${W[r.state]}</b>。代码 <code data-commit>${esc(r.commit.slice(0,7))}</code>，${when(r.at)}。原件 <code data-path>${esc(m.path)}</code></p>
    <p><small>前置完成另须一次独立复核，结论见审查记录。报出的业务缺陷留给 M1、M2 修，不算前置失败。真实模型读得对不对、创意有没有增益，这里没有验证。</small></p>
    ${wrap(`<table><tr><th>类别</th><th>哪一项</th><th>内容</th><th>结论</th><th>依据</th><th></th></tr>${rows}</table>`)}${past}</section>`};
