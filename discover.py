"""Discover advertised Yandex speakers without changing their state."""
import argparse
import json
import socket
import ssl
import base64
import os
import ipaddress
import time
from zeroconf import Zeroconf, ServiceBrowser, IPVersion

SERVICE = "_yandexio._tcp.local."


def check_service(host, port):
    # Local discovery only. No credentials; the speaker certificate is not verified.
    if not ipaddress.ip_address(host).is_private:
        return {'error': 'Expected LAN address'}
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    key = base64.b64encode(os.urandom(16)).decode()
    request = (f'GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n'
               f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n')
    with socket.create_connection((host, port), timeout=4) as sock:
        with ctx.wrap_socket(sock) as tls:
            tls.sendall(request.encode())
            with tls.makefile('rb') as stream:
                status = stream.readline(512).decode(errors='replace').strip()
                headers = {}
                for _ in range(40):
                    line = stream.readline(1024).strip()
                    if not line:
                        break
                    k, _, v = line.partition(b':')
                    headers[k.lower()] = v.strip()
            return dict(tls=tls.version(), status=status,
                        server=headers.get(b'server', b'').decode(errors='replace'))


def discover(interface, seconds):
    found = {}

    def on_change(zeroconf, service_type, name, state_change):
        if state_change.name == 'Removed':
            found.pop(name, None)
            return
        info = zeroconf.get_service_info(service_type, name, timeout=1800)
        if not info:
            return
        props = {k.decode(errors='replace'): (v or b'').decode(errors='replace')
                 for k, v in info.properties.items()}
        found[name] = dict(addresses=info.parsed_addresses(IPVersion.V4Only),
                           port=info.port, fields=list(props),
                           metadata={k:v for k,v in props.items() if k.lower() in
                           ('platform','model','version','firmware','deviceplatform','softwareversion','fwversion')})

    with Zeroconf(interfaces=[interface], ip_version=IPVersion.V4Only) as zc:
        browser = ServiceBrowser(zc, SERVICE, handlers=[on_change])
        time.sleep(seconds)
        browser.cancel()
    return list(found.values())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('interface', help='Local Wi-Fi IPv4 address')
    parser.add_argument('--seconds', default=5, type=float)
    args = parser.parse_args()
    devices = discover(args.interface, args.seconds)
    for device in devices:
        if device['metadata'].get('platform') == 'cucumber' and device['addresses']:
            try:
                device['connection'] = check_service(device['addresses'][0], device['port'])
            except OSError as err:
                device['error'] = str(err)
    print(json.dumps(devices, indent=2))

