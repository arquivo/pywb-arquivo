# Security: SSRF protection of save and patching

## The issue

The `save` and `patching` instances request urls chosen by their users:

- `save` fetches a page from the live web and records it in a WARC
  (`/save/record/...`);
- `patching` fills missing resources by fetching them from other web archives
  (eg. the Internet Archive) and from the live web.

Without restrictions, this is a server-side request forgery (SSRF): a user can
make pywb request a service that is only reachable from the server, like
`http://127.0.0.1:8081/`, a host on a private network, a cloud metadata
service (`169.254.169.254`) or the Arquivo.pt internal infrastructure. With
`save` it is worse, as the response is recorded and can then be replayed, so
the internal content is exposed to anyone.

### DNS rebinding

Checking the url before the request is not enough. The check resolves the
host name, then urllib3 resolves it again when connecting. A DNS rebinding
domain, with a TTL of 0, answers a public address to the first lookup and an
internal one (eg. `127.0.0.1`) to the next, so the check sees the public
address and pywb connects to the internal one.

## The fix: pywb's built-in `live_url_filter`

`save` and `patching` use pywb's built-in `live_url_filter`
([webrecorder/pywb#1112](https://github.com/webrecorder/pywb/pull/1112)),
with the Arquivo.pt domain and networks, see
[live_url_filter.md](live_url_filter.md) for the details:

- a live url in a blocked domain, by default `arquivo.pt` and all its
  subdomains, isn't requested;
- the host is resolved before connecting, and no connection is made if any of
  its addresses isn't public (private networks, loopback, link-local,
  carrier-grade NAT, reserved, multicast, ..., including the IPv6 forms that
  embed one of those IPv4 addresses) or is in a blocked network, by default
  the Arquivo.pt public networks;
- against DNS rebinding, the address pywb connected to is checked again, and
  the connection is closed before anything is sent if it is blocked.

The checks are only made on pywb's live web connections. The other requests
keep working: WARC records loaded over http from an internal host, the
remote web archives set in the config, and the recorder calls to the internal
warcserver on `localhost`.

A blocked request isn't retried, and returns an HTTP 400 error in record mode.

## Limitations

- When a host rebinds to an internal address between the check and the
  connection, the internal host sees a connection attempt, closed before
  anything is sent.
- A SOCKS proxy (`SOCKS_HOST`) or an http proxy from the environment
  (`HTTP_PROXY`, `HTTPS_PROXY`) resolves the host on the proxy, so the
  addresses aren't checked. None is set on `save` or `patching`.
- `youtube-dl` / `yt-dlp` makes its own requests after the filter check of the
  video info url. It is not installed on `save` or `patching`.

Network level egress rules on the servers are an additional layer, managed
outside this repository.

## Tests

The tests load the `live_url_filter` of the `save` and `patching` config and
check it with pywb's filter, each blocked request also made without the filter
to show that it reaches a local server:

- [`tests/test_live_url_filter.py`](../tests/test_live_url_filter.py): the
  allowed and blocked urls, loaded as live web urls, and addresses;
- [`tests/test_live_connect_guard.py`](../tests/test_live_connect_guard.py): the
  connection guard, DNS rebinding and hosts with an internal address, and the
  requests it must not affect (the recorder calls to the warcserver, WARC
  records loaded over http);
- [`tests/test_live_connect_guard_record.py`](../tests/test_live_connect_guard_record.py):
  recording with the `save` config, run by
  [`tests/record_app.py`](../tests/record_app.py).

```bash
uv run pytest
```
