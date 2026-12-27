import unittest

from interrupted import InterruptedCase


class InterruptedTest(InterruptedCase):
    turn = 2

    def test_broken_at_every_write_it_still_does_each_thing_once(self):
        self.walk()


if __name__ == "__main__":
    unittest.main()
