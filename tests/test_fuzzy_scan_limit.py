import logging

import pytest

from pywb.utils.canonicalize import canonicalize
from pywb.warcserver.index import aggregator, cdxops
from pywb.warcserver.index.aggregator import SimpleAggregator
from pywb.warcserver.index.fuzzymatcher import FuzzyMatcher
from pywb.warcserver.index.indexsource import BaseIndexSource
from pywb.warcserver.index.query import CDXQuery

from pywb_arquivo import fuzzy_scan_limit
from pywb_arquivo.fuzzy_scan_limit import install


SCAN_LIMIT = 50

RULES = """
default_filters:
    fuzzy_search_limit: '100'
{0}
    not_exts: []
    mimes: []
    url_normalize: []

rules:
    - url_prefix: 'com,example)/widget'
      fuzzy_lookup:
          - href
"""

URL = 'http://example.com/widget?href=http://example.org/page'

MATCH_URL = URL + '&width=100'

# install() does nothing on a pywb with its own fuzzy_scan_limit
without_pywb_scan_limit = pytest.mark.skipif(hasattr(CDXQuery, 'scan_limit'),
                                             reason='pywb has fuzzy_scan_limit')


def widget_url(i):
    return 'http://example.com/widget?href=http://example.org/other{0:05d}'.format(i)


class WidgetSource(BaseIndexSource):
    """``count`` captures under the fuzzy match prefix of URL, and a capture
    matching the fuzzy filter of URL at position ``match_at``, if set.
    Counts the captures read."""

    def __init__(self, count, match_at=None):
        self.count = count
        self.match_at = match_at
        self.read = 0

    def load_index(self, params):
        # nothing for the exact lookup, to fall back to the fuzzy match
        if params.get('matchType', 'exact') == 'exact':
            return iter([])

        return self._iter_captures()

    def _iter_captures(self):
        for i in range(self.count):
            self.read += 1
            url = MATCH_URL if i == self.match_at else widget_url(i)
            yield {'urlkey': canonicalize(url), 'url': url}


@pytest.fixture
def installed():
    process_cdx = cdxops.process_cdx
    get_fuzzy_match = FuzzyMatcher.get_fuzzy_match
    install()
    yield
    cdxops.process_cdx = aggregator.process_cdx = process_cdx
    FuzzyMatcher.get_fuzzy_match = get_fuzzy_match


def make_fuzzy(tmp_path, scan_limit=SCAN_LIMIT):
    path = tmp_path / 'rules.yaml'
    line = "    fuzzy_scan_limit: '{0}'".format(scan_limit) if scan_limit is not None else ''
    path.write_text(RULES.format(line))
    return FuzzyMatcher(str(path))


def lookup(fuzzy, source, **params):
    params.update({'url': URL, 'key': canonicalize(URL)})
    cdx_iter, errs = fuzzy(SimpleAggregator({'source': source}), params)
    return [cdx['url'] for cdx in cdx_iter]


def test_no_match_stops_at_scan_limit(installed, tmp_path, caplog):
    source = WidgetSource(1000)
    with caplog.at_level(logging.WARNING, logger=fuzzy_scan_limit.__name__):
        assert lookup(make_fuzzy(tmp_path), source) == []

    # one more capture is read, to know that there are more
    assert source.read == SCAN_LIMIT + 1
    assert 'Index query stopped after reading {0} captures'.format(SCAN_LIMIT) in caplog.text
    assert 'url=http://example.com/widget?' in caplog.text


def test_match_within_scan_limit(installed, tmp_path):
    source = WidgetSource(1000, match_at=SCAN_LIMIT - 1)
    assert lookup(make_fuzzy(tmp_path), source) == [MATCH_URL]


def test_match_after_scan_limit(installed, tmp_path):
    source = WidgetSource(1000, match_at=SCAN_LIMIT)
    assert lookup(make_fuzzy(tmp_path), source) == []


def test_fewer_captures_than_scan_limit(installed, tmp_path, caplog):
    source = WidgetSource(SCAN_LIMIT, match_at=SCAN_LIMIT - 1)
    with caplog.at_level(logging.WARNING, logger=fuzzy_scan_limit.__name__):
        assert lookup(make_fuzzy(tmp_path), source) == [MATCH_URL]

    assert source.read == SCAN_LIMIT
    assert caplog.text == ''


@without_pywb_scan_limit
def test_default_scan_limit(installed, tmp_path):
    # the pywb rules files have no fuzzy_scan_limit
    assert 'fuzzy_scan_limit' not in FuzzyMatcher().default_filters

    scan_limit = int(fuzzy_scan_limit.FUZZY_SCAN_LIMIT)
    source = WidgetSource(scan_limit * 2, match_at=scan_limit)
    assert lookup(make_fuzzy(tmp_path, scan_limit=None), source) == []
    assert source.read == scan_limit + 1


def test_request_params_cant_change_scan_limit(installed, tmp_path):
    fuzzy = make_fuzzy(tmp_path)
    for scan_limit in ('0', '', '1000'):
        source = WidgetSource(1000)
        assert lookup(fuzzy, source, _scan_limit=scan_limit) == []
        assert source.read == SCAN_LIMIT + 1


@without_pywb_scan_limit
def test_not_installed(tmp_path):
    source = WidgetSource(1000, match_at=999)
    assert lookup(make_fuzzy(tmp_path), source) == [MATCH_URL]
    assert source.read == 1000


@without_pywb_scan_limit
def test_install_twice_wraps_once(installed):
    process_cdx = cdxops.process_cdx
    get_fuzzy_match = FuzzyMatcher.get_fuzzy_match
    install()
    assert cdxops.process_cdx is aggregator.process_cdx is process_cdx
    assert FuzzyMatcher.get_fuzzy_match is get_fuzzy_match


def test_exact_lookup_not_limited(installed):
    # only the fuzzy match queries have a scan limit
    source = WidgetSource(1000)
    source.load_index = lambda params: source._iter_captures()
    cdx_iter, errs = SimpleAggregator({'source': source})({'url': URL})
    assert len(list(cdx_iter)) == 1000
