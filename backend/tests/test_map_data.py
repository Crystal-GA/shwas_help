"""Map geography and compact prediction receipts preserve their source lineage."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.expanded import TRAIN_END
from app.expanded_service import ExpandedService
from app.services.map_data import boundary_features, contains, representative


class MapDataTests(unittest.TestCase):
    def test_all_ward_queries_are_inside_their_own_mumbai_polygon(self):
        backend = Path(__file__).resolve().parents[1]
        features = boundary_features(backend)
        self.assertEqual(len(features), 24)
        for feature in features:
            lat, lon = representative(feature)
            self.assertTrue(contains(feature, lon, lat), feature['properties']['name'])

    def test_receipt_references_immutable_rows_without_copying_raw_documents(self):
        service = ExpandedService('.')
        service.model_sha = 'model-checksum'
        data = SimpleNamespace(
            captured_at=TRAIN_END, origin=TRAIN_END,
            source_rows=[{'id': 7, 'content_sha256': 'row-checksum', 'details_text': 'large upstream payload'}],
            weather_runs={4: {'raw_payload': 'large weather document'}},
            weather={(4, 1, TRAIN_END): {'temperature_2m': 25}}, sha='ordered-input-checksum',
        )
        db = MagicMock()
        cursor = db.__enter__.return_value.cursor.return_value.__enter__.return_value
        with patch('app.database.connection.connect', return_value=db):
            service.persist('station','1',{'issued_at_utc':TRAIN_END},data)
        receipt = json.loads(cursor.execute.call_args_list[0].args[1][2])
        self.assertEqual(receipt['selected_row_ids'], [7])
        self.assertEqual(receipt['weather_run_ids'], [4])
        self.assertEqual(receipt['input_sha256'], data.sha)
        self.assertNotIn('large upstream payload', json.dumps(receipt))
        self.assertEqual(cursor.execute.call_args_list[1].args[1][1], data.expanded_receipt_sha)


if __name__ == '__main__':
    unittest.main()
