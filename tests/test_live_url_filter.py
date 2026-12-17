"""The ``live_url_filter`` of the save and patching instances, pywb's built-in
filter, with the Arquivo.pt blocked domains and networks of their config."""
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest
import yaml

from pywb.warcserver.http import BlockedConnectionError, DefaultAdapters
from pywb.warcserver.liveurlfilter import LiveUrlFilter


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REAL_GETADDRINFO = socket.getaddrinfo

PUBLIC_IP = '93.184.215.14'


def load_filter_config(instance):
    with open(os.path.join(ROOT_DIR, instance, 'config.yaml')) as fh:
        return yaml.safe_load(fh)['live_url_filter']


CONFIG = load_filter_config('save')


@pytest.fixture
def live_url_filter():
    LiveUrlFilter.init(CONFIG)
    yield LiveUrlFilter.func
    LiveUrlFilter.init(None)


def test_same_config_on_save_and_patching():
    assert load_filter_config('patching') == CONFIG


def test_connection_guard_enabled(live_url_filter):
    assert DefaultAdapters.live_adapter.guarded
    assert LiveUrlFilter.func is not None


@pytest.mark.parametrize('addr', [
    PUBLIC_IP,
    '2606:2800:21f:cb07:6820:80da:af6b:8b2c',
    # next to the Arquivo.pt networks
    '194.210.235.64',
    '2001:690:a00:103a::1',
    # NAT64 of a public address
    '64:ff9b::5db8:d70e',
])
def test_allowed_address(live_url_filter, addr):
    assert live_url_filter.is_ip_blocked(addr) is False


@pytest.mark.parametrize('addr', [
    # private, loopback, link-local, cgnat, unspecified, reserved, multicast
    '10.0.0.1',
    '172.16.5.4',
    '192.168.1.1',
    '127.0.0.1',
    '169.254.169.254',
    '100.64.0.1',
    '0.0.0.0',
    '240.0.0.1',
    '224.0.0.1',
    '::1',
    '::',
    'fe80::1',
    'fe80::1%eth0',
    'fc00::1',
    'fec0::1',
    '4000::1',
    # IPv4 embedded in IPv6
    '::ffff:10.0.0.1',
    '2002:a00:1::1',
    '64:ff9b::a00:1',
    '64:ff9b:1::a00:1',
    '::127.0.0.1',
    '::ffff:0:a00:1',
    # Arquivo.pt public networks
    '194.210.235.1',
    '194.210.235.63',
    '2001:690:a00:1039::1',
    '::ffff:194.210.235.10',
])
def test_blocked_address(live_url_filter, addr):
    assert live_url_filter.is_ip_blocked(addr) is True


@pytest.mark.parametrize('url, allowed', [
    ('http://arquivo.pt/', False),
    ('https://ARQUIVO.PT./', False),
    ('http://backend.arquivo.pt:8080/', False),
    ('http://user:pass@sub.arquivo.pt/', False),
    ('http://www.notarquivo.pt/', True),
    ('http://arquivo.pt.example.com/', True),
])
def test_blocked_domain(live_url_filter, url, allowed):
    assert LiveUrlFilter.is_allowed(url, {'url': url, 'load_url': url, 'is_live': '1'}) is allowed


class FakeDNS(object):
    """``socket.getaddrinfo`` replacement, ``hosts`` maps a host name to a list
    of answers, one per lookup (the last one is repeated), like a DNS
    rebinding domain with TTL 0. Other hosts use the real resolver."""
    def __init__(self, hosts):
        self.hosts = hosts
        self.lookups = 0

    def __call__(self, host, port, family=0, type=0, proto=0, flags=0):
        if host not in self.hosts:
            return REAL_GETADDRINFO(host, port, family, type, proto, flags)

        answers = self.hosts[host]
        ips = answers[min(self.lookups, len(answers) - 1)]
        self.lookups += 1
        return [(socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '',
                 (ip, port or 0, 0, 0) if ':' in ip else (ip, port or 0))
                for ip in ips]


@pytest.fixture
def server():
    """http server on 127.0.0.1, standing in for an internal service"""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'INTERNAL SECRET')

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.requests = requests
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def live_get(url):
    return DefaultAdapters.live_adapter.poolmanager.urlopen('GET', url, retries=False)


@pytest.mark.parametrize('answers', [
    # DNS rebinding: public on the first lookup, loopback when connecting
    [[PUBLIC_IP], ['127.0.0.1']],
    # one of the addresses is internal
    [[PUBLIC_IP, '127.0.0.1']],
])
def test_connection_blocked(live_url_filter, server, answers):
    dns = FakeDNS({'internal.example.com': answers})
    with patch('socket.getaddrinfo', dns), pytest.raises(BlockedConnectionError):
        live_get('http://internal.example.com:%d/secret' % server.server_port)

    assert server.requests == []


def test_connection_not_blocked_without_filter(server):
    # checks that the server is reachable, so the test above reproduces the request
    dns = FakeDNS({'internal.example.com': [['127.0.0.1']]})
    with patch('socket.getaddrinfo', dns):
        res = live_get('http://internal.example.com:%d/secret' % server.server_port)

    assert res.data == b'INTERNAL SECRET'
    assert server.requests == ['/secret']
