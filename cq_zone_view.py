"""Native Tk map for CQ-zone progress."""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import ttk
from pathlib import Path

from qso_paths import RESOURCE_DIR
from cq_zone_map import ZoneTracker

HERE = RESOURCE_DIR


def simplify(ring, tolerance=0.16):
    """Drop visually redundant points at world-map scale."""
    if len(ring) < 4:
        return ring
    result = [ring[0]]
    for point in ring[1:-1]:
        if abs(point[0] - result[-1][0]) >= tolerance or abs(point[1] - result[-1][1]) >= tolerance:
            result.append(point)
    result.append(ring[-1])
    return result if len(result) >= 4 else ring


def land_rings(data):
    for feature in data['features']:
        geometry = feature.get('geometry') or {}
        if geometry.get('type') == 'Polygon':
            polygons = [geometry['coordinates']]
        elif geometry.get('type') == 'MultiPolygon':
            polygons = geometry['coordinates']
        else:
            continue
        for polygon in polygons:
            if polygon:
                yield simplify(polygon[0])


class CQZoneView(ttk.Frame):
    def __init__(self, parent, configured_path):
        super().__init__(parent)
        self.configured_path = configured_path
        self.tracker = None
        self.queue = queue.Queue()
        self.busy = False
        self.state = None
        self.land = []
        self.zones = []
        self.redraw_id = None
        self.status = tk.StringVar(value='Loading CQ zone map and logs…')
        self.needed = tk.StringVar(value='')
        header = ttk.Frame(self, padding=(10, 8))
        header.pack(fill='x')
        ttk.Label(header, text='CQ zones still needed', font=('Segoe UI', 12, 'bold')).pack(anchor='w')
        ttk.Label(header, textvariable=self.needed, foreground='#a13b17', font=('Segoe UI', 10, 'bold'), wraplength=850).pack(anchor='w', pady=(2, 3))
        ttk.Label(header, textvariable=self.status, wraplength=850).pack(anchor='w')
        self.canvas = tk.Canvas(self, bg='#deebf2', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True, padx=8, pady=(0, 4))
        self.canvas.bind('<Configure>', self.schedule_draw)
        ttk.Label(self, text='Orange: no worked contact recorded  •  Numbers: CQ zones  •  Map: Natural Earth / HB9HIL', padding=(10, 0, 10, 6)).pack(anchor='w')
        self.after(100, self.poll_result)
        self.refresh()

    def refresh(self):
        if not self.busy:
            self.busy = True
            threading.Thread(target=self._read_logs, daemon=True).start()
        self.after(10000, self.refresh)

    def _read_logs(self):
        try:
            if self.tracker is None:
                tracker = ZoneTracker(self.configured_path)
                data = json.loads((HERE / 'cqzones.geojson').read_text(encoding='utf-8'))
                zones = [(int(f['properties']['cq_zone_number']),
                          f['properties']['cq_zone_name_loc'],
                          [simplify(ring) for ring in f['geometry']['coordinates']])
                         for f in data['features']]
                land = list(land_rings(json.loads((HERE / 'cq-map-land.geojson').read_text(encoding='utf-8'))))
                self.tracker = tracker
                self.queue.put(('geometry', (land, zones)))
            self.queue.put(('state', self.tracker.snapshot()))
        except Exception as exc:
            self.queue.put(('error', str(exc)))
        finally:
            self.queue.put(('done', None))

    def poll_result(self):
        try:
            while True:
                kind, value = self.queue.get_nowait()
                if kind == 'geometry':
                    self.land, self.zones = value
                elif kind == 'state':
                    changed = value != self.state
                    self.state = value
                    self.needed.set('  ·  '.join(map(str, value['missing'])) or 'All 40 zones worked')
                    inferred = value['inferred']
                    self.status.set(f"{len(value['worked'])}/40 zones worked  •  Updates every 10 seconds" +
                                    ('  •  Grid-estimated: ' + ', '.join(map(str, inferred)) if inferred else '') +
                                    '  •  Unconfirmed contacts included')
                    if changed:
                        self.draw()
                elif kind == 'error':
                    self.status.set('Could not update the CQ map: ' + value)
                elif kind == 'done':
                    self.busy = False
        except queue.Empty:
            pass
        self.after(150, self.poll_result)

    def schedule_draw(self, event=None):
        if self.redraw_id is not None:
            self.after_cancel(self.redraw_id)
        self.redraw_id = self.after(120, self.draw)

    def draw(self):
        self.redraw_id = None
        canvas = self.canvas
        canvas.delete('all')
        if not self.state or not self.zones:
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 10 or height < 10:
            return
        # Equirectangular world view, centered in the available space.
        scale = min(width / 360, height / 180)
        left, top = (width-360*scale)/2, (height-180*scale)/2
        def xy(point):
            return (left + (point[0]+180)*scale, top + (90-point[1])*scale)
        def coords(ring):
            return [coordinate for point in ring for coordinate in xy(point)]
        canvas.create_rectangle(left, top, left+360*scale, top+180*scale, fill='#deebf2', outline='')
        for ring in self.land:
            if len(ring) >= 3:
                canvas.create_polygon(coords(ring), fill='#e6e9df', outline='#abbab4', width=0.5)
        missing = set(self.state['missing'])
        for number, location, rings in self.zones:
            for ring in rings:
                if len(ring) >= 3:
                    if number in missing:
                        canvas.create_polygon(coords(ring), fill='#f77936', stipple='gray50', outline='#b1431e', width=1)
                    else:
                        canvas.create_polygon(coords(ring), fill='', outline='#a8b5ba', width=0.5)
        for number, location, rings in self.zones:
            if number in missing:
                lat, lon = location
                x, y = xy((lon, lat))
                canvas.create_oval(x-11, y-10, x+11, y+10, fill='#fff6e9', outline='#a13b17')
                canvas.create_text(x, y, text=str(number), fill='#8b2f12', font=('Segoe UI', 9, 'bold'))
