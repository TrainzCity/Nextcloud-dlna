#!/usr/bin/env python3
"""Verify the bridge from another machine on the same network. Python 3.10+."""
import argparse
from http.client import HTTPConnection
from ipaddress import IPv4Address
import socket
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, urljoin

SERVICE = 'urn:schemas-upnp-org:service:ContentDirectory:1'
GROUP = ('239.255.255.250', 1900)


def discover(client, server, port):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((client, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(client))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
               'MAN: "ssdp:discover"\r\nMX: 2\r\n'
               'ST: urn:schemas-upnp-org:device:MediaServer:1\r\n\r\n')
        sock.sendto(msg.encode(), GROUP)
        end = time.monotonic() + 4
        while time.monotonic() < end:
            sock.settimeout(max(0.01, end - time.monotonic()))
            try:
                packet, (addr, _) = sock.recvfrom(8192)
            except TimeoutError:
                break
            if addr == server and f'http://{server}:{port}/'.encode() in packet.lower():
                return True
    return False


def catalog(host, port):
    def getxml(path, body=None):
        conn = HTTPConnection(host, port, timeout=12)
        try:
            headers = {'SOAPAction': '"'+SERVICE+'#Browse"', 'Content-Type': 'text/xml; charset=utf-8'}
            conn.request('POST' if body else 'GET', path, body, headers if body else {})
            r = conn.getresponse()
            if r.status != 200:
                raise ValueError(f'{path} HTTP {r.status}')
            xml = r.read(1024*1024)
            if b'<!DOCTYPE' in xml.upper():
                raise ValueError('DTD')
            return ET.fromstring(xml)
        finally:
            conn.close()
    root = getxml('/rootDesc.xml')
    print('DLNA:', root.findtext('.//{*}friendlyName'))
    ctrl = next((s.findtext('{*}controlURL') for s in root.findall('.//{*}service')
                 if s.findtext('{*}serviceType') == SERVICE), None)
    if not ctrl:
        raise ValueError('ContentDirectory отсутствует')
    path = urlsplit(urljoin('/rootDesc.xml', ctrl)).path
    body = f'''<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
    <s:Body><u:Browse xmlns:u="{SERVICE}"><ObjectID>0</ObjectID>
    <BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter><StartingIndex>0</StartingIndex>
    <RequestedCount>10</RequestedCount><SortCriteria/></u:Browse></s:Body></s:Envelope>'''
    reply = getxml(path, body.encode())
    print('Объектов в корне:', reply.findtext('.//{*}TotalMatches'))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('server', type=IPv4Address)
    p.add_argument('--port', default=7879, type=int)
    p.add_argument('--client', type=IPv4Address, help='IPv4 тестового ПК для проверки SSDP')
    args = p.parse_args()
    try:
        if args.client:
            ok = discover(str(args.client), str(args.server), args.port)
            print('SSDP:', 'обнаружен' if ok else 'нет ответа за 4 с')
        catalog(str(args.server), args.port)
    except (OSError, ValueError, ET.ParseError) as exc:
        raise SystemExit(f'Ошибка проверки: {exc}')
