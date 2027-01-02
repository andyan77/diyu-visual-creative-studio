"""专业适配：读一份委托和一份专业资料，交出本次使用表、生效委托和矩阵，后两样直接交给 run。原委托和资料都不动。

走五步，每步是一次或几次互不相见的模型请求，都经 Harness 独用运行发出，所以授权、去重、对账和恢复与别的请求一样：
条目清单（同一版资料做一次，只是引文）→ 列一遍要求（只给委托）→ 写使用表 → 没参与起草的一次拿原文对照，查可能性有没有被压缩
→ 带着疑点补一次，再问哪几条还有分歧。

资料另有专业声明的，走 _computed：由程序逐案求值，只把声明里没有、又挡住了什么的几条拿去问一次，其余一次也不问。

核对都由程序做：引文逐字、条目和要求有没有去向、矩阵排不排得出来。一次不过，带着原因再问一次。仍不过就列给人，不自动修补。
请求身份由哪一步决定，重复执行同一条命令只取回，不重发。提问文字不提任何专业。
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Literal

from contracts.codec import ContractError, digest, dump, parse, text_digest
from contracts.execution import ExecutionTask, Grant, ReturnContract
from contracts.search import Adjustment, Commission, Confirmed, Material, Part
from harness import Harness, Refused
from studio import accept, declared, experts, pcm, table
from studio.express import given, segments
from studio.intake import STALE, chances, current, stale
from studio.review import UNCONFIRMED, untold
from studio.table import Asked, Checked, Fate, Inventory, Item, Table, Unsure

USE = "text_task"
AGAIN = "上一次的回答没有通过核对，照下面的问题逐条改正："
# 改的时候，没有动的栏不必重抄，程序沿用上一次的那一栏。
KEEP = "照旧"
KEPT = f"只交回要改的栏，每栏写完整。不用改的栏整栏只写“{KEEP}”两个字，程序沿用上一次的。"
PLACE = {"open": "打开", "fixed": "固定", "limited": "受限", "none": "不适用", "unclear": "说不清", "idle": "有资格没用到"}


class Waiting(Exception):
    """这一步现在没有结果，也不能接着往下走。说明怎样接着做。"""


@dataclass(frozen=True)
class Doubt:
    """没有参与起草的一方提出的疑点：原文有的可能没展开也没说明，漏了成立条件，或关系被简化。两边的原句都附上。"""

    kind: Literal["possibility", "condition", "relation", "forced", "clash"]
    entry: str
    quote: str
    table: str
    text: str


@dataclass(frozen=True)
class Reply:
    """补使用表时对一条疑点的答复。"""

    doubt: str
    changed: bool
    why: str


@dataclass(frozen=True)
class Left:
    doubt: str
    why: str


@dataclass(frozen=True)
class Read:
    """对声明里没有的一条的解读，只在本案有效。entry 说清它能供哪个变量取材，part 说清那个部位能不能做到。quote 是依据的原句。"""

    id: str
    quote: str
    why: str
    variable: str | None = None
    holds: Literal["yes", "no", "unknown"] | None = None
    value: str | None = None


@dataclass(frozen=True)
class Fresh:
    """给已有变量补一种取值。parts 写它的部位能做到什么，不知道的写 unknown。"""

    variable: str
    id: str
    text: str
    quote: str
    parts: tuple[Part, ...] = ()


@dataclass(frozen=True)
class Limit:
    """认为该有的限制。只记下来等专业方确认，不排除任何取法。"""

    text: str
    quote: str


@dataclass(frozen=True)
class Spot:
    """条目在资料里从第几行到第几行。"""

    id: str
    name: str
    start: int
    end: int


KINDS = {"possibility": "原文有的可能没有展开也没有说明", "condition": "漏了成立条件", "relation": "关系被简化", "forced": "加了委托和资料都没有要求的限制", "clash": "同一张画面或同一项任务的要求互相矛盾"}

INVENTORY = """给下面这份专业资料列一张条目清单，只用来逐条核对有没有漏用。不取舍，不改写，不评价。
资料每行前面的“12|”是行号，不是原文。
一条就是资料里能单独决定用或不用的一项：一个可以变化的选择、一条成立条件、一项限制、一种做法、一条判断标准。表格一般一行一条。
资料自己给了编号的，id 照抄它的编号，一字不改。没有编号的，自己起一个不重复的短 id。成段的专业要求没有编号也要列。拿不准算不算的，列上。
只有标题、目录、分隔线、表头，和说明怎样读这份资料的话不列。"""

SHOWN = "这版专业声明没有写每项关系凭什么证据才算做到，现在都按全身静态图看。动作过程、实际穿着感受和供给，静图认定不了，看图的一方写看不清的记待证。哪几项不能凭图认定，要专业方补"
MEANS = "这版专业声明只列了手段，没有写每种手段达到什么作用。几份同不同，现在比的是整身实际用成了哪种手段：手段不同只说明做法不同，起的作用是不是也不同，还要专业方定"

REQUIREMENTS = """把委托里提出的要求逐条列出来，之后要一条一条核对有没有落实。只看这份委托，不补充它没有说的，也不评价。
一条只写一件能单独判断做没做到的事。一句话里有两件事就列成两条，例如“要甲和乙”是甲一条、乙一条。
要什么、给谁、要几样、用什么、不能怎样、交成什么样，都算要求。明说留给创作者定的、只是偏好的、只作参考的，也各列一条，强度照原话写，不加重也不放宽。
背景介绍和商品事实不算。已经写在“必须保持”里的不用再列。
什么时候交、分几次交不算要求，不用列。
最后看委托自己有没有没说清的地方，写进 unsure：两处说法没法同时照做，或一共要几套没有定成一个数。随附的事实和“必须保持”里的话也要对着看。只写明摆着的，不替用户判断该听哪一处。"""

USAGE = """你是这份委托的专业主责。逐条判断专业资料里的条目这一次怎么用，把真正有选择余地的展开成变量，排出搜索方向。
程序会照这张表组合出一项项任务，每项交给一位互不相见的创作者。所以这里只写改什么、从什么变成什么、在哪里看，不写方案，也不写哪个更好。
资料原文是唯一依据，不改它的意思。资料里没有、但这份委托值得试的新变量和新关系可以加，写明是新发现的。
委托写死的、“必须保持”的和客观事实，不能写成变量。
委托没有写的人物、场合和另外要用的东西，不替用户补成固定条件或必保，留给创作者定。参考图里有的、资料里举的，也不等于必须用。"""

FIELDS = {
    "entries": """条目清单里的每一条恰好写一次，不漏不添。[{"id":"条目编号","use":"open","why":null}]
use 写 open 打开（这次有选择余地，成了变量）、fixed 固定（这次保持不变，或只作依据）、limited 受限（只在写明的范围里可用）、none 不适用、unclear 说不清。
除 open 以外都用一句话写 why。写了 open 的，至少有一个变量以它为依据。""",
    "unused": """打开的条目里，原文列出、这次没有展开成状态的可能，逐条写明为什么。[{"entry":"条目编号","what":"哪种可能","why":"原因"}]，没有就写 []""",
    "variables": """这次的专业变量。[{"id":"英文短名","label":"叫法","basis":["条目编号"],"found":null,"states":[{"id":"英文短名","text":"这个状态是什么样"}],"settled":null}]
states 有几个真正不同的就写几个，至少两个，不为凑数，也不无故少写。text 写到创作者照着做得出来，彼此的作用要不同，不写哪个更好。一个状态只写这个变量自己，不顺带把别的变量也定死。
资料里没有的，basis 写 []，在 found 写明为什么这次值得试。这次已经定下、不再变化的，在 settled 写那个状态的 id，并照样列出它。不必每个变量都有操作去变它，没有操作去变的留给创作者定，程序照样把它的原文附给创作者。""",
    "conflicts": """照着两边的 text 做，实物上确实做不到同时成立的状态。[{"states":[{"dimension":"变量 id","state":"状态 id"},{"dimension":"变量 id","state":"状态 id"}],"reason":"为什么"}]，没有就写 []。
通常不这样做，不等于做不到。同一件东西换一个对象、位置或用途就能同时成立，原文和委托又没有不许的，不写。创作者会把这里写的当成不能越过的限制。conditions 里已经说了的，这里不再写一遍。""",
    "conditions": """取了一个状态就必须先有另一个的，照原文的成立条件写全。[{"state":{"dimension":"变量 id","state":"状态 id"},"needs":{"dimension":"变量 id","state":"状态 id"},"reason":"为什么"}]，没有就写 []。
