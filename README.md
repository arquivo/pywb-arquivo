## pywb-arquivo

At [Arquivo.pt](https://arquivo.pt) anyone can search for information published since 1996.

One software component, responsible for replaying preserved pages, is the Wayback. [Arquivo.pt](https://arquivo.pt) uses [pywb](https://github.com/webrecorder/pywb) Wayback written in python by Ilya Kreymer.

This repository contains [Arquivo.pt](https://arquivo.pt)'s branding customizations for our instance of pywb.

## Development workflow

This repository uses a single `main` branch.

## Instances

We use different pywb instances for different purposes.

| pywb instance type | port | pywb wayback description                                                      |
|--------------------|------|-------------------------------------------------------------------------------|
| framed             | 8081 | The normal wayback                                                            |
| unframed/noframe   | 8082 | Wayback without the Arquivo.pt branding                                       |
| patching           | 8083 | Wayback that tries to fill missing resources by harvesting from other sources |
| save               | 8586 | Wayback that archives a live page                                             |

## Security

The `save` and `patching` instances fetch urls chosen by their users, from the live web and from other
web archives. To prevent them from requesting (and recording) Arquivo.pt internal infrastructure, they
use pywb's built-in `live_url_filter`, which blocks the Arquivo.pt domain and only connects to public
addresses outside the Arquivo.pt networks.
See [docs/security.md](docs/security.md) for the issue and the fix, and
[docs/live_url_filter.md](docs/live_url_filter.md) for the details of the filter and its configuration.

Run the tests with:

```bash
uv run pytest
```

## Dependencies

All the pywb instances share the same Python version (3.14) and dependencies, defined on the
[`pyproject.toml`](pyproject.toml) and locked on the [`uv.lock`](uv.lock) using [uv](https://docs.astral.sh/uv/).
pywb is installed from its [PyPI](https://pypi.org/project/pywb/) release.

To upgrade the dependencies, change the `pyproject.toml` if needed and run:

```bash
uv lock --upgrade
```

## Development using docker

Build and run using docker compose:

```bash
docker compose build && docker compose up
```

If you want to just run the `framed` pywb instance:

```bash
docker compose run --build --remove-orphans pywb-arquivo-framed
```

## Development using uv

Create the virtual environment with the locked dependencies and activate it.

```bash
uv sync
. .venv/bin/activate
```

## Flash (Ruffle)

The `framed` instance emulates the Flash Player on the replayed pages with [Ruffle](https://ruffle.rs).
The [`framed/Dockerfile`](framed/Dockerfile) downloads the pinned Ruffle release and checks its sha256;
pywb's `inject_scripts` on the [`framed/config.yaml`](framed/config.yaml) adds it to the replayed pages.
To upgrade, change the version and the sha256 on the Dockerfile.

To run the `framed` instance without docker, download it to `framed/static/js/ruffle/`:

```bash
RUFFLE_VERSION=$(sed -n 's/^ARG RUFFLE_VERSION=//p' framed/Dockerfile)
gh release download "v$RUFFLE_VERSION" --repo ruffle-rs/ruffle --pattern '*-web-selfhosted.zip' --output /tmp/ruffle.zip
python -m zipfile -e /tmp/ruffle.zip framed/static/js/ruffle/
```

## Local cdx files

If you prefer to use your local cdx files you need to change the pywb instance `config.yaml` file, for example
[`framed/config.yaml`](framed/config.yaml). `CDX_FOLDER` is the host folder mounted on `/data/indexes_cdx`
(the default path of the cdx indexes on the `config.yaml` files):

```bash
CDX_FOLDER=/my-folder-to/indexes_cdx docker compose run pywb-arquivo-framed
```

## LMDB path index (PoC)

The `framed` and `unframed` instances can resolve the WARC file locations with an LMDB database, one
named database per branch, loaded from the TSV path indexes, instead of the TSV files:

```yaml
archive_paths:
  - lmdb:///data/warcIndex/pathindex.lmdb?db=branchA
  - lmdb:///data/warcIndex/pathindex.lmdb?db=branchB
```

See [docs/lmdb_path_index.md](docs/lmdb_path_index.md) to load the TSV files and to run the benchmark.

## LMDB ZipNum secondary index (PoC)

A `zipnum` index can read its secondary index (`.idx`) from an LMDB database loaded from the `.idx`
file, instead of the binary search over the file; the shards and the `.loc` file are used as before:

```yaml
index:
  type: zipnum
  path: /data/indexes_cdx/RAQ2019/RAQ2019.idx
  lmdb: lmdb:///data/indexes_cdx/idx.lmdb?db=RAQ2019
```

See [docs/lmdb_zipnum_index.md](docs/lmdb_zipnum_index.md) to load the `.idx`, the benchmark and its results.

## Production

For production you need to review the `uwsgi.ini` and `config.yaml` files.

## Performance

The `framed` and `unframed` instances keep the captures read from the index for a url in a uWSGI cache, `pywb-index`,
shared by all the workers, for 60 seconds. The request that follows a `redirect_to_exact` redirect, the lookup of the
original of a revisit and the cdx/timemap queries for the same url then don't read the index again. It is only used for
local indexes (CDX(J) files, folders of them and ZipNum), and captures added to an index can take up to 60 seconds to be
found. The cache uses 128 MB of shared memory for up to 20000 urls; change it with the `INDEX_CACHE` environment
variable, a uWSGI [`cache2`](https://uwsgi-docs.readthedocs.io/en/latest/Caching.html) value named `pywb-index`, or
disable it with `index_cache: false` on the `config.yaml`. See "Index Cache (uWSGI)" on the pywb docs.

ZipNum index blocks are decompressed with [isal](https://pypi.org/project/isal/), about 2.5 times faster than `zlib`.

When a url isn't found, the fuzzy match fallback reads at most 30000 captures under the url prefix, so a prefix with
millions of captures and no match doesn't keep a worker busy for minutes
([`fuzzy_scan_limit`](pywb_arquivo/fuzzy_scan_limit.py)). A fallback that stops there logs a
`Index query stopped after reading 30000 captures` warning with the prefix and the filter of the query.

## Monitoring

Each instance enables the uWSGI stats server on the `/tmp/uwsgi-stats.sock` unix socket (change it with the
`STATS_SOCKET` environment variable), so it isn't reachable from the network. To monitor the uWSGI workers
directly inside the docker container, run [uwsgitop](https://github.com/xrmx/uwsgitop):

```bash
docker compose exec pywb-arquivo-framed uwsgitop /tmp/uwsgi-stats.sock
```

On the `framed` and `unframed` instances, the `caches` section of the stats shows the items, hits, misses and full
counters of the `pywb-index` cache (`--connect-and-read` writes the stats to stderr); the `save` and `patching`
instances don't use this cache:

```bash
docker compose exec pywb-arquivo-framed uwsgi --connect-and-read /tmp/uwsgi-stats.sock 2>&1
```

