# QSO Watch user guide

## Requirements

- Windows 10 or 11, 64-bit; the release installer includes its Python runtime.
- WSJT-X or a compatible program sending supported status/decode messages via UDP. QSO Watch does not control the radio, transmit, or own a serial port.
- An internet connection for QRZ lookup and QRZ/LoTW synchronization. A QRZ XML subscription and credentials are needed for online callsign lookups. QRZ Logbook synchronization requires a QRZ Logbook API key; LoTW synchronization requires LoTW credentials.

## Install and first launch

Download `QSO-Watch-Setup.exe` from Releases and run it as your Windows user. Choose the desktop shortcut if desired. Open QSO Watch from Start. On first run the Settings window appears; all credentials and the home grid are optional. Enter your home Maidenhead grid (four or six characters) for distance estimates. Use **Browse** to select an existing ADIF file if you have one. Choose **Save**. Restart after changing the ADIF path or UDP port. You can reopen Settings later.

The installer is unsigned, so Windows may report an unknown publisher. Check the release checksum and download source. The program stores settings per Windows user; installing or updating does not transfer another user's data.

## Check for updates

Starting with version 0.1.1, QSO Watch checks its public GitHub Releases page at startup. To turn this off, clear **Check GitHub for updates when QSO Watch starts** in Settings and click **Save**. You can choose **Help → Check for updates** or use the button at the bottom of the main window. If a newer release is found, select **Update available** to choose whether to download it. QSO Watch verifies its size and SHA-256 digest using GitHub's release metadata, then asks before launching the installer. This detects a corrupted download but is not a digital signature; the installer is currently unsigned. Follow the installer prompts and close QSO Watch if asked.

Updates use the same installation and keep `%LOCALAPPDATA%\QSO Watch`, including saved settings, encrypted credentials, downloaded logs, and the callsign cache. Keep your own backups of important logs. If you installed version 0.1.0, download and run the 0.1.1 installer from GitHub once to get the update checker.

## Help menu

Use **Help** beside Settings to open the offline release notes or user guide, check for updates, or view the About window with the app version and author information.

## Connect WSJT-X

QSO Watch defaults to UDP port **2239** on `127.0.0.1`. In WSJT-X open **File → Settings → Reporting**, enable UDP reporting and use server `127.0.0.1`, port `2239`, when no other program needs the same feed. Restart QSO Watch after changing its listening port. Start WSJT-X and confirm live decodes appear in **Live Watch**.

If another logger already listens on 2237 and both apps need the feed, launch **QSO Watch UDP Relay** from Start, configure WSJT-X to send to `127.0.0.1:2238`, leave the logger on 2237, and leave QSO Watch on 2239. The relay forwards unchanged packets locally to both ports. Only one application can normally bind a given unicast UDP port. Start the relay before WSJT-X sends traffic. Closing the relay stops forwarding. The relay console stays open while running; close it to stop. The relay and QSO Watch do not use CAT or PTT.

## Add accounts and logs

In **Settings**:

- Enter the QRZ Logbook API key and select **Save & Sync Logbook** to download your QRZ ADIF. This makes the downloaded file the selected progress log.
- Enter QRZ XML username and password for live callsign lookup. A QRZ XML subscription may be required. Click **Save**.
- Enter LoTW username and password, then choose **Sync LoTW**. LoTW results are stored separately.
- Enter a home grid, choose an existing ADIF file, and change the UDP port as needed. Empty password boxes retain previously saved credentials. Reopen settings to make changes.

The main award dashboard uses QRZ confirmation fields in the configured ADIF; a general ADIF without those fields may show no confirmed credits. LoTW is displayed separately. Refresh QRZ or LoTW using their sync buttons; downloads are not automatic. Local WSJT-X ADIF contacts can update lookup and worked-zone results when WSJT-X writes them, but QSOs are not necessarily confirmed.

## Live Watch and awards

