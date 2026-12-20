#!/usr/bin/env python3
"""Nextcloud → rclone DLNA. Linux, Python 3.10+. AGPL-3.0-or-later."""
import argparse
import base64
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from urllib import error, parse, request
from xml.etree import ElementTree as ET

CONFIG = Path.home() / '.config' / 'nextcloud-dlna' / 'bridge.json'
LAN = [ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')]
PROPS = b'''<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
<d:prop><d:resourcetype/><oc:fileid/><oc:owner-id/><oc:permissions/></d:prop>
</d:propfind>'''
EXT = ('flac,mp3,m4a,aac,wav,wma,ogg,oga,opus,aif,aiff,alac,'
       'mp4,m4v,mkv,avi,mov,mpg,mpeg,m2ts,mts,ts,wmv,webm,'
       'jpg,jpeg,png,bmp,gif,webp')
STOP = threading.Event()


class Problem(Exception):
    pass


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validate(c):
    for k in ('server', 'reader', 'owner', 'folder', 'interface', 'ip', 'name', 'password'):
        v = c.get(k)
        if not isinstance(v, str) or not v or not v.isprintable() or v != v.strip():
            raise Problem('Проверьте поле ' + k)
    u = parse.urlsplit(c['server'])
    if (u.scheme != 'https' or not u.hostname or u.username is not None or u.query or
            u.fragment or '\\' in c['server'] or ' ' in c['server']):
        raise Problem('Укажите основной HTTPS URL Nextcloud без логина и параметров.')
    if c['reader'].lower() == c['owner'].lower():
        raise Problem('Нужна отдельная учётная запись для чтения.')
    if any(x in c['reader'] for x in '/:\\') or c['reader'] in ('.', '..'):
        raise Problem('Некорректный ID служебной записи.')
    if any(p in ('', '.', '..') or '\\' in p for p in c['folder'].split('/')):
        raise Problem('Нужен относительный путь непустой папки, например DLNA.')
    if not any(ipaddress.IPv4Address(c['ip']) in n for n in LAN):
        raise Problem('Укажите частный IPv4-адрес домашнего сервера.')
    if not re.fullmatch(r'[\w.:-]{1,15}', c['interface'], flags=re.ASCII):
        raise Problem('Проверьте имя сетевого интерфейса.')
    if not 1024 <= int(c['port']) <= 65535:
        raise Problem('Порт должен быть в диапазоне 1024–65535.')
    if any(x in c['name'] for x in '<>&'):
        raise Problem('Выберите имя сервера без угловых скобок и амперсанда.')


def url(c):
    return (c['server'].rstrip('/') + '/remote.php/dav/files/' +
            parse.quote(c['reader'], safe='') + '/' + parse.quote(c['folder']) + '/')


def inspect_folder(c):
    auth = base64.b64encode((c['reader'] + ':' + c['password']).encode()).decode()
    req = request.Request(url(c), PROPS, method='PROPFIND', headers={
        'Authorization': 'Basic ' + auth, 'Depth': '0', 'Content-Type': 'application/xml'})
    try:
        with request.build_opener(request.ProxyHandler({}), NoRedirect()).open(req, timeout=12) as r:
            if r.status != 207:
                raise Problem('Ожидался ответ WebDAV 207.')
            data = r.read(262145)
    except error.HTTPError as e:
        raise Problem(f'WebDAV HTTP {e.code}. Проверьте путь, пароль приложения и доступ.') from None
    except error.URLError as e:
        raise Problem(f'Соединение с Nextcloud прервано ({e.reason}).') from None
    if len(data) > 262144 or b'<!DOCTYPE' in data.upper():
        raise Problem('Недопустимый XML от WebDAV.')
    replies = ET.fromstring(data).findall('{DAV:}response')
    if len(replies) != 1:
        raise Problem('Ожидалась ровно одна папка.')
    props = {}
    for ps in replies[0].findall('{DAV:}propstat'):
        if ' 200 ' in (ps.findtext('{DAV:}status') or '') + ' ':
            props.update({x.tag: x for x in ps.findall('{DAV:}prop/*')})
    rt = props.get('{DAV:}resourcetype')
    if rt is None or rt.find('{DAV:}collection') is None:
        raise Problem('Объект не является папкой.')
    def prop(k):
        x = props.get('{http://owncloud.org/ns}' + k)
        return x.text if x is not None and x.text else ''
    if prop('owner-id') != c['owner']:
        raise Problem('Не совпадает владелец папки.')
    fid = prop('fileid')
    if not fid.isdecimal() or ('fileid' in c and fid != c['fileid']):
        raise Problem('Изменился ID папки. Сначала проверьте доступ в Nextcloud.')
    perm = prop('permissions')
    if 'G' not in perm or set(perm).intersection('WCKR'):
        raise Problem('Проверьте права. Разрешите чтение без записи и повторной передачи.')
    return fid


def rclone_env(c):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('RCLONE_')}
    binary = shutil.which('rclone')
    if not binary:
        raise Problem('Установите rclone.')
    masked = subprocess.run([binary, 'obscure', '-', '--config', '/dev/null'],
                            env=env, input=c['password'], text=True,
                            check=True, stdout=subprocess.PIPE).stdout.strip()
    env.update(RCLONE_CONFIG_CLOUD_TYPE='webdav', RCLONE_CONFIG_CLOUD_VENDOR='nextcloud',
               RCLONE_CONFIG_CLOUD_URL=url(c), RCLONE_CONFIG_CLOUD_USER=c['reader'],
               RCLONE_CONFIG_CLOUD_PASS=masked)
    return binary, env


