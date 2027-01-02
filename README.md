# Diyu Visual Creative Studio

**工作区入口 · CIE 架构设计 0.8 · 视觉交付修订版 · 2026-12-27**

[CIE 架构设计稿 0.8](CIE架构设计稿.md)定义系统行为。增量 I1（计划与派发）和 I2（响应与决定）已可运行，图像通道和 Codex 适配端（I3.1）已离线验证，并用真实模型实测过收图、出图、出图途中取消和重启后找回。看图选稿（I3.2）可在本机网页操作，已用真实模型跑通一组。开放发现、反馈改派和按需消融（I3.3）可运行，**没有证实能改善创意结果**。从委托和专业资料直接写出矩阵、按专家的展示规范核图（I7）可运行，**没有证实能改善创意结果**。沿同一项目接续、锁定局部、找回留存和查当时的版本（I3.4）可运行，锁定人物换场景、补缺和按新要求重出已用真实模型各跑通一次（I4），另一次按看图意见重出没有达成，不代表每次都能做到。专业判断目前是替代数据或未经校准的模型判断，没有生产基线。此前架构独审未通过，遗留反例按所属能力保留到代码验证。真实模型和出图只用用户现有的 Codex 订阅额度，订阅之外的付费和发布须另行授权。

只想拿来用，看[使用说明](使用说明.md)。构建方从 [AGENTS.md](AGENTS.md) 进入。

**目标**　在相同资源约束下，帮助专家突破未经要求的共同限制，保护最佳作品质量，交出更多值得选择、实质不同的方案，并让选中的关系完整保留到真实制品。复刻和局部修订按已定条件收敛。

**唯一工程实施入口**　[CIE 与 Harness 工程建设总纲、渐进式集成及 CI/CD 验收标准](CIE渐进式构建与集成交付验收方案.md)。首版服务个人本机 Codex，交两个可独用的模块和一个已验证的组合。第 2 节列能力边界，第 3 节给出首个可运行增量，第 4 节分配旧反例，第 5～7 节规定持续交付、放行和自主纠偏。

## 运行 I1

I1 把一份委托和一张专业矩阵变成计划，隔离派发到模拟执行端，取回结果，中断后可恢复。只需要 uv 和 Python 3.12，不联网、不调用模型。运行数据默认存在用户目录下的 `.local/state/diyu-studio`，可用 `--home` 改到仓库外的其他位置。

两次机会，两项必保任务各占一次：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio run --run demo-1 --commission tests/cases/two-chances/commission.json --matrix tests/cases/two-chances/matrix.json --grant tests/cases/two-chances/grant.json
```

三次机会，四个备选选三个。附上主责判断后，会选能打开“突出腰线”这一默认的 A′，再选 B、C，并说明 A 为什么落选。主责还没答过时去掉 `--judgments`，会先返回要问的问题，不派发。同一项目内只沿用依据仍有效的判断：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio run --run demo-2 --commission tests/cases/four-pick-three/commission.json --matrix tests/cases/four-pick-three/matrix.json --grant tests/cases/four-pick-three/grant.json --judgments tests/cases/four-pick-three/judgments.json
```

之后只凭运行 ID 就能查询和恢复：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio query --run demo-1
```

| 命令 | 用途 |
|---|---|
| `prepare` | 读委托和一份专业资料，写出使用表、生效委托和矩阵，后两样直接交给 `run`，见下文“运行 I7” |
| `plan` | 只规划并保存，不派发。之后用 `resume` 派发 |
| `run` | 规划并派发，等到完成或超时。相同输入重复执行只会续上，不会重发 |
| `deliver` | 把取回的方案组织成候选清单，见下文“运行 I2” |
| `query` | 查看运行。加 `--request` 看实发全文、原返和事件，加 `--record` 看某个候选或某份清单 |
| `resume` | 对账、安全重试并继续未发项。结果不明到截止时，加 `--request --decide abandon` 或 `reexecute` 和 `--basis` 作决定。原执行没有核实停止前仍占并发。新关系在现有的图上看不清时，加 `--picture 方案/视图` 只多出这一张，照常占额度 |
| `redo` | 以某请求为前序再执行：补缺项 `fill_gap`、送达有误 `packaging_error`、要求重出 `user_request` |
| `revoke` | 撤权并停止新派发。返回的 `running` 列出没有确认停止、仍占并发的请求 |
| `across` | 横着看一批成果：哪里反复出现，两份之间可互换、互补、冲突、有差别还是说不清。加 `--earlier` 再与以前各次对照，见下文“看一批成果有没有收窄”。不派发，也不改派 |
| `extend`、`lock`、`shelf`、`trace` | 从已有的运行接续、锁定局部、找回留存、查当时的版本，见下文“运行 I3.4” |

授权文件写明次数、并发和时长上限。每次发送都计入次数，未受理也不退回。次数按授权 ID 累计，换运行 ID 不会得到新的额度，要追加次数须给新的授权 ID 或用 `raise` 增加。授权里的图片上限管的是整个项目的累计张数，没有写就是没有写明，要出图时会先停下请你写清，不当成 0，也不当成不限，换运行、换授权都不重新起算，要多出图须用 `raise` 明确增加，或给上限更高的授权。同一运行同一时刻只由一个会话推进，另一会话最多等一个单次时长，仍未轮到则返回 `CONFLICT`。查询和撤权随时可用。

在命令前加 `--fault 片段=故障` 可演练回执丢失、部分返回和进程中断等情况，可用故障见 `--help`。

### 用构建好的包运行

第一次用、只想拿成品来用的，看[使用说明](使用说明.md)：领取、核对、运行、备份、恢复和移除都在那里。

检查命令会在 `build` 目录生成 `contracts.zip`、`cie.zip`、`harness.zip`、`studio.zip` 四个包，和把它们连同样例、说明装在一起的交付包 `diyu-studio-版本号.zip`，都不用安装。同一份源码在任何机器上构建，校验值都相同：

```bash
uv run --no-cache --offline --no-project --python 3.12 tools/check.py
```

把 `src` 换成这几个包，其余命令不变：

```bash
PYTHONPATH=build/contracts.zip:build/cie.zip:build/harness.zip:build/studio.zip uv run --no-cache --offline --no-project --python 3.12 -m studio query --run demo-1
```

单独用 CIE 只需要前两个，单独用 Harness 只需要 `contracts.zip` 和 `harness.zip`，样例脚本在 `tests/cases/standalone`。每个包写明自己和哪些版本一起验过，用到的包版本不对会拒绝导入。最外层的那个没有别的包来核，用交付包时照使用说明的启动命令，会先核对每个包的校验值。`build/manifest.json` 是各包的版本、绑定关系、源文件摘要和校验值，每次运行实际用的由 `trace --run …` 列出，两边应当一致。

本地耗时、内存和故障恢复用下面这条量，约两三分钟，不调用真实模型。指标和实测见实施方案 3.3 节：

```bash
uv run --no-cache --offline --no-project --python 3.12 python tools/load.py
```

## 运行 I2

I2 从取回的原返走到文字候选清单：先由主责看原文，说明每份方案实际起到什么作用，再据此判是否合格，然后给出能否互换和方向内排序。程序据此归属、比较、限量，并说明每个没列入的原因。全程不出图、不触发新的生成。

两个隔离分支，各返回一份方案。`--replies` 预设模拟返回的内容，每项写 `proposal`、`key_relations`、`conditions` 和 `note` 四栏，缺一栏就算没有收齐。`note` 放方案以外的说明，只留在原返里供查看，不进候选、出图和判断，没有就写“无”：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/two-branches/replies.json run --run demo-3 --commission tests/cases/two-branches/commission.json --matrix tests/cases/two-branches/matrix.json --grant tests/cases/two-branches/grant.json
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio deliver --run demo-3 --reviews tests/cases/two-branches/reviews.json
```

