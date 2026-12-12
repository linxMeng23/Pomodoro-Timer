import unittest

from hello_muse import greet


class GreetTest(unittest.TestCase):
    def test_greet(self) -> None:
        self.assertIn("GitHub", greet())


if __name__ == "__main__":
    unittest.main()