原文、事实和实物都没有这样要求，只是通常一起出现的，不写，道理同 conflicts。
操作的 varies 里写了 state 那个变量的，needs 那个变量也要写进同一个 varies，或者已经写在 settled 里，否则这个状态做不成。""",
    "views": """委托要出图的，写每份方案要看哪几张。[{"id":"英文短名","label":"叫法","text":"这张画面里必须看清什么"}]。一张看得清的不分成两张。同一张的要求彼此不能矛盾，写了整个人入画，就不能又写只取一段或裁掉哪里。只拍局部的另写一张。
写进关系 views 的，每份方案都一定会画，各占一张图的额度，没有“看不清时再补”这种写法。全身图放大就看得清的，只写全身图。委托只要文字的写 []""",
    "relations": """变量之间靠什么起作用。[{"id":"英文短名","label":"叫法","dimensions":["变量 id"],"observe":"在成果的什么地方看、看什么","confirmed_by":"preview","views":["视图 id"],"effects":[{"id":"英文短名","text":"成果里能认出来的一类作用"}]}]
一项关系只看一种结果。effects 是这种结果的几个类别，互相排除：一份成果在一项关系上只记一类，同时做到了几类也只算一类。同一份成果能同时做到的，是几种结果，分成几项关系，各写各的 effects 和 observe。同一个变量可以写进几项关系的 dimensions。
effects 写一份成果自己就看得出来的作用，彼此不同，不写任务名。没有做到、看不出来，不单独写成一类，看成果时另有“不涉及”和“看不清”两种记法，只有一类就写一类。要拿几份对照才看得出的变化，不写成一类作用，写成各份各自的作用，并按要比的那个结果分类，不按靠什么做到来分。例如要比位置变没变，就按落在哪里分，不按用什么标出来分。要看图才能确证的 confirmed_by 写 preview 并写 views；委托只要文字的，这种关系照样写 preview、views 写 []，成果会记为待证。单凭文字就能核实的，例如数量、次序、有没有写明，才写 text，不写 views。原文说几样东西要一起成立才有某种结果的，都写进看这种结果的那项关系，不拆开。dimensions 写全起作用的变量，没有操作去变的也写，否则创作者看不到它的原文。""",
    "defaults": """多数人会不约而同采用、委托却没有要求的前提。[{"id":"英文短名","text":"前提","source":"model","directions":["搜索方向 id"],"states":[{"dimension":"变量 id","state":"状态 id"}]}]，没有就写 []。
states 写取了就等于还在保留这条前提的状态，解除它的任务不会取这些。变量的每个状态都对照前提看一遍，只换了位置、程度而前提还在的也算。确实没有的写 []。source 写它从哪来：commission 委托，fact 事实，professional 资料，template 模板，model 你自己想到的，unknown 不清楚""",
    "directions": """搜索方向。[{"id":"英文短名","label":"叫法","relation":"关系 id","priority":1,"serves":["要求编号"],"explore":null,"operators":[{"op":"Vary","start":"这项关系原来是什么样","varies":["变量 id"],"text":"交给创作者的一句任务，不写答案","scope":"作用在什么上、到哪里为止","links":[],"fills":[]}]}]
一个方向只改一项关系，varies 只能写这项关系 dimensions 里的变量，会同时改到的另一项关系写进 links。
varies 只写这个任务非由你定不可的变量：换掉其中任何一个，这个任务就成了另一件事。只是跟着调、怎样配都还是同一件事的不写，留给创作者按委托和专业判断定。几个变量要一起变、互相配合，才形成另一种完整做法的，写进同一个操作；只变一个就足够的，仍只写一个。程序会从写进 varies 的变量的全部状态里挑一个配给这个任务，所以每个状态和 text、fills 放在一起都要说得通。text 已经说定取哪个状态的，那个变量不写进 varies；要分开试几个状态的，text 不说定是哪一个。各个操作该写几个就写几个，不求一样多，也不为凑数增减。要求里点名了状态的、必须同时成立才有意义的几样，照样写全。
priority 数字越小越先，同样要紧的写同一个数。
serves 写它落实哪几条要求。不对应任何要求的，serves 写 []，在 explore 写明为什么值得自己去试。
op 按真正要做的事选，不必用全：Vary 换一个状态，方向不变；Invert 把主次、因果或方向对调；Relax 拿掉 defaults 里的一条前提，写成 "opens":"前提 id"，只有它写 opens，每一条都要主责先核过才派得出去，所以只写真的挡住了委托要的选择的，也不能靠它独自承担 required 和 wanted；Reframe 换观察的主体、尺度或问题的说法；Transfer 从别的领域借一种起作用的机制，text 写明从哪个领域借什么原理；Recombine 让两项以上关系一起改变、互相依靠。
也可以只给问题：text 写清要解决什么、怎样算解决了，varies 写 []，start 写 null。从哪里入手、动哪几样都由创作者定，程序照样把这项关系的原文、限制和条件全附给他。委托和资料没有要求非取哪几样不可的，先想一想只给问题够不够。点名要的状态、要精确照做的、必须一起变的，照样写进 varies。
指定了变量的，start 写这项关系原来是什么样，委托和事实里看不出原来是什么样的写 null。不为凑齐格式编一个起点，也不随手挑一个变量。
同一个问题只写一次，换个说法不算另一个。同一项关系上要问几个不同的问题，用 scope、parameters 或 links 写明差在哪里。
text、scope、observe 和各处叫法里，不暗含委托和资料都没有要求的唯一主角、固定成员或先后次序。
parameters 可选，写这个操作从什么角度去找办法，例如 "parameters":{"viewpoint":["具体取值"]}。用得上、说得出对这个任务有什么用才写，不需要就整项不写，不为写全而写。写了几个取值就各排一次，一般只写一个。取值用一句具体的话，会原样交给创作者。它不能代替 varies，也不能放宽事实和必须保持的。名字只能用这八个：
"viewpoint" 视角，从谁的位置或立场看，不换服务的对象；"domain_distance" 领域距离，到同一领域、相邻领域还是很远的领域去借办法，写明是哪个领域；"abstraction" 抽象层级，在细节、关系还是系统这一层找原理；"mechanism" 目标机制，靠什么原理起作用；"open_value" 开放项取值，在准许的范围里取哪一端，或先固定哪个开放项；"radicality" 变化幅度，保守、显著还是突破；"temporal_shift" 时间尺度，看一瞬间、使用过程还是长期；"system_boundary" 系统边界，只看单件、看整体，还是连使用环境一起看。
mechanism 可选，和 parameters 里的目标机制是两回事，写在操作这一层，例如 "mechanism":"kinds 里的 id"：它只给程序比较用，两项任务同一类就算换汤不换药，不同类的优先一起派，不会交给创作者。一个操作整个属于哪一类才写，几个取值分属不同类的、没有依据的不写。不写照样能派。
fills 写它最可能做出哪一类作用：[{"relation":"关系 id","effect":"作用 id"}]，能做出几类就写几类，说不准写 []。""",
    "kinds": """作用机制的分类，供 directions 里的 mechanism 引用。[{"id":"英文短名","text":"这一类靠什么起作用","quote":"资料里说谁和谁同类、谁和谁不同类的原句，逐字照抄"}]。
只收资料自己说得出同类还是不同类的，没有这样的话就写 []，不自己推断，不拿目标机制的字面当分类，也不写“未知”“其他”来占位。说法不同、其实是同一类的只列一次。""",
    "delivery": """清单按什么分组给人看。[{"id":"英文短名","label":"叫法","level":"L2","relations":["关系 id"]}]。每个搜索方向用的关系都要进某一组。要再细分的写 L3 并写 "parent":"上一级 id"。""",
    "exclusive": """wanted 里有两类以上落在同一项关系上的，写明一份方案为什么只能落在其中一类。[{"relation":"关系 id","why":"为什么做到了一类就做不到另一类"}]，没有就写 []。
做得到的不写在这里，照 relations 的说明分成几项关系。""",
    "requirements": """要求清单里的每一条恰好写一次。[{"id":"要求编号","fixed":false,"required":[],"wanted":[],"between":[],"minor":null,"open":null,"why":null}]，至少写一种去向：
