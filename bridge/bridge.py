#!/usr/bin/env python3
"""Nextcloud → rclone DLNA. Linux, Python 3.10+. AGPL-3.0-or-later."""
import argparse
from shares import Cloud, Problem, gateway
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
from urllib import parse
from xml.etree import ElementTree as ET

CONFIG = Path.home() / '.config' / 'nextcloud-dlna' / 'bridge.json'
LAN = [ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')]
STOP = threading.Event()


def validate(c):
    for k in ('server', 'reader', 'owner', 'interface', 'ip', 'name', 'password'):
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
    if c.get('mode') != 'direct-shares-v2' or 'folder' in c:
        raise Problem('Нужна настройка режима отдельных разрешений через init.')
    if not any(ipaddress.IPv4Address(c['ip']) in n for n in LAN):
        raise Problem('Укажите частный IPv4-адрес домашнего сервера.')
    if not re.fullmatch(r'[\w.:-]{1,15}', c['interface'], flags=re.ASCII):
        raise Problem('Проверьте имя сетевого интерфейса.')
    if not 1024 <= int(c['port']) <= 65535:
        raise Problem('Порт должен быть в диапазоне 1024–65535.')
    if any(x in c['name'] for x in '<>&'):
        raise Problem('Выберите имя сервера без угловых скобок и амперсанда.')


def rclone_env(srv):
    binary = shutil.which('rclone')
    if not binary:
        raise Problem('Установите rclone.')
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('RCLONE_')}
    env.update(NO_PROXY='127.0.0.1', no_proxy='127.0.0.1',
               RCLONE_CONFIG_CLOUD_TYPE='webdav', RCLONE_CONFIG_CLOUD_VENDOR='other',
               RCLONE_CONFIG_CLOUD_URL=f'http://127.0.0.1:{srv.server_port}/',
               RCLONE_CONFIG_CLOUD_HEADERS='X-Bridge-Key,'+srv.key)
    return binary, env


def command(binary, c):
    return [binary, 'serve', 'dlna', 'cloud:', '--config', '/dev/null',
            '--addr', f"{c['ip']}:{c['port']}", '--name', c['name'],
            '--interface', c['interface'], '--announce-interval', '60s',
            '--read-only', '--dir-cache-time', '0s', '--poll-interval', '0',
            '--vfs-cache-mode', 'off', '--buffer-size', '0',
            '--low-level-retries', '1', '--retries','1']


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
    validate(c)
    return c


def setup():
    def ask(prompt, default=''):
        return input(prompt + (f' [{default}]' if default else '') + ' > ').strip() or default
    if CONFIG.exists() and ask('Заменить текущие настройки? Введите ДА') != 'ДА':
        return
    c = dict(server=ask('URL Nextcloud, например https://cloud.example.org'),
             owner=ask('ID владельца медиа'), reader=ask('ID служебной записи', 'dlna'),
             mode='direct-shares-v2',
             interface=ask('Интерфейс для SSDP, например enp3s0'),
             ip=ask('Локальный IPv4 этого Linux-сервера'), port=int(ask('Порт', '7879')),
             name=ask('Название в меню устройств', 'Nextcloud Media'),
             password=getpass.getpass('Пароль приложения служебной записи > '))
    validate(c)
    print('Режим публикации всех прямых разрешений на чтение от указанного владельца.')
    preview(c)
    print('Устройства с сетевым доступом к DLNA смогут читать и копировать медиа.')
    if ask('Сохранить настройки? Введите ДА') == 'ДА':
        save(c)
        print(f'Настройки сохранены в {CONFIG}. Для запуска используйте run.')


def preview(c):
    rows = Cloud(c).resolve((), 1)[1]
    print('Доступно объектов в корне:', len(rows)-1)
    for name, item in rows.items():
        if name:
            print('  ', name + ('/' if item['folder'] else ''))


def check(c):
    preview(c)
    with gateway(c) as srv:
        binary, env = rclone_env(srv)
        subprocess.run([binary, 'lsf', 'cloud:', '--config', '/dev/null', '--max-depth', '1',
                        '--retries', '1', '--low-level-retries', '1'], env=env,
                       check=True, stdout=subprocess.DEVNULL)
    print('Проверены OCS и чтение каталога через rclone.')


def serve(c):
    socket.if_nametoindex(c['interface'])
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    Cloud(c).grants()
    with gateway(c) as srv:
        binary, env = rclone_env(srv)
        with subprocess.Popen(command(binary, c), env=env) as proc:
            try:
                while not STOP.wait(1):
                    if proc.poll() is not None:
                        raise Problem(f'rclone завершился с кодом {proc.returncode}.')
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()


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
