import io
import os
import tempfile
import unittest
from datetime import datetime

from openpyxl import Workbook

from app.macro import (
    MacroCache,
    parse_bcu_csv,
    parse_bcu_monitor,
    parse_es_number,
    parse_ine_xlsx,
)


class MacroParsingTest(unittest.TestCase):
    def test_parse_es_number(self):
        self.assertEqual(parse_es_number("41,15"), 41.15)
        self.assertEqual(parse_es_number("\u22120,03"), -0.03)
        self.assertIsNone(parse_es_number(""))
        self.assertIsNone(parse_es_number("—"))

    def test_parse_bcu_csv(self):
        text = (
            "fecha,infla_mes_median,infla_t_median,infla_12m_median,infla_24m_median\n"
            "2026-11-01,0.29,5.07,4.645,4.565\n"
            "2026-12-01,-0.03,5.10,4.56,4.54\n"
        )
        points = parse_bcu_csv(text)
        self.assertEqual(len(points), 2)
        self.assertEqual(points[-1]["date"], "2026-12-01")
        self.assertEqual(points[-1]["month"], -0.03)
        self.assertEqual(points[-1]["current_year"], 5.10)
        self.assertEqual(points[-1]["next_12m"], 4.56)
        self.assertEqual(points[-1]["next_24m"], 4.54)

    def test_parse_ine_xlsx(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Índice de Precios del Consumo"])
        sheet.append([])
        sheet.append(["Mes y año", "Índice", "Mensual", "Acum. año", "Acum.12 meses"])
        sheet.append([datetime(2026, 10, 1), 119.83012735, 0.58658986, 4.82399382, 4.87351103])
        sheet.append([datetime(2026, 11, 1), 120.18978447, 0.30013914, 5.13861165, 5.04031897])
        buffer = io.BytesIO()
        workbook.save(buffer)
        points = parse_ine_xlsx(buffer.getvalue())
        self.assertEqual(len(points), 2)
        self.assertEqual(points[-1]["date"], "2026-11-01")
        self.assertEqual(points[-1]["monthly"], 0.3001)
        self.assertEqual(points[-1]["annual_12m"], 5.0403)

    def test_parse_bcu_monitor(self):
        html = """
        <html><body>
        <table>
          <tr><td class="gt_title">EXPECTATIVAS DE INFLACIÓN</td></tr>
          <tr><td class="gt_subtitle">Diciembre de 2026</td></tr>
          <tr>
            <th></th>
            <th>Diciembre 2026 (este mes)</th>
            <th>Enero – Diciembre 2026 (año calendario)</th>
          </tr>
          <tr><th>Mediana</th><td>−0,03</td><td>5,10</td></tr>
          <tr><th>Promedio simple</th><td>−0,03</td><td>5,08</td></tr>
          <tr><th>Desvío estándar</th><td>0,21</td><td>0,19</td></tr>
          <tr><th>Mínimo</th><td>−0,84</td><td>4,42</td></tr>
          <tr><th>Máximo</th><td>0,28</td><td>5,36</td></tr>
          <tr><th>Cantidad de respuestas</th><td>25</td><td>25</td></tr>
        </table>
        <table>
          <tr><td class="gt_title">EXPECTATIVAS ECONÓMICAS</td></tr>
          <tr><td class="gt_subtitle">Diciembre de 2026</td></tr>
          <tr><th></th><th>Mediana</th><th>Promedio simple</th><th>Desvío estándar</th><th>Mínimo</th><th>Máximo</th><th>Cantidad de respuestas</th></tr>
          <tr><th class="gt_group_heading">Tipo de cambio nominal</th></tr>
          <tr><th>Diciembre 2026 (este mes)</th><td>41,15</td><td>41,10</td><td>0,29</td><td>40,20</td><td>41,70</td><td>23</td></tr>
          <tr><th class="gt_group_heading">Empleo</th></tr>
          <tr><th>Enero – Diciembre 2026 (año calendario)</th><td>59,70</td><td>59,63</td><td>0,22</td><td>59,00</td><td>60,00</td><td>14</td></tr>
        </table>
        </body></html>
        """
        parsed = parse_bcu_monitor(html)
        self.assertEqual(parsed["survey_label"], "Diciembre de 2026")
        self.assertEqual(len(parsed["inflation_horizons"]), 2)
        self.assertEqual(parsed["inflation_horizons"][1]["median"], 5.10)
        self.assertEqual(parsed["inflation_horizons"][1]["responses"], 25)
        self.assertEqual(len(parsed["exchange_horizons"]), 1)
        self.assertEqual(parsed["exchange_horizons"][0]["median"], 41.15)
        self.assertEqual(parsed["exchange_horizons"][0]["responses"], 23)


class MacroCacheTest(unittest.TestCase):
    def test_update_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "macro.json")
            cache = MacroCache(path)
            cache.update("ufex", {"contracts": []})
            loaded = MacroCache(path)
            self.assertTrue(loaded.load())
            snapshot = loaded.snapshot()
            self.assertIn("ufex", snapshot)
            self.assertEqual(snapshot["ufex"]["data"], {"contracts": []})
            self.assertIsInstance(snapshot["ufex"]["fetched_at"], int)


if __name__ == "__main__":
    unittest.main()