强度没有说清、只是偏好或参考、留给创作者定的，不写 fixed、required、wanted 和 between，照原话写进 open 或 why。只对整批说的不写 fixed。
fixed 写 true：每份方案都必须守住的条件。
required：委托点明要分别去做、少了哪一样都不行的，才派人专门去试，[{"direction":"搜索方向 id","operator":null,"states":[{"dimension":"变量 id","state":"状态 id"}]}]，要点名到状态才说得清的就点名。三样以上必须同时成立才有意义的，一起点在同一条里。
  只要成果里有、没有说要专门派人去试的，只写 wanted。程序会保证有任务去做它，别的做法做到了也算数。
  每份方案都该守住的写 fixed，不写 required。只是和某个方向有关的，写进那个方向的 serves，也不写 required。
wanted：成果里必须交得出的一类作用，[{"relation":"关系 id","effect":"作用 id","count":1,"shared":true}]。必须试的写 required，必须交得出的写 wanted，委托两样都说了才都写。
  作用只写到委托要的程度。委托只要看得出变化、没有指定怎样做到的，不把其中一种做法写成必须交的作用。
  shared 写 true：成果里有这一类就行，同一份方案可以同时做到别的约定作用。委托说了这几样要分开、各出一份的才写 false。只说“都要有”，或另外说了一共要几份的，不算分开。
between：委托要从几份之间看出变化的，写一起变的几项关系 ["关系 id"]。甲变了乙、丙也要跟着变的，甲、乙、丙都写上。成果出来后，程序核有没有同一对方案在这几项上都不同。
  委托没有指定变成哪几类的，只写 between，不把其中几类写进 wanted。单独一份守不住，也不写进 fixed 和 open。
  between 里的每项关系，都要有不写 opens 的操作在 fills 里写明能把它做成哪几类，合起来至少两类。这只用来在成果没有变时再补一份，不交给创作者。
  required 和 wanted 的每一项，都至少要有一个不写 opens 的操作能去做，wanted 的那一类作用要写进它的 fills。
  只说几份要明显不同、或说了怎样不算不同的，不是要哪几项一起变，写 minor，不写 between。
minor：委托说几份之间怎样才算（或不算）不同的，写只在哪几项关系上不同不算数 ["关系 id"]。只说要明显不同、没有说怎样才算的，写 []。不是这类要求的写 null。两份只在这几项关系上不同时，另请主责判断能不能互换，能互换的只算一份。
open：委托留给创作者自己定的，写一句。
why：这次不安排的，写明原因。要求之间冲突、做不到的也写在这里。""",
}

SPACE = """你没有参与起草。对照专业资料原文和这张使用表，只查一件事：原文给出的可能，有没有被无缘无故地压缩。另外看有没有反过来多加了限制，画面和任务的要求有没有自相矛盾。只列五类疑点：
possibility：原文列了某种可能，表里没有展开成状态，也没有在 unused 或 why 里说明。
condition：原文写了成立条件、限制或依赖，表里用到这一条，却没有带上。
relation：原文说几样东西要一起成立、有先后或有方向，表里拆开了、合并了或只留了一半。kinds 把原文分开的归成一类、把原文同一类的拆成几类，或引的那句说明不了同类不同类，也列在这里。
forced：任务点名的变量和起点，或者问题、范围、叫法、画面要求里暗含的唯一主角、固定成员、先后次序、固定角度，委托和原文都没有要求，却把创作者限在一条路上。要求里的 wanted 把一种具体做法写成必须交的，或委托没有说要分开交、shared 却写了 false，也算。只要成果里有、却又写成 required 专门派人去试，或委托只要几份之间有变化、却把变成哪几类写进 wanted，也算。exclusive 说互相排除、其实一份成果能同时做到的，也算。conflicts 和 conditions 逐条看：同一件东西换一个对象、位置或用途就能同时成立，原文和委托又没有不许的，却写成不能同时或非先有不可，也算。委托或原文确实要求的，不算。entry 写最相关的条目，quote 照抄那一条的原句。
clash：views 里同一张画面的要求互相矛盾，照着拍必有一条做不到，例如既要整个人入画，又要裁掉一段。先后次序和说法怎样写都算。与展示规范矛盾的也算。分别写在两张上的不算，只是要看清某个局部的不算。directions 里也逐个操作看：程序会从 varies 每个变量的全部状态里任取一个配给它，有哪个状态和它的 text 或 fills 说的正相反，也算，例如 text 说的是早上那一段，varies 的变量里却有只在晚上的状态。entry 写最相关的条目，quote 照抄那一条的原句，table 写矛盾的那几句。
只有一个状态但理由说得通的，不算。变量和状态都列在 variables 里、只是没有操作去变它的，是留给创作者定，原文会照样附给创作者，不算漏，也不算条件没有带上。原文以外新加的变量和关系，不算。不评价好坏，不建议凑数，不提表里没有打开、理由也成立的条目。没有疑点就写 []。"""


HELP = """这些是程序照专业声明算完以后还定不了的。只看列出的几条，已经算定的不要改，也不要重写整张表。
不知道就写 unknown 或不写，不要猜。没有限定不等于不行。常见做法、审美习惯和你自己的偏好都不是限制。
依据只能逐字照抄上面给出的原文。没有原文依据的不要写。"""
ASSIST = {
    "answers": '对 entry 和 part 的解读。[{"id":"编号","quote":"依据的原句","why":"为什么","variable":"entry 能供哪个变量取材，写变量 id，看不出就不写","holds":"part 能不能做到：yes、no 或 unknown"}]，没有写 []',
    "states": '原文给出、已有变量里还没有的取值。[{"variable":"变量 id","id":"英文短名","text":"说明","quote":"原句","parts":[{"id":"部位","can":"能做到什么","holds":"unknown"}]}]，没有写 []',
    "limits": '你认为原文里有、程序却没有列出的限制。只会记下来等专业方确认。[{"text":"是什么限制","quote":"原句"}]，没有写 []',
    "requirements": "对 ask 的解读，只写列在疑问里的要求。" + FIELDS["requirements"] + "\n没有这样的疑问就写 []"}


HEARD = {
    "answers": '对 input 的解读：委托的文字里有没有说到这件事。[{"id":"编号","quote":"委托里的原句，逐字照抄","why":"为什么这样读","value":"照疑问里写明的取值写"}]，没有说到的不写，都没有写 []',
    "limits": ASSIST["limits"], "requirements": """对 ask 的解读，只写列在疑问里的要求，每条恰好一次。[{"id":"要求编号","fixed":false,"minor":null,"open":null,"why":null}]，至少写一种去向：
