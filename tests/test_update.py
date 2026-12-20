import hashlib
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import qso_update as update

class Response(io.BytesIO):
    def __init__(self, data, url='https://release-assets.githubusercontent.com/file'):
        super().__init__(data)
        self.url = url
    def geturl(self): return self.url

class UpdateTests(unittest.TestCase):
    def release(self, version='v0.1.4', data=b'example installer'):
        return {'tag_name': version, 'draft':False, 'prerelease':False, 'assets':[{
            'name':update.ASSET_NAME,'state':'uploaded','size':len(data),
            'digest':'sha256:'+hashlib.sha256(data).hexdigest(),
            'browser_download_url':'https://github.com/'+update.REPOSITORY+'/releases/download/'+version+'/'+update.ASSET_NAME}]}

    def test_stable_version_and_official_asset(self):
        payload=json.dumps(self.release()).encode()
        with patch.object(update,'urlopen',return_value=Response(payload)):
            result=update.check_latest()
        self.assertEqual(result['version'],'0.1.4')
        self.assertEqual(update.version_tuple('v1.2.3'),(1,2,3))
        with self.assertRaises(ValueError):update.version_tuple('1.2.3-beta')

    def test_no_update_and_reject_unexpected_asset(self):
        with patch.object(update,'urlopen',return_value=Response(json.dumps(self.release('v0.1.0')).encode())):
            self.assertIsNone(update.check_latest())
        data=self.release();data['assets'][0]['browser_download_url']='https://example.com/installer.exe'
        with patch.object(update,'urlopen',return_value=Response(json.dumps(data).encode())):
            with self.assertRaises(ValueError):update.check_latest()

    def test_download_verification_and_cleanup(self):
        data=b'example installer';release={'version':'0.1.4','url':'https://github.com/example', 'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
        root=Path(os.environ['QSO_WATCH_DATA_DIR'])/'update-test';root.mkdir(parents=True,exist_ok=True)
        target=root/'QSO-Watch-Setup-0.1.4.exe'
        try:
            with patch.object(update,'urlopen',return_value=Response(data)):
                self.assertEqual(update.download_installer(release,root).read_bytes(),data)
            with patch.object(update,'urlopen',return_value=Response(b'corrupt data')):
                with self.assertRaises(ValueError):update.download_installer(release,root)
            self.assertEqual(target.read_bytes(),data)
            self.assertEqual(list(root.glob('*.tmp')),[])
            with patch.object(update,'urlopen',return_value=Response(data,'http://example.com/file')):
                with self.assertRaises(ValueError):update.download_installer(release,root)
        finally:
            target.unlink(missing_ok=True)

if __name__=='__main__':unittest.main()
