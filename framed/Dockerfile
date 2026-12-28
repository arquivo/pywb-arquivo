# Ruffle, the Flash Player emulator injected on the replayed pages (inject_scripts on config.yaml).
# To upgrade, change the version and the sha256 of the web-selfhosted zip of the release:
# https://github.com/ruffle-rs/ruffle/releases
FROM python:3.14.8 AS ruffle
ARG RUFFLE_VERSION=0.8.0
ADD --checksum=sha256:9c08a0220a79dbe410435499d576d7ce6d0f146b4691ceb1e4e4d46ed2cf0bc4 \
    https://github.com/ruffle-rs/ruffle/releases/download/v${RUFFLE_VERSION}/ruffle-${RUFFLE_VERSION}-web-selfhosted.zip \
    /ruffle.zip
RUN python -m zipfile -e /ruffle.zip /ruffle

FROM python:3.14.8

COPY --from=ghcr.io/astral-sh/uv:0.12.21 /uv /bin/

# install the dependencies locked on the repository uv.lock (uv_project build context)
# on a virtual environment outside the application folder, used by uwsgi.ini
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never
ENV VIRTUAL_ENV=/opt/venv
ENV PATH=/opt/venv/bin:$PATH

# base location for application source code
WORKDIR /app

RUN --mount=type=bind,from=uv_project,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,from=uv_project,source=uv.lock,target=uv.lock \
    uv sync --locked --no-dev --no-install-project

# copy everything else the current folder has on a different docker stage
COPY . .
COPY --from=pywb_arquivo . pywb_arquivo/
COPY --from=ruffle /ruffle static/js/ruffle/

# Expose the http port
ARG HTTP_PORT=8081
ENV HTTP_PORT=$HTTP_PORT
EXPOSE $HTTP_PORT

# Expose the socker port
ARG SOCKET_PORT=8181
ENV SOCKET_PORT=$SOCKET_PORT
EXPOSE $SOCKER_PORT

# Startup uwsgi
CMD ["uwsgi", "--ini", "uwsgi.ini"]
