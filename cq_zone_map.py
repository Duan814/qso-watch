"""Local, read-only CQ zone tracking for WSJT Award Watch."""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from qso_paths import DATA_DIR, RESOURCE_DIR

HERE = RESOURCE_DIR
FIELD = re.compile(r'<([A-Za-z0-9_]+):(\d+)(?::[^>]*)?>', re.I)
GRID = re.compile(r'^[A-R]{2}[0-9]{2}(?:[A-X]{2})?$', re.I)


def read_records(path):
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except (OSError, ValueError):
        return []
    text = re.split(r'<eoh\s*>', text, maxsplit=1, flags=re.I)[-1]
    records = []
    for raw in re.split(r'<eor\s*>', text, flags=re.I)[:-1]:
        fields = {m.group(1).upper(): raw[m.end():m.end()+int(m.group(2))].strip()
                  for m in FIELD.finditer(raw)}
        if fields.get('CALL'):
            records.append(fields)
    return records


def grid_points(grid):
    grid = grid.upper().strip()
    if not GRID.fullmatch(grid):
        return []
    lon = (ord(grid[0])-65)*20 - 180 + int(grid[2])*2
    lat = (ord(grid[1])-65)*10 - 90 + int(grid[3])
    width, height = 2.0, 1.0
    if len(grid) == 6:
        width, height = 2/24, 1/24
        lon += (ord(grid[4])-65)*width
        lat += (ord(grid[5])-65)*height
    # Use inset corners and center; ambiguous grids are left unassigned.
    e = 0.000001
    return [(lon+width*x, lat+height*y) for x,y in
            ((e,e),(e,1-e),(1-e,e),(1-e,1-e),(.5,.5))]


def point_in_ring(x, y, ring):
    inside = False
    x0, y0 = ring[-1][:2]
    for pt in ring:
        x1, y1 = pt[:2]
        if (y1 > y) != (y0 > y) and x < (x0-x1)*(y-y1)/(y0-y1)+x1:
            inside = not inside
        x0, y0 = x1, y1
    return inside


class ZoneTracker:
    def __init__(self, configured_path):
        self.configured_path = configured_path
        self.lock = threading.Lock()
        self.signature = None
        self.result = None
        self.grid_cache = {}
        data = json.loads((HERE / 'cqzones.geojson').read_text(encoding='utf-8'))
        self.polygons = []
        for feature in data['features']:
            rings = feature['geometry']['coordinates']
            outer = rings[0]
            xs, ys = zip(*(p[:2] for p in outer))
            self.polygons.append((int(feature['properties']['cq_zone_number']), rings,
                                  (min(xs), min(ys), max(xs), max(ys))))

    def grid_zone(self, grid):
        grid = grid.upper().strip()
        if grid in self.grid_cache:
            return self.grid_cache[grid]
        points = grid_points(grid)
        matches = []
        if points:
            for number, rings, (xmin,ymin,xmax,ymax) in self.polygons:
                if all(xmin <= x <= xmax and ymin <= y <= ymax and
                       point_in_ring(x, y, rings[0]) and
                       not any(point_in_ring(x, y, hole) for hole in rings[1:])
                       for x,y in points):
                    matches.append(number)
        answer = matches[0] if len(matches) == 1 else None
        self.grid_cache[grid] = answer
        return answer

    def paths(self):
        paths = [Path(self.configured_path()), DATA_DIR / 'qrz-logbook-sync.adi', DATA_DIR / 'lotw-confirmed.adi']
        local = os.environ.get('LOCALAPPDATA')
        if local:
            paths.append(Path(local) / 'WSJT-X' / 'wsjtx_log.adi')
        return list(dict.fromkeys(p.resolve() for p in paths))

    def snapshot(self):
        with self.lock:
            paths = self.paths()
            signature = []
            for path in paths:
                try:
                    st = path.stat()
                    signature.append((str(path), st.st_mtime_ns, st.st_size))
                except OSError:
                    signature.append((str(path), None, None))
            if signature == self.signature:
                return self.result
            explicit, inferred = set(), set()
            missing_fields = 0
            wsjt = (Path(os.environ.get('LOCALAPPDATA', '')) / 'WSJT-X' / 'wsjtx_log.adi').resolve()
            for path in paths:
                for record in read_records(path):
                    value = record.get('CQZ', '')
                    if value.isdigit() and 1 <= int(value) <= 40:
                        explicit.add(int(value))
                    else:
                        missing_fields += 1
                        if path == wsjt:
                            n = self.grid_zone(record.get('GRIDSQUARE', ''))
                            if n:
                                inferred.add(n)
            worked = explicit | inferred
            self.result = {'worked': sorted(worked), 'missing': sorted(set(range(1,41))-worked),
                           'inferred': sorted(inferred-explicit), 'missing_fields': missing_fields}
            self.signature = signature
            return self.result


