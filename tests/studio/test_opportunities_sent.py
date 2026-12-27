"""留下的机会的组合：已经派发的。规则和核对见 opportunities.py。"""

import unittest

from opportunities import Combination


class SentTest(Combination):
    states = ("送出中", "已返回", "换后送出中", "换后已返回")

    def test_every_combination(self):
        self.walk()


if __name__ == "__main__":
    unittest.main()
