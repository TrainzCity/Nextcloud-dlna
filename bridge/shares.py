"""Read-only WebDAV view of direct Nextcloud grants. AGPL-3.0-or-later."""
import base64
import contextlib
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import error, parse, request
from xml.etree import ElementTree as ET

EXT = frozenset(('flac,mp3,m4a,aac,wav,wma,ogg,oga,opus,aif,aiff,alac,'
                 'mp4,m4v,mkv,avi,mov,mpg,mpeg,m2ts,mts,ts,wmv,webm,'
                 'jpg,jpeg,png,bmp,gif,webp').split(','))
PROPS = b'''<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop>
<d:resourcetype/><d:getetag/><d:getcontentlength/><d:getlastmodified/>
<d:getcontenttype/><oc:fileid/><oc:owner-id/><oc:permissions/>
</d:prop></d:propfind>'''
DAV = '{DAV:}'
OC = '{http://owncloud.org/ns}'
ET.register_namespace('d', 'DAV:')


class Problem(Exception):
    pass


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def safe(parts):
    return all(p and p.isprintable() and not p.startswith('.') and '\\' not in p
               and not re.search(r'%[a-fA-F0-9]{2}', p) for p in parts)


def media(name):
    return '.' in name and name.rsplit('.', 1)[-1].lower() in EXT


@dataclass(frozen=True)
class Grant:
    sid: str
    fid: str
    path: tuple
    folder: bool


def allowed(rows, c):
    result = {}
    for s in rows:
        if (not isinstance(s, dict) or str(s.get('share_type')) != '0'
                or s.get('share_with') != c['reader'] or s.get('uid_owner') != c['owner']
                or s.get('uid_file_owner') != c['owner'] or str(s.get('permissions')) != '1'
                or s.get('item_type') not in ('file', 'folder') or s.get('hide_download')
                or not str(s.get('id')).isascii() or not str(s.get('id')).isdigit()
                or not str(s.get('file_source')).isdigit()):
            continue
        attrs = s.get('attributes') or []
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except ValueError:
                continue
        if not isinstance(attrs, list) or any(not isinstance(a, dict) or
                (a.get('scope') == 'permissions' and a.get('key') == 'download'
                 and a.get('value', a.get('enabled')) is not True) for a in attrs):
            continue
        path = s.get('file_target')
        if not isinstance(path, str) or not path.startswith('/'):
            continue
        parts = tuple(path[1:].split('/'))
        folder = s['item_type'] == 'folder'
        if not safe(parts) or (not folder and not media(parts[-1])):
            continue
        # Flatten the recipient's mount path. Never merge two homonymous grants.
        name = parts[-1]
        result[name] = (Grant(str(s['id']), str(s['file_source']), parts, folder)
                        if name not in result else None)
    return {name: g for name, g in result.items() if g}


def read_limited(r):
    data = r.read(16*1024*1024+1)
    if len(data) > 16*1024*1024:
        raise Problem('Слишком большой ответ каталога.')
    return data


class Cloud:
    def __init__(self, c):
        self.c = c
        self.base = c['server'].rstrip('/')
        self.dav = self.base + '/remote.php/dav/files/' + parse.quote(c['reader'], safe='') + '/'
        self.auth = 'Basic ' + base64.b64encode((c['reader']+':'+c['password']).encode()).decode()

    def open(self, url, method, headers, data=None):
        req = request.Request(url, data, method=method, headers={
            'Authorization': self.auth, 'Cache-Control': 'no-cache', **headers})
        return request.build_opener(request.ProxyHandler({}), NoRedirect()).open(req, timeout=20)

    def grants(self):
        endpoint = '/ocs/v2.php/apps/files_sharing/api/v1/shares?shared_with_me=true&format=json'
        with self.open(self.base + endpoint, 'GET', {'OCS-APIRequest':'true',
                                                     'Accept':'application/json'}) as r:
            ocs = json.loads(read_limited(r))['ocs']
        if ocs['meta']['status'] != 'ok' or not isinstance(ocs['data'], list):
            raise Problem('Нет подтверждения прав от Nextcloud.')
        return allowed(ocs['data'], self.c)

    def url(self, parts):
        return self.dav + parse.quote('/'.join(parts))

    def stat(self, grant, tail=(), depth=0):
        if not grant.folder and tail:
            raise Problem('У отдельного файла нет вложений.')
        parts = grant.path + tail
        if not safe(parts):
            raise Problem('Неверный путь.')
        target = self.url(parts)
        with self.open(target, 'PROPFIND', {'Depth':str(depth), 'Content-Type':'application/xml'}, PROPS) as r:
            if r.status != 207:
                raise Problem('Ожидался ответ WebDAV 207.')
            data = read_limited(r)
        if b'<!DOCTYPE' in data.upper():
            raise Problem('Недопустимый XML.')
        base = parse.unquote(parse.urlsplit(target).path)
        found = {}
        for reply in ET.fromstring(data).findall(DAV+'response'):
            href = parse.unquote(parse.urlsplit(reply.findtext(DAV+'href') or '').path,
                                 errors='strict').rstrip('/')
            if href == base:
                key = ''
            elif depth == 1 and href.startswith(base + '/'):
                key = href[len(base)+1:]
                if '/' in key or not safe((key,)):
                    continue
            else:
                continue
            props = {}
            for ps in reply.findall(DAV+'propstat'):
                if ' 200 ' in (ps.findtext(DAV+'status') or '') + ' ':
                    props.update({x.tag:x for x in ps.findall(DAV+'prop/*')})
            def value(k):
                return (props[k].text or '') if k in props else ''
            rt = props.get(DAV+'resourcetype')
            if rt is None or value(OC+'owner-id') != self.c['owner']:
                continue
            perm = value(OC+'permissions')
            if 'G' not in perm or set(perm).intersection('WCKR'):
                continue
            folder = rt.find(DAV+'collection') is not None
            if not key and not tail and (value(OC+'fileid') != grant.fid or folder != grant.folder):
                raise Problem('Объект не совпадает с разрешением.')
            if not folder and not media(key or parts[-1]):
                continue
            if key in found:
                raise Problem('Неоднозначный ответ WebDAV.')
            found[key] = {n:value(DAV+n) for n in ('getetag','getcontentlength','getlastmodified','getcontenttype')}
            found[key]['folder'] = folder
        if '' not in found:
            raise Problem('Объект недоступен.')
        return found

    def resolve(self, parts, depth=0):
        grants = self.grants()
        if not parts:
            rows = {'': {'folder':True}}
            if depth:
                for name, g in grants.items():
                    try:
                        rows[name] = self.stat(g)['']
                    except (Problem, error.HTTPError):
                        continue
            return None, rows
        g = grants.get(parts[0])
        if not g or (len(parts) > 1 and not g.folder):
            raise Problem('Нет разрешения.')
        if len(parts) > 1:
            self.stat(g)
        return g, self.stat(g, parts[1:], depth)