不带 `--reviews` 时返回 `NEEDS`，列出现在能回答的问题和对应的候选全文。把回答按样例格式写进文件再执行一次。后面的问题以前面的回答为前提，从头作答要走三轮：观察、合格、互换与排序，每轮只交新的即可。样例文件已备齐三轮，所以一次就能得到清单。每条判断都必须写明 `stand_in`，`true` 表示替代数据，标记会一路带到清单。答过的不再问，要更正就改文件重来，旧判断和旧清单仍可查。

更正之后哪些要重新问：

| 更正了什么 | 重新问什么 |
|---|---|
| 对任务的响应 | 该候选是否合格 |
| 观察时还没有给出任务要求（旧版存下的回答） | 只重核响应，问题种类为 `response`，回答写成不带作用的观察，`effects` 留空。响应与原来相同就不再问别的 |
| 任一实际作用，包括临时作用的文字定义 | 该候选是否合格、相关的互换、该候选参评的全部排序 |
| 只改依据 `basis` | 都不问 |
| 直接改合格判断 | 不再问合格。合格的候选有增减时，相关方向重新排序 |

改回原样就是原来的问题，旧答案照常有效。

换成页面文案，四份方案里有三份同向。阅读先后上首尾两份不能互换，三份都保留。证据呈现上两两可互换，才共用一个代表：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/reading-order/replies.json run --run demo-4 --commission tests/cases/reading-order/commission.json --matrix tests/cases/reading-order/matrix.json --grant tests/cases/reading-order/grant.json
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio deliver --run demo-4 --reviews tests/cases/reading-order/reviews.json
```

`--level`、`--top`、`--total`、`--direction` 只改变展示，恢复原配置就得到原清单。不写 `--top` 的，开放的单品搭配（`prepare` 核过，或直接在委托的 `things` 写明恰好一件核心商品）全部列出，约定了几套的照套数列，其余每个方向 3 个；写了才只看前几个，去掉就恢复。`--renew all` 是换一批：同一份委托以前交过的都不再列，不论是哪次运行交的，写清单编号就只避开那一份，`--keep 方案` 留下其中几版。先从已经做好的里面换，不新做；不够的写明欠几套，再用 `extend --count` 补。`amounts` 的 `first` 和 `again` 是列出的里第一次交的和以前交过的各几份。样例里也备了 `--level L3` 的判断，看 L2 时它们列在 `unused_answers`，表示这次没有用到。返回里先看这几项：

| 字段 | 含义 |
|---|---|
| `list`、`not_listed` | 列入的和没列入的，每个候选恰好在其中一处，没列入的写明原因 |
| `placements` | 在哪些方向、第几名、代表了哪些可互换的候选 |
| `observed` | 实际作用。`confirmed` 为原件可确证，`claimed` 为只有文字主张，后者不用于合并 |
| `actions` | 下一步建议及依据，只建议，不自动执行。撤权、到期或余量不足时写成暂停，并附原因 |
| `notices` | 使用前必须知道的限制 |
| `request_id` | 方案来自哪次请求，用 `query --request` 看原返 |

矩阵要声明 `delivery_directions`，相关关系要声明 `effects`，才能组织清单。I1 的两个样例没有这些声明，`deliver` 会说明原因。

## 运行 I3.2：看图选稿

从商品原图走到本机网页：按方向看系列组图，打开大图和同一版创意执行说明（CEA），选定，关掉再打开还能找回。

先用程序画的示意图走一遍，不联网、不调用模型。四条依次执行，`DRAWN` 换成仓库外的任一目录：

```bash
python3 tests/cases/visual-boundary/draw.py DRAWN
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/visual-boundary/replies.json --pictures DRAWN/pictures.json run --run demo-5 --commission DRAWN/commission.json --matrix tests/cases/visual-boundary/matrix.json --grant tests/cases/visual-boundary/grant.json
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio deliver --run demo-5 --reviews tests/cases/visual-boundary/reviews.json
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio desk --run demo-5 --rehearse
```

最后一条会打印一个 `http://127.0.0.1:…` 网址，在本机浏览器里打开，用完按 Ctrl+C 关闭。网址带一次性口令，每次启动都会换，只有本机能打开。`--rehearse` 是演练，页面上的确认和选定记为替代数据，与正式的分开保存，互不影响。用命令行查看演练结果时，`deliver` 也加 `--rehearse`。主责的判断两边共用。**自己选稿时去掉它**，选定才算你的决定。

页面上能做什么：

| 操作 | 说明 |
|---|---|
| 切方向、层级和每个方向的数量 | 只改变展示，不出图也不调用模型。“恢复默认”得到原来的清单，开放的单品搭配就是找回全部 |
| 点开一张图 | 左边看原图和商品原图，右边是同一版 CEA。没有列入的方案也能打开，写明原因。商品原图默认不放上来，只写有几张，委托里写 `"shown": ["来源名"]` 才放 |
| 确认能否合并 | 主责认为几案可以互换时才问你，一组只问一次。拒绝、跳过或不回答都分开展示 |
| 选定、撤回 | 立即保存。之后图或判断有变，会标出“依据有变，需复核”。旧清单里的方案，图或判断变过的不能选，要回到现在的清单。选定不等于批准制作 |
| 看过的清单 | 找回以前打开过的那一版 |

### 怎样判断

矩阵用 `views` 声明视图，每项靠画面确证的关系都要写明看清它需要哪些视图，漏写会被拒绝。文字就能确证的写 `confirmed_by: text`。委托没有附图、或只要文字的，靠画面的关系也不改成文字确证：做到没做到记为待证，不算交齐，`lacking` 写明要附图另开运行才核得清。`run` 取回方案后，按“方案 × 必要视图”补齐预览图，先用已有的，缺的才出。商品原图写在委托的 `images` 里。判断分三步，每步都绑定到具体的图：

1. 独立观察者只看图写事实，问题里没有方案、任务和候选编号。
2. 主责对照这份观察、商品原图和方案，认出作用，写明哪张图有问题。
3. 再判是否合格，之后是互换和排序。

缺图或图有问题的方案列为待核，不凭文字淘汰，也不参加相关方向的排序。换了图，或更正了独立观察，就要重新判断。换的是与关键关系无关的图时不重问。

**`complete` 和 `status` 说的是两件事。** `complete` 只说答应的方案和图收齐了没有。判断做没做完看 `status`，`NEEDS` 是还有判断没做，列在 `needs`，`OK` 才组织出了清单。图齐了、判断还没做时，就是 `complete` 为 `true` 而 `status` 为 `NEEDS`。

每张图记下的问题一直跟着这张图，直到看过新图，或主责看过后撤销。同案别的图换了不会让它消失，改版沿用这张图时也一起带过去。原图打不开时列为缺图，不自动重画，恢复原件或明确重出后继续。还有这类图时 `complete` 是 `false`，`query` 的 `gaps` 逐张写明是什么问题、再出要接续哪一笔请求。

判断有两种来源。人作判断时用 `--reviews`。加 `--judge` 则由执行端的模型作判断，**结果一律标明“模型判断，未经校准”**，不能代替专家。你在页面上的确认和选定只能由页面操作产生，模型和判断文件都写不进去。

模型判断时，同一阶段的几笔同时做，最多做授权准许的并发数。有一笔没做成，其余的照样存下，再执行一次只补没做成的。认作用时一并逐件核对委托里的商品图（`role` 是 `product`），只核露出来的部位，被遮住的、尺寸和成分不核：

| 核对结论 | 之后怎样 |
|---|---|
| 相符 | 照常往下。模型会看漏细小的差别，以你本人对照原图为准 |
| 不符、待核（露出来了却分辨不清） | 连同写明的部位和应有的样子记成这张图的问题，重出时自动带上。这一案不进排序，等重出，或由主责看过原件后更正 |
| 未入画 | 不算问题，只在依据里写明没有核 |

