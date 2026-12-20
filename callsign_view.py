"""Callsign lookup tab using the user's QRZ XML account and local logs."""
from __future__ import annotations

import base64
import json
import math
import os
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
import xml.etree.ElementTree as ET

from qso_paths import DATA_DIR, RESOURCE_DIR
from cq_zone_map import ZoneTracker, grid_points, read_records

HERE = RESOURCE_DIR
CALL = re.compile(r'^[A-Z0-9]+(?:/[A-Z0-9]+)*$')
EXTRA_COUNTRY_CODES = {'UNITED STATES': 'US', 'USA': 'US', 'UNITED STATES OF AMERICA': 'US',
    'ALASKA': 'US', 'HAWAII': 'US', 'ENGLAND': 'GB', 'SCOTLAND': 'GB', 'WALES': 'GB',
    'NORTHERN IRELAND': 'GB', 'SOUTH KOREA': 'KR', 'NORTH KOREA': 'KP',
    'RUSSIA': 'RU', 'CZECH REPUBLIC': 'CZ', 'TAIWAN': 'TW', 'VIETNAM': 'VN'}


def log_paths(configured):
    paths = [Path(configured), DATA_DIR/'qrz-logbook-sync.adi', DATA_DIR/'lotw-confirmed.adi']
    if os.environ.get('LOCALAPPDATA'):
        paths.append(Path(os.environ['LOCALAPPDATA'])/'WSJT-X'/'wsjtx_log.adi')
    return list(dict.fromkeys(p.resolve() for p in paths))


def find_contacts(call, paths):
    """Merge overlapping export records where a full QSO identity is available."""
    records, seen = [], set()
    read_count, failed = 0, 0
    for path in paths:
        if not path.is_file():
            continue
        try:
            # read_records handles absent files; check readability separately so failures are visible.
            with path.open('rb'):
                pass
            data = read_records(path)
            read_count += 1
        except OSError:
            failed += 1
            continue
        for record in data:
            if record.get('CALL', '').upper() != call:
                continue
            date, qtime = record.get('QSO_DATE', ''), record.get('TIME_ON', '')
            key = (date, qtime[:4], record.get('BAND', '').upper(), record.get('MODE', '').upper())
            if all(key):
                if key in seen:
                    continue
                seen.add(key)
            records.append(record)
    records.sort(key=lambda r: (r.get('QSO_DATE',''), r.get('TIME_ON','')), reverse=True)
    return records, read_count, failed


def parse_coordinate(value, latitude):
    """Parse decimal degrees or the ADIF NDDD MM.MMM / WDDD MM.MMM form."""
    value = str(value or '').strip().upper()
    match = re.fullmatch(r'([NSEW])\s*(\d{1,3})\s+(\d{1,2}(?:\.\d+)?)', value)
    try:
        if match:
            hemisphere, degrees, minutes = match.groups()
            if (latitude and hemisphere not in 'NS') or (not latitude and hemisphere not in 'EW') or float(minutes) >= 60:
                return None
            result = int(degrees) + float(minutes) / 60
            if hemisphere in 'SW': result = -result
        else:
            result = float(value)
        return result if math.isfinite(result) and abs(result) <= (90 if latitude else 180) else None
    except (ValueError, TypeError):
        return None


def station_coordinates(paths, home_grid=""):
    """Use the configured home grid, or most recent station coordinates in logs."""
    points = grid_points(home_grid)
    if points:
        return points[-1][1], points[-1][0]
    choices = []
    for path in paths:
        for record in read_records(path):
            lat = parse_coordinate(record.get('MY_LAT'), True)
            lon = parse_coordinate(record.get('MY_LON'), False)
            if lat is not None and lon is not None:
                choices.append((record.get('QSO_DATE',''), record.get('TIME_ON',''), lat, lon))
    if not choices:
        return None
    latest = max(choices, key=lambda item: (item[0], item[1]))
    return latest[2], latest[3]


def distance_miles(origin, lat, lon):
    if origin is None:
        return None
    lat = parse_coordinate(lat, True)
    lon = parse_coordinate(lon, False)
    if lat is None or lon is None:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (origin[0], origin[1], lat, lon))
    a = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 3958.7613 * 2 * math.asin(math.sqrt(min(1, max(0, a))))


