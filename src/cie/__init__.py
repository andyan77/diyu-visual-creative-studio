"""CIE：创意搜索引擎。纯计算，不访问模型、文件或宿主，相同输入得到相同结果。

plan 规划任务，inherit 给出接续的起点，observe 认出实际作用，compare 比较候选，advance 更新搜索状态并建议下一步，
reassign 判断留下的机会要不要换任务，recur 找出成果里反复出现的地方并核它的来源，sorted_by_mechanism 把几份成果按靠什么起作用归类，deliver 组织清单，Novel 核各份在已列关系之外的新关系是不是同一处，merging 核对一组合并还是不是请用户确认的那一组，
needed 列出看清一项任务的结果要哪些视图，looked 列出看图判断用得到的全部视图，brief 列出一项任务要求做什么，left 列出同一关系里留给创作者定的变量。
holding 把一项锁定写成任务要守的要求，meaning 给出一类作用在一份矩阵里的含义，供核对锁定是否还是原来的意思。
unchanged 列出换了版的矩阵里要求没有变的任务，供核对以前做好的还算不算。
touched 列出一项任务会改动哪几项锁定，规划时的拒绝和给用户的提示都取它。
usable 给出去掉已隔离部分的矩阵，供展示和表达用。wished 按状态数估算要几次机会。
isolated 列出隔离了哪些部分、为什么，owing 数约定的各类作用现在交得出几个，fillable 列出补哪几类能多交一份，gain 算假设再有几份能多交几份，satisfies 核对一项任务算不算某条要求要的那一项，met 核对各项必保任务是不是都有了。
allot 给出每一项约定各由哪几份抵，expected 照同一种分法估计计划里的任务都做到时抵得上几项，largest 给出一批里最多有几份彼此不同，together 给出能不能由同一组把各项都凑够，unlike 列出哪几份确证不同。
"""

from importlib import import_module

VERSION = "1.3.0"
# 一起验过的版本，差一点也不收。
NEEDS = {"contracts": "1.3.0"}
for _name, _version in NEEDS.items():
    if (_found := import_module(_name).VERSION) != _version:
        raise ImportError(f"cie {VERSION} 只和 {_name} {_version} 一起验过，现在装的是 {_found}。请换成同一份交付里的包")

from cie.allot import Need, allot, largest, together
from cie.course import STAGE
from cie.delivery import deliver, merging
from cie.feedback import reassign
from cie.matrix import usable
from cie.novel import Novel
from cie.observing import compare, observe, unlike
from cie.planning import RULES, brief, holding, inherit, isolated, left, looked, meaning, met, needed, plan, serving, touched, unchanged, wished
from cie.recurring import recur, sorted_by_mechanism
from cie.state import Offer, advance, expected, fillable, gain, owing, worth
from cie.tasks import satisfies

__all__ = ["Offer", "RULES", "STAGE", "VERSION", "Need", "Novel", "advance", "allot", "brief", "compare", "deliver", "expected", "fillable", "gain", "holding", "inherit", "isolated", "left", "largest", "looked", "meaning", "merging", "met", "needed", "observe", "owing", "plan", "reassign", "recur", "satisfies", "serving", "sorted_by_mechanism", "together", "touched", "unchanged", "unlike", "usable", "wished", "worth"]
