"""请求登记之后：做过什么就是什么。"""

import unittest

from moments import Moments


class MomentTest(Moments):
    moments = {"派发后": "换后已返回"}

    def test_every_change(self):
        self.walk_moments()


if __name__ == "__main__":
    unittest.main()
