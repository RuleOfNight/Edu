import unittest
from backend.chat_host.pricing import add_price, finish_price


class Prices(unittest.TestCase):
    def test_per_request(self):
        t = {}
        add_price(t, 'gpt-6-luna', 272000, 1000, 1000)
        add_price(t, 'gpt-6-luna', 273000, 1000)
        finish_price(t)
        self.assertAlmostEqual(t['cost_vnd'], (27.1 + .01 + .5 + 54.6 + .75) * .02608 * 1000)

    def test_cache(self):
        t = {}
        add_price(t, 'claude-haiku-5-5', 100000, 1000, 97000, 2000, 1000)
        finish_price(t)
        self.assertAlmostEqual(t['cost_vnd'], (100 + 970 + 125 + 200 + 500) * .02608)
