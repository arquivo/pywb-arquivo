"""Record with a pywb FrontEndApp loaded from the save instance config (gevent,
recorder calling the internal warcserver on localhost, live_url_filter),
run in a subprocess by test_live_connect_guard_record.py, as pywb's gevent
monkey patching must not leak into the other tests.

Prints a JSON object with the results. With ``--no-filter``, the config's
live_url_filter is removed, to check that the test reproduces the requests.
"""
from gevent import monkey; monkey.patch_all()  # noqa: E702, as pywb.apps.frontendapp

import glob
import gzip
import ipaddress
import json
import os
import sys
import time

from unittest.mock import patch
from werkzeug.test import Client
from werkzeug.wrappers import Response

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_test_utils import FakeDNS, LocalServer, PUBLIC_IP, ROOT_DIR, RedirectConnections  # noqa: E402


def read_warcs(collections_root):
    data = b''
    for name in glob.glob(os.path.join(collections_root, '*', 'archive', '*.warc.gz')):
        with gzip.open(name) as fh:
            data += fh.read()
    return data


def main(work_dir, no_filter=False):
    from pywb.apps.frontendapp import FrontEndApp

    # recorded into a directory collection, like save/collections/save
    collections_root = os.path.join(work_dir, 'collections')
    for name in ('archive', 'indexes'):
        os.makedirs(os.path.join(collections_root, 'save', name))

    custom_config = {'collections_root': collections_root, 'debug': False}
    if no_filter:
        custom_config['live_url_filter'] = None

    results = {}

    dns = FakeDNS({
        'public.example.com': [PUBLIC_IP],
        # rebinding domain: public address on the first lookup, loopback next
        'rebind.example.com': [[PUBLIC_IP], ['127.0.0.1']],
        'www.arquivo.pt': [PUBLIC_IP],
    })
    with LocalServer(files={'/page': b'PUBLIC PAGE', '/arquivo': b'ARQUIVO PAGE'}) as server, \
            patch('socket.getaddrinfo', dns), RedirectConnections(server.port) as redirect:
        app = FrontEndApp(config_file=os.path.join(ROOT_DIR, 'save', 'config.yaml'),
                          custom_config=custom_config)
        client = Client(app, Response)

        public = client.get('/save/record/id_/http://public.example.com:%d/page' % server.port)
        results['public_status'] = public.status_code
        results['public_body'] = public.get_data(as_text=True)

        arquivo = client.get('/save/record/id_/http://www.arquivo.pt:%d/arquivo' % server.port)
        results['arquivo_status'] = arquivo.status_code

        rebind = client.get('/save/record/id_/http://rebind.example.com:%d/secret' % server.port)
        results['rebind_status'] = rebind.status_code
        results['rebind_body_has_secret'] = b'INTERNAL SECRET' in rebind.get_data()

        # wait for the recorder to write and close the WARC
        for _ in range(50):
            warcs = read_warcs(collections_root)
            if b'PUBLIC PAGE' in warcs:
                break
            time.sleep(0.1)

        results['warc_has_public_page'] = b'PUBLIC PAGE' in warcs
        results['warc_has_arquivo_page'] = b'ARQUIVO PAGE' in warcs
        results['warc_has_secret'] = b'INTERNAL SECRET' in warcs
        results['server_paths'] = server.paths
        # not the recorder calls to the internal warcserver on localhost
        results['connected_to'] = [addr for addr in redirect.addresses
                                   if not ipaddress.ip_address(addr).is_loopback]
        results['rebind_lookups'] = dns.lookups_for('rebind.example.com')

    print(json.dumps(results))


if __name__ == '__main__':
    main(sys.argv[1], no_filter='--no-filter' in sys.argv[2:])
