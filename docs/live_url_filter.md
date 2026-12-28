# Live web requests filter

The `save` (ArchivePageNow) and `patching` pywb instances fetch pages from the live web, for any url
requested by a user. Without restrictions, they could be used to request, and record, content from
the Arquivo.pt internal infrastructure or any other host only reachable from the pywb servers
(Server-Side Request Forgery, SSRF), see [security.md](security.md).

To prevent it, those instances use pywb's built-in `live_url_filter`
([webrecorder/pywb#1112](https://github.com/webrecorder/pywb/pull/1112)), see its
[documentation](https://github.com/webrecorder/pywb/blob/main/docs/manual/configuring.rst#filtering-live-web-requests).

## Configuration

It is enabled on the `save` and `patching` `config.yaml`:

```yaml
live_url_filter:
  blocked_domains:
    - arquivo.pt
  # Arquivo.pt public networks
  blocked_networks:
    - 194.210.235.0/26
    - 2001:690:a00:1039::/64
```

| Option             | Description                                                                           |
|--------------------|---------------------------------------------------------------------------------------|
| `blocked_domains`  | live urls whose host is one of these domains, or one of their subdomains, are blocked |
| `blocked_networks` | IPs or CIDRs pywb must not connect to, besides the non public addresses               |
| `allowed_networks` | IPs or CIDRs pywb may connect to, even if not public or in `blocked_networks`         |

Unknown options are an error when pywb starts. The blocked networks must be kept up to date if the
Arquivo.pt addresses change.

## What is blocked

* A live url whose host is a blocked domain, or one of its subdomains: `arquivo.pt` matches
  `www.arquivo.pt`, but not `notarquivo.pt` or `arquivo.pt.example.com`. pywb doesn't request it.
* A connection to the live web whose address isn't public, as reported by Python's `ipaddress`
  (`is_global`): private networks, loopback, link-local (eg. cloud metadata `169.254.169.254`),
  carrier-grade NAT, unspecified, reserved, documentation, ... and multicast addresses. The IPv6
  forms that embed one of those IPv4 addresses are also blocked: IPv4-mapped (`::ffff:127.0.0.1`),
  6to4 (`2002::/16`), Teredo, NAT64 (`64:ff9b::/96`) and the deprecated IPv4-compatible
  (`::127.0.0.1`) and IPv4-translated (`::ffff:0:a.b.c.d`) forms.
* A connection to the live web whose address is in a blocked network.

The addresses are checked when pywb connects, so the check covers IP literals in any notation
(`0x7f000001`, `2130706433`, `127.1`, ...) and every host name. The host is resolved before
connecting, and no connection is made if **any** of its addresses is blocked. The address pywb
connected to is checked again, before anything is sent, against DNS rebinding.

In record mode, a blocked request returns an HTTP 400 error, nothing is recorded and pywb logs a
warning, for the url or for the connection:

```
WARNING:warcserver:live_url_filter blocked: http://www.arquivo.pt/
WARNING:warcserver:live_url_filter blocked: connection to 127.0.0.1:8081 at 127.0.0.1
```

pywb doesn't follow redirects when fetching, the redirect is sent to the browser and the new url is
checked when it is requested.

## Where it is enabled

| pywb instance | `live_url_filter` | Reason                                                                 |
|---------------|-------------------|------------------------------------------------------------------------|
| save          | enabled           | records any url from the live web                                      |
| patching      | enabled           | records missing resources from the Internet Archive and the live web   |
| framed        | disabled          | only loads from the `memento+https://arquivo.pt/wayback/` index        |
| unframed      | disabled          | only loads from the `memento+https://arquivo.pt/wayback/` index        |

The framed and unframed instances don't fetch user provided urls.

### Loading from another web archive

The filter only checks the live web. Loads from a remote web archive set in the config, like the
Internet Archive memento index of `patching`, aren't checked: the web archive host comes from the
config, and the original url of the capture isn't contacted.

## Limitations

The filter is an application level check, it should be complemented by network egress rules on
the save and patching servers:

* **DNS rebinding**: when a host resolves to a public address on the check and to an internal one
  when connecting, the connection is closed before anything is sent, but the internal host still
  sees a connection attempt;
* **Proxies**: with a SOCKS proxy (`SOCKS_HOST`) or an http proxy from the environment
  (`HTTP_PROXY`, `HTTPS_PROXY`), the proxy resolves the host and the addresses aren't checked.
  None is set on `save` or `patching`;
* **Videos**: `youtube-dl` / `yt-dlp` makes its own requests, only the video info url is checked.
  It is not installed on `save` or `patching`.

## Tests

[`tests/test_live_url_filter.py`](../tests/test_live_url_filter.py),
[`tests/test_live_connect_guard.py`](../tests/test_live_connect_guard.py) and
[`tests/test_live_connect_guard_record.py`](../tests/test_live_connect_guard_record.py) check the
`save` and `patching` config with pywb's filter: the blocked urls, domains and addresses, that a
rebinding domain or a host with an internal address doesn't reach a local server, and that
recording on `save` still works. Run them with:

```bash
uv run pytest
```

To check it on a running instance, eg. with `docker compose up`, a blocked url returns an HTTP 400
error and a public url is recorded:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8586/save/record/mp_/http://127.0.0.1/
# 400
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8586/save/record/mp_/https://www.fccn.pt/
# 200
```

The tests and examples must only use generic host names (eg. `backend.example.com`) and
documentation addresses ([RFC 5737](https://www.rfc-editor.org/rfc/rfc5737) IPv4,
`2001:db8::/32` IPv6), never Arquivo.pt server names or internal addresses.