def listing(parts, rows):
    root = ET.Element(DAV+'multistatus')
    for key, item in rows.items():
        names = parts + (key,) if key else parts
        path = '/' + parse.quote('/'.join(names))
        if names and item['folder']:
            path += '/'
        reply = ET.SubElement(root, DAV+'response')
        ET.SubElement(reply, DAV+'href').text = path
        ps = ET.SubElement(reply, DAV+'propstat')
        props = ET.SubElement(ps, DAV+'prop')
        rt = ET.SubElement(props, DAV+'resourcetype')
        if item['folder']:
            ET.SubElement(rt, DAV+'collection')
        for k, v in item.items():
            if k != 'folder' and v:
                ET.SubElement(props, DAV+k).text = v
        ET.SubElement(ps, DAV+'status').text = 'HTTP/1.1 200 OK'
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def dispatch(self):
        self.started = False
        try:
            if not secrets.compare_digest(self.headers.get('X-Bridge-Key',''), self.server.key):
                raise Problem('Отказ.')
            path = parse.unquote(self.path, errors='strict')
            if not path.startswith('/') or '//' in path:
                raise Problem('Неверный путь.')
            parts = tuple(path.strip('/').split('/')) if path != '/' else ()
            if not safe(parts):
                raise Problem('Неверный путь.')
            cloud = self.server.cloud
            if self.command == 'PROPFIND':
                length = int(self.headers.get('Content-Length','0'))
                if not 0 <= length <= 65536:
                    raise Problem('Неверный запрос.')
                self.rfile.read(length)
                depth = self.headers.get('Depth','0')
                if depth not in ('0','1'):
                    raise Problem('Недопустимая глубина.')
                body = listing(parts, cloud.resolve(parts, int(depth))[1])
                self.send_response(207)
                self.send_header('Content-Type','application/xml; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.started = True
                self.wfile.write(body)
                return
            if not parts or not media(parts[-1]):
                raise Problem('Файл недоступен.')
            grant, rows = cloud.resolve(parts)
            item = rows['']
            if item['folder']:
                raise Problem('Папка.')
            headers = {}
            if self.headers.get('Range'):
                if not re.fullmatch(r'bytes=\d+-\d*', self.headers['Range']):
                    raise Problem('Неверный диапазон.')
                headers['Range'] = self.headers['Range']
            etag = item.get('getetag','')
            if re.fullmatch(r'"[^"\r\n]+"', etag):
                headers['If-Match'] = etag
            with cloud.open(cloud.url(grant.path + parts[1:]), self.command, headers) as response:
                if response.status not in (200,206):
                    raise Problem('Файл недоступен.')
                self.send_response(response.status)
                for k in ('Content-Length','Content-Type','Content-Range','Accept-Ranges','Last-Modified','ETag'):
                    if response.getheader(k):
                        self.send_header(k, response.getheader(k))
                self.end_headers()
                self.started = True
                if self.command == 'HEAD':
                    return
                deadline = time.monotonic()+10
                while chunk := response.read(65536):
                    if time.monotonic() >= deadline:
                        if cloud.grants().get(parts[0]) != grant:
                            return
                        deadline = time.monotonic()+10
                    self.wfile.write(chunk)
        except (ConnectionResetError, BrokenPipeError):
            pass
        except (Problem, OSError, HTTPException, ValueError, TypeError, KeyError, ET.ParseError):
            if not self.started:
                self.send_error(404)
        finally:
            self.close_connection = True

    do_PROPFIND = do_GET = do_HEAD = dispatch


@contextlib.contextmanager
def gateway(c):
    with ThreadingHTTPServer(('127.0.0.1',0), Gateway) as srv:
        srv.key = secrets.token_hex(32)
        srv.cloud = Cloud(c)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            yield srv
        finally:
            srv.shutdown()
            t.join()