商品的问题只写在核对结论里，由程序并进图的问题。判了不符或待核却没有写明问题的回答不用，再问一次，仍不行就留给人。

### 用真实模型出图

在命令前加 `--codex-home 专用目录`（准备方法见下一节），其余不变。**这会消耗订阅额度**，次数和张数以授权文件为准，用途须含 `preview`，用模型判断时还须含 `review`：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --codex-home 专用目录 deliver --run 运行ID --judge
```

| 要做的事 | 命令 |
|---|---|
| 图有问题，重出这一张 | `redo --run … --request 请求 --reason user_request`，请求取 `gaps` 里这张图的 `request_id`。没有复验的问题自动带上，另有要改的用 `--issue` 补充。这张图还被改版沿用时，加 `--candidate` 写明要改哪一版，另一版不动。请求和要求都相同时不会再出，取回原来那张。只要有一样不同就拒绝，并写明现在应接续哪一笔。原来那张图会一起附上，请模型照它改，没提到的地方不变，返回里的 `base` 写明附的是哪一张。方案里写明的内容（如场景）要换掉的，宜用 `revise` 改方案：只写在 `--issue` 里，看图时仍可能拿原方案来比。前面没有得到过图、原件打不开，或加上它超过一次 6 张图时不附，按方案重出，`base` 写明原因。出完再执行一次 `deliver`，新图看过才算数，之前返回非零是正常的 |
| 图片原件丢了 | 要用到它的请求不会发出，也不占次数和并发，写明缺哪一张。放回原位或从备份恢复后，再执行 `resume` 就接着发 |
| 出图途中断了 | 先执行 `resume` 对账。确认没有图回来的不会自动再出，按 `gaps` 里的 `next` 用 `redo` 再出一次。断掉的那次照占一张 |
| 张数用完了 | 先报差额，不自动加。同意增加时用 `raise --run … --id 标识 --add images=1 --basis 依据`，再执行 `redo` 或 `resume` |
| 主责改了方案 | `revise --run … --revision 文件`，文件里逐个写明哪些视图可以沿用旧图及依据，其余的用 `resume` 补 |

## 运行 I3.3：开放发现与反馈改派

**默认**　计划一次定好，封存后不改。发现方案越做越像时只在 `actions` 里提示。

**开放发现**　委托没有写明时，必保任务连同出图都放得下之后，默认从原有机会里留一次，请专家到矩阵已列的关系之外找新切入点。总次数不变，所以定向任务会少一项。不想要就在委托里写 `discovery: 0`，想多留就写次数。专业方可以在矩阵的 `discovery` 里声明具体做法，没有声明就不指定做法。主责核过确是新关系的，清单里单列一个“已列关系之外的新发现”方向，按同样的规则择优。没有新发现也正常。矩阵不会因此改动。

**反馈改派**　委托写 `mode: FEEDBACK_REASSIGN`，再写明 `wanted`（需要哪些作用、各要几个合格的）。`wait_s` 是最多等多少秒，不写按 4 小时，授权先到期的会提前截止。先派发其余任务，留下最多一项。只有下面几条同时成立才换：

1. 两项不同任务看图确证是同一类作用，或它们共同沿用的非必要前提挡住了缺口。
2. `wanted` 里还有缺，矩阵也预先提供了适合补它的操作（在操作的 `fills` 写明），余量够它构思并出齐图。
3. 主责核对过，你在选稿网页上看图确认过。模型不能代替这两步。要看的图都得打得开，只靠文字确证的关系没有图可看，不改派。

确定有一条不成立，就按原计划派发。还在等判断或等你确认时先留着，到截止仍没有结果，也按原计划派发，之后不再收确认。你点同意时，图打不开、图或判断已经变了、余量不够、过了时限或已经撤权的，当场写明原因，不会存下。执行端收下之前随时可以改口，包括交出去却没有被受理的：重新打开选稿网页，会列出你现在的回答，点另一个就改，下一次 `resume` 就按改口后的办。撤权之后也能这样撤回同意。已经收下的来不及换，说不清是否收下的先对账，都会明说。`resume --request` 指明这个机会的某一笔时只对账，要接着派发请执行不带请求号的 `resume`。`feedback.next` 写明在等什么、最晚到什么时候。其他任务和清单不受影响。换过的机会在 `plan.rows` 里用 `replaces` 写明原来的任务，依据用 `query --record assignment/b1/o3` 查看。派发之后依据变了，结果照常保留，清单会写明。

用示意图走一遍，`DRAWN` 换成仓库外的任一目录。两案的分界都停在腰部，确认后留下的一项换成把分界落到下摆的做法。`run --rehearse` 把整次运行定为演练，之后的命令不用再写：

```bash
python3 tests/cases/converge/draw.py DRAWN
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/converge/replies.json --pictures DRAWN/pictures.json run --run demo-6 --commission DRAWN/commission.json --matrix tests/cases/converge/matrix.json --grant tests/cases/converge/grant.json --rehearse
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio deliver --run demo-6 --reviews tests/cases/converge/reviews.json
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio desk --run demo-6
```

在页面上点“确实如此，同意改派”，关掉网页，再执行：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/converge/replies.json --pictures DRAWN/pictures.json resume --run demo-6
```

再执行一次上面的 `deliver`，得到三案的清单。`run` 在留着一项时返回非零，`complete` 是 `false`，这是正常的。没有后台程序，等到时限后要由你再执行一次 `resume` 才会派发。自己用时去掉 `--rehearse`，正式运行只认你本人在网页上的确认，不收演练的。演练运行的实际用量照常计入授权和项目的图片累计。

**按需消融**　主责核对时如果现有的图分不清，可以答 `unknown`，并在 `probe` 写明在哪一版、哪个视图上只改哪一处。下一次 `resume` 照现在的图改画一张对照图，主责看过再答。每条依据只做一次，占原来的图片额度，授权的用途须含 `probe`。没有许可、没有底图、没有得到图，或给计划里的任务留够之后额度不够，都按“仍未知”处理，不改派。没有被受理的，`resume` 只在仍有必要时才重发。请模型作的看图判断同样先给计划里的任务留够次数，没有被受理的等下次 `deliver --judge` 再问。

## 图像通道与 Codex 适配端（I3.1）

任务可带多张图。返回按项带图，每项最多一张，多个视图分成多项或多个请求。下面单独使用 Harness，不需要 CIE。把三处路径换成仓库外的位置，用 `PYTHONPATH=src` 运行：

```python
from harness import Harness
from harness.controlled import ControlledExecutor

data, coat, mood = "/仓库外/运行数据", "/仓库外/外套.png", "/仓库外/氛围.jpg"
harness = Harness(data, "me", "p", ControlledExecutor(data + "/controlled"))
harness.open_run("r1", "standalone", {
    "schema": "grant/1", "id": "g1", "operator": "me", "project": "p", "uses": ["image_task"],
    "limits": {"calls": 2, "images": 2}, "concurrency": 1, "request_timeout_s": 900, "reconcile_s": 600, "valid_s": 86400,
})
images = []
for path, source, role in ((coat, "商品:外套", "product"), (mood, "参考:氛围", "reference")):
    found = harness.admit_image("r1", path, source, "1")["image"]
    images.append({"source": source, "version": "1", "role": role, "media_type": found["media_type"], "ref": found["ref"]})
done = harness.submit({
    "schema": "execution-task/1", "run_id": "r1", "project": "p", "operator": "me", "grant_id": "g1", "use": "image_task",
    "executor": harness.executor.name, "task_id": "t1", "version": "1", "slot": "s1",
    "segments": [{"source": "brief", "text": "第一张是商品，第二张是氛围参考。出一张海报，并写明标题。"}],
    "visible": ["brief", "商品:外套", "参考:氛围"], "must_carry": ["出一张海报"], "images": images,
    "returns": {"items": 1, "fields": ["title"], "images": 1}, "cost": {"images": 1},
})
print(done["request"]["state"], done["request"]["visibility"])
for item in done["position"]["items"]:
    print(item["item"]["title"], harness.open_image("r1", item["images"][0])["image"])
```

