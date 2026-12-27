"""留下的机会的组合：交出去过、执行端从未收下的。规则和核对见 opportunities.py。"""

import unittest

from opportunities import Combination


class UntakenTest(Combination):
    states = ("没收下", "换后没收下")

    def test_every_combination(self):
        self.walk()


if __name__ == "__main__":
    unittest.main()
