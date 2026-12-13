"""Check Mumbai identity checks and duplicate-safe archive import behavior."""

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))
from import_mumbai import identity, import_rows, UNITS
from helpers.serialization import digest


class MumbaiImportTests(unittest.TestCase):
    def test_wrong_agency_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "Bandra Kurla Complex, Mumbai - IITM"
            (folder / "aqi").mkdir(parents=True)
            (
                folder
                / "aqi/AQI_Data_Station_Level_Site_5392_Bandra_Kurla_Complex_Mumbai_MPCB_September_2026_Hourly.xlsx"
            ).touch()
            with self.assertRaises(ValueError):
                identity(folder)

    def test_exact_site_and_agency(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "Bandra Kurla Complex, Mumbai - IITM"
            (folder / "aqi").mkdir(parents=True)
            (
                folder
                / "aqi/AQI_Data_Station_Level_Site_5392_Bandra_Kurla_Complex_Mumbai_IITM_September_2026_Hourly.xlsx"
            ).touch()
            mapping, paths = identity(folder)
            self.assertEqual(mapping, {5392: "Bandra_Kurla_Complex_Mumbai_IITM"})
            self.assertEqual(len(paths), 1)

    def row(self, value=None):
        return {
            "document_id": 1,
            "station_id": 2,
            "provider_column": "PM2.5",
            "interval_start_utc": datetime(2026, 9, 1),
            "reported_value": value,
        }

    def test_missing_stays_null(self):
        cursor = Mock()
        cursor.fetchall.return_value = []
        self.assertEqual(import_rows(cursor, [self.row()])["inserted"], 1)
        self.assertIsNone(cursor.executemany.call_args.args[1][0][-2])

    def test_duplicate_safe_rerun(self):
        row = self.row(12.3)
        checksum = digest(
            {k: str(v) if isinstance(v, datetime) else v for k, v in row.items()}
        )
        cursor = Mock()
        cursor.fetchall.return_value = [{**row, "content_sha256": checksum}]
        self.assertEqual(import_rows(cursor, [row]), {"inserted": 0, "unchanged": 1})
        cursor.executemany.assert_not_called()

    def test_changed_immutable_value_rejected(self):
        cursor = Mock()
        cursor.fetchall.return_value = [{**self.row(), "content_sha256": "different"}]
        with self.assertRaises(ValueError):
            import_rows(cursor, [self.row(99)])

    def test_no_invented_weather_or_nox_units(self):
        for parameter in ("WS", "WD", "BP", "AT", "NOX"):
            self.assertNotIn(parameter, UNITS)
        self.assertEqual(UNITS["CO"], "mg/m3")


if __name__ == "__main__":
    unittest.main()
