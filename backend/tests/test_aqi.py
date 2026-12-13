"""Tests of averaging, data availability, boundaries and the government calculator."""

import ast
import hashlib
import math
import random
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from app.aqi import (
    ANCHORS,
    UNITS,
    average_window,
    subindex,
    station_result,
    pollutant_result,
    round_half_up,
)

ISSUE = datetime(2026, 9, 2)
HOUR = timedelta(hours=1)


def history(parameter="pm25", value=30, n=24):
    return [
        dict(
            id=i + 1,
            interval_start_utc=ISSUE - (n - i) * HOUR,
            interval_end_utc=ISSUE - (n - i - 1) * HOUR,
            reconstructed_value=value,
            reconstructed_unit=UNITS[parameter],
            eligible_quality_strict=True,
        )
        for i in range(n)
    ]


def evaluate_formula(formula, cell, value):
    """Small allowlisted AST interpreter. No eval, file access or external formula execution."""
    tree = ast.parse(formula.lstrip("="), mode="eval")
    functions = {
        "IF": lambda c, a, b=False: a if c else b,
        "AND": lambda *a: all(a),
        "ISTEXT": lambda a: isinstance(a, str),
    }

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)):
            return node.value
        if isinstance(node, ast.Name) and node.id == cell:
            return value
        if isinstance(node, ast.BinOp):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = walk(node.left), walk(node.comparators[0])
            op = node.ops[0]
            if isinstance(op, ast.LtE):
                return a <= b
            if isinstance(op, ast.Gt):
                return a > b
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in functions
            and not node.keywords
        ):
            return functions[node.func.id](*(walk(a) for a in node.args))
        raise ValueError("Unsupported reference formula syntax")

    return walk(tree)


class AveragingTests(unittest.TestCase):
    def test_16_of_24_accepted(self):
        rows = history()
        [r.update(eligible_quality_strict=False) for r in rows[:8]]
        result = average_window(rows, ISSUE, 24, 16)
        self.assertEqual(result["valid_hours"], 16)
        self.assertEqual(result["concentration"], 30)

    def test_15_of_24_rejected(self):
        rows = history()
        [r.update(eligible_quality_strict=False) for r in rows[:9]]
        self.assertIsNone(average_window(rows, ISSUE, 24, 16)["concentration"])

    def test_8_of_8_gases(self):
        self.assertEqual(
            pollutant_result("co", history("co", 0.5, 8), ISSUE)["concentration"], 0.5
        )

    def test_7_of_8_gases_rejected(self):
        self.assertIsNone(
            pollutant_result("co", history("co", 0.5, 7), ISSUE)["concentration"]
        )

    def test_missing_not_zero(self):
        rows = history()
        rows[0]["reconstructed_value"] = None
        self.assertEqual(average_window(rows, ISSUE, 24, 16)["concentration"], 30)

    def test_actual_zero_is_valid(self):
        r = pollutant_result("pm25", history(value=0), ISSUE)
        self.assertEqual(r["valid_hours"], 24)
        self.assertEqual(r["display_index"], 0)

    def test_future_not_read(self):
        rows = history()
        before = average_window(rows, ISSUE, 24, 16)
        rows.append(
            dict(
                id=99,
                interval_start_utc=ISSUE,
                interval_end_utc=ISSUE + HOUR,
                reconstructed_value=9000,
                reconstructed_unit="ug/m3",
                eligible_quality_strict=True,
            )
        )
        self.assertEqual(average_window(rows, ISSUE, 24, 16), before)

    def test_left_boundary_excluded(self):
        rows = history(n=25)
        rows[0]["reconstructed_value"] = 9000
        self.assertEqual(average_window(rows, ISSUE, 24, 16)["concentration"], 30)

    def test_earlier_issue_unchanged_by_later_data(self):
        rows = history()
        a = pollutant_result("pm25", rows[:16], rows[15]["interval_end_utc"])
        b = pollutant_result("pm25", rows, rows[15]["interval_end_utc"])
        self.assertEqual(a, b)

    def test_duplicate_hour_rejected(self):
        rows = history()
        rows.append(rows[0])
        with self.assertRaises(ValueError):
            average_window(rows, ISSUE, 24, 16)

    def test_partial_hour_is_excluded(self):
        rows = history()
        rows[0].update(reconstructed_value=9000, eligible_quality_strict=False)
        self.assertEqual(average_window(rows, ISSUE, 24, 16)["concentration"], 30)

    def test_mean_then_index_not_reverse(self):
        rows = history()
        [r.update(reconstructed_value=90) for r in rows[12:]]
        r = pollutant_result("pm25", rows, ISSUE)
        self.assertEqual(r["concentration"], 60)
        self.assertEqual(r["display_index"], 100)

    def test_missing_latest_has_age(self):
        rows = history()
        rows[-1]["eligible_quality_strict"] = False
        r = average_window(rows, ISSUE, 24, 16)
        self.assertEqual(r["reading_age_hours"], 1)
        self.assertIn("latest_hour_unavailable", r["flags"])

    def test_wrong_units_rejected(self):
        rows = history("co", 0.5)
        rows[0]["reconstructed_unit"] = "ppb"
        with self.assertRaises(ValueError):
            pollutant_result("co", rows, ISSUE)


