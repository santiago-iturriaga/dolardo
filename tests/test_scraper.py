import unittest

from app.scraper import parse_number, parse_rates

HTML = """
<table>
  <tr><td></td><td></td><td>Compra</td><td></td><td>Venta</td></tr>
  <tr>
    <td><p class="moneda">Dólar</p></td><td></td>
    <td>39,95000</td><td></td><td>42,35000</td>
  </tr>
  <tr>
    <td><p class="moneda">Peso Argentino</p></td><td></td>
    <td>0,02000</td><td></td><td>0,20000</td>
  </tr>
</table>
"""


class ScraperTest(unittest.TestCase):
    def test_parse_number(self):
        self.assertEqual(parse_number("39,95000"), 39.95)
        self.assertEqual(parse_number("2.117,50000"), 2117.5)

    def test_parse_rates(self):
        rates = parse_rates(HTML)
        self.assertEqual(len(rates), 2)
        self.assertEqual(rates[0]["currency"], "Dólar")
        self.assertEqual(rates[0]["buy"], 39.95)
        self.assertEqual(rates[0]["sell"], 42.35)
        self.assertEqual(rates[1]["currency"], "Peso Argentino")


if __name__ == "__main__":
    unittest.main()