- **登记**　图片按来源和版本登记在项目内，换了文件须换版本号。别的项目不能引用，也不能读取。支持 PNG、JPEG、WebP。PNG 能查出任何损坏，JPEG 和 WebP 只能查出截断。
- **送达**　`visibility` 为 `confirmed` 表示执行端收到的文字和每张图都与原件一致，次序也一致。漏图、错序为 `mismatch`，结果不采用。比的是本系统写的任务全文和图。同一次请求里还有适配端固定写的交回说明，和 Codex 自带的通用说明，这两样不在比对范围。Codex 自带的那段这里不记录、也没有核过，所以 `confirmed` 不证明模型只看到了这些，也不证明作答没有受它影响。
- **返回**　`returns` 里的 `images` 只能是 0 或 1，写更大的数会被拒绝。坏图、缺图只影响所属的那一项，可用 `fill_gap` 只补缺的，补回后放在原来的位置。`incomplete` 写明缺的是第几项（从 0 数起），各项内容不同时，补缺任务的文字要写明补哪一项。执行端给同一项带回多张时不猜用哪张，这一项算不完整。意外多出的图照样保存并计入消耗。
- **尺寸**　图片长边不超过 6000 像素、总像素不超过 980 万，才能原样送达。更大的会被拒绝，请缩小后登记为新版本。

改用 Codex 时，把执行端换成 `CodexExecutor(运行目录, 专用的 CODEX_HOME)`，从 `harness.codex` 导入，其余不变。**这会消耗账号的订阅额度**，次数和张数以授权文件写明的上限为准。使用前：

1. 新建一个仓库外的空目录作为专用的 `CODEX_HOME`，不要用日常的 `~/.codex`。
2. 本人执行 `CODEX_HOME=该目录 codex login`，用非免费版的 ChatGPT 账号登录。用 API key 登录不提供出图，会被拒绝。
3. 官方提示出一张图可能要几分钟，本机实测 12 张各用 58 至 98 秒，一笔出 3 张的用了 164 秒，`request_timeout_s` 按张数留足。图片在本机的路径会随请求一起发给模型。

超时或撤权时会结束本机的 Codex 进程，核实全部退出后才让出并发。这里有两个数，不要混用：**实收张数**是真正收到并存下的图，**额度占用**是从上限里扣掉的数。正常完成、该出的图都收到时两者相同。中途停止时，服务端是否照常计费没有公开说明，额度占用取预留和实收中较大的一个，所以一张图没收到也会占额度。受理了、正常完成却少收的也一样，不退回。确认没有受理的不占。多试一次没有出成的、读不到的，不算实收，也不加占用，另记在 `metered.failed_images` 或那张图的原因里。`project_images` 里 `used` 是占用，`received` 是实收。

## 设计入口

