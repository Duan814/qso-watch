"""Offline checks for packaged assets and basic functionality."""
from pathlib import Path
from qso_paths import RESOURCE_DIR, DATA_DIR
from cq_zone_map import ZoneTracker
from callsign_view import distance_miles, country_code


def run():
    assert DATA_DIR.is_dir()
    assert len(ZoneTracker(lambda: DATA_DIR / 'absent.adi').polygons) == 40
    assert (RESOURCE_DIR / 'cq-map-land.geojson').is_file()
    assert (RESOURCE_DIR / 'waw-icon.png').is_file()
    assert (RESOURCE_DIR / 'docs' / 'USER-GUIDE.md').is_file()
    assert (RESOURCE_DIR / 'docs' / 'RELEASE-NOTES.md').is_file()
    assert country_code('United States', '291') == 'US'
    assert abs(distance_miles((0, 0), '0', '1') - 69.09) < 0.5
