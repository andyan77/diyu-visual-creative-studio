"""请求登记之前的两个时点：替换登记前，替换登记后。"""

import unittest

from moments import Moments


class MomentTest(Moments):
    moments = {"登记前": "未发", "登记后派发前": "已换未发"}

    def test_every_change(self):
        self.walk_moments()


if __name__ == "__main__":
    unittest.main()
