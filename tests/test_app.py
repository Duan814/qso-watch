import os
from pathlib import Path
import struct
import unittest

os.environ.setdefault('QSO_WATCH_DATA_DIR', str(Path(__file__).resolve().parent.parent / 'build' / 'test-data'))
import wsjt_award_watch as app
from callsign_view import country_code, qrz_flag_code, distance_miles, station_coordinates, find_contacts
from cq_zone_map import ZoneTracker

class ApplicationTests(unittest.TestCase):
    def test_flag_uses_operating_dxcc_not_mailing_code(self):
        self.assertEqual(qrz_flag_code({'country': 'Belize', 'dxcc': '66', 'ccode': '32'}), 'BZ')
        self.assertEqual(qrz_flag_code({'country': 'United States', 'dxcc': '66', 'ccode': '291'}), 'BZ')
        self.assertEqual(qrz_flag_code({'country': 'Belize', 'ccode': '32'}), 'BZ')
        self.assertEqual(country_code('United States', '66'), 'BZ')
        self.assertEqual(country_code('United States', 'not-a-number'), 'US')

    def test_status_message_and_cleared_contact(self):
        def field(value):
            data = value.encode('utf8')
            return struct.pack('>I', len(data)) + data
        head = struct.pack('>III', app.MAGIC, 3, app.STATUS) + field('test') + struct.pack('>Q', 14074000)
        self.assertEqual(app.parse_status(head + field('FT8') + field('K1ABC')), (14074000, 'K1ABC'))
        self.assertEqual(app.parse_status(head + field('FT8') + field('')), (14074000, ''))
        self.assertEqual(app.parse_status(head), (14074000, None))

    def test_current_and_deleted_dxcc_entities(self):
        current = app.load_current_dxcc_entities(app.DXCC_CONTINENTS_PATH)
        all_entities = app.load_current_dxcc_entities(app.DXCC_CONTINENTS_PATH, include_deleted=True)
        self.assertEqual(len(current), 340)
        self.assertGreater(len(all_entities), len(current))
        self.assertIn('291', current)

    def test_home_grid_and_distance(self):
        origin = station_coordinates([], 'FN31')
        self.assertIsNotNone(origin)
        self.assertAlmostEqual(distance_miles((0, 0), '0', '1'), 69.09, delta=0.2)
        self.assertIsNone(distance_miles(origin, '', ''))

    def test_log_update_changes_missing_zones(self):
        path = Path(os.environ['QSO_WATCH_DATA_DIR']) / 'test-log.adi'
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_text('<EOH><CALL:5>K1ABC<QSO_DATE:8>20261219<TIME_ON:4>1200<BAND:3>20M<MODE:3>FT8<CQZ:2>17<EOR>', encoding='utf8')
            tracker = ZoneTracker(lambda: path)
            tracker.paths = lambda: [path]
            self.assertNotIn(17, tracker.snapshot()['missing'])
            self.assertIn(18, tracker.snapshot()['missing'])
            path.write_text('<EOH><CALL:5>K1ABC<QSO_DATE:8>20261219<TIME_ON:4>1200<BAND:3>20M<MODE:3>FT8<CQZ:2>17<EOR><CALL:5>K2XYZ<CQZ:2>18<EOR>', encoding='utf8')
            self.assertNotIn(18, tracker.snapshot()['missing'])
            self.assertEqual(len(find_contacts('K1ABC', [path, path])[0]), 1)
        finally:
            path.unlink(missing_ok=True)

if __name__ == '__main__':
    unittest.main()
