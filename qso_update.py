"""Read stable QSO Watch releases from GitHub and verify installer downloads."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

VERSION = '0.1.2'
REPOSITORY = 'Duan814/qso-watch'
API_URL = 'https://api.github.com/repos/' + REPOSITORY + '/releases/latest'
ASSET_NAME = 'QSO-Watch-Setup.exe'
MAX_INSTALLER_BYTES = 150 * 1024 * 1024


def version_tuple(value):
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', str(value))
    if not match:
        raise ValueError('Release has an unsupported version number.')
    return tuple(int(part) for part in match.groups())


def check_latest():
    request = Request(API_URL, headers={'User-Agent': 'QSO-Watch/' + VERSION, 'Accept': 'application/vnd.github+json'})
    with urlopen(request, timeout=15) as response:
        data = json.load(response)
    tag = str(data.get('tag_name', ''))
    latest = version_tuple(tag)
    if data.get('draft') or data.get('prerelease'):
        raise ValueError('GitHub returned an unpublished or preview release.')
    if latest <= version_tuple(VERSION):
        return None
    assets = [asset for asset in data.get('assets', []) if asset.get('name') == ASSET_NAME and asset.get('state') == 'uploaded']
    if len(assets) != 1:
        raise ValueError('The release has no unique Windows installer.')
    asset = assets[0]
    digest = str(asset.get('digest') or '')
    if not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest):
        raise ValueError('GitHub did not provide an installer SHA-256 digest.')
    size = asset.get('size')
    if not isinstance(size, int) or not 1 <= size <= MAX_INSTALLER_BYTES:
        raise ValueError('The installer size is invalid or too large.')
    url = str(asset.get('browser_download_url') or '')
    parts = urlsplit(url)
    expected_path = '/' + REPOSITORY + '/releases/download/' + tag + '/' + ASSET_NAME
    if parts.scheme != 'https' or parts.netloc != 'github.com' or parts.path != expected_path or parts.query or parts.fragment:
        raise ValueError('The installer URL is not the expected GitHub release URL.')
    return {'version': '.'.join(map(str, latest)), 'url': url, 'size': size, 'sha256': digest[7:].lower()}


def download_installer(release, directory):
    """Stream to a temporary file and publish it only after size/hash validation."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    version = '.'.join(map(str, version_tuple(release['version'])))
    target = directory / ('QSO-Watch-Setup-' + version + '.exe')
    request = Request(release['url'], headers={'User-Agent': 'QSO-Watch/' + VERSION})
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='qso-update-', suffix='.tmp', dir=directory, delete=False) as out:
            temporary = Path(out.name)
            digest, total = hashlib.sha256(), 0
            with urlopen(request, timeout=30) as response:
                final_url = urlsplit(response.geturl())
                if final_url.scheme != 'https' or final_url.hostname not in {
                    'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'
                }:
                    raise ValueError('The download was redirected to an unexpected server.')
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > release['size'] or total > MAX_INSTALLER_BYTES:
                        raise ValueError('Downloaded installer is larger than expected.')
                    digest.update(chunk)
                    out.write(chunk)
        if total != release['size'] or digest.hexdigest() != release['sha256']:
            raise ValueError('Downloaded installer failed the size or checksum check.')
        os.replace(temporary, target)
        return target
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
