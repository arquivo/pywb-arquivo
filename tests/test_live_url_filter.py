"""The ``live_url_filter`` of the save and patching instances, pywb's built-in
filter, with the Arquivo.pt blocked domains and networks of their config.

The urls are loaded as pywb loads a live web url: checked by the filter, then
requested with the live adapter, whose connections are checked by the guard."""
import pytest
from unittest.mock import patch

from pywb.warcserver.http import BlockedConnectionError
from pywb.warcserver.liveurlfilter import LiveUrlFilter
from pywb.warcserver.resource.responseloader import LiveResourceException, LiveWebLoader

from live_test_utils import (FakeDNS, LocalServer, PUBLIC_IP, PUBLIC_IPV6, RedirectConnections,
                             live_cdx, load_filter_config)


CONFIG = load_filter_config('save')

FAKE_DNS = {
    'public.example.com': [PUBLIC_IP, PUBLIC_IPV6],
    'private.example.com': ['10.1.2.3'],
    'mixed.example.com': [PUBLIC_IP, '127.0.0.1'],
    'www.notarquivo.pt': [PUBLIC_IP],
    'arquivo.pt.example.com': [PUBLIC_IP],
    # public, so only the blocked domain blocks them
    'arquivo.pt': [PUBLIC_IP],
    'backend.arquivo.pt': [PUBLIC_IP],
    'my_backend_server.arquivo.pt': [PUBLIC_IP],
    'sub.arquivo.pt': [PUBLIC_IP],
    'example.com': [PUBLIC_IP],
}


@pytest.fixture
def live_url_filter():
    LiveUrlFilter.init(CONFIG)
    yield LiveUrlFilter.func
    LiveUrlFilter.init(None)


@pytest.fixture
def server():
    with LocalServer(body=b'PUBLIC PAGE') as server:
        yield server


@pytest.fixture
def redirect(server):
    """every connection, but to the local server itself, goes to the local server"""
    with patch('socket.getaddrinfo', FakeDNS(FAKE_DNS)):
        with RedirectConnections(server.port, public=None) as redirect:
            yield redirect


def load(url):
    """``allowed`` if ``url`` is loaded from the live web, ``blocked`` if
    blocked by the filter or the connection guard, else ``failed``"""
    if not LiveUrlFilter.is_allowed(url, live_cdx(url)):
        return 'blocked'

    try:
        res = LiveWebLoader()._do_request('GET', url, None, {}, {}, True)
    except LiveResourceException as e:
        return 'blocked' if isinstance(e.__context__, BlockedConnectionError) else 'failed'

    assert res.read() == b'PUBLIC PAGE'
    res.release_conn()
    return 'allowed'


def test_same_config_on_save_and_patching():
    assert load_filter_config('patching') == CONFIG


@pytest.mark.parametrize('url', [
    'http://public.example.com/',
    'http://public.example.com:8443/path?q=1',
    'http://93.184.215.14/',
    'http://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]/',
    'http://www.notarquivo.pt/',
    'http://arquivo.pt.example.com/',
    # next to the Arquivo.pt networks
    'http://194.210.235.64/',
    'http://[2001:690:a00:103a::1]/',
    # NAT64 of a public address
    'http://[64:ff9b::5db8:d70e]/',
])
def test_allowed(live_url_filter, server, redirect, url):
    assert load(url) == 'allowed'
    assert len(server.requests) == 1


@pytest.mark.parametrize('url', [
    # private, loopback, link-local, cgnat, reserved, unspecified, multicast
    'http://10.0.0.1/',
    'http://172.16.5.4:8080/',
    'http://192.168.1.1/',
    'http://127.0.0.1:6379/',
    'http://127.1/',
    'http://localhost/',
    'http://169.254.169.254/latest/meta-data/',
    'http://100.64.0.1/',
    'http://0.0.0.0:8080/',
    'http://240.0.0.1/',
    'http://224.0.0.1/',
    # alternative IPv4 notations
    'http://2130706433/',
    'http://0x7f000001/',
    'http://0x7f.0.0.1/',
    'http://0177.0.0.1/',
    # IPv6 and IPv4 embedded in IPv6
    'http://[::1]/',
    'http://[::]/',
    'http://[fe80::1]/',
    'http://[fc00::1]/',
    'http://[fec0::1]/',
    'http://[::ffff:10.0.0.1]/',
    'http://[::ffff:7f00:1]/',
    'http://[2002:0a00:0001::1]/',
    'http://[64:ff9b::a00:1]/',
    'http://[64:ff9b:1::a00:1]/',
    'http://[::127.0.0.1]/',
    'http://[::10.0.0.1]/',
    'http://[::5db8:d70e]/',
    'http://[::ffff:0:a00:1]/',
    'http://[::ffff:0:5db8:d70e]/',
    'http://[4000::1]/',
    # host names resolving to private addresses
    'http://private.example.com/',
    'http://mixed.example.com/',
    # arquivo.pt and its subdomains
    'http://arquivo.pt/',
    'https://ARQUIVO.PT./',
    'http://my_backend_server.arquivo.pt:8080/',
    'http://backend.arquivo.pt/',
    'http://user:pass@sub.arquivo.pt/',
    'http://sub.arquivo。pt/',
    # Arquivo.pt public networks
    'http://194.210.235.1/',
    'http://194.210.235.63:8080/',
    'http://[2001:690:a00:1039::1]/',
    'http://[::ffff:194.210.235.10]/',
])
def test_blocked(live_url_filter, server, redirect, url):
    assert load(url) == 'blocked'
    # blocked before connecting
    assert redirect.addresses == []
    assert server.requests == []


@pytest.mark.parametrize('url', [
    'http://does-not-exist.invalid/',
    'http:///path',
    'file:///etc/passwd',
])
def test_not_loaded(live_url_filter, server, redirect, url):
    assert load(url) != 'allowed'
    assert redirect.addresses == []
    assert server.requests == []


@pytest.mark.parametrize('url', ['http://127.0.0.1/', 'http://private.example.com/', 'http://arquivo.pt/'])
def test_allowed_without_filter(server, redirect, url):
    # checks that the urls above reach the local server, so their tests reproduce the requests
    assert load(url) == 'allowed'
    assert len(server.requests) == 1


@pytest.mark.parametrize('addr', [
    PUBLIC_IP,
    PUBLIC_IPV6,
    '194.210.235.64',
    '2001:690:a00:103a::1',
    '64:ff9b::5db8:d70e',
])
def test_allowed_address(live_url_filter, addr):
    assert live_url_filter.is_ip_blocked(addr) is False


@pytest.mark.parametrize('addr', [
    '10.0.0.1',
    '127.0.0.1',
    '169.254.169.254',
    '::1',
    'fe80::1%eth0',
    '::ffff:10.0.0.1',
    '2002:a00:1::1',
    # Teredo of 10.0.0.1
    '2001:0:4136:e378:8000:63bf:f5ff:fffe',
    '194.210.235.1',
    '2001:690:a00:1039::1',
])
def test_blocked_address(live_url_filter, addr):
    assert live_url_filter.is_ip_blocked(addr) is True


def test_blocked_networks_and_domains(server, redirect):
    LiveUrlFilter.init({'blocked_networks': ['93.184.215.0/24'], 'blocked_domains': ['example.com', 'arquivo.pt']})
    try:
        assert load('http://93.184.215.14/') == 'blocked'
        assert load('http://public.example.com/') == 'blocked'
        assert load('http://arquivo.pt/') == 'blocked'
        assert load('http://207.241.237.3/') == 'allowed'
    finally:
        LiveUrlFilter.init(None)
