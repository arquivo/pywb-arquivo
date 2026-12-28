"""The connection guard of pywb's built-in live_url_filter, set up by the
save and patching config: the live adapter checks the addresses it connects
to, so a host resolving to a blocked address, or rebinding to one, is
blocked even if its url is allowed."""
import logging
import socket
from io import BytesIO

import pytest
import requests
from unittest.mock import patch
from urllib3 import PoolManager
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError
from urllib3.poolmanager import pool_classes_by_scheme
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter
from werkzeug.test import Client
from werkzeug.wrappers import Response

from pywb.indexer.cdxindexer import write_cdx_index
from pywb.utils.loaders import BlockLoader
from pywb.warcserver.http import (BlockedConnectionError, DefaultAdapters, GuardedConnectionMixin,
                                  GuardedHTTPConnection, GuardedHTTPConnectionPool,
                                  GuardedHTTPSConnectionPool)
from pywb.warcserver.liveurlfilter import LiveUrlFilter
from pywb.warcserver.resource.responseloader import LiveResourceException, LiveWebLoader
from pywb.warcserver.warcserver import WarcServer

from live_test_utils import (FakeDNS, LocalServer, PUBLIC_IP, PUBLIC_IP_2, PUBLIC_IPV6,
                             RedirectConnections, load_filter_config)


CONFIG = load_filter_config('save')

GUARDED_POOL_CLASSES = {'http': GuardedHTTPConnectionPool, 'https': GuardedHTTPSConnectionPool}


@pytest.fixture
def live_url_filter():
    LiveUrlFilter.init(CONFIG)
    yield LiveUrlFilter.func
    LiveUrlFilter.init(None)


@pytest.fixture
def server():
    with LocalServer() as server:
        yield server


@pytest.fixture
def dns():
    dns = FakeDNS({
        'public.example.com': [PUBLIC_IP],
        'multi.example.com': [PUBLIC_IP, PUBLIC_IP_2, PUBLIC_IPV6],
        'mixed.example.com': [PUBLIC_IP, PUBLIC_IP_2, PUBLIC_IPV6, '127.0.0.1', '10.1.2.3', '192.168.0.1'],
        # rebinding domain: public address on the first lookup, loopback next
        'rebind.example.com': [[PUBLIC_IP], ['127.0.0.1']],
        'internal.example.com': ['127.0.0.1'],
        # host resolving to a blocked address, like the arcproxy hosts
        'backend.arquivo.pt': ['127.0.0.1'],
    })
    with patch('socket.getaddrinfo', dns):
        yield dns


@pytest.fixture
def redirect(server):
    with RedirectConnections(server.port) as redirect:
        yield redirect


@pytest.fixture
def restore_pywb():
    live_adapter = DefaultAdapters.live_adapter
    remote_adapter = DefaultAdapters.remote_adapter
    yield
    DefaultAdapters.live_adapter = live_adapter
    DefaultAdapters.remote_adapter = remote_adapter
    LiveUrlFilter.init(None)


def live_get(url):
    """request ``url`` as pywb does for a live load"""
    return LiveWebLoader()._do_request('GET', url, None, {}, {}, True)


def assert_blocked_logged(caplog, host):
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(m.startswith('live_url_filter blocked: connection to ' + host) for m in messages), messages


# Installation
def test_installed_on_live_adapter(live_url_filter):
    assert DefaultAdapters.live_adapter.poolmanager.pool_classes_by_scheme == GUARDED_POOL_CLASSES
    assert GuardedConnectionMixin.is_ip_blocked == live_url_filter.is_ip_blocked


def test_not_installed_without_live_url_filter():
    # framed, unframed and check don't configure the filter
    LiveUrlFilter.init(None)
    assert GuardedConnectionMixin.is_ip_blocked is None


def test_urllib3_default_pool_classes_not_changed(live_url_filter):
    assert pool_classes_by_scheme['http'].__name__ == 'HTTPConnectionPool'
    assert pool_classes_by_scheme['https'].__name__ == 'HTTPSConnectionPool'
    assert PoolManager().pool_classes_by_scheme is pool_classes_by_scheme


def test_installed_on_adapters_created_later(restore_pywb):
    # WarcServer replaces both adapters when the config has a certificates section
    WarcServer(config_file=None, custom_config={
        'certificates': {'cert_reqs': 'CERT_REQUIRED'},
        'live_url_filter': CONFIG,
        'enable_auto_colls': False,
    })
    assert DefaultAdapters.live_adapter.cert_reqs == 'CERT_REQUIRED'
    assert DefaultAdapters.live_adapter.poolmanager.pool_classes_by_scheme == GUARDED_POOL_CLASSES
    assert GuardedConnectionMixin.is_ip_blocked is not None


