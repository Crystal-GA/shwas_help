"""Validate the official hourly AQI matrix parser and comparison arithmetic."""

import calendar
import sys
import unittest
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))
from compare_official_aqi import parse_matrix, read_official, summarize


def matrix():
    header = {"A": "Date", **{chr(66 + h): f"{h:02}:00" for h in range(24)}}
    return [header] + [
        {"A": str(d), **{chr(66 + h): "38" for h in range(24)}} for d in range(1, 31)
    ]


class OfficialAQITests(unittest.TestCase):
    def test_ist_midnight_previous_utc_day(self):
        data = parse_matrix(matrix(), 2026, 9)
        self.assertEqual(data[datetime(2026, 8, 31, 18, 30)], 38)
        self.assertEqual(len(data), 720)

    def test_missing_is_not_zero(self):
        rows = matrix()
        rows[1]["B"] = ""
        rows[1]["C"] = "0"
        data = parse_matrix(rows, 2026, 9)
        self.assertIsNone(data[datetime(2026, 8, 31, 18, 30)])
        self.assertEqual(data[datetime(2026, 8, 31, 19, 30)], 0)

    def test_duplicate_hour_header_rejected(self):
        rows = matrix()
        rows[0]["C"] = "00:00"
        with self.assertRaises(ValueError):
            parse_matrix(rows, 2026, 9)

    def test_duplicate_day_rejected(self):
        rows = matrix()
        rows[-1]["A"] = "29"
        with self.assertRaises(ValueError):
            parse_matrix(rows, 2026, 9)

    def test_missing_calendar_day_rejected(self):
        with self.assertRaises(ValueError):
            parse_matrix(matrix()[:-1], 2026, 9)

    def test_invalid_index_rejected(self):
        for value in ("-1", "501", "38.5", "nan"):
            rows = matrix()
            rows[1]["B"] = value
            with self.assertRaises(ValueError):
                parse_matrix(rows, 2026, 9)

    def test_comparison_metrics(self):
        result = summarize(
            [
                {"calculated_aqi": 10, "official_aqi": 11},
                {"calculated_aqi": 12, "official_aqi": 11},
            ]
        )
        self.assertEqual(result["mae"], 1)
        self.assertEqual(result["rmse"], 1)
        self.assertEqual(result["mean_signed_error"], 0)
        self.assertEqual(result["within_one_point"], 2)

    def test_supplied_monthly_workbook(self):
        path = next(
            (
                BACKEND.parent
                / "data/download/cpcb/Mumbai/Bandra Kurla Complex, Mumbai - MPCB/aqi"
            ).glob("AQI_Data_*_September_2026_Hourly.xlsx")
        )
        data = read_official(path)
        self.assertEqual(len(data), 720)
        self.assertEqual(sum(v is not None for v in data.values()), 647)


if __name__ == "__main__":
    unittest.main()