def command(binary, c):
    return [binary, 'serve', 'dlna', 'cloud:', '--config', '/dev/null',
            '--addr', f"{c['ip']}:{c['port']}", '--name', c['name'],
            '--interface', c['interface'], '--announce-interval', '60s',
            '--read-only', '--dir-cache-time', '15s', '--poll-interval', '0',
            '--vfs-cache-mode', 'off', '--buffer-size', '4M',
            '--ignore-case', '--filter', '- .*/**', '--filter', '- .*',
            '--filter', '+ *.{'+EXT+'}', '--filter', '- **']


def save(c):
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=CONFIG.parent, delete=False, encoding='utf8') as f:
        json.dump(c, f, indent=2, ensure_ascii=False)
        f.write('\n')
    os.replace(f.name, CONFIG)


def load():
    with CONFIG.open(encoding='utf8') as f:
        mode = os.fstat(f.fileno())
        if mode.st_uid != os.getuid() or stat.S_IMODE(mode.st_mode) & 0o077:
            raise Problem(f'Проверьте владельца и выполните chmod 600 {CONFIG}')
        c = json.load(f)
    if not c.get('fileid'):
        raise Problem('Сначала выполните init.')
    validate(c)
    return c


def setup():
    def ask(prompt, default=''):
        return input(prompt + (f' [{default}]' if default else '') + ' > ').strip() or default
    if CONFIG.exists() and ask('Заменить текущие настройки? Введите ДА') != 'ДА':
        return
    c = dict(server=ask('URL Nextcloud, например https://cloud.example.org'),
             owner=ask('ID владельца папки'), reader=ask('ID служебной записи', 'dlna'),
             folder=ask('Путь в файлах служебной записи без начального /', 'DLNA'),
             interface=ask('Интерфейс для SSDP, например enp3s0'),
             ip=ask('Локальный IPv4 этого Linux-сервера'), port=int(ask('Порт', '7879')),
             name=ask('Название в меню устройств', 'Nextcloud Media'),
             password=getpass.getpass('Пароль приложения служебной записи > '))
    validate(c)
    c['fileid'] = inspect_folder(c)
    print(f"Проверена папка {c['folder']} (ID {c['fileid']}) владельца {c['owner']}.")
    print('Устройства с сетевым доступом к DLNA смогут читать и копировать медиа.')
    if ask('Сохранить настройки? Введите ДА') == 'ДА':
        save(c)
        print(f'Настройки сохранены в {CONFIG}. Для запуска используйте run.')


def check(c):
    inspect_folder(c)
    binary, env = rclone_env(c)
    subprocess.run([binary, 'lsf', 'cloud:', '--config', '/dev/null', '--max-depth', '1',
                    '--retries', '1', '--low-level-retries', '1'], env=env,
                   check=True, stdout=subprocess.DEVNULL)
    print('WebDAV, владелец, ID, права и чтение каталога через rclone проверены.')


def supervise(c, args, env, interval=15):
    with subprocess.Popen(args, env=env) as proc:
        try:
            while not STOP.is_set():
                for _ in range(interval):
                    if STOP.wait(1):
                        return
                    if proc.poll() is not None:
                        raise Problem(f'rclone завершился с кодом {proc.returncode}.')
                inspect_folder(c)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


def serve(c):
    socket.if_nametoindex(c['interface'])
    inspect_folder(c)
    binary, env = rclone_env(c)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    supervise(c, command(binary, c), env)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['init', 'check', 'run'])
    args = p.parse_args()
    try:
        if args.action == 'init':
            setup()
        else:
            (check if args.action == 'check' else serve)(load())
    except (OSError, Problem, ValueError, KeyError, ET.ParseError, subprocess.SubprocessError) as e:
        print('Ошибка:', e, file=sys.stderr)
        sys.exit(1)
