"""CIE：创意搜索引擎。纯计算，不访问模型、文件或宿主，相同输入得到相同结果。

plan 规划任务，observe 认出实际作用，compare 比较候选，advance 更新搜索状态并建议下一步，deliver 组织清单。
"""

from cie.delivery import deliver
from cie.observing import compare, observe
from cie.planning import plan
from cie.state import advance

VERSION = "0.2.0"

__all__ = ["VERSION", "advance", "compare", "deliver", "observe", "plan"]
