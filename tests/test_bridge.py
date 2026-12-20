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
import json
import contextlib
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bridge'))
import bridge
import probe
import shares

BASE = '/nc/remote.php/dav/files/dlna/'
OCS = '/nc/ocs/v2.php/apps/files_sharing/api/v1/shares'
def grant(sid, path, kind='file'):
    return dict(id=sid, file_source=219+sid, share_type=0, uid_owner='alice', uid_file_owner='alice',
                share_with='dlna', permissions=1, item_type=kind, file_target=path)
GRANTS = [grant(1, '/Видео & фото','folder'), grant(2, '/Shared/fake.FLAC')]
DATA = bytes(range(256)) * 1024
ITEM = 'Видео & фото/Клип 1.mp4'
CDS = 'urn:schemas-upnp-org:service:ContentDirectory:1'
http = request.build_opener(request.ProxyHandler({}))


class MockDAV(BaseHTTPRequestHandler):
    owner = 'alice'
    fid = None
    rows = GRANTS.copy()
    perm = 'SGDNV'
    removed = False
    files = {'Видео & фото/': None, ITEM: DATA, 'Shared/fake.FLAC': DATA, 'Shared/private.mp4':DATA, 'secret.mp4':DATA,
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
        if path+'/' in self.files:
            path += '/'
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
            <oc:owner-id>{self.owner}</oc:owner-id><oc:fileid>{self.fid or (220 if name.startswith('Видео') else 221)}</oc:fileid>
            <oc:permissions>{self.perm}</oc:permissions>
            </d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'''
        self.respond(207, (body + '</d:multistatus>').encode(), 'application/xml')

    def do_GET(self):
        if self.path.startswith(OCS + '?'):
            if self.removed or self.headers.get('OCS-APIRequest') != 'true' or 'shared_with_me=true' not in self.path:
                return self.send_error(403)
            data = json.dumps({'ocs':{'meta':{'status':'ok'}, 'data':self.rows}}).encode()
            return self.respond(200, data, 'application/json')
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
                     reader='dlna', password='test-password', mode='direct-shares-v2',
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

    def test_2_policy(self):
        valid = GRANTS[1]
        for bad in [dict(share_type=3),dict(share_type=1),dict(permissions=31),
                    dict(uid_file_owner='eve'),dict(uid_owner='eve'),dict(share_with='other'),
                    dict(file_target='/'),dict(file_target='/../secret.mp4'),
                    dict(file_target='/Shared/.hidden.mp4'),dict(file_target='/Shared/a%2fb.mp4'),
                    dict(attributes='[{"scope":"permissions","key":"download","value":false}]')]:
            self.assertFalse(shares.allowed([dict(valid,**bad)], self.c))
        self.assertFalse(shares.allowed([valid,dict(valid,id=9)],self.c))
        cloud = shares.Cloud(self.c)
        for key, value in [('owner','eve'),('fid',999),('perm','SGR'),('perm','SGDNVCK')]:
            previous = getattr(MockDAV, key)
            try:
                setattr(MockDAV,key,value)
                self.assertEqual(set(cloud.resolve((),1)[1]), {''})
            finally:
                setattr(MockDAV,key,previous)

    def denied(self, uri, key=None):
        headers = {'X-Bridge-Key':key} if key else {}
        try:
            with http.open(request.Request(uri, headers=headers),timeout=5) as r:
                self.assertNotIn(r.status,(200,206))
        except error.HTTPError as ex:
            self.assertIn(ex.code,(400,403,404,500,502,503))

    def test_3_direct_and_revoke(self):
        with shares.gateway(self.c) as srv:
            base = f'http://127.0.0.1:{srv.server_port}/'
            self.denied(base+'fake.FLAC')
            for p in ['secret.mp4','Shared/private.mp4','fake.FLAC/private.mp4',
                      'fake.FLAC/%2e%2e/secret.mp4','%252e%252e/secret.mp4']:
                self.denied(base+p, srv.key)
            try:
                MockDAV.removed = True
                self.denied(base+'fake.FLAC',srv.key)
            finally:
                MockDAV.removed = False
            self.assertFalse(any('private.mp4' in p or 'secret.mp4' in p for _,p in MockDAV.access))

    def test_4_end_to_end(self):
        bridge.check(self.c)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            c = dict(self.c, port=sock.getsockname()[1])
        base = f"http://127.0.0.1:{c['port']}"
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        srv = stack.enter_context(shares.gateway(c))
        binary, env = bridge.rclone_env(srv)
        self.assertNotIn(c['password'],str(env))
        cmd = bridge.command(binary, c)
        # This isolated test host has no netlink. Test HTTP/UPnP locally.
        pos = cmd.index('--interface')
        try:
            socket.if_nameindex()
        except PermissionError:
            del cmd[pos:pos+2]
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
                single = entries.find('{*}item').findtext('{*}res')
                with http.open(single, timeout=5) as rep:
                    self.assertEqual(rep.read(),DATA)
                self.denied(base+'/r/secret.mp4')
                self.denied(base+'/r/Shared/private.mp4')
                MockDAV.files['Видео & фото/new.mp4'] = DATA
                time.sleep(1.25)
                self.assertIn('new.mp4',[n.findtext('{*}title') for n in browse(ctrl,folder.get('id'))])
                MockDAV.rows.pop()
                self.denied(single)
                time.sleep(1.25)
                self.assertEqual([n.findtext('{*}title') for n in browse(ctrl)],['Видео & фото'])
                with http.open(uri,timeout=5) as rep:
                    self.assertEqual(rep.read(),DATA)
                MockDAV.rows.clear()
                self.denied(uri)
                time.sleep(1.25)
                self.assertEqual(len(browse(ctrl)),0)
                self.assertTrue(all(path.startswith(BASE) and verb in ('GET','HEAD','PROPFIND')
                                    and 'secret.mp4' not in path and 'private.mp4' not in path
                                    for verb, path in MockDAV.access))
            finally:
                MockDAV.rows = GRANTS.copy()
                MockDAV.files.pop('Видео & фото/new.mp4',None)
                proc.terminate()
                proc.wait(timeout=8)


if __name__ == '__main__':
    unittest.main(verbosity=2)
