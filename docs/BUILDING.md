# Building QSO Watch on Windows

These instructions are for maintainers. Build a 64-bit release on Windows 10/11 using Python 3.13, PyInstaller 6.17.0, and Inno Setup 7.1.1. Use a clean checkout, do not copy account credentials or logs into it, and review third-party licenses in `THIRD-PARTY.md`.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install pyinstaller==6.17.0
python -m PyInstaller --noconfirm --clean --windowed --onedir --name QSO-Watch --icon waw-icon.ico --add-data "cqzones.geojson;." --add-data "cq-map-land.geojson;." --add-data "dxcc.json;." --add-data "waw-icon.png;." --add-data "docs\USER-GUIDE.md;docs" --add-data "docs\RELEASE-NOTES.md;docs" wsjt_award_watch.py
& "C:\Program Files\Inno Setup 7\ISCC.exe" installer\qso-watch.iss
Get-FileHash release\QSO-Watch-Setup.exe -Algorithm SHA256
```

Adjust the Inno Setup compiler path for your installation. The installer and `dist` folder are build outputs and should not be committed. Test a fresh install and a first run using an empty user data directory, the setup, lookup, CQ map, UDP messages, and uninstall before publishing. See the guide for supported behaviors and limitations. The published binary is unsigned unless a maintainer separately signs it.