- **搜索**（第 3、4 节）　专业矩阵声明知识切入点、专业关系与观察依据。CVF 提变量组合，任务组合器核语义，规划器选可行组合，专业适配组织指令，Harness 核权并派发。六类操作与八个起始参数维度各自可扩展，无需遍历。按原件核任务、关系、特征与有效覆盖。共同假设先查来源，未知不解除。已确认且可行的突破任务优先保留到实发。按有效覆盖核选择缺口。CIM 按版本追溯成果，QD 视图分列合格选项、可深化线索和待核证据。两者复用原记录。
- **规划**（第 4.2.1、4.4 节）　两种策略均可配置。首版默认 PREPLAN 预先规划、隔离生成。反馈改派只改未发机会，同一任务内的重复不能充当跨任务趋同，经对照有效并由用户决定后才可改默认。按需消融，基础变异可选。交叉进化、复杂搜索算法和在线学习留待后续验证。
- **生成**（第 2.2、4.2.2、7.2 节）　行内独立生成用作质量对照，批量生成单独核成本和趋同。专家只需表达方案、关键关系与成立条件，身份及原件引用由系统维护。
- **选择**（第 4.5 节）　视觉委托默认提供图片，系统保留同版 CEA，[按约对外提供](专家创意候选与交互协作契约.md#cea-scope)。必要图证齐备后由专家按方向择优。展示、选稿和接续按[候选契约 1.0](专家创意候选与交互协作契约.md)。I2 的文字回放只验证组织逻辑。
- **制作与接续**（第 6 节）　预览在项目范围内按需执行，不能代替正式制品。商业数量、规格和验收按[商业契约 1.0](商业产品与最终交付契约.md)。制作须有有效 E。未选、未展示、未深化和未执行的成果可按权限接续。
- **保障与评测**（第 7、8 节）　Harness 管隔离、权限、预算、版本与恢复。未选、未展示、未深化和未执行均可按权限调回，只增量补缺。在线按本次证据行动。离线独立评测分别看最佳质量、覆盖与集中度、有效选择数（Yield）和资源效率。第 8.2 节列出六个独立验证问题，其中 Q5 用同一候选池找评价和筛选损失。评测结果不直接改变创作，策略更新经独立复验和用户批准。

受托施工后，按工程方案核对授权与已完成增量，优先打通委托及矩阵到计划、派发、返回和恢复。真实模型、轻量示范矩阵和少量真图用于集成验收，另核实际用量与权限。后续正式专家、团队运行、商业作品和算法增益分别取证。

## 运行 I3.4：沿同一项目接续

上一次没做完、没选中的都还在。接续时开一次新运行，指明从哪次运行、哪几版接着做，要补哪几项。原来的方案、图、判断、选定和锁定原样带过来，不重问也不重出，上一次的记录一个字不改。

| 命令 | 用途 |
|---|---|
| `extend --run 新 --from 旧 --grant 授权` | 接续。`--candidate` 从哪一版接着做，不写就带来现在的全部方案。`--fill 关系=作用` 补一个这类作用的方案，要几个就写几次。`--count 套数` 是连同带来的一共要几套：带来的和别的接续已经补出的合格方案先算进去，只新做差的那几套，以前真的派发过的不重做，别处计划着还没派发的先让开、放开以后照样轮得到，与 `--fill`、`--resume` 分开用。委托另写了要几种不同的，按差得多的那个数做，改套数不改要几种。都已经有了或正在补的，报 `CONFLICT` 并写明是哪一次、怎样接着做，不重复派。别处只计划、没有派发的，现在恢复还会发才算正在补。别的运行里补出的，对那次运行执行 `deliver` 交过才算交了，清单的 `goal.elsewhere` 写明各在哪里。一次补几项、其中有别处已经补上的，整单不发，写明是哪一项，去掉它再提就行。`--basis` 写为什么先接着做这几版，以后在 `shelf` 里查得到选了谁、暂缓了谁。`--resume b1/o3` 续做那次计划里没有派发的一项。`--view 方案/视图` 准许给带来的方案补哪张图，`all` 表示缺的都补。`--matrix` 改用新版矩阵。`--plan-only` 只登记和规划，不派发。登记了就算，放得下就会封存计划，`--resume` 指明的机会这时已经从原运行接过来 |
| `lock --run … --candidate … --relation …` | 锁定某一版的一项关系，例如保留人物、只换场景。加 `--release` 解除。网页上点开大图也能锁定 |
| `shelf --run …` | 找回已交没选的、因名额没展示的、草稿和值得深化的、没有派发的，连同成立条件和怎样接着做。值得深化的（`to_develop`）另写现在做得怎样（`verdict`、`basis`）、放弃它会少什么（`only`）、再做一次最多要多少（`cost`）、还差多少（`short`）、已经被哪次带走或暂缓（`taken`、`passed`）。只读，不生成 |
| `trace --run …` | 当时实际用的矩阵、策略、程序版本，每项任务和每份判断依据的是哪一版。旧运行没有留下的列在 `unknown`，不会拿现在的版本补 |

**缺口照实写。** 委托的 `wanted` 写明约定要哪些作用、各要几个。`due` 列出现在交得出哪几个、还缺几个。每项各占一份，一个方案只抵一项。委托只说都要有、没有要求分开交的，写 `"shared": true`，同一份方案就可以同时给几项都这样写的约定作证。没有写的那一项要独占一份，那一份不再抵任何别的。同一类作用要几个的，总是几份不同的方案。`shared` 只准许共用一份作品，不替作品证明它做到了。一份方案在一项关系上只记一类作用，所以能同时做到的几类要写成几项关系，各看各的，例如“通勤”和“短途”各一项。做到兼用的那一份，两项都要有图证才两项都算。要补的几项连同出图放不下时返回 `GAP`，写明差多少，一项也不派发，也不会自己减少数量。只补图也一样，差一张就一张不出。别处已经出好或正在出的那张取回来用，不算在内。用 `raise` 增加额度后用同样的命令再执行一次，就接着做。同一份委托的同一个缺口，几次接续合起来只补一次，从不同的运行分出来的也算：别处正在补、说不清收没收到、已经补到了的，这里不派发，写明是哪次运行。别处合格、那边清单里写着的，这里也算有，`due` 的 `elsewhere` 写明在哪次运行、是哪几份，`owed` 是连同它们还缺几个，`short` 只说这一次。真正交出去之前会再核一次。撤了权、转给别的接续、试满次数的不占名额，别的照补。方案有了、只差图的，恢复时只补图，不重做构思。从头另做一次搜索是另一次探索，不受这条限制。

**做完没有只看答应的。** `promised` 列出这次 `--fill` 答应补的各类作用要几个、还缺几个，委托约定之外的也算。获准补的图、答应补的缺项、续做的机会都做到了，`complete` 才是 `true`。还没有排进计划、补回来不合格、图有问题，都是 `false`。

**锁定只管这一项。** 保住的是写明的那句作用，例如“黑色齐肩短发，停下站定，一手插袋”，不保证是同一身衣服或同一张脸。衣服这类说得清的，可以在开始时写进委托的 `fixed`。同一张脸目前保证不了。只有看图确证的作用才能锁定。之后从那一版改出的、接续新做的，图里都要看得见它。看不见就只暂停那一版，带着这个问题重出并复验，别的方案照常。会改动这项关系的做法不再拿来补缺。它不等于选定整个方案。正在派发时锁定或解除，要等派发结束才存下，等不到返回 `CONFLICT`，稍后再试。

锁定靠当时那几张图成立。图换了、打不开了，看图的结论变了，或者新版矩阵改了这项作用的说法，它就标“需复核”，`why` 写明原因。这时先不排新任务，返回 `CONFLICT`，由它约束的新版也先不算合格。其他方案的图照常补，前提是获准的图全部放得下。重新锁定或解除之后执行 `resume` 接着做。锁定的那一版没有带过来的，在这次运行里只能解除。

计划是按封存那一刻的锁定做的。封存之后锁定或解除了，还没有发出的构思就不再照旧发，`next` 直接给出再接续要执行的命令，新任务只带现在有效的锁定。会改动已锁定关系的任务，写明先解除哪一项，不会改动的另给一条命令。已经发出的来不及改。还没有发出的预览图按现在的锁定重新写，出过的可以用 `redo` 重出，也按现在的锁定写。

**同一张图不出两次。** 几次接续补的是同一版方案的同一个视图，就只登记、预留、发出一次，图共用，费用记在发出的那一次，换授权也一样。那边看出过问题的图，取来时问题一起带来，要由你用 `redo` 明确重出。发出的一方撤权或放弃了，还没有核实停止，别的运行就不补，`refused` 写明在等哪一笔。核实停了又没有图，才接着补一次。图片张数按整个项目累计，换授权不会重新起算，新授权写了更大的上限就只多出差额。`project_images` 写明已占用几张、上限几张、还能出几张，先加 `--plan-only` 执行一次就能在派发前看到。

**续做的机会只做一次。** 用 `--resume` 接过去之后，原运行不再派发它，`continued` 写明去了哪次运行。接的是原来计划的任务。已经同意改派、还没有派发的不能接，先在原运行执行 `resume`，或在选稿网页上把同意改成跳过，再接续。接过去之后再同意改派不收。新授权没有构思或出图的用途、已经到期，都在登记之前拒绝，原运行不受影响。那次运行撤权了，还可以再从它接续。

用示意图走一遍，`DRAWN` 换成仓库外的任一目录。约定五个场景各一版，第一次做出两版，锁定其中一版的人物，再补三个场景。样例里有一个被判不合格，所以最后仍报缺一个，最后两条命令返回非零是正常的：

```bash
python3 tests/cases/casting/draw.py DRAWN
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/casting/replies.json --pictures DRAWN/pictures.json run --run demo-7 --commission DRAWN/commission.json --matrix tests/cases/casting/matrix.json --grant tests/cases/casting/grant.json --rehearse
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio deliver --run demo-7 --reviews tests/cases/casting/reviews.json
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio lock --run demo-7 --candidate C-e0b2b91db3c997f6 --relation cast
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/casting/replies.json --pictures DRAWN/pictures.json extend --run demo-8 --from demo-7 --grant tests/cases/casting/grant.json --fill scene=studio --fill scene=stage --fill scene=field
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio deliver --run demo-8 --reviews tests/cases/casting/reviews.json
```

接续沿用上一次的性质：演练接着是演练，正式接着是正式。`resume` 只恢复同一次运行，反馈改派只换同一次运行里留着的机会，都不能代替接续。

## 运行 I7：从委托和专业资料直接到矩阵

`prepare` 把“读懂委托、翻专业资料、写矩阵”这一步也接上。专业资料是独立维护的原件，怎么编号、怎么排版都可以，程序只逐字照抄，不改写。

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/packing/replies.json prepare --run demo-9 --commission tests/cases/packing/commission.json --material tests/cases/packing/material.md --grant tests/cases/packing/grant.json --expert 收纳专家 --out PREPARED
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio run --run demo-10 --commission PREPARED/commission.json --matrix PREPARED/matrix.json --grant tests/cases/packing/grant.json
```

**资料写成专业声明的，由程序逐案求值，不请模型。** 下面这份样例从头到尾没有一次模型请求：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio prepare --run demo-11 --commission tests/cases/layered/commission.json --material tests/cases/layered/material.md --declared tests/cases/layered/declared.json --grant tests/cases/layered/grant.json --expert 搭配专家 --out DECLARED
```

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio run --run demo-12 --commission DECLARED/commission.json --matrix DECLARED/matrix.json --grant tests/cases/layered/grant.json
```

样例里的资料和声明都是编造的，不是正式专业资料。声明怎样写见下面[专业声明](#专业声明)。

`PREPARED`、`DECLARED` 换成仓库外的任一目录。没有声明的资料，授权的 `uses` 须含 `text_task`，调用数取决于是否需要读原话、清单复用和补问。未复用、无补问的原话示例包含读要求、列条目、起草和核对四次，按实际记录计。写出四份文件：

| 文件 | 内容 |
|---|---|
| `usage.json` | 本次使用表：资料的每一条这次打开、固定、受限、不适用还是说不清，为什么；有哪些变量、关系、任务；另一方提出的疑点和答复 |
| `commission.json` | 生效委托：原委托加上逐条落实的要求。用户自己写明的必保任务、约定作用和固定条件一字不改 |
| `matrix.json` | 矩阵。每个变量带着所依据的资料原文，随任务一起送到创作者手里 |
| `inventory.json` | 资料的条目清单，只是引文。同一版资料只列一次。`unassigned` 是没有归进任何条目的行，请看一眼 |

**谁核什么。** 程序核引文逐字相同、条目不漏不多、每条要求都有去向、每项任务都说得出依据，再按正常入口试排一遍，不派发。写错了带着原因再问一次，仍不过就返回 `GAP` 列给人，不写委托和矩阵。每项任务只指定几个起决定作用的变量，同一关系里其余的留给创作者定，资料原文照样附给他，输出里每项任务的 `left` 列出是哪几个。资料里的可能性有没有被压缩，程序核不了，由一次没有参与起草的请求拿原文对照，只提疑点，补过一次还有分歧的写进 `notices` 交主责定。

**要求有没有列全，由人说了算。** 原话按需读取一次，写成字段的要求直接读取，不论有没有专业声明都不再问模型。未归入的原话须核对，不能当成已落实。`--confirm 依据` 是用户或主责看过之后的一句确认，演练时加 `--rehearse`。没有确认的，`run`、`query`、`resume`、`deliver` 的 `requirements` 和清单的说明里一直写着。

**单品搭配不需要先约定交付批次。** 当前委托接收不从原话提取分交或准许缺额，原文保留。已有明确字段 `separate` 的旧委托按原约处理。现有规划在未填该字段且一项不可行时仍可能整份暂停，属已知限制。选定已有作品和要求再看新一批分开处理，见[目标流程](CIE架构设计稿.md#open-outfit)。

| 参数 | 用途 |
|---|---|
| `--expert` | 由哪位专家承担。`搭配专家` 有专属的展示规范，由程序照抄进矩阵，构思、出图、重出和看图核对都用同一份。手写矩阵的 `full` 视图，文字要写明“头顶到鞋底完整入画”，从哪个角度拍由委托定，没有定的留给创作者。局部图只作补充。规则全文在[候选契约](专家创意候选与交互协作契约.md)第 3 节 |
| `--inventory` | 资料方自己给的条目清单，核过引文才用 |
| `--adjust` | 只在本次有效的临时调整，写成列表，每条写 `change`（`add` 增加、`stop` 停用、`limit` 改适用范围、`hold` 资格照留、等专业方确认之前先不拿来构造）、`item`、`by`、`basis`，停用以外还要写 `text`。撤掉就恢复，资料原件不改。专业声明旁边放了同名的 `.adjust.json`（例如 `declarations.adjust.json`），会自动带上并说明带了哪几条，不用再写这个参数。撤一条就从里面删一条，两处写了同一个条目的以 `--adjust` 为准 |
| `--before` | 换了资料版本时给出旧的 `usage.json`，`changes` 列出哪些条目变了、哪些方向要重新验证。使用表总是整张重做 |

**中途断了，照原样再执行同一条命令。** 已有的回答取回，不重发。没有做成的那一步接着问。

**探索几次可以让程序算。** 委托里写 `opportunity_limit`（最多几次），程序按做得成的状态试排，定出要几次，不超过这个上限和 16 次。当前未写时仍可能安排 4 次，这是现有规划的限制，不能当成用户要求。委托写了要交几套（`goal`）的，次数由套数推算，不受 16 次限制，见下。`amounts` 列出各种数量，`untried` 写明哪些状态没轮到、为什么。

**`complete` 与 `fulfilled` 是两回事。** 前者说派出去的收齐了没有，后者说委托约定的必保任务和作用现在都有了没有，约定了几套的，要列进清单交过才算（只看几套的，没有列的照样算欠），还缺的在 `lacking` 写明缺几个、为什么、怎样补。两者互不为条件，四种组合都可能：约定的都有了、额外探索还没做完，`complete` 是 `false`、`fulfilled` 是 `true`，没做完的照各位置的 `next` 接着做，不会因此停下。必保任务要有完整方案，必要的图也看过、能用；要求判合格的，写成约定作用。`fulfilled` 为 `true` 不等于你已经签收。仅未履行的有效义务计缺口，未采纳的参考或偏好不应算欠交。委托没有约定的写“没有约定”。

**备选上限（`max_candidates`）至少要装得下必保任务。** 每项必保各要一行，装不下时在派发前报 `GAP`，写明要几行。没有写就按机会数自动定，一般够用。

**先看委托读得对不对，加 `--intake`。** 只列出每条要求的原话、强度、每份都要还是整批里有就行，明确给出的套数和还没有澄清的，写出 `intake.json` 就停，不碰专业资料的内容。两处说法相反、数目没有定下来的，会指出是哪几句，不替你选。看过之后去掉它再执行同一条命令，接着往下做，问过的不再问。写了 `asks` 的在这一步零调用直传，给不给 `--declared` 都一样，空清单也算写了。`292f04c` 及更早的开发版没有给 `--declared` 时会重读并可能盖掉已有要求，那时存下的要重新接收一次。M2 的专业适配另计，可能调用模型。`--before` 给上一版的 `intake.json`，会逐处列出委托改了什么。

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio --replies tests/cases/intake/replies.json prepare --intake --run demo-14 --commission tests/cases/intake/raw.json --material tests/cases/exchange/material.md --inventory tests/cases/exchange/inventory.json --declared tests/cases/exchange/declarations.json --grant tests/cases/exchange/grant.json --expert 搭配专家 --out READ
```

`READ` 换成仓库外的目录。照原文手写的预期核一遍：`python3 tests/cases/intake/check.py tests/cases/intake/raw.expected.json READ/intake.json tests/cases/intake/raw.json tests/cases/exchange/grant.json tests/cases/exchange/material.md material 未写明 demo-14`，会报出一处已经登记的缺陷（说到的木桌没有成为一件东西），别的都应对上。M1 前置离线自验用 `tools/m1.py`，见实施方案 3.5 节“现行施工顺序”。

**写成字段却漏了一句，会提示。** 委托里有一句原话没有被任何要求引到，`notices` 会列出来，可能是背景，也可能是漏了。程序不替你补字段。

**要几个明显不同的方案，写 `distinct`。** 例如 `"distinct": 3`，意思是至少 3 个合格、而且互相不能替代的。已经确认可以互换的只算一个，说不清的不报交齐。约定某类作用要两个以上的，也这样数。它不增加探索次数，次数不够时派发前会写明最多能做到几个。`prepare` 只从委托原话里取这个数目，只说了一个数目的（“给我 20 套”“约 20 套”）是近似目标，只写进 `goal`，没有说就都不写。

**只说要几套，写 `goal`。** 一套就是一份合格的方案，不要求彼此实质不同。 例如 `"goal": {"count": 50, "rule": "exact", "quote": "恰好 50 套"}`。`rule` 是这个数怎么算：`exact` 恰好，`least` 至少，`most` 最多，`about` 只说了一个数目。安排几次、每次几份由程序推算，写在计划的 `estimate`。要求彼此不同的另写 `distinct`，两个数分开核：四套只换了配饰、又两两可以互换，是四套、一种创意，只约定四套的不报欠，约定四种不同的还差三种。清单只列代表，可以互换的收在它下面，数在 `amounts.goal` 的 `beside`，方案和图都在。`prepare` 只在原话说了要不同时才把那个数也写进 `distinct`。写了更大的 `distinct` 的，照它安排，做出来供挑选，交付仍按套数。派发之前连同出图核够不够：恰好、至少做不到的报 `GAP`，写明差几套，一次也不派；委托写了 `"separate": true` 的，能做的先做，差的照写。`prepare` 从委托原话里取，数目没定就提示。约数不代表硬下限，现有履约仍可能按差额报欠，见实施方案已知问题。

- 超过 16 次的计划，每 16 行是一个可以停的位置。`plan.course` 逐处写明停在那里时，各个取值、两两搭配和有依据的关键联合各试过几种。先后次序与重排过的几种比过，没有证明是全部排法里最好的。
- `deliver` 不写 `--top` 时照套数列。明确上限或恰好数按约定执行。**已知限制（`292f04c`）** 近似目标仍可能被当成上限截取或按下限报欠。M9、M10 应按[实际约定](CIE渐进式构建与集成交付验收方案.md#i7-intent)核邻近自然批次并提供全部可取索引。`amounts.goal` 分开写合格几套、列出几套、交齐几套、还欠几套，`amounts.distinct_range` 写实质不同的至少几种、至多几种，没有约定套数的也写，两个数不一样就是还有没核清的，`notices` 里写明还有几对待核。用 `extend --count` 改套数，不改要几种不同。
- 合格的方案多于 64 份时，不再逐对列 `comparisons`，改按作用归类列在 `kinds`。

**写了 `distinct` 的，多看一眼 `group`。** 它是抵约定的那几份，和它们彼此是不是实质不同。`distinct` 数的是全部合格方案，不替这几份作证。证不了的，写明缺哪一对。

**“没有找到”不等于“做不成”。** 组合太多时程序不逐一核，没有碰到的写“这次没有找到”，换一个 `seed` 另开运行再找，或少让几个变量一起变。只有规则本身不许的、逐一核过的，才写做不成。

**约定了作用（`wanted`），不等于一定排上任务。** 机会先给必保任务（`required`）和已确认可以解除的前提。`prepare` 会先试排，约定的作用排得下却会被挤掉的，由程序写成必保，机会数不变，`notices` 写明是哪几项。自己手写矩阵的，要自己把那项操作写进委托的 `required`。同一个操作有几个问题的，再加 `aim` 写明冲着哪一类作用去。没有排到任务的，派发前写在 `lacking` 里。

**能由同一份做到的几类，要分成几项关系。** 一份方案在一项关系上只记一类作用。几类约定作用挤在同一项关系上、又准许兼证的，做到了也只认得出一类，会一直报欠交。`prepare` 会退回请写表的一方分开，或写明为什么互相排除。问过仍没有分开的停在 `GAP`，不写出文件：请在委托里写明能不能由同一份做到，换一个运行 ID 再来。

**几份之间要变的，写 `between`。** 委托要“开合一变，腰线也跟着变”，单看一份看不出来。`prepare` 把一起变的几项关系写进那条要求的 `between`，成果判过之后，程序找有没有同一对合格方案在这几项上都确证不同。做到的列在 `compared`，写明是哪一对、各是什么。没有做到的列在 `lacking`，写明差在哪一项。看不清、没有图证、一方不涉及的写待核，不当成变了，也不当成没有变。两对各做到一半的不拼在一起算。结论照全部合格方案算，名额收紧、清单没有列全作证的那一对时，`notices` 写明少了哪一份。确证没有变的，照 `next` 给出的 `extend --fill` 补一份不同的，要补成哪一类会写进创作者收到的正文，不保证一次就成。`prepare` 会要求矩阵在 `fills` 写明哪些操作能把它做成哪几类，手写矩阵要自己写，不写就没有路可补。

### 专业声明

专业含义由专业方定，写进 `declared.json`，跟着一版资料走（`material` 是资料原文的校验值，资料改一个字就要重新确认）。`confirmed` 写明谁、凭什么确认，`stand_in` 为真的是工程用的合成声明，结果里一直标着。程序只解析和求值，不替专业方定规矩。能写的有这些：

| 栏 | 写什么 | 程序怎样算 |
|---|---|---|
| `entries` | 每个条目可以怎么用，可兼几样：`calc` 拿来算、`draw` 供取材、`observe` 只看成果、`bound` 是约束 | 没有写的条目记“待判”，不拿来算，也不当成限制 |
| `variables` | 变量、取值和依据。只有原句、列不出取值的不写 `options`；与另一个是同一件事的写 `same_as` | 只有原句的照送给创作者，不编取值。等义的并成一个，不多得机会 |
| `laws` | 取了 `on` 就要怎样：`all` 都要有、`any` 任选一组、`able` 要有几个不同部位都能做到某件事，三样都不写就是不能同时取 | 逐种核，编成互斥。确证不行的写“不成立”，没有依据的写“待证”，两样都不放行，分开列 |
| `laws` 的 `force` | `must` 是硬条件，`usual` 是惯例 | 惯例只告诉人，不排除任何取法 |
| `needs` | 人真要做的一件事，靠哪几处一起成立 | 委托提了，那几处才一起比。没有提就照旧开放 |
| `gates` | 某一处什么时候才用得上，对委托事实的 `value` | 委托没有写那条事实，记待证 |
| `relations`、`directions`、`delivery`、`views`、`kinds`、`defaults` | 与使用表同名的栏一样 | 去掉这次用不上的变量和关系，其余照用 |

委托也可以把要求写成字段：`asks` 逐条写原话和力度（`must`、`forbid`、`prefer`、`reference`、`open`、`differ`），`things` 写本案的东西（`core` 核心商品、`choice` 可以选用、`reference` 只供参考）和它们的部位能做到什么。写了 `asks`，就不再从文字里抽取要求。只有 `must` 和 `forbid` 会限定取法。两条要求对同一个变量说得不一样的，先退回请你解开。

声明里没有的条目、没有依据的部位和没有写成字段的要求，合起来只问模型一次，只给它有疑问的那几条原文。引不出原句的、改动已定内容的不采用。它认为该有的限制只记下来等专业方确认，不排除任何取法。没有问到就照未知处理，已经算定的照样交出来。各条的结果写在 `usage.json` 的 `declared`。

本版还不会算的：连续数值和区间、随先后变化的条件、几份之间的条件。写不成上面这几种的，留原文，不要硬写。

**另一种写法：PCM 交换声明（`pcm-declarations/1-draft`）。** 专业方自己的声明文件不改写，直接给 `--declared`，程序照文件里的 `schema` 认。它只带原文的摘要，条目清单要另给 `--inventory`。`tests/cases/exchange` 是一份编造的样例，也不请模型：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio prepare --run demo-13 --commission tests/cases/exchange/commission.json --material tests/cases/exchange/material.md --inventory tests/cases/exchange/inventory.json --declared tests/cases/exchange/declarations.json --grant tests/cases/exchange/grant.json --expert 搭配专家 --out EXCHANGE
```

这种写法不给变量列取值，正文里的列举都是示意。程序不编取值，做法是这样的：

- **拿来组合的是切入处和手段。** 机会规则成立的，打开它列出的切入处。切入处牵到的关系进入构造，每项关系的手段逐条求值，另外总留一项“不用资料列出的，另找一种”。变量原文随任务送到，取什么值由创作者定。取了哪种手段，才附那一条的原文。
- **条件分五种结果。** 成立、不成立、没有触发、待证，还有“条件随任务送到”：对象还由创作者挑的，路照走，要满足什么写给创作者，成果出来再核。商品事实缺依据的手段先不采用，那项关系仍然派。缺的是供给或授权，创作者补不了，不派。
- **本案的事实写在委托里。** `facts` 的编号照声明的输入写，`value` 写值。只属于某一件的写在那件东西自己的 `facts`。同一条写了两个不同的值就是有冲突，类型不对的按没有核实算，都不当成立。几件东西各核各的，不拼着算。
- **职业这类叫法不参与计算。** 实际做的事由声明里的语义标识比较。没有写成字段、委托的话里说到了的，合起来只问模型一次，要逐字引出原句。
- **临时调整照旧走 `--adjust`。** `stop` 只是这次不走那条路，不解除任何硬条件。`limit` 可以在 `needs` 里另加要成立的输入，也可以写 `unless`：由声明里哪一条来判（`item`）、判为成立还是不成立时放开（`lifts` 写 `holds` 或 `fails`）、凭什么事实（`facts`）。只放开这一项，缺证据的照旧限定，用户自己不许的不归它管。撤回以后与原来一样。
- **每个条目三件事分开写。** 矩阵的 `standings` 逐条写明：资料怎么说（种类、许可、缺省处置、关联，换委托不变），这一案能不能用（`state`：开放、固定、受限、不适用、未知，连同依据和还缺什么），这一案拿来做什么（`purposes`，可以兼几样）。哪条要求要它必试（`must`）、指定了它取什么（`assigned`）另记，撤掉之后资格还在。规划只用 `state` 挡住不适用和未知的，不把整份账发给创作者。以前的矩阵没有这一栏，照样能用，读出来是没有记录。
- **只供参阅的引用（`related`）不判资格，手段的条件只管那一条手段。** 列出的手段都走不通的，那项关系照派，身份写受限，由创作者另找手段，不用一套冒充几套。手段写明要几套合起来才做得成的，资格照留，不排进只交一套的任务。没有写明一共几套的，程序不填。要不要整项先不派，程序不替资料定，用 `hold` 调整写明等谁确认、依据哪句原文。附上才停，撤掉哪一项就恢复哪一项，那条手段自己判成什么样照写。
- **没有依据的不算数。** 每一条限制、排除和“已落实”都要指得出资料原文、委托原话或已确认的事实。点名的条目，只有自己就是那项关系、或是它的手段、或是手段要一起动的，才算落实和排前，相邻的不算，没有真的排进任务的手段也不算。点名的条目这次用不上时，偏好的别的照做，必须的写明仍是缺口，确认做不成的才停下说明冲突。停用、等确认或委托不许的操作不派。两件以上核心商品是配成一套还是一盘货，程序不猜，请写委托类型，没写就问一次。可选的几件写在同一部位，不当成只能选一件。
- **不走某种手段，只关那一种。** 在 `facts` 里把那条手段的输入写成 `false`，那项关系照派，另找手段。又写走又写不走的是冲突，按待证算。
- **强度没有说清的不变成必须。** 局部求助写成每份必守、必试、必交的不采用，原话照送。没有专业声明、由模型起草整张表的，照它的读法用，在提示里逐条写明委托没有说清，请写明强度。
- **静图认定不了的写看不清。** 声明还没有写哪项关系凭什么证据才算做到，附了图的都按整身静图看。动作过程、实际穿着感受和供给，观察的问题里写明静图认定不了。哪几项要别的证据，等专业方补，程序不猜。
- **从图上看来的事实写明看的是哪张图。** 事实可以写 `seen`（`source` 和 `version`）。看不出来的不写 `value`，就是未知，不当成没有。委托换了那张图的版本，旧事实不再算，提示重核。

坏一处只停那一处和必须靠它的，写明原因，别的照用：一条的原文、名称、字段、种类或规则依据对不上，停那一条；条件里有一处读不懂，那一处按不知道算；只供参阅的引用断了，只去掉引用。版本或整份原文对不上、编号重复、读不出是哪一条，或停完没有可用的关系或切入处，整份不收。停了哪些在提示和 `declared.isolated` 里。原文和摘要一起换过的，文件自己查自己查不出，请用 `--declared-sha256` 写明获准那一份的校验值。`usage.json` 的 `declared` 里，`entries` 是每个条目的去向，`inputs` 是用到的每条输入的值、出处和情形。这种声明目前是候选稿，结果里一直写着“没有正式采用”。

本版还不会算的：要几套之间才成立的手段，一格只交一套，先不采用；解除假设这类操作不自动派；正文里没有写成规则的话，程序不解读，照原文送到。

**怎样才算不同，写 `minor`。** 委托说“只换颜色或只换配饰不算不同”，`prepare` 把只在哪几项关系上不同不算数写进那条要求的 `minor`；只说要明显不同、没有说怎样才算的写空列表。两份只差在这几项上时，不凭作用不同就算两个，由主责按图判断能不能互换：能互换的只算一个，不能互换的仍算两个，说不清的不报交齐。没有写的，在矩阵列出、这份方案又用得上的关键作用上确证不同，就算不同；没有列成关键作用的差别，不自动算新创意。

**程序补的必保，不是用户点名的做法。** 它只保证约定的作用有任务去试，单独记在 `prepared.pinned`。有几种补法的，先取一次能顾到更多约定的，再取优先级高的，与书写次序无关。每补一项都试排一遍，要各占一项任务，同一项不算两次；放不下的换别的补法，都不成的不写。那一类作用由别的方案交出来了，这一项没有做成也不算欠。

**同一张图不能自相矛盾。** 搭配专家的全身图既写头到脚完整入画，又写只拍上半身或裁掉双脚的，派发前就退回，写明是哪几句，先写哪一句、写不写在同一句里都一样。程序只认得出说取景的常见写法，换了说法的由 `prepare` 里没有参与起草的一方另看一遍，没有消解的不写出文件。手写矩阵没有这一遍，认不出的不会提醒，但这张图照样按头到脚出：不论首次出图、重出还是对照图，发出去的话最后都写明，别处要求只取一段、裁掉或不拍哪里的不照做。要看清局部的，另写一张视图，两张可以并存。任务也一样：程序会从 `varies` 各变量的全部状态里挑一个配给任务，`text` 已经说定的那个变量不要写进 `varies`，不然会派出“为短途找做法，却要成通勤的样子”这种任务。

**任务可以只给问题。** 搜索方向里的操作可以不写 `start` 和 `varies`，`text` 写清要解决什么、怎样算解决了，从哪里入手由创作者定。这项关系的专业原文、限制和条件照样附上。同一项关系上问几个不同的问题，用 `scope`、`parameters` 或 `links` 写明差在哪里，只换说法只算一个。

**普通任务也会长出新关系。** 方案里出现矩阵没有列的关系，不论任务是不是开放发现，都单独问、对着看得见它的那张图核。核实了的列成一个方向，写作 `N-…`，与别的方向一样排先后。几份说的是同一处只算一个，由主责整批核一次（`echoes`）。图上看不见的不算核实，也不因此否定这份方案。

### 看一批成果有没有收窄

判完之后，可以横着看一遍：

```bash
PYTHONPATH=src uv run --no-cache --offline --no-project --python 3.12 -m studio across --run demo-1
```

- `repeats` 是反复出现的地方，都从做出来的成果算，不从计划算：过半的任务落在同一种作用上（`single`），单项分散、搭配却固定（`pairing`），作用不同、靠的却是同一种机制（`mechanism`），委托没有提出、成果却都采用的前提（`premise`）。后两种由一次没有看过矩阵的请求列出。
- 反复只是线索。每一处都先问主责它从哪来、去掉它方案还成不成立、有没有挡住用户要的选择。来自委托、商品事实、专业资料的，或去掉就不成立的，记为必要（`necessary`）。模板或模型自己带来的、去掉照样成立、又挡住选择的，才写可以另试（`open`）和怎样试。其余只留记录（`noted`），不会变成默认前提。
- `pairs` 是合格的几份两两之间的关系，`gives` 写去掉其中一份就没有了的作用。能不能同时采用，整批只问主责一次，问的是都采用、各用各的，还会不会互相妨碍。同一件东西在两份里样子不同，却不必同时用的，不算冲突。核出冲突的，清单的说明里会写。
- `standing` 给每份方案分开写四种依据，不合成一个分数：`quality` 做得好不好、`novelty` 新在哪里和与谁比过、`use` 对上约定的哪一项、`only` 放弃它会少什么。少见不加分也不减分。
- 加 `--earlier`，`earlier` 写与同一项目以前各次比多了什么：`choices` 是真正新增的有效选择，各写明机制是新的、见过的还是说不清；`again` 是又做了一遍的；`matured` 是以前没成、这次成立的；`brought` 是带过来的同一版，不重复算。比不了的写在 `partial`，不当成新增。`spent` 是这次花了多少，没有新增就只报总数。

加 `--judge` 请模型回答，会消耗调用次数。也可以照列出的问题自己写进 `--reviews`，栏名是 `habits`、`origins`、`clashes` 和 `echoes`。
