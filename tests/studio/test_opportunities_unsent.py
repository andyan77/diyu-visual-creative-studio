"""留下的机会的组合：还没有派发的，和派发后失败的。规则和核对见 opportunities.py。"""

import unittest

from opportunities import Combination


class UnsentTest(Combination):
    states = ("未发", "已换未发", "失败")

    def test_every_combination(self):
        self.walk()


if __name__ == "__main__":
    unittest.main()