class IndexTests(unittest.TestCase):
    def test_decimal_gap_regression(self):
        self.assertEqual(
            [subindex("pm25", v, "ug/m3")["display_index"] for v in (30, 30.5, 31)],
            [50, 51, 52],
        )

    def test_midpoint_example(self):
        self.assertEqual(subindex("pm25", 45, "ug/m3")["display_index"], 75)

    def test_all_upper_anchors(self):
        for p, bounds in ANCHORS.items():
            for c, i in zip(bounds, (50, 100, 200, 300, 400)):
                self.assertEqual(subindex(p, c, UNITS[p])["display_index"], i)

    def test_severe_at_380_and_510(self):
        self.assertEqual(subindex("pm25", 380, "ug/m3")["display_index"], 500)
        self.assertEqual(subindex("pm10", 510, "ug/m3")["display_index"], 500)

    def test_uncapped_preserved(self):
        r = subindex("pm25", 600, "ug/m3")
        self.assertGreater(r["uncapped_index"], 500)
        self.assertEqual(r["display_index"], 500)

    def test_negative_nan_missing(self):
        for v in (-1, float("nan"), float("inf"), None):
            self.assertIsNone(subindex("pm25", v, "ug/m3")["display_index"])

    def test_half_up(self):
        self.assertEqual(round_half_up(50.5), 51)

    def test_monotonic_dense_decimals(self):
        for p, bounds in ANCHORS.items():
            previous = -1
            for i in range(4001):
                c = (bounds[-1] if p == "o3" else bounds[-1] * 3) * i / 4000
                current = subindex(p, c, UNITS[p])["display_index"]
                self.assertGreaterEqual(current, previous)
                previous = current

    def test_no_nox_are_not_aqi(self):
        for p in ("no", "nox"):
            with self.assertRaises(ValueError):
                subindex(p, 10, "ug/m3")

    def test_high_ozone_not_8h_extrapolated(self):
        self.assertEqual(
            subindex("o3", 209, "ug/m3")["status"], "ozone_1h_method_review_required"
        )

    def test_three_and_pm_gate(self):
        ps = [
            pollutant_result(p, history(p, 10), ISSUE) for p in ("pm25", "so2", "no2")
        ]
        self.assertEqual(station_result(ps, ISSUE)["status"], "calculated")
        self.assertEqual(station_result(ps[:2], ISSUE)["status"], "insufficient_data")

    def test_no_pm_gate(self):
        ps = [pollutant_result(p, history(p, 0.5), ISSUE) for p in ("co", "so2", "no2")]
        self.assertIsNone(station_result(ps, ISSUE)["aqi"])

    def test_zero_counts_and_maximum(self):
        ps = [pollutant_result(p, history(p, 0), ISSUE) for p in ("pm25", "so2", "no2")]
        self.assertEqual(station_result(ps, ISSUE)["aqi"], 0)
        ps[1] = pollutant_result("so2", history("so2", 380), ISSUE)
        self.assertEqual(station_result(ps, ISSUE)["aqi"], 200)

    def test_high_ozone_cannot_be_silently_ignored(self):
        ps = [
            pollutant_result(p, history(p, 10), ISSUE) for p in ("pm25", "so2", "no2")
        ]
        ps.append(pollutant_result("o3", history("o3", 209), ISSUE))
        self.assertEqual(station_result(ps, ISSUE)["status"], "method_review_required")

    def test_duplicate_pollutant_rejected(self):
        p = pollutant_result("pm25", history(), ISSUE)
        with self.assertRaises(ValueError):
            station_result([p, p], ISSUE)


class GovernmentCalculatorTests(unittest.TestCase):
    def test_verified_formula_parity(self):
        path = (
            Path(__file__).resolve().parents[2]
            / "data/download/methods/AQI-Calculator.xlsx"
        )
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(),
            "57af7da1cde181197c4657194c05a845dc07bd5fcd4d1aa017c2abce45d51146",
        )
        ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with ZipFile(path) as z:
            root = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        formulas = {
            c.get("r"): "=" + c.find("m:f", ns).text
            for c in root.findall(".//m:c", ns)
            if c.find("m:f", ns) is not None
        }
        mapping = {
            "pm10": ("D8", "C8"),
            "pm25": ("D10", "C10"),
            "so2": ("D12", "C12"),
            "no2": ("D14", "C14"),
            "co": ("D16", "C16"),
            "o3": ("D18", "C18"),
            "nh3": ("D20", "C20"),
        }
        randomizer = random.Random(42)
        for p, (formula, cell) in mapping.items():
            top = 208 if p == "o3" else ANCHORS[p][-1] * 3
            for value in [
                0,
                *ANCHORS[p],
                *[randomizer.uniform(0, top) for _ in range(100)],
            ]:
                with self.subTest(parameter=p, concentration=value):
                    expected = evaluate_formula(formulas[formula], cell, value)
                    self.assertAlmostEqual(
                        subindex(p, value, UNITS[p])["uncapped_index"],
                        expected,
                        places=10,
                    )

    def test_reference_parser_rejects_code(self):
        with self.assertRaises(ValueError):
            evaluate_formula("__import__('os').getcwd()", "C8", 1)


if __name__ == "__main__":
    unittest.main()
