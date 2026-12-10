"""Limit the captures read by pywb's fuzzy match fallback
(arquivo/pwa-technologies#1693).

When an exact lookup misses, pywb queries the index again with
``matchType=prefix`` and the filters of the matching fuzzy rule, limited to
``fuzzy_search_limit`` (100) results. The filters run before the limit, so
when no capture under the prefix matches, every capture under it is read.
Widget urls with millions of captures under the same path then keep a uWSGI
worker at 100% CPU for minutes per request.

:func:`install`, called by the :mod:`pywb_arquivo.wayback` WSGI application,
makes the fuzzy query stop after ``fuzzy_scan_limit`` captures, before any
filter, and log a warning when it does. A fuzzy match is still found among
the first ``fuzzy_scan_limit`` captures under the prefix. The limit is read
from the ``default_filters`` of the pywb rules file, as
``fuzzy_search_limit``, and is :data:`FUZZY_SCAN_LIMIT` if it isn't set.

pywb versions with ``fuzzy_scan_limit`` (``CDXQuery.scan_limit``) do the
same, and :func:`install` does nothing on them.
"""
import logging

from pywb.warcserver.index import aggregator, cdxops
from pywb.warcserver.index.fuzzymatcher import FuzzyMatcher
from pywb.warcserver.index.query import CDXQuery


logger = logging.getLogger(__name__)

# captures read at most by a fuzzy match query, about 0.5 s of CPU. A ZipNum
# query reads as many on its first page, with 3000-line blocks and pywb's
# default max_blocks (10)
FUZZY_SCAN_LIMIT = '30000'

# internal param of the fuzzy query with its scan limit, as on pywb
SCAN_LIMIT_PARAM = '_scan_limit'


def cdx_scan_limit(cdx_iter, scan_limit, query):
    """Read at most ``scan_limit`` captures of ``cdx_iter``, before they are
    filtered."""
    for scanned, cdx in enumerate(cdx_iter):
        if scanned == scan_limit:
            logger.warning('Index query stopped after reading %d captures: url=%s matchType=%s filter=%s',
                           scan_limit, query.url, query.match_type, query.filters)
            return

        yield cdx


def install():
    """Limit the captures read by the pywb fuzzy match queries."""
    if hasattr(CDXQuery, 'scan_limit'):
        return

    process_cdx = cdxops.process_cdx
    if getattr(process_cdx, '_scan_limit_installed', False):
        return

    def process_cdx_with_scan_limit(cdx_iter, query):
        scan_limit = query.params.get(SCAN_LIMIT_PARAM)
        if scan_limit:
            cdx_iter = cdx_scan_limit(cdx_iter, int(scan_limit), query)

        return process_cdx(cdx_iter, query)

    get_fuzzy_match = FuzzyMatcher.get_fuzzy_match

    def get_fuzzy_match_with_scan_limit(self, urlkey, url, params):
        res = get_fuzzy_match(self, urlkey, url, params)
        scan_limit = self.default_filters.get('fuzzy_scan_limit', FUZZY_SCAN_LIMIT)
        if res and scan_limit:
            # after the request params, so that they can't raise or remove it
            res[1][SCAN_LIMIT_PARAM] = scan_limit

        return res

    process_cdx_with_scan_limit._scan_limit_installed = True
    # the aggregators call the process_cdx imported into their module
    cdxops.process_cdx = aggregator.process_cdx = process_cdx_with_scan_limit
    FuzzyMatcher.get_fuzzy_match = get_fuzzy_match_with_scan_limit
