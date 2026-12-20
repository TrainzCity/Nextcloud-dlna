"""Local integration test. Real rclone, synthetic WebDAV, no Nextcloud credentials."""
from concurrent.futures import ThreadPoolExecutor
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib import request, parse, error
from unittest.mock import patch
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bridge'))
import bridge
import probe

BASE = '/nc/remote.php/dav/files/dlna/DLNA/'
DATA = bytes(range(256)) * 1024
ITEM = 'Видео & фото/Клип 1.mp4'
CDS = 'urn:schemas-upnp-org:service:ContentDirectory:1'
http = request.build_opener(request.ProxyHandler({}))


class MockDAV(BaseHTTPRequestHandler):
    owner = 'alice'
    fid = '219'
    perm = 'SGDNV'
    removed = False
    files = {'Видео & фото/': None, ITEM: DATA, 'fake.FLAC': DATA,
             'secret.txt': DATA, '.private.mp4': DATA, '.hidden/': None,
             '.hidden/hidden.mp4': DATA}
    access = []

    def log_message(self, *_):
        pass

    def respond(self, status, data, mime, headers=None):
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Content-Type', mime)
        for key, val in (headers or {}).items():
            self.send_header(key, val)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def path_in_share(self):
        path = parse.unquote(parse.urlsplit(self.path).path)
        self.access.append((self.command, path))
        if self.headers.get('Authorization') != 'Basic ' + base64.b64encode(b'dlna:test-password').decode():
            self.send_error(401)
        elif self.removed or not path.startswith(BASE):
            self.send_error(404)
        else:
            return path[len(BASE):]
        return None

    def do_PROPFIND(self):
        self.rfile.read(int(self.headers.get('Content-Length', '0')))
        path = self.path_in_share()
        if path is None:
            return
        if path and path not in self.files:
            self.send_error(404)
            return
        paths = [path]
        if self.headers.get('Depth') == '1':
            paths.extend(n for n in list(self.files) if n.startswith(path) and n != path
                         and '/' not in n[len(path):].rstrip('/'))
        body = '<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
        for name in paths:
            data = self.files.get(name)
            res = '<d:collection/>' if data is None else ''
            mime = 'video/mp4' if name.endswith('.mp4') else 'audio/flac'
            body += f'''<d:response><d:href>{escape(parse.quote(BASE + name))}</d:href>
            <d:propstat><d:prop><d:resourcetype>{res}</d:resourcetype>
            <d:getcontentlength>{len(data or b'')}</d:getcontentlength>
            <d:getlastmodified>Wed, 21 Oct 2015 07:28:00 GMT</d:getlastmodified>
            <d:getcontenttype>{mime}</d:getcontenttype><d:getetag>"tag"</d:getetag>
            <oc:owner-id>{self.owner}</oc:owner-id><oc:fileid>{self.fid}</oc:fileid>
            <oc:permissions>{self.perm}</oc:permissions>
            </d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'''
        self.respond(207, (body + '</d:multistatus>').encode(), 'application/xml')

    def do_GET(self):
        path = self.path_in_share()
        if path is None:
            return
        data = self.files.get(path)
        if not data:
            self.send_error(404)
            return
        total = len(data)
        status = 200
        headers = {'Accept-Ranges': 'bytes'}
        m = re.fullmatch(r'bytes=(\d+)-(\d*)', self.headers.get('Range', ''))
        if m:
            a = int(m[1])
            b = min(int(m[2] or total-1), total-1)
            data = data[a:b+1]
            status = 206
            headers['Content-Range'] = f'bytes {a}-{b}/{total}'
        self.respond(status, data, 'video/mp4', headers)

    do_HEAD = do_GET


def browse(control, oid='0'):
    body = f'''<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
    <s:Body><u:Browse xmlns:u="{CDS}"><ObjectID>{escape(oid)}</ObjectID>
    <BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter>
    <StartingIndex>0</StartingIndex><RequestedCount>100</RequestedCount>
    <SortCriteria></SortCriteria></u:Browse></s:Body></s:Envelope>'''
    req = request.Request(control, body.encode(), headers={
        'Content-Type': 'text/xml; charset="utf-8"', 'SOAPAction': f'"{CDS}#Browse"'})
    with http.open(req, timeout=5) as reply:
        return ET.fromstring(ET.fromstring(reply.read()).findtext('.//{*}Result'))


class Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dav = ThreadingHTTPServer(('127.0.0.1', 0), MockDAV)
        threading.Thread(target=cls.dav.serve_forever, daemon=True).start()
        cls.c = dict(server=f'http://127.0.0.1:{cls.dav.server_port}/nc', owner='alice',
                     reader='dlna', password='test-password', folder='DLNA', fileid='219',
                     ip='127.0.0.1', interface='lo', name='Nextcloud Media', port=7879)

    @classmethod
    def tearDownClass(cls):
        cls.dav.shutdown()
        cls.dav.server_close()

    def test_1_configuration(self):
        valid = dict(self.c, ip='192.168.1.21', server='https://cloud.example.org/nc')
        bridge.validate(valid)
        for bad in [dict(folder=''), dict(folder='../'), dict(folder='foo/../private'),
                    dict(reader='alice'), dict(ip='0.0.0.0'), dict(ip='8.8.8.8'),
                    dict(server='http://example.org'), dict(server='https://u:p@host')]:
            with self.assertRaises(bridge.Problem):
                bridge.validate(dict(valid, **bad))
        old = bridge.CONFIG
        with tempfile.TemporaryDirectory() as tmp:
            try:
                bridge.CONFIG = Path(tmp)/'test.json'
                bridge.save(valid)
                self.assertEqual(bridge.load(), valid)
                bridge.CONFIG.chmod(0o644)
                with self.assertRaises(bridge.Problem):
                    bridge.load()
            finally:
                bridge.CONFIG = old

    def test_2_identity_and_revoke(self):
        self.assertEqual(bridge.inspect_folder(self.c), '219')
        for key, value in [('owner', 'eve'), ('fid', '220'), ('perm', 'SGDNVCK'),
                           ('perm', 'SGR'), ('removed', True)]:
            previous = getattr(MockDAV, key)
            try:
                setattr(MockDAV, key, value)
                with self.assertRaises(bridge.Problem):
                    bridge.inspect_folder(self.c)
            finally:
                setattr(MockDAV, key, previous)

    def test_3_stop_on_revoke(self):
        # Exercise real child termination on loss of the share.
        original = subprocess.Popen
        children = []
        def record(*args, **kw):
            proc = original(*args, **kw)
            children.append(proc)
            return proc
        MockDAV.removed = True
        try:
            with patch.object(subprocess, 'Popen', record), self.assertRaisesRegex(bridge.Problem, '404'):
                bridge.supervise(self.c, [sys.executable, '-c', 'import time; time.sleep(20)'],
                                 None, interval=1)
            self.assertIsNotNone(children[0].poll())
        finally:
            MockDAV.removed = False

    def test_4_end_to_end(self):
        bridge.check(self.c)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            c = dict(self.c, port=sock.getsockname()[1])
        base = f"http://127.0.0.1:{c['port']}"
        binary, env = bridge.rclone_env(c)
        cmd = bridge.command(binary, c)
        # This isolated test host has no netlink. Test HTTP/UPnP locally.
        pos = cmd.index('--interface')
        try:
            socket.if_nameindex()
        except PermissionError:
            del cmd[pos:pos+2]
        cmd[cmd.index('15s')] = '1s'
        with subprocess.Popen(cmd, env=env) as proc:
            try:
                for _ in range(50):
                    if proc.poll() is not None:
                        self.fail('rclone exited early')
                    try:
                        with http.open(base+'/rootDesc.xml', timeout=2) as rep:
                            root = ET.fromstring(rep.read())
                        break
                    except error.URLError:
                        time.sleep(.1)
                else:
                    self.fail('No UPnP descriptor')
                self.assertEqual(root.findtext('.//{*}friendlyName'), c['name'])
                probe.catalog(c['ip'], c['port'])
                ctrl = next(s.findtext('{*}controlURL') for s in root.findall('.//{*}service')
                            if s.findtext('{*}serviceType') == CDS)
                ctrl = parse.urljoin(base, ctrl)
                entries = browse(ctrl)
                self.assertEqual({i.findtext('{*}title') for i in entries},
                                 {'Видео & фото', 'fake.FLAC'}, ET.tostring(entries, encoding='unicode'))
                folder = entries.find('{*}container')
                video = browse(ctrl, folder.get('id')).find('{*}item')
                uri = video.findtext('{*}res')
                self.assertTrue(uri.startswith(base+'/'), uri)
                self.assertNotIn('test-password', uri)
                def read(pair):
                    a, b = pair
                    req = request.Request(uri, headers={'Range': f'bytes={a}-{b}'})
                    with http.open(req, timeout=6) as rep:
                        self.assertEqual(rep.status, 206)
                        self.assertEqual(rep.headers['Content-Range'], f'bytes {a}-{b}/{len(DATA)}')
                        self.assertEqual(rep.read(), DATA[a:b+1])
                with ThreadPoolExecutor(2) as pool:
                    list(pool.map(read, [(123, 511), (228007, 240001)]))
                with http.open(uri, timeout=6) as rep:
                    self.assertEqual(rep.read(), DATA)
                MockDAV.files['new.mp4'] = DATA
                time.sleep(1.25)
                self.assertIn('new.mp4', [n.findtext('{*}title') for n in browse(ctrl)])
                self.assertTrue(all(path.startswith(BASE) and verb in ('GET','HEAD','PROPFIND')
                                    for verb, path in MockDAV.access))
            finally:
                MockDAV.files.pop('new.mp4', None)
                proc.terminate()
                proc.wait(timeout=8)


if __name__ == '__main__':
    unittest.main(verbosity=2)
