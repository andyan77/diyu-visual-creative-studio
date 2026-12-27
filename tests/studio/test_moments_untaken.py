"""替代任务交出去过、执行端从未收下：和派发前一样，依据不再成立就不发它。"""

import unittest

from moments import Moments


class MomentTest(Moments):
    moments = {"没被收下": "换后没收下"}

    def test_every_change(self):
        self.walk_moments()


if __name__ == "__main__":
    unittest.main()