强度没有说清、只是偏好或参考、留给创作者定的，不写 fixed、required、wanted 和 between，照原话写进 open 或 why。只对整批说的不写 fixed。
fixed 写 true：每份方案都必须守住的条件。
minor：委托说几份之间怎样才算（或不算）不同的，写只在哪几项关系上不同不算数 ["关系 id"]，从给出的关系里选。只说要明显不同、没有说怎样才算的，写 []。不是这类要求的写 null。
open：委托留给创作者自己定的，写一句。
why：这次不安排的，写明原因。没有这样的疑问就写 []"""}


def _claims(data):
    """专业声明有两种写法，照它自己写的 schema 认。"""
    return pcm.load(data) if isinstance(data, pcm.Pcm) or isinstance(data, dict) and data.get("schema") == pcm.SCHEMA else parse(declared.Declared, data, "专业声明")


class Adapter:
    """一次适配。inputs 是登记过的输入，之后各步都只从它取，所以恢复时与当初相同。"""

    def __init__(self, harness: Harness, run_id: str):
        self.harness, self.run_id = harness, run_id
        inputs = harness.recorded(run_id, "input")
        if "material" not in inputs:
            raise Refused("UNSUPPORTED", f"{run_id} 不是 prepare 开的运行")
        self.grant, self.commission = parse(Grant, inputs["grant"]), parse(Commission, inputs["commission"])
        self.text, self.expert, self.before = inputs["material"]["text"], inputs["expert"], inputs.get("before")
        self.supplied = parse(Inventory, inputs["inventory"]) if "inventory" in inputs else None
        self.material = Material(
            inputs["material"]["name"], inputs["material"]["version"], text_digest(self.text), parse(tuple[Adjustment, ...], inputs["adjust"], "临时调整"))
        self.norm = experts.NORMS.get(self.expert)
        self.declared = _claims(inputs["declared"]) if "declared" in inputs else None

    # ---- 五步 ----

    def run(self) -> dict:
        """走到有结果为止。返回交给人看的结果和要写的各份文件。上次没有下文的，先对账。"""
        self._ok(self.harness.resume(self.run_id, resend=False))
        if self.declared:
            return self._computed()
        with ThreadPoolExecutor(max_workers=2) as pool:
            listing, taking = pool.submit(self._inventory), pool.submit(self._accepted)
        (inventory, wrong), (heard, stopped) = _all([listing, taking])
        if stopped:
            return stopped
        if wrong:
            return self._stopped("条目清单没有列好", wrong)
        if wrong := table.adjusted(inventory, self.material.adjustments):
            return self._stopped("临时调整写得不对", wrong)
        requirements, count = heard.requirements, heard.count
        wanted = self._materials(inventory, requirements, count)

        def read(answer: dict):
            made, wrong = _table(answer)
            wrong += table.classed(made, (self.text, *(item.text for item in self.material.adjustments if item.text))) if made else []
            if made and self.commission.images and not made.views and (blind := [item.id for item in made.relations if item.confirmed_by == "preview"]):
                wrong.append(f"委托附了图、要出图，关系 {'、'.join(blind)} 要看图才能确证，却没有挂视图")
            checked = table.check(made, inventory, self.material, self.commission, requirements, self.expert, count) if made else None
            return (made, checked), [*wrong, *(checked.wrong if checked else ())], [
                *(f"{line}。这一处会被整个隔离掉" for line in checked.aside), *checked.mixed, *checked.vague,
                *(() if checked.capped else (f"试排的结果：{line}" for line in checked.short))] if checked else []
        got, wrong = self._ask("usage", wanted, FIELDS, read, self.commission.images)
        if wrong:
            return self._stopped("使用表两次都没有通过核对", wrong, requirements)
        made, checked = got
        doubts, unread = self._space("space", {**wanted, "table": _shown(made)})
        replies, left = (), ()
        if doubts:
            named = {f"D{n}": item for n, item in enumerate(doubts, 1)}
            listed = [_told(name, item) for name, item in named.items()]

            def reread(answer: dict):
                got, wrong, better = read(answer)
                replied = _items(Reply, answer.get("answers"), "answers", wrong)
                wrong += table.unmatched((item.doubt for item in replied), named, "疑点")
                return (*got, replied), wrong, better
            later, wrong = self._ask("usage-again", {
                **wanted, "table": ["现在的使用表：", *_shown(made)], "doubts": [
                    "没有参与起草的一方拿原文对照，提出下面的疑点。逐条处理：说得对就改表，这次确实不用的写明为什么。没有提到的不动。" + KEPT, *listed]},
                {**FIELDS, "answers": '对每条疑点的答复。[{"doubt":"D1","changed":true,"why":"改了哪里，或这次为什么不用"}]，每条恰好一次'}, reread, self.commission.images,
                {name: json.dumps(dump(getattr(made, name)), ensure_ascii=False) for name in table.KINDS})
            if not wrong:
                made, checked, replies = later
                left, more = self._left({**wanted, "table": _shown(made)}, named, listed, replies)
                unread += more
            else:
                # 补的那一次没做成，原来那张通过了核对的照用，疑点原样交给主责。
                left = tuple(Left(name, "补使用表的那一次没有通过核对，没有改") for name in named)
            doubts = [{"id": name, **dump(item), "answer": next((item.why for item in replies if item.doubt == name), None),
                       "open": next((item.why for item in left if item.doubt == name), None)} for name, item in named.items()]
        usage = {
            "schema": "usage/1", "run": self.run_id, "expert": self.expert, "commission_ref": digest(self.commission), "intake": dump(heard), "material": dump(self.material),
            "table": dump(made), "doubts": doubts, "inventory": dump(inventory), "matrix": digest(checked.matrix)}
        self.harness.record(self.run_id, "usage", "usage", usage, revise=True)
        return self._finished(made, checked, inventory, usage, heard, unread)

    def _computed(self) -> dict:
        """有专业声明的：条目、适用、约束和可选范围都由程序算。要求已经写成字段的，整条路一次模型也不用。"""
        made = self.declared
        listed_ = isinstance(made, declared.Declared)
        kit = declared if listed_ else pcm
        if made.material != self.material.ref:
            return self._stopped("专业声明没有对上", ["专业声明不是这一版资料的。同名的资料换过内容，声明要由专业方重新确认"])
        inventory, wrong = self._inventory()
        if wrong := wrong or [*kit.misfit(made, inventory), *table.adjusted(inventory, self.material.adjustments)]:
            return self._stopped("条目清单、专业声明或临时调整没有对上", wrong)
        got, stopped = self._accepted()
        if stopped:
            return stopped
        requirements, count = got.requirements, got.count

        def worked(source, **helps):
            found = kit.work(source, self.commission, requirements, inventory, self.material, **({} if listed_ else {"expert": self.expert}), **helps)
            checked = None if found.wrong else table.check(found.table, inventory, self.material, self.commission, requirements, self.expert, count)
            return found, checked, found.wrong or list(checked.wrong)
        found, checked, wrong = worked(made)
        helped = {"asked": [], "used": [], "refused": [], "proposed": [], "note": None}
        if not found.wrong and (doubts := [item for item in found.unresolved if item["kind"] != "fact"]):
            try:
                value, unread = self._ask("assist", self._doubtful(found, doubts, inventory), ASSIST if listed_ else HEARD, lambda answer: (self._read if listed_ else self._heard)(answer, found, doubts, inventory, requirements))
            except (Waiting, Refused) as reason:
                # 没有问到、超时或额度不许的，照未知往下走。已经算定的不受影响。
                helped |= {"asked": [item["id"] for item in doubts], "note": f"声明里没有的几条没有问到，先都按未知处理：{reason}"}
            else:
                better, fates, holds, helped = value or (made, {}, {}, {**helped, "asked": [item["id"] for item in doubts], "note": f"声明里没有的几条没有得到可用的回答，先都按未知处理：{'；'.join(unread)}"})
                if helped["used"] or fates:
                    later = worked(better, fates=fates, **{"holds" if listed_ else "facts": holds})
                    # 采纳之后反而拼不成的，退回只用声明算出来的那一份。
                    if later[2]:
                        helped |= {"refused": [*helped["refused"], *(f"整份没有采用：{line}" for line in later[2])], "used": []}
                    else:
                        found, checked, wrong = later
        if wrong:
            return self._stopped("照专业声明算出来的使用表没有通过核对", wrong, requirements)
        wrong = table.classed(found.table, (self.text, *(item.text for item in self.material.adjustments if item.text)))
        if wrong:
            return self._stopped("专业声明里的可比分类没有依据", wrong, requirements)
        usage = {
            "schema": "usage/1", "run": self.run_id, "expert": self.expert, "commission_ref": digest(self.commission), "intake": dump(got), "material": dump(self.material),
            "table": dump(found.table), "doubts": [], "inventory": dump(inventory), "matrix": digest(checked.matrix), "declared": {
                "ref": kit.ref(made), "schema": made.schema, "confirmed": made.standing, "inputs": found.inputs, "structured": got.structured, "entries": found.entries, "laws": found.laws,
                "things": found.things, "unresolved": found.unresolved, "left_out": list(dict.fromkeys(found.left_out)), "assist": helped,
                **({"isolated": found.isolated} if found.isolated else {}), **({"lifted": found.lifted} if found.lifted else {})}}
        self.harness.record(self.run_id, "usage", "usage", usage, revise=True)
        return self._finished(found.table, checked, inventory, usage, got, [
            *(["专业声明是工程用的合成声明，不是正式专业资料，不能据此说正式资料已经接入"] if made.standing["stand_in"] else []),
            *([f"专业声明是候选稿（{made.schema}，{made.version} 版），用户只授权联调，没有正式采用"] if made.standing.get("draft") else []),
            *(f"专业声明坏了一处，只停这一处：{f'{item['id']}　' if item['id'] else ''}{item['why']}" for item in found.isolated),
            *(f"临时限定“{item['text']}”（{item['item']}）：{item['law']} 判为{item['verdict']}，{'已放开' if item['lifted'] else '照旧限定'}" for item in found.lifted),
            *([helped["note"]] if helped["note"] else []), *(f"没有采用的解读：{line}" for line in helped["refused"]),
            *(f"只记下、等专业方确认的限制：{item['text']}（“{item['quote']}”）" for item in helped["proposed"]),
            *(f"待证：{item['text']}" for item in found.unresolved)])

    def _accepted(self) -> tuple[accept.Intake | None, dict | None]:
        """委托接收，两条路都只走这一处。返回（收下的，停下的结果）。收下的存进运行，随时能重新读出来。"""
        if wrong := accept.misfit(self.commission):
            return None, self._stopped("委托写成字段的内容对不上", wrong)
        asks, unsure = None, ()
        # 问不问模型只看委托有没有写成字段，空清单也算写了。有没有专业声明是之后适配的事。
        if self.commission.asks is None:
            heard, wrong = self._listed()
            if wrong:
                return None, self._stopped("要求没有列好", wrong)
            asks, unsure = heard
        got = accept.accepted(self.run_id, self.commission, self.material, self.grant, asks, unsure, self.before)
        self.harness.record(self.run_id, "intake", "intake", got, revise=True)
        return got, None

    def accept(self) -> dict:
        """只做委托接收就停，不读专业资料的内容。同一个运行之后照常适配，已经问过的不再问。"""
        self._ok(self.harness.resume(self.run_id, resend=False))
        got, stopped = self._accepted()
        return stopped or {"status": "OK", "complete": True, "requirements": dump(got.requirements), "notices": got.notices, "files": {"intake": dump(got)}}

    def _doubtful(self, found, doubts, inventory: Inventory) -> dict[str, list[str]]:
        """只给有疑问的几条的原文、它们挡住的约束，和已经定了的变量，不给整份资料。"""
        quotes, laws = {item.id: item.quote for item in inventory.entries} | {item.item: item.text for item in self.material.adjustments if item.change == "add"}, {item["id"]: item for item in found.laws}
        near = {laws[name]["entry"] for item in doubts for block in item["blocks"] if (name := block.partition(":")[2]) in laws}
        parts = {item["id"] for item in doubts if item["kind"] == "part"}
        things = [f"{item.id}：{item.text}" for item in self.commission.things if parts & {part.id for part in item.parts or ()}]
        return {
            **_commission(replace(self.commission, asks=None, things=()), seen=False),
            "material": ["有疑问的几条和相关约束的原文：", *(f"{name}：{quotes[name]}" for name in quotes if name in near | {item["id"] for item in doubts}), *things],
            "table": ["已经算定、不能改的变量和取值：", *(f"{item.id}（{item.label}）{'，已定为 ' + item.settled if item.settled else ''}：{'；'.join(f'{state.id}={state.text}' for state in item.states) or '只有原句'}" for item in found.table.variables),
                      "关系：", *(f"{item.id}：{item.observe}" for item in found.table.relations)],
            "doubts": ["程序定不了的几条：", *(f"{item['id']}（{item['kind']}）：{item['text']}" for item in doubts)],
            "question": HELP.splitlines()}

    def _read(self, answer: dict, found, doubts, inventory: Inventory, requirements):
        """逐条决定采不采用。引不出原句的、改动已定内容的、与已知事实相反的都不采用。提出的限制只记下来。"""
        wrong: list[str] = []
        reads, fresh, limits, fates = (_items(kind, answer.get(name), name, wrong) for name, kind in (("answers", Read), ("states", Fresh), ("limits", Limit), ("requirements", Fate)))
        texts = [item.quote for item in inventory.entries] + [item.text or "" for item in self.material.adjustments] + [
            self.commission.text, *(item.text for item in (*self.commission.facts, *self.commission.things))]
        kinds, axes = {item["id"]: item["kind"] for item in doubts}, {item.id: item for item in found.table.variables}
        made, used, refused = self.declared, [], []
        old, holds = {item.id: item for item in made.variables}, {}

        def quoted(item) -> bool:
            return bool(item.quote.strip()) and any(item.quote in text for text in texts)
        for item in reads:
            kind = kinds.get(item.id)
            if kind not in ("entry", "part"):
                refused.append(f"{item.id} 不在要问的几条里")
            elif not quoted(item):
                refused.append(f"{item.id} 的依据“{item.quote}”不是给出的原文")
            elif kind == "part":
                if item.holds in ("yes", "no"):
                    holds[item.id] = item.holds
                    used.append({"id": item.id, "what": f"{'能' if item.holds == 'yes' else '不能'}做到", "quote": item.quote, "why": item.why})
            elif item.variable and item.variable not in old:
                refused.append(f"{item.id} 要供 {item.variable} 取材，没有这个变量")
            elif item.variable:
                old[item.variable] = replace(old[item.variable], basis=tuple(dict.fromkeys((*old[item.variable].basis, item.id))))
                made = replace(made, entries=(*made.entries, declared.Meant(item.id, ("draw",), item.why)))
                used.append({"id": item.id, "what": f"供 {item.variable} 取材", "quote": item.quote, "why": item.why})
        for item in fresh:
            axis = axes.get(item.variable)
            if not axis or item.variable not in old:
                refused.append(f"新取值 {item.variable}={item.id}：没有这个变量")
            elif axis.settled:
                refused.append(f"新取值 {item.variable}={item.id}：这一项已经定为 {axis.settled}，与已知事实相反")
            elif item.id in {state.id for state in axis.states} or any(item.text == state.text for state in axis.states):
                refused.append(f"新取值 {item.variable}={item.id}：与已有的取值重了")
            elif not quoted(item):
                refused.append(f"新取值 {item.variable}={item.id}：依据“{item.quote}”不是给出的原文")
            else:
                # 部位能不能做到，只凭解读不当成有依据，约束照样按待证核。
                old[item.variable] = replace(old[item.variable], options=(*old[item.variable].options, declared.Option(item.id, item.text, parts=tuple(replace(part, holds="unknown") if part.holds == "yes" else part for part in item.parts or ()) or None)))
                used.append({"id": f"{item.variable}={item.id}", "what": "补一种取值", "quote": item.quote, "why": item.text})
        proposed = [dump(item) for item in limits if quoted(item)]
        refused += [f"限制“{item.text}”没有给出原句" for item in limits if not quoted(item)]
        asked = {name for name, kind in kinds.items() if kind == "ask"} if self.commission.asks is None else set()
        refused += [f"要求 {item.id} 不是等着解读的那几条" for item in fates if item.id not in asked]
        fates, harder = _softened(requirements, [item for item in fates if item.id in asked])
        refused += harder
        made = replace(made, variables=tuple(old.values()))
        helped = {"asked": sorted(kinds), "used": used, "refused": [*wrong, *refused], "proposed": proposed, "note": None}
        return (made, {item.id: item for item in fates}, holds, helped), [], [*wrong, *refused]

    def _heard(self, answer: dict, found, doubts, inventory: Inventory, requirements):
        """委托的文字里说到、没有写成字段的事实，和各条要求的去向。只认委托原句，取值要合声明的类型。提出的限制只记下来。"""
        wrong: list[str] = []
        reads, limits, fates = (_items(kind, answer.get(name), name, wrong) for name, kind in (("answers", Read), ("limits", Limit), ("requirements", Fate)))
        kinds, inputs, facts, used, refused = {item["id"]: item["kind"] for item in doubts}, {item.id: item for item in self.declared.inputs}, {}, [], []
        for item in reads:
            if kinds.get(item.id) != "input":
                refused.append(f"{item.id} 不在要问的几条里")
            elif not item.quote.strip() or item.quote not in self.commission.text:
                refused.append(f"{item.id} 的依据“{item.quote}”不是委托原文")
            elif item.value is None or pcm.spelled(inputs[item.id], item.value) is None:
                refused.append(f"{item.id} 写的“{item.value}”不合它的取值")
            else:
                facts[item.id] = (item.value, item.quote)
                used.append({"id": item.id, "what": f"{inputs[item.id].name}：{(inputs[item.id].values or {}).get(item.value, item.value)}", "quote": item.quote, "why": item.why})
        texts = [self.commission.text, *(item.quote for item in inventory.entries)]
        proposed = [dump(item) for item in limits if item.quote.strip() and any(item.quote in text for text in texts)]
        refused += [f"限制“{item.text}”没有给出原句" for item in limits if dump(item) not in proposed]
        asked, plain = {name for name, kind in kinds.items() if kind == "ask"}, []
        for item in fates:
            if item.id not in asked:
                refused.append(f"要求 {item.id} 不是等着解读的那几条")
            elif item.required or item.wanted or item.between:
                refused.append(f"要求 {item.id} 写了派哪项任务或要哪类作用，委托没有写成字段的不由局部解读定")
            else:
                plain.append(item)
        plain, harder = _softened(requirements, plain)
        refused += harder
        helped = {"asked": sorted(kinds), "used": used, "refused": [*wrong, *refused], "proposed": proposed, "note": None}
        return (self.declared, {item.id: item for item in plain}, facts, helped), [], [*wrong, *refused]

    def _inventory(self):
        """同一版资料只列一次，同项目的别的委托直接取用。资料方自己给的，核过再用。"""
        if known := self.supplied or self.declared and self.declared.inventory() or self.harness.recorded(self.run_id, "inventory").get(self.material.ref) or self.harness.recall("inventory", self.material.ref):
            known = parse(Inventory, known)
            wrong = table.quoted(self.text, known)
            if not wrong:
                self.harness.record(self.run_id, "inventory", self.material.ref, known)
            return known, wrong
        lines = self.text.split("\n")

        def read(answer: dict):
            wrong: list[str] = []
            spots = _items(Spot, answer["entries"], "entries", wrong)
            found = []
            for item in spots:
                if not 1 <= item.start <= item.end <= len(lines):
                    wrong.append(f"条目 {item.id} 的行号 {item.start} 至 {item.end} 不在资料里")
                    continue
                found.append(Item(item.id, "\n".join(lines[item.start - 1:item.end]), item.name))
            made = Inventory("inventory/1", self.material.ref, tuple(found))
            return made, [*wrong, *table.quoted(self.text, made)], []
        made, wrong = self._ask("inventory", {"material": _numbered(self.text), "question": INVENTORY.splitlines()}, {
            "entries": '[{"id":"编号","name":"这几行里原样出现的一个叫法，逐字照抄","start":起始行号,"end":结束行号}]，按出现的先后，不漏'}, read)
        if not wrong:
            self.harness.record(self.run_id, "inventory", self.material.ref, made)
        return made, wrong

    def _listed(self):
        """只凭委托列一遍要求。换版之前发出的照当时的正文收，那时的分交一栏不再读。"""
        def read(answer: dict):
            wrong: list[str] = []
            found, unsure = _items(Asked, answer["requirements"], "requirements", wrong), _items(Unsure, answer.get("unsure"), "unsure", wrong)
            return (found, unsure), [*wrong, *table.misquoted(self.commission, found), *table.miscounted(found), *accept.misplaced(self.commission, unsure)], []
        return self._ask("requirements-1", {**_commission(replace(self.commission, things=()), seen=False), "question": REQUIREMENTS.splitlines()}, {
            "requirements": '[{"quote":"委托里的原话，只取说这件事的那几个字，逐字照抄","text":"一句话说清这条要求，不看原文也懂，不添原话没有的人、用途和倾向"}]，一条都没有写 []。原话写明了一共要交几套（几个）方案的那一条，再加 "distinct":数目 和 "rule":怎么算。数目只照抄原话里的；没有写数目、没有定成一个数（如“两三套”“3 到 5 套”）、或数目说的不是一共要几个方案的，两样都不加。rule 按原话的意思写：exact 恰好这么多，least 至少，most 最多，about 只说了一个数目，没说恰好、至少还是最多。这一条若明说这几套要彼此不同，force 写 differ；只说各套的某一处不同，或只说其中几套怎样，不算，另列一条。每条都写 "force"，照原话的强度：must 必须，forbid 不许，prefer 偏好、可以不照，reference 只作参考，open 明说留给创作者定，或只说可以、允许，differ 说的是几份之间怎样才算（或不算）不同；和 "each"：true 是每一份都要这样，false 是只对整批说，例如一共几套、其中有一套要怎样',
            "unsure": '[{"kind":"clash","quotes":["一处原话，逐字照抄","另一处原话"],"why":"一句话说清为什么没法同时照做"}]，没有就写 []。kind：clash 两处说法没法同时照做，quotes 两处都写；count 一共要几套没有定成一个数，如“两三套”“3 到 5 套”，quotes 写那一句。写了一个数目的（如“给我 3 套”“约 20 套”“至少 5 套”）不算。能同时照做的、留给创作者定的、委托没有提到的，都不写'}, read)

    def _space(self, name: str, wanted: dict) -> tuple[list[Doubt], list[str]]:
        """没有参与起草的一次，只查可能性、条件和关系有没有被压缩。引文对不上的再问一次，仍对不上的不采用，写明有几条。"""
        def read(answer: dict):
            wrong: list[str] = []
            found = _items(Doubt, answer["doubts"], "doubts", wrong)
            good = [item for item in found if item.quote in self.text]
            return good, [*wrong, *(f"“{item.quote}”不是资料原文，须逐字照抄" for item in found if item not in good)], []
        found, wrong = self._ask(name, {
            **self._unseen(wanted), "question": [*SPACE.splitlines(), *self._frame()]}, {
            "doubts": '[{"kind":"possibility","entry":"条目编号","quote":"资料里的原句，逐字照抄","table":"表里对应的那句，没有就写 没有写","text":"被压缩掉的，或多加的限制，是什么"}]'}, read)
        return found or [], [f"对照专业空间的那一次有几条没有采用：{line}" for line in wrong]

    def _unseen(self, wanted: dict) -> dict:
        """给没有参与起草的一方的材料：同一份委托、资料和使用表，不附图，也不说附了图。"""
        return {**{key: lines for key, lines in wanted.items() if key != "question"}, **_commission(self.commission, seen=False)}

    def _left(self, wanted: dict, named: dict, listed: list[str], replies) -> tuple[tuple[Left, ...], list[str]]:
        """补过之后还有分歧的，交给主责，不自动加状态。"""
        def read(answer: dict):
            wrong: list[str] = []
            found = _items(Left, answer["left"], "left", wrong)
            strange = [item.doubt for item in found if item.doubt not in named]
            return tuple(item for item in found if item.doubt in named), [*wrong, *(f"疑点 {name} 不在清单里" for name in strange)], []
        answered = [f"{item.doubt} 的答复：{'改了表。' if item.changed else '这次不用。'}{item.why}" for item in replies]
        found, wrong = self._ask("space-again", {
            **self._unseen(wanted), "doubts": ["之前提出的疑点：", *listed, "起草一方的答复：", *answered],
            "question": ["你没有参与起草。对照资料原文、现在的使用表和答复，之前的疑点里哪几条还没有解决？改对了的、理由说得通的都算解决。不提新的疑点。"]}, {
            "left": '[{"doubt":"D1","why":"还差什么"}]，都解决了写 []'}, read)
        return found or (), [f"复查疑点的那一次有几条没有采用：{line}" for line in wrong]

    # ---- 材料 ----

    def _frame(self) -> list[str]:
        """展示规范只限制画面，不能拿它压缩专业空间。"""
        if not self.norm:
            return []
        return ["这位专家的图必须遵守下面的展示规范。它只管画面怎样呈现，不能因为它就把条目写成不适用、少展开状态，要专门查这一点：", *self.norm.text]

    def _materials(self, inventory: Inventory, requirements, count: table.Count = table.Count()) -> dict[str, list[str]]:
        changes = {item.item: item for item in self.material.adjustments}
        lines = []
        for item in inventory.entries:
            change = changes.get(item.id)
            if change and change.change == "stop":
                lines.append(f"{item.id}：这次停用，不用写，也不能作依据")
                continue
            start = self.text[:self.text.find(item.quote)].count("\n") + 1
            end = start + item.quote.count("\n")
            lines.append(f"{item.id}｜{item.name or ''}｜第 {start}{f' 至 {end}' if end > start else ''} 行" + (f"｜本次调整：{change.text}" if change else ""))
        lines += [f"{item.item}｜本次增加｜{item.text}" for item in self.material.adjustments if item.change == "add"]
        told = f"。约定{count.said}，成果判过之后由程序核，这一条不必再写去向"
        view = [
            f"委托要出图的，每份方案都必须有一张 {self.norm.view.label}图，视图编号固定写 {self.norm.view.id}，text 从“{self.norm.view.text}”写起，后面接着写这张要看清什么。规范不管从哪个角度拍，正面、侧面和站姿，委托或资料定了的才写，没有定的不写死，留给创作者。别的视图只作补充。委托只要文字、不要图的，views 仍写 []，要看图的关系照样写 preview。"] if self.norm else []
        return {
            **_commission(self.commission, seen=True), "material": _numbered(self.text), "entries": ["条目清单：", *lines],
            "requirements": ["要求清单：", *(f"{item.id}（{table.strength(item)}）：{item.text}（原话“{item.quote}”）{told if item.distinct and count.said else ''}{self._placed(item.id)}" for item in requirements)] if requirements else ["要求清单：没有列出要求"],
            "question": [*USAGE.splitlines(), chances(replace(self.commission, goal=count.goal)), *self._frame(), *view]}

    def _placed(self, name: str) -> str:
        """用户把这条要求写成了字段的，它落在哪里照抄给起草的一方。"""
        ask = next((item for item in self.commission.asks or () if item.id == name), None)
        kept = {key: value for key, value in dump(ask).items() if key not in ("id", "quote", "text", "force") and value not in (None, [], ())} if ask else {}
        return f"。用户已写成字段，照它的编号落实：{json.dumps(kept, ensure_ascii=False)}" if kept else ""

    # ---- 发问 ----

    def _ask(self, name: str, wanted: dict, fields: dict, read, images=(), base: dict | None = None):
        """问一次，不过就带着原因再问一次。read 返回（读到的，哪里不对，还能改好的）。

        还能改好的是会被隔离的部分和试排的缺口，也请它改一次，再不改就照样往下走，列给人看。返回（读到的，还是不对的地方）。
        base 是要它改的那一份，写了照旧的栏从这里取。
        """
        first, answer = self._answer(self._task(name, "a1", wanted, fields, images))
        answer = _kept(answer, base)
        value, wrong, better = read(answer) if answer else (None, first, [])
        if not (wrong or better):
            return value, []
        kept, before = value if not wrong else None, answer
        second, answer = self._answer(self._task(name, "a2", {
            **wanted, "again": [AGAIN, *(f"- {line}" for line in (*wrong, *better)),
                                *([KEPT, "上一次的回答：", json.dumps(answer, ensure_ascii=False)] if answer else [])]}, fields, images))
        answer = _kept(answer, before)
        value, wrong, _ = read(answer) if answer else (None, second, [])
        # 第一次本身没有错、只是还能改好的，第二次反而写错了，就用第一次的。
        return (kept, []) if wrong and kept is not None else (value, wrong)

    def _task(self, name: str, slot: str, wanted: dict, fields: dict, images) -> ExecutionTask:
        parts = {**wanted, "returns": [
            "返回一个 JSON 列表，共 1 项，字段如下，每个都要写。每个字段的内容是一段 JSON 文本，照给出的格式写，不加说明：",
            *(line for key, text in fields.items() for line in f"{key}：{text}".splitlines())]}
        made = segments(parts)
        return ExecutionTask(
            schema="execution-task/1", run_id=self.run_id, project=self.harness.project, operator=self.harness.operator, grant_id=self.grant.id,
            use=USE, executor=self.harness.executor.name, task_id=name, version=digest([wanted, fields]), slot=slot, segments=made,
            visible=tuple(dict.fromkeys([*parts, *(image.source for image in images)])), must_carry=tuple(item.text for item in made),
            returns=ReturnContract(1, tuple(fields)), images=tuple(images))

    def _answer(self, task: ExecutionTask) -> tuple[list[str], dict | None]:
        """取回这一步的回答，没有问过才发。登记过的照登记时的正文，换了版本也接得上，不会再发一次。

        说不清有没有收下的不另发，先对账。确认没有结果的，这次命令里不自动再发，再执行一次同一条命令才接着问。
        """
        key, again = f"{task.task_id}/{task.slot}", None
        place = next((item for item in self._ok(self.harness.query(self.run_id))["positions"] if item["position"] == key), None)
        if place:
            last = place["requests"][-1]
            task = parse(ExecutionTask, self._ok(self.harness.query(self.run_id, last["request_id"]))["request"]["task"])
            if last["predecessor"]:
                again = {"predecessor": last["predecessor"], "reason": last["reason"]}
            if last["state"] in ("failed", "partial", "received") and not _settled(last):
                again = {"predecessor": last["request_id"], "reason": "packaging_error" if last["visibility"] == "mismatch" else "user_request"}
        done = self._ok(self.harness.submit(task, again, resend=True))
        last, items = done["request"], done["position"]["items"]
        if _settled(last):
            if items:
                return [], {name: _plain(value) for name, value in items[0]["item"].items()}
            return [item["reason"] for item in (last["result"] or {}).get("incomplete", ())] or ["没有交回约定的一项"], None
        if last["state"] == "abandoned":
            raise Refused("CONFLICT", f"{key} 已由用户放弃，这次适配到此为止。要重新来，请换一个运行 ID")
        what = f"{key}（{last['request_id']}，{last['state']}）{'：' + last['note'] if last['note'] else ''}"
        if last["state"] in ("failed", "received", "partial", "reserved", "not_accepted"):
            raise Waiting(f"{what}没有得到可用的回答。再执行一次同一条命令就接着问")
        if last["state"] in ("sent", "unknown"):
            raise Waiting(f"{what}还说不清执行端有没有做完。再执行一次同一条命令会先对账，不会重复发送")
        raise Waiting(f"{what}须由用户决定：执行 resume --request {last['request_id']} --decide reexecute 接受可能重复扣费后再问一次，或 --decide abandon 放弃")

    @staticmethod
    def _ok(answer: dict) -> dict:
        if answer["status"] != "OK":
            raise Refused(answer["status"], answer["reason"])
        return answer

    # ---- 结果 ----

    def _stopped(self, what: str, wrong, requirements=()) -> dict:
        """两次都不过：把缺口列给人，不写委托和矩阵。"""
        return {
            "status": "GAP", "complete": False, "reasons": [f"{what}，没有写出委托和矩阵。要重新来，请改好委托、资料或调整，换一个运行 ID", *wrong],
            **({"requirements": dump(requirements)} if requirements else {}), "files": {}}

    def _finished(self, made: Table, checked: Checked, inventory: Inventory, usage: dict, got: accept.Intake, unread: list[str]) -> dict:
        commission = checked.commission
        if saved := self.harness.recorded(self.run_id, "confirmed").get("requirements"):
            commission = replace(commission, prepared=replace(commission.prepared, confirmed=parse(Confirmed, saved)))
        # 开放的单品搭配缺省全部列出。带专业声明的照逐条输入判，没有声明的看委托写明了几件核心商品。
        if pcm.outfit(usage["declared"]["inputs"]) if isinstance(self.declared, pcm.Pcm) else "搭配" in self.expert and sum(item.role == "core" for item in self.commission.things) == 1:
            commission = replace(commission, prepared=replace(commission.prepared, browse="all"))
        prepared, uses = commission.prepared, {}
        for item in made.entries:
            uses[PLACE[item.use]] = uses.get(PLACE[item.use], 0) + 1
        open_ = [item for item in usage["doubts"] if item["open"]]
        notices = [
            *([f"这份委托按只出文字处理，不出图，所以{self.expert}的展示规范这次用不上。要图请在委托里写明"] if self.norm and not checked.matrix.views else []),
            *([MEANS] if isinstance(self.declared, pcm.Pcm) else []), *([SHOWN] if isinstance(self.declared, pcm.Pcm) and checked.matrix.views else []),
            *([] if prepared.confirmed else [UNCONFIRMED]),
            *(["要求已列全这一条是演练确认的，不是用户的决定"] if prepared.confirmed and prepared.confirmed.stand_in else []),
            *got.notices, *(f"待重核：{item.id}，{item.text.removesuffix(f'（{STALE}）')}。{STALE}" for item in stale(self.commission)),
            *(f"要求 {item.id}“{item.text}”{untold(item)}" for item in prepared.requirements if item.why),
            *(f"要求 {item.id}“{item.text}”委托没有说清是不是必须，现在写成{'、'.join(up)}，是起草的一方读出来的。不是这个意思，请在委托写明强度"
              for item in prepared.requirements if not item.force and (up := table.raised(item, Fate(item.id, bool(item.fixed), item.required, item.wanted, between=item.between)))),
            *(f"条目 {item.id} 说不清怎么用：{item.why}" for item in made.entries if item.use == "unclear"),
            *(f"主责请定：{item['entry']} 原文“{item['quote']}”，{KINDS[item['kind']]}：{item['text']}。{item['open']}" for item in open_),
            *([told] if (told := table.few(checked)) else []),
            *(f"约定作用 {relation}={effect}：{told['next']}" for (relation, effect), told in table.aimed(checked.plan, commission.wanted).items() if "next" in told),
            *([checked.pinned] if checked.pinned else ()), *(() if checked.pinned and checked.commission.prepared.pinned else checked.late),
            *(f"已隔离：{line}" for line in checked.aside), *checked.vague, *checked.tight, *unread]
        if clashing := [item for item in open_ if item["kind"] == "clash"]:
            # 照着做必有一条做不到，机会和图用掉了也用不上，不能留到派发之后。
            return self._stopped(f"{KINDS['clash']}，还没有消解", [f"“{item['table']}”：{item['text']}。{item['open']}" for item in clashing], prepared.requirements)
        if checked.mixed:
            # 做到了也认不出，会一直报欠交、叫人补做已有的成果。
            return self._stopped("能同时做到的几类约定作用挤在同一项关系上，还没有分开", [
                *checked.mixed, "改法：在委托里写明能不能由同一份做到，换一个运行 ID 再来"], prepared.requirements)
        rest = table.leftover(self.text, inventory)
        result = {
            "status": "GAP" if checked.short else "NEEDS" if checked.needs else "OK", "complete": not (checked.short or checked.needs),
            "commission": self.commission.text, "requirements": table.downward(checked, made), "tasks": table.upward(checked, made, self.commission),
            "entries": uses, "unassigned_lines": len(rest), "notices": notices,
            **({"reasons": list(checked.short)} if checked.short else {}), **({"estimate": checked.estimate} if checked.estimate else {}),
            **({"needs": [{"question_id": item.id, "kind": item.kind, "text": item.text, "answer_by": item.answer_by} for item in checked.needs]} if checked.needs else {}),
            **({"conflicts": [item.reason for item in made.conflicts]} if made.conflicts else {}),
            **({"changes": table.changes(self.before, made, inventory, self.material)} if self.before and "table" in self.before else {}),
            **({"commission_changes": dump(got.changes)} if got.changes else {})}
        return {**result, "files": {
            "intake": dump(got), "usage": usage, "commission": dump(commission), "matrix": dump(checked.matrix), "inventory": {**dump(inventory), "unassigned": rest}}}


def start(harness: Harness, run_id: str, commission, material: dict, grant, expert: str, inventory=None, adjust=(), before=None, admit=None, claims=None) -> None:
    """登记输入。claims 是这版资料的专业声明。同一个运行 ID 只认同样的输入。admit 登记委托里的图片。"""
    asked = parse(Commission, commission)
    if asked.project != harness.project:
        raise Refused("DENIED", "委托不属于当前项目")
    if asked.prepared:
        raise Refused("INVALID_INPUT", "这已经是一份生效委托，请给原来的委托")
    if any(item.id.startswith("req-") for item in asked.fixed):
        raise Refused("INVALID_INPUT", "固定条件的编号不能以 req- 开头，这个前缀留给 prepare 落实的要求")
    text = parse(str, material["text"], "专业资料").replace("\r\n", "\n")
    inputs = {
        "commission": asked, "material": {"name": material["name"], "version": material["version"], "text": text}, "grant": parse(Grant, grant),
        "expert": parse(str, expert, "专家"), "adjust": parse(tuple[Adjustment, ...], adjust, "临时调整"),
        **({"inventory": parse(Inventory, {key: value for key, value in inventory.items() if key != "unassigned"})} if inventory else {}),
        **({"declared": _claims(claims)} if claims else {}),
        **({"before": before} if before else {})}
    harness.open_run(run_id, "standalone", grant, inputs)
    if admit:
        admit(asked.images)


def confirm(harness: Harness, run_id: str, by: str, basis: str, stand_in: bool) -> None:
    """用户或主责看过清单和委托原文，确认要求列全了。还没有列出来的不能先确认。演练的不能盖掉真实的。"""
    if "usage" not in harness.recorded(run_id, "usage"):
        raise Refused("CONFLICT", "要求清单还没有列出来，先不带 --confirm 执行一次，看过清单再确认")
    old = harness.recorded(run_id, "confirmed").get("requirements")
    if old and stand_in and not old["stand_in"]:
        raise Refused("CONFLICT", "已经由用户确认过，不能用演练的代替")
    harness.record(run_id, "confirmed", "requirements", Confirmed(by, parse(str, basis, "确认依据"), stand_in), revise=True)


# ---- 读回答 ----


def _settled(request: dict) -> bool:
    """这一笔的回答能不能采用。不能证明送达了全部文字和图的不用。"""
    return request["state"] in ("received", "partial") and request["visibility"] == "confirmed"


def _kept(answer: dict | None, before: dict | None) -> dict | None:
    """没有改的栏沿用上一次的。上一次没有这一栏的照原样留着，由核对指出来。"""
    return answer and before and {
        name: before[name] if value.strip().strip("“”\"。") == KEEP and name in before else value for name, value in answer.items()} or answer


def _all(steps) -> list:
    """几步都做完再看有没有出错。一步没有结果，别的步骤的回答照样存着。"""
    errors = [error for step in steps if (error := step.exception())]
    if errors:
        others = [error for error in errors if not isinstance(error, Waiting)]
        if others:
            raise others[0]
        raise Waiting("；".join(str(error) for error in errors))
    return [step.result() for step in steps]


def _plain(value) -> str:
    """一个字段的内容。执行端可能分成几段返回，或直接给出结构。"""
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        value = [json.loads(item) for item in value] if value and all(_is_json(item) for item in value) else "".join(value)
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _is_json(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def _loaded(text, name: str, wrong: list[str]):
    body = (text or "").strip()
    if body.startswith("```"):
        body = body.partition("\n")[2].rpartition("```")[0]
    try:
        return _bare(json.loads(body or "[]"))
    except ValueError as error:
        wrong.append(f"{name} 不是能读懂的 JSON：{error}")
        return []


def _bare(value):
    """写成 null 或空文本的，就是没有写。"""
    if isinstance(value, dict):
        return {key: _bare(item) for key, item in value.items() if item is not None and item != ""}
    return [_bare(item) for item in value] if isinstance(value, list) else value


def _one(kind, value, where: str, wrong: list[str]):
    try:
        return parse(kind, value, where)
    except ContractError as error:
        wrong.append(str(error))


def _items(kind, text, name: str, wrong: list[str]) -> tuple:
    """逐项读，一项写错不影响别的，错处一次列全。"""
    found = _loaded(text, name, wrong)
    if not isinstance(found, list):
        wrong.append(f"{name} 应为列表")
        return ()
    made = [_one(kind, item, f"{name}[{n}]", wrong) for n, item in enumerate(found)]
    return tuple(item for item in made if item is not None)


def _table(answer: dict) -> tuple[Table | None, list[str]]:
    """读成使用表。有一项读不懂就先不往下核，免得把没读到的报成漏了。"""
    wrong: list[str] = []
    found = {name: _items(kind, answer.get(name), name, wrong) for name, kind in table.KINDS.items()}
    return (None if wrong else Table(**found)), wrong


def _shown(made: Table) -> list[str]:
    """使用表写成一行一项，供对照。"""
    return [line for name in table.KINDS for line in (f"{name}：", *(json.dumps(dump(item), ensure_ascii=False) for item in getattr(made, name)))]


def _softened(requirements, fates: list[Fate]) -> tuple[list[Fate], list[str]]:
    """局部解读写的去向，比委托说的更硬的不采用，那条要求照原话留着。返回（采用的，没有采用的原因）。"""
    known = {item.id: item for item in requirements}
    hard = {item.id: up for item in fates if (up := table.raised(known[item.id], item))}
    return [item for item in fates if item.id not in hard], [f"要求 {name}“{known[name].text}”{table.strength(known[name])}，不能写成{'、'.join(up)}，照原话留着" for name, up in hard.items()]


def _told(name: str, item: Doubt) -> str:
    return f"{name}　{item.entry}，{KINDS[item.kind]}：{item.text}。原文“{item.quote}”，表里“{item.table}”"


def _numbered(text: str) -> list[str]:
    return ["专业资料：", *(f"{number}|{line}" for number, line in enumerate(text.split("\n"), 1))]


def _commission(commission: Commission, seen: bool) -> dict[str, list[str]]:
    """委托原文。seen 表示随附了图片。用户已经写明的必保任务和约定作用照列，编号不能改。"""
    commission = current(commission)
    if not seen and commission.images:
        named = [f"委托另附图片：{'、'.join(image.source for image in commission.images)}，这一步不看图"]
        parts = given(replace(commission, images=()))
        parts["commission"] += named
    else:
        parts = given(commission)
    kept = [
        *(f"用户已写明的必保任务，搜索方向必须用这个编号：{json.dumps(dump(item), ensure_ascii=False)}" for item in commission.required),
        *(f"用户已写明的约定作用，关系和作用必须用这个编号：{json.dumps(dump(item), ensure_ascii=False)}" for item in commission.wanted)]
    return {**parts, **({"agreed": kept} if kept else {})}
