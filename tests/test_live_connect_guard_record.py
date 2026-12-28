"""Recording on the save instance, with its live_url_filter config, see record_app.py"""
import json
import os
import subprocess
import sys

from live_test_utils import PUBLIC_IP, ROOT_DIR


TESTS_DIR = os.path.dirname(os.path.abspath(__file__))


def record(tmp_path, *args):
    out = subprocess.run([sys.executable, os.path.join(TESTS_DIR, 'record_app.py'), str(tmp_path)] + list(args),
                         cwd=os.path.join(ROOT_DIR, 'save'), env=dict(os.environ, PYTHONPATH=ROOT_DIR),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1]), out.stderr


def test_record_without_filter(tmp_path):
    # the requests reach the local server, so the test below reproduces them
    results, stderr = record(tmp_path, '--no-filter')

    assert results['arquivo_status'] == 200
    assert results['rebind_status'] == 200
    assert results['rebind_body_has_secret'] is True
    assert results['warc_has_arquivo_page'] is True
    assert results['warc_has_secret'] is True
    assert results['server_paths'] == ['/page', '/arquivo', '/secret']


def test_record_with_filter(tmp_path):
    results, stderr = record(tmp_path)

    # a public page is still recorded, through the recorder calls to the internal warcserver on localhost
    assert results['public_status'] == 200
    assert results['public_body'] == 'PUBLIC PAGE'
    assert results['warc_has_public_page'] is True

    # arquivo.pt is blocked by the filter, on a public address
    assert results['arquivo_status'] == 400
    assert results['warc_has_arquivo_page'] is False

    # a rebinding domain is allowed by the filter, but the connection is blocked
    assert results['rebind_status'] == 400
    assert results['rebind_body_has_secret'] is False
    assert results['warc_has_secret'] is False
    assert results['rebind_lookups'] == [[PUBLIC_IP], ['127.0.0.1']]

    assert results['server_paths'] == ['/page']
    assert results['connected_to'] == [PUBLIC_IP]

    assert 'live_url_filter blocked: http://www.arquivo.pt' in stderr
    assert 'live_url_filter blocked: connection to rebind.example.com' in stderr