def distance_text(origin, lat, lon, source):
    miles = distance_miles(origin, lat, lon)
    return f'About {miles:,.0f} miles\nfrom your station\n({source})' if miles is not None else 'Distance unavailable'


def xml_value(root, name):
    return next(((n.text or '').strip() for n in root.iter() if n.tag.rsplit('}', 1)[-1].lower() == name.lower()), '')


def qrz_lookup(call, username, password):
    if not username or not password:
        raise ValueError('QRZ XML credentials are not configured in Settings.')
    base = 'https://xmldata.qrz.com/xml/current/?'
    query = urlencode({'username': username, 'password': password, 'agent': 'QSOWatch1.0'})
    with urlopen(base + query, timeout=20) as response:
        root = ET.fromstring(response.read())
    key = xml_value(root, 'Key')
    if not key:
        raise ValueError(xml_value(root, 'Error') or 'QRZ login did not return a session key.')
    with urlopen(base + urlencode({'s': key, 'callsign': call}), timeout=20) as response:
        root = ET.fromstring(response.read())
    callsign_node = next((n for n in root.iter() if n.tag.rsplit('}', 1)[-1].lower() == 'callsign'), None)
    if callsign_node is None:
        raise ValueError(xml_value(root, 'Error') or 'No QRZ record found for this callsign.')
    fields = {n.tag.rsplit('}',1)[-1].lower(): (n.text or '').strip() for n in callsign_node}
    return fields


def country_code(country, entity_code=""):
    name = country.strip().upper()
    try:
        countries = json.loads((HERE/'dxcc.json').read_text(encoding='utf-8'))['dxcc']
        if str(entity_code).isdigit():
            code = next((c.get('countryCode','') for c in countries if str(c.get('entityCode')) == str(int(entity_code))), '')
            if code: return code.upper()
        if name in EXTRA_COUNTRY_CODES:
            return EXTRA_COUNTRY_CODES[name]
        return next((c.get('countryCode','').upper() for c in countries if c.get('name','').upper() == name), '')
    except (OSError, ValueError, KeyError):
        return EXTRA_COUNTRY_CODES.get(name, '')


def qrz_flag_code(data):
    """Use the callsign's DXCC, not QRZ's mailing-address country code."""
    return country_code(data.get('country', ''), data.get('dxcc', ''))



def fetch_flag(code):
    if not re.fullmatch('[A-Z]{2}', code):
        return b''
    with urlopen('https://flagcdn.com/w80/' + code.lower() + '.png', timeout=10) as response:
        return response.read(100000)


