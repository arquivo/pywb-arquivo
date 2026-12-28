"""Helpers shared by the live_url_filter tests: the filter config of the save
and patching instances, a fake DNS and a local http server, standing in for
both internal services and public hosts."""
import os
import socket
import threading
import weakref
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import yaml


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REAL_GETADDRINFO = socket.getaddrinfo

PUBLIC_IP = '93.184.215.14'
PUBLIC_IP_2 = '93.184.215.15'
PUBLIC_IPV6 = '2606:2800:21f:cb07:6820:80da:af6b:8b2c'


def load_filter_config(instance):
    with open(os.path.join(ROOT_DIR, instance, 'config.yaml')) as fh:
        return yaml.safe_load(fh)['live_url_filter']


def live_cdx(url):
    return {'url': url, 'load_url': url, 'is_live': 'true'}


def addr_infos(ips, port, type=socket.SOCK_STREAM, proto=0):
    return [(socket.AF_INET6 if ':' in ip else socket.AF_INET, type or socket.SOCK_STREAM, proto, '',
             (ip, port or 0, 0, 0) if ':' in ip else (ip, port or 0))
            for ip in ips]


class FakeDNS(object):
    """``socket.getaddrinfo`` replacement.

    ``hosts`` maps a host name to its addresses, or to a list of answers,
    one per lookup (the last one is repeated), like a DNS rebinding domain
    with TTL 0. Other hosts, except ``localhost``, only resolve IP literals:
    the real DNS is never queried.
    """
    def __init__(self, hosts):
        self.hosts = hosts
        self.lookups = []

    def __call__(self, host, port, family=0, type=0, proto=0, flags=0):
        if host == 'localhost':
            return REAL_GETADDRINFO(host, port, family, type, proto, flags)

        if host not in self.hosts or flags & socket.AI_NUMERICHOST:
            return REAL_GETADDRINFO(host, port, family, type, proto, flags | socket.AI_NUMERICHOST)

        answers = self.hosts[host]
        if answers and isinstance(answers[0], list):
            ips = answers[min(len(self.lookups_for(host)), len(answers) - 1)]
        else:
            ips = answers

        self.lookups.append((host, ips))
        return addr_infos(ips, port, type, proto)

    def lookups_for(self, host):
        return [ips for name, ips in self.lookups if name == host]


class RedirectConnections(object):
    """Patches ``socket.socket``: a connection to one of the ``public``
    addresses (every address if None) goes to the local server instead, and
    the socket reports the public address as its peer, so connections to
    "public" addresses can be tested without network. Addresses in
    ``errors`` raise that exception. Other connections are made as usual.

    ``addresses`` lists every address connected to, in order.
    """
    def __init__(self, local_port, public=(PUBLIC_IP, PUBLIC_IP_2, PUBLIC_IPV6), errors=None):
        self.local_port = local_port
        self.public = public
        self.errors = errors or {}
        self.addresses = []
        self.peers = weakref.WeakKeyDictionary()

    def __enter__(self):
        sock_class = socket.socket
        real_connect = sock_class.connect
        real_getpeername = sock_class.getpeername

        def connect(sock, address):
            self.addresses.append(address[0])
            if address[0] in self.errors:
                raise self.errors[address[0]]

            if self.public is not None and address[0] not in self.public:
                return real_connect(sock, address)

            local = '127.0.0.1' if sock.family == socket.AF_INET else '::ffff:127.0.0.1'
            real_connect(sock, (local, self.local_port))
            self.peers[sock] = address

        def getpeername(sock):
            if sock in self.peers:
                return self.peers[sock]
            return real_getpeername(sock)

        self.patches = [patch.object(sock_class, 'connect', connect),
                        patch.object(sock_class, 'getpeername', getpeername)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *args):
        for p in reversed(self.patches):
            p.stop()


class LocalServer(object):
    """http server on 127.0.0.1, ``files`` maps a path to its content,
    served with Range support, other paths return ``body``."""
    def __init__(self, body=b'INTERNAL SECRET', files=None):
        self.body = body
        self.files = files or {}
        self.requests = []

        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server.requests.append((self.command, self.path, dict(self.headers)))
                content = server.files.get(self.path, server.body)
                status = 200
                range_header = self.headers.get('Range')
                if range_header:
                    start, end = range_header.split('=', 1)[1].split('-')
                    end = int(end) if end else len(content) - 1
                    content = content[int(start):end + 1]
                    status = 206

                self.send_response(status)
                self.send_header('Content-Type', 'text/plain')
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_HEAD = do_GET

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def paths(self):
        return [path for method, path, headers in self.requests]
