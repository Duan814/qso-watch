# QSO Watch

QSO Watch is a Windows companion for amateur radio operators. It reads local WSJT-X UDP status and decode messages to help track award progress, look up callsigns, and explore CQ zones. It does not control or transmit from your radio. It is an independent project, not affiliated with WSJT-X, QRZ, or ARRL.

## Install

1. Download `QSO-Watch-Setup.exe` from the repository's Releases page.
2. Close any running copy of QSO Watch and run the installer. Follow the wizard. The app installs for the current Windows user; it does not require Python.
3. Open **QSO Watch** from the Start menu or the optional desktop shortcut. The setup window opens on first launch.
4. Enter your 4- or 6-character Maidenhead home grid for approximate distance calculations. Optionally select an existing ADIF log with **Browse**. You may leave account fields blank and add them later.
5. Configure UDP and, if desired, QRZ/LoTW as described in [the full user guide](docs/USER-GUIDE.md). Click **Save**, then restart if you changed the UDP port or log path.

The release is not digitally signed. Windows may identify the publisher as unknown; download only from the project's official Releases page and compare the SHA-256 checksum supplied there.

## Features

- Live CQ decodes and potential grid, DXCC, state, county, band, and MRC opportunities.
- Callsign lookup, approximate distance and country flag, with optional QRZ XML access.
- Optional automatic lookup of the callsign selected in WSJT-X.
- Worked CQ-zone map updated from local logs, including cautiously estimated zones from eligible grid squares.
- Optional QRZ Logbook and LoTW synchronization; credentials use Windows DPAPI for the current Windows account.
- GitHub release checks and an optional verified installer download; upgrades retain per-user data.
- Help menu with offline release notes, a user guide, update checks, and application information.

See [the full user guide](docs/USER-GUIDE.md) for setup, operation, limitations, troubleshooting, data storage, and uninstall instructions. [Build instructions](docs/BUILDING.md) explain how to reproduce the Windows installer.

## Privacy

No account credentials, logs, caches, or station location are included in the distribution. The application stores local data in `%LOCALAPPDATA%\QSO Watch`. QRZ and LoTW credentials are encrypted using Windows DPAPI for the current Windows account. QRZ/LoTW synchronization and QRZ lookups send requests to those services; a flag image request goes to flagcdn.com. By default, the app checks GitHub for a newer release at startup; this can be disabled in Settings. Read [the user guide](docs/USER-GUIDE.md#privacy-and-local-files) before enabling these services.

## License and attribution

QSO Watch source code is licensed under GPL-3.0; see [LICENSE](LICENSE). Bundled third-party resources retain their own licenses; see [THIRD-PARTY.md](THIRD-PARTY.md). No affiliation with the creators of WSJT-X is implied.
