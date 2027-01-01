import unittest

from trial import add


class Add(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add.add(2, 3), 5)
