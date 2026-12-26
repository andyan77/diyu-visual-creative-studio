"""CIE：创意搜索引擎。纯计算，不访问模型、文件或宿主，相同输入得到相同结果。

I1 提供 plan。observe、compare、advance、deliver 随后续增量接入。
"""

from cie.planning import plan

VERSION = "0.1.0"

__all__ = ["VERSION", "plan"]