# DNS rebinding
def test_connection_not_blocked_without_guard(dns, server):
    # checks that the server is reachable, so the tests below reproduce the requests
    res = live_get('http://internal.example.com:%d/secret' % server.port)
    assert res.status == 200
    assert res.read() == b'INTERNAL SECRET'
    assert server.paths == ['/secret']


def test_rebinding_blocked(live_url_filter, dns, server, caplog):
    url = 'http://rebind.example.com:%d/' % server.port
    assert LiveUrlFilter.is_allowed(url, {'url': url, 'is_live': 'true'}) is True

    with pytest.raises(LiveResourceException) as e:
        live_get(url)

    assert isinstance(e.value.__context__, BlockedConnectionError)
    assert server.requests == []
    # one lookup by the guard, one when connecting, not retried
    assert dns.lookups_for('rebind.example.com') == [[PUBLIC_IP], ['127.0.0.1']]
    assert_blocked_logged(caplog, 'rebind.example.com:%d at 127.0.0.1' % server.port)


def test_rebinding_blocked_live_index_session(live_url_filter, dns, server, caplog):
    # LiveIndexSource sends a HEAD request with a session using the live adapter
    sesh = requests.Session()
    sesh.mount('http://', DefaultAdapters.live_adapter)

    with pytest.raises(BlockedConnectionError):
        sesh.head('http://rebind.example.com:%d/' % server.port)

    assert server.requests == []
    assert_blocked_logged(caplog, 'rebind.example.com')


@pytest.mark.parametrize('answers', [
    # DNS rebinding: public on the first lookup, loopback when connecting
    [[PUBLIC_IP], ['127.0.0.1']],
    # one of the addresses is internal
    [[PUBLIC_IP, '127.0.0.1']],
])
def test_connection_blocked(live_url_filter, server, answers):
    dns = FakeDNS({'internal.example.com': answers})
    with patch('socket.getaddrinfo', dns), pytest.raises(BlockedConnectionError):
        DefaultAdapters.live_adapter.poolmanager.urlopen(
            'GET', 'http://internal.example.com:%d/secret' % server.port, retries=False)

    assert server.requests == []


@pytest.mark.parametrize('host', ['internal.example.com', '127.0.0.1', 'localhost', '[::1]', '0x7f.1', '2130706433'])
def test_blocked_hosts(live_url_filter, dns, server, host):
    with pytest.raises(LiveResourceException):
        live_get('http://%s:%d/' % (host, server.port))

    assert server.requests == []


def test_blocked_error(live_url_filter, dns, server, caplog):
    pool = GuardedHTTPConnectionPool('internal.example.com', server.port, retries=False)
    with pytest.raises(BlockedConnectionError) as e:
        pool.urlopen('GET', '/', retries=False)

    assert str(e.value) == 'Blocked by live_url_filter'
    assert_blocked_logged(caplog, 'internal.example.com:%d at 127.0.0.1' % server.port)


def test_mixed_addresses_blocked(live_url_filter, dns, server, redirect):
    # one blocked address blocks the host, before connecting to the public ones
    with pytest.raises(LiveResourceException):
        live_get('http://mixed.example.com:%d/' % server.port)

    assert redirect.addresses == []
    assert server.requests == []


# Allowed connections
def test_public_host_connects(live_url_filter, dns, server, redirect):
    res = live_get('http://public.example.com:%d/path?q=1' % server.port)
    assert res.status == 200
    assert res.read() == b'INTERNAL SECRET'

    assert redirect.addresses == [PUBLIC_IP]
    # the connection keeps the host name
    assert server.requests[0][1] == '/path?q=1'
    assert server.requests[0][2]['Host'] == 'public.example.com:%d' % server.port


def test_public_ip_literal_connects(live_url_filter, dns, server, redirect):
    res = live_get('http://%s:%d/' % (PUBLIC_IP, server.port))
    assert res.status == 200
    assert redirect.addresses == [PUBLIC_IP]


def test_multiple_addresses_next_public(live_url_filter, dns, server, redirect):
    # the first public address refuses the connection, the next public is tried
    redirect.errors[PUBLIC_IP] = ConnectionRefusedError('refused')
    res = live_get('http://multi.example.com:%d/' % server.port)
    assert res.status == 200
    assert redirect.addresses == [PUBLIC_IP, PUBLIC_IP_2]


