"""Paths for installed resources and per-user QSO Watch data."""
import os
from pathlib import Path

RESOURCE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get('QSO_WATCH_DATA_DIR') or (Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'QSO Watch'))
DATA_DIR.mkdir(parents=True, exist_ok=True)