class CallsignView(ttk.Frame):
    def __init__(self, parent, configured_path, secret, home_grid=lambda: ""):
        super().__init__(parent, padding=12)
        self.configured_path, self.secret, self.home_grid = configured_path, secret, home_grid
        self.results = queue.Queue()
        self.sequence = 0
        self.current_dx_call = ''
        self.follow_timer = None
        self.follow_dx = tk.BooleanVar(value=True)
        self.dx_status = tk.StringVar(value='WSJT-X DX Call: waiting for status')
        self.flag_image = None
        self.call = tk.StringVar()
        self.distance = tk.StringVar(value='Distance unavailable')
        self.operator_name = tk.StringVar(value='—')
        self.status = tk.StringVar(value='Enter a callsign to search QRZ and your local logs.')
        self.location = tk.StringVar(value='—')
        self.zone = tk.StringVar(value='—')
        self.worked = tk.StringVar(value='—')
        search = ttk.Frame(self); search.pack(fill='x')
        ttk.Label(search, text='Callsign:', font=('Segoe UI', 10, 'bold')).pack(side='left')
        self.entry = ttk.Entry(search, textvariable=self.call, width=20); self.entry.pack(side='left', padx=8)
        self.entry.bind('<Return>', lambda event: self.lookup())
        ttk.Button(search, text='Look up', command=self.lookup).pack(side='left')
        ttk.Checkbutton(search, text='Follow WSJT-X DX Call', variable=self.follow_dx,
                        command=self.follow_changed).pack(side='left', padx=15)
        ttk.Label(self, textvariable=self.dx_status).pack(anchor='w', pady=(5, 0))
        ttk.Label(self, textvariable=self.status, wraplength=850).pack(anchor='w', pady=(9, 8))
        details = ttk.Frame(self); details.pack(fill='x')
        flag_area = ttk.Frame(details); flag_area.grid(row=0, column=0, rowspan=4, sticky='nw', padx=(0,12))
        self.flag = ttk.Label(flag_area, text='Flag unavailable', width=18); self.flag.pack(anchor='w')
        ttk.Label(flag_area, textvariable=self.distance, justify='left', wraplength=155).pack(anchor='w', pady=(6,0))
        for row, (label, var) in enumerate((('Name:', self.operator_name), ('Location:', self.location), ('CQ zone:', self.zone), ('Contact history:', self.worked))):
            ttk.Label(details, text=label, font=('Segoe UI', 9, 'bold')).grid(row=row, column=1, sticky='nw', padx=(0, 6), pady=2)
            ttk.Label(details, textvariable=var, wraplength=620).grid(row=row, column=2, sticky='w', pady=2)
        ttk.Label(self, text='Matching contacts in local logs', font=('Segoe UI', 10, 'bold')).pack(anchor='w', pady=(12, 4))
        cols = ('date', 'time', 'band', 'mode', 'grid', 'zone')
        self.table = ttk.Treeview(self, columns=cols, show='headings', height=7)
        for key, label, width in [('date','Date (UTC)',100),('time','Time (UTC)',90),('band','Band',80),('mode','Mode',85),('grid','Grid',90),('zone','CQ zone',80)]:
            self.table.heading(key, text=label); self.table.column(key, width=width, anchor='w')
        self.table.pack(fill='both', expand=True)
        ttk.Label(self, text='Flag uses DXCC when available; QRZ location is the listed address. A portable station may be elsewhere.', wraplength=850).pack(anchor='w', pady=(6,0))
        self.after(150, self.poll)

    def lookup(self):
        if self.follow_timer is not None:
            self.after_cancel(self.follow_timer)
            self.follow_timer = None
        call = self.call.get().strip().upper()
        if not CALL.fullmatch(call) or not any(c.isdigit() for c in call) or len(call) > 25:
            self.status.set('Enter a valid callsign.'); return
        self.call.set(call); self.sequence += 1
        self.status.set('Checking your logs and QRZ…')
        self.operator_name.set('—')
        self.location.set('—'); self.zone.set('—'); self.worked.set('Checking…')
        self.flag.configure(image='', text='Flag unavailable'); self.flag_image = None
        self.distance.set('Distance unavailable')
        self.table.delete(*self.table.get_children())
        threading.Thread(target=self.worker, args=(self.sequence, call), daemon=True).start()

    def follow_changed(self):
        if self.follow_timer is not None:
            self.after_cancel(self.follow_timer)
            self.follow_timer = None
        if self.follow_dx.get() and self.current_dx_call:
            self.update_dx_call(self.current_dx_call, force=True)

    def update_dx_call(self, call, force=False):
        """Follow changes to the selected contact, not every status packet."""
        call = call.strip().upper()
        if call == self.current_dx_call and not force:
            return
        self.current_dx_call = call
        self.dx_status.set('WSJT-X DX Call: ' + (call or 'none (previous lookup remains shown)'))
        if self.follow_timer is not None:
            self.after_cancel(self.follow_timer)
            self.follow_timer = None
        if self.follow_dx.get() and CALL.fullmatch(call) and any(c.isdigit() for c in call) and len(call) <= 25:
            self.follow_timer = self.after(1000, self._follow_current_call)

    def _follow_current_call(self):
        self.follow_timer = None
        self.call.set(self.current_dx_call)
        self.lookup()

    def worker(self, sequence, call):
        try:
            paths = log_paths(self.configured_path())
            records, read_count, failed = find_contacts(call, paths)
            origin = station_coordinates(paths, self.home_grid())
            self.results.put((sequence, 'history', (records, read_count, failed, origin)))
        except Exception as exc:
            records = []
            origin = None
            self.results.put((sequence, 'history_error', str(exc)))
        try:
            data = qrz_lookup(call, self.secret('qrz_xml_username'), self.secret('qrz_xml_password'))
            if not data.get('cqzone') and data.get('grid') and data.get('geoloc','').lower() != 'dxcc':
                try:
                    zone = ZoneTracker(self.configured_path).grid_zone(data['grid'][:6])
                    if zone:
                        data['estimated_cqzone'] = str(zone)
                except (OSError, ValueError, KeyError):
                    pass
            self.results.put((sequence, 'qrz', (data, origin)))
            code = qrz_flag_code(data)
            if code:
                try:
                    flag = fetch_flag(code)
                    if flag: self.results.put((sequence, 'flag', flag))
                except Exception: pass
        except Exception as exc:
            self.results.put((sequence, 'qrz_error', str(exc)))
            if records:
                try:
                    code = country_code(records[0].get('COUNTRY',''), records[0].get('DXCC',''))
                    if code:
                        flag = fetch_flag(code)
                        if flag: self.results.put((sequence, 'flag', flag))
                except Exception: pass

    def poll(self):
        try:
            while True:
                sequence, kind, data = self.results.get_nowait()
                if sequence != self.sequence: continue
                if kind == 'history':
                    records, count, failed, origin = data
                    if count == 0:
                        self.worked.set('Unknown — no local logs could be read')
                    elif records:
                        self.worked.set(f'Yes — {len(records)} matching contact(s)' + ('; some logs could not be read' if failed else ''))
                    else:
                        self.worked.set('No match found in accessible local logs' + ('; some logs could not be read' if failed else ''))
                    for r in records[:100]:
                        d, t = r.get('QSO_DATE',''), r.get('TIME_ON','')
                        date = f'{d[:4]}-{d[4:6]}-{d[6:8]}' if len(d)==8 else d
                        stamp = f'{t[:2]}:{t[2:4]}' if len(t)>=4 else t
                        self.table.insert('', 'end', values=(date,stamp,r.get('BAND',''),r.get('MODE',''),r.get('GRIDSQUARE',''),r.get('CQZ','')))
                    if records:
                        latest = records[0]
                        self.operator_name.set(latest.get('NAME') or 'Not in log')
                        self.location.set(', '.join(x for x in (latest.get('QTH',''),latest.get('STATE',''),latest.get('COUNTRY','')) if x) or 'Not in log')
                        self.zone.set((latest.get('CQZ') or 'Not in log') + ' (last logged contact)')
                        self.distance.set(distance_text(origin, latest.get('LAT'), latest.get('LON'), 'last logged location'))
                elif kind == 'history_error':
                    self.worked.set('Unable to read logs: ' + data)
                elif kind == 'qrz':
                    data, origin = data
                    name = data.get('name_fmt') or ' '.join(filter(None, (data.get('fname'), data.get('name'))))
                    if name:
                        self.operator_name.set(name)
                    elif self.operator_name.get() == '—':
                        self.operator_name.set('Not supplied by QRZ')
                    location = ', '.join(x for x in (data.get('addr2',''),data.get('state',''),data.get('country','')) if x)
                    self.location.set(location or 'Not supplied by QRZ')
                    self.distance.set(distance_text(origin, data.get('lat'), data.get('lon'), 'QRZ listed location'))
                    self.zone.set(data.get('cqzone') or (data['estimated_cqzone'] + ' (estimated from QRZ grid)' if data.get('estimated_cqzone') else 'Not supplied by QRZ'))
                    self.status.set('QRZ lookup complete. Location is the QRZ-listed address.')
                elif kind == 'qrz_error':
                    self.status.set('QRZ lookup unavailable: ' + data + ' Local log results are shown below.')
                elif kind == 'flag':
                    try:
                        self.flag_image = tk.PhotoImage(data=base64.b64encode(data))
                        self.flag.configure(image=self.flag_image, text='')
                    except tk.TclError:
                        self.flag.configure(text='Flag unavailable')
        except queue.Empty:
            pass
        self.after(150, self.poll)