**Live Watch** lists CQ decodes and highlights possible opportunities. Alerts are suggestions, not proof of award credit. **Award Progress** shows current confirmed results and needed entities based on the configured QRZ ADIF and bundled reference data. Reference data can become outdated; validate award claims with the award sponsor. LoTW shows the locally downloaded confirmed records.

## Callsign Lookup

Open **Callsign Lookup** and enter a complete callsign; press Enter or click **Look up**. With **Follow WSJT-X DX Call** enabled, a new DX Call selected in WSJT-X is searched automatically. Clear the checkbox for manual lookup. When WSJT-X clears its DX Call, the last result remains visible with an indication that there is no current selection.

The tab searches the selected ADIF, downloaded QRZ/LoTW files, and the default WSJT-X log. Matches are exact, including portable suffixes. Overlapping entries with the same date, minute, band, and mode are deduplicated. No match means no match was found in the accessible local files, not that a QSO never happened. The table displays up to 100 matching entries.

QRZ may provide the name, listed address, grid, and CQ zone. Some fields may be unavailable. A grid-derived zone is explicitly marked as estimated. The flag is based on the callsign's reported DXCC entity when available; otherwise it uses the listed country when recognized. Flag images require internet access. The flag and listed mailing address can differ, and a portable station may be elsewhere. Distance is approximate great-circle distance in miles, using the configured home grid center; if no home grid is set it uses the most recent station coordinates available in your local logs. The far end uses QRZ's listed location, or a logged location when QRZ is unavailable.

## CQ Zone Map

Click **CQ Zone Map**. Orange numbered areas indicate zones without a worked contact detected in available logs. The map updates every ten seconds while open. ADIF CQZ fields are used directly; WSJT-X records without CQZ may be estimated from grid squares when the sampled corners and center are in one zone. This is an estimate, not confirmation or guaranteed boundary containment. Contacts without usable zone information may mean a zone appears needed even if it was worked. The map is offline after installation.

## Privacy and local files

`%LOCALAPPDATA%\QSO Watch` contains the configuration, encrypted account data, downloaded logs, and lookup cache. Windows DPAPI ties protected credentials to the current Windows user; it does not protect them from a program running as that user. Do not share this directory or export it to a public repository. The app contacts QRZ for lookups and QRZ log sync, LoTW for a requested sync, and flagcdn.com for a flag image; offline lookups can still search your local logs. By default, startup update checks contact GitHub, which receives the usual network information such as your IP address; no credentials, logs, or station details are sent. Disable this in Settings if desired. Your home grid remains local; the lookup sends the requested callsign to QRZ and the country code to the flag provider. The installer does not include any user's saved credentials or logs.

## Troubleshooting

- **No live decodes:** verify UDP server and ports, that the relay is running if needed, and that no other program owns QSO Watch's receive port. WSJT-X emits messages when its state changes and after decoding.
- **No current callsign:** choose a station in WSJT-X and verify the DX Call field, UDP reporting, and the follow checkbox.
- **No QRZ details:** check the XML subscription and credentials in Settings and internet connectivity. Log history can still appear.
- **No distance:** set your home grid and look up a station with valid QRZ coordinates, or use a log containing both station and contact coordinates.
- **Zone or history appears incomplete:** synchronize the relevant log and check CQZ and grid data. The displayed estimates are not award adjudication.
- **Radio/CAT failure:** QSO Watch reads UDP and does not open the radio's CAT serial port. Diagnose the radio, cable, logger, RF interference, and WSJT-X settings separately. Stop transmitting if the radio stays keyed.

## Uninstall

Close QSO Watch and its UDP relay. Use **Windows Settings → Apps → Installed apps → QSO Watch → Uninstall**. The uninstaller keeps `%LOCALAPPDATA%\QSO Watch` so your credentials and logs survive upgrades. Remove that folder yourself if you want to erase the application's local data; keep any logs you need first. It does not remove WSJT-X or other radio software.