def test_multiple_addresses_all_public_fail(live_url_filter, dns, server, redirect):
    for addr in (PUBLIC_IP, PUBLIC_IP_2, PUBLIC_IPV6):
        redirect.errors[addr] = ConnectionRefusedError('refused')

    conn = GuardedHTTPConnection('multi.example.com', server.port)
    with pytest.raises(NewConnectionError) as e:
        conn.connect()

    assert 'Failed to establish a new connection' in str(e.value)
    assert redirect.addresses == [PUBLIC_IP, PUBLIC_IP_2, PUBLIC_IPV6]
    assert server.requests == []


def test_connect_timeout(live_url_filter, dns, server, redirect):
    redirect.errors[PUBLIC_IP] = socket.timeout('timed out')
    conn = GuardedHTTPConnection('public.example.com', 80, timeout=2)
    with pytest.raises(ConnectTimeoutError) as e:
        conn.connect()

    assert 'Connection to public.example.com timed out. (connect timeout=2)' in str(e.value)


def test_host_not_resolved(live_url_filter, dns):
    def not_found(*args, **kwargs):
        raise socket.gaierror(socket.EAI_NONAME, 'Name or service not known')

    with patch('socket.getaddrinfo', not_found):
        conn = GuardedHTTPConnection('notfound.example.com', 80)
        with pytest.raises(NewConnectionError):
            conn.connect()


def test_https_keeps_host_name(live_url_filter, dns, server, redirect):
    # TLS SNI and the certificate host name check use the host name, not the address
    with patch('urllib3.connection.ssl_wrap_socket', side_effect=RuntimeError('stop')) as wrap:
        with pytest.raises(RuntimeError):
            DefaultAdapters.live_adapter.poolmanager.urlopen(
                'GET', 'https://public.example.com:%d/' % server.port, retries=False)

    assert redirect.addresses == [PUBLIC_IP]
    assert wrap.call_args[1]['server_hostname'] == 'public.example.com'

    pool = DefaultAdapters.live_adapter.poolmanager.connection_from_url('https://public.example.com/')
    assert isinstance(pool, GuardedHTTPSConnectionPool)
    assert pool.host == 'public.example.com'


# Requests that must not be affected
def test_recorder_localhost_not_affected(live_url_filter, dns, server):
    # the recorder and rewriter call the internal warcserver on localhost with requests
    url = 'http://localhost:%d/coll/resource/postreq?param.recorder.coll=coll' % server.port
    res = requests.request('GET', url)
    assert res.status_code == 200
    assert res.content == b'INTERNAL SECRET'

    assert requests.Session().get_adapter(url).poolmanager.pool_classes_by_scheme is pool_classes_by_scheme


def test_http_loader_archive_path_not_affected(live_url_filter, dns, server):
    # WARC records loaded from an http:// archive path (arcproxy), on a host
    # resolving to a blocked address, use HttpLoader with its own session
    server.files['/arcproxy/test.warc.gz'] = b'0123456789WARC RECORD'
    url = 'http://backend.arquivo.pt:%d/arcproxy/test.warc.gz' % server.port

    assert BlockLoader().load(url, 10, 11).read() == b'WARC RECORD'
    assert server.requests[-1][2]['Range'] == 'bytes=10-20'

    # the same host is blocked for live loads
    with pytest.raises(LiveResourceException):
        live_get(url)


def write_warc(tmp_path):
    warc = BytesIO()
    writer = WARCWriter(warc, gzip=True)
    http_headers = StatusAndHeaders('200 OK', [('Content-Type', 'text/plain')], protocol='HTTP/1.0')
    writer.write_record(writer.create_warc_record('http://example.com/', 'response',
                                                  payload=BytesIO(b'ARCHIVED PAGE'),
                                                  http_headers=http_headers))

    index = tmp_path / 'index.cdxj'
    with open(str(index), 'wb') as out:
        write_cdx_index(out, BytesIO(warc.getvalue()), 'test.warc.gz', cdxj=True)

    return warc.getvalue(), index


def test_warcserver_http_archive_path_not_affected(dns, server, tmp_path, restore_pywb):
    # a collection with an http:// archive path, as used to load WARC records from arcproxy
    warc, index = write_warc(tmp_path)
    server.files['/arcproxy/test.warc.gz'] = warc

    app = WarcServer(config_file=None, custom_config={
        'collections': {'arc': {
            'index_paths': str(index),
            'archive_paths': 'http://backend.arquivo.pt:%d/arcproxy/' % server.port,
        }},
        'live_url_filter': CONFIG,
        'enable_auto_colls': False,
    })
    assert GuardedConnectionMixin.is_ip_blocked is not None

    res = Client(app, Response).get('/arc/resource?url=http://example.com/')

    assert res.status_code == 200
    assert b'ARCHIVED PAGE' in res.data
    assert server.requests[-1][1] == '/arcproxy/test.warc.gz'
    assert server.requests[-1][2]['Range'].startswith('bytes=0-')
