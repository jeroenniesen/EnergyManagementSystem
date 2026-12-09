# syntax=docker/dockerfile:1.7
# EMS relay image (#499): nginx (SNI router) + Caddy (relay TLS) + frps (tunnels) + the relay app,
# supervised by `ems-relay container`. Multi-arch (linux/amd64, linux/arm64).
#
# frps and Caddy are pinned and verified against the upstream checksum files kept in
# container/*.sha256|sha512 (update both version and checksums together).

ARG PYTHON_IMAGE=python:3.12-slim-bookworm

# ---------------------------------------------------------------- pinned upstream binaries
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS fetch
ARG TARGETARCH
ARG FRP_VERSION=0.72.0
ARG CADDY_VERSION=2.11.9
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /fetch
COPY container/frp.sha256 container/caddy.sha512 ./
RUN set -eu; \
    frp="frp_${FRP_VERSION}_linux_${TARGETARCH}.tar.gz"; \
    caddy="caddy_${CADDY_VERSION}_linux_${TARGETARCH}.tar.gz"; \
    curl -fsSLO "https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${frp}"; \
    curl -fsSLO "https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}/${caddy}"; \
    grep " ${frp}\$" frp.sha256 | sha256sum -c -; \
    grep " ${caddy}\$" caddy.sha512 | sha512sum -c -; \
    tar -xzf "${frp}" --strip-components=1 "frp_${FRP_VERSION}_linux_${TARGETARCH}/frps"; \
    tar -xzf "${caddy}" caddy; \
    install -m 0755 frps caddy /usr/local/bin/

# ---------------------------------------------------------------- relay app
FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY ems_relay ./ems_relay
RUN uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.source="https://github.com/jeroenniesen/EnergyManagementSystem" \
      org.opencontainers.image.description="EMS relay: SNI-passthrough remote access for EMS Minis" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx libnginx-mod-stream tini ca-certificates \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled /etc/nginx/conf.d \
    && groupadd --system --gid 10001 relay \
    && useradd --system --uid 10001 --gid relay --home-dir /data --shell /usr/sbin/nologin relay \
    && mkdir -p /data /run/ems-relay && chown relay:relay /data /run/ems-relay
COPY --from=fetch /usr/local/bin/frps /usr/local/bin/caddy /usr/local/bin/
COPY --from=build /opt/venv /opt/venv
COPY container/nginx.conf container/Caddyfile container/frps.toml.tmpl \
     container/tls-acme.caddy container/tls-internal.caddy /etc/ems-relay/

ENV PATH=/opt/venv/bin:$PATH \
    HOME=/data \
    XDG_DATA_HOME=/data \
    XDG_CONFIG_HOME=/run/ems-relay/xdg \
    RELAY_NGINX_MAP=/run/ems-relay/minis.map \
    RELAY_NGINX_RELOAD_CMD="nginx -e stderr -c /etc/ems-relay/nginx.conf -s reload" \
    RELAY_TLS_MODE=acme \
    PYTHONUNBUFFERED=1

USER relay
VOLUME ["/data"]
# 8443: nginx SNI router (publish as 443). 7000: frps control channel (TLS).
EXPOSE 8443 7000
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD ["ems-relay", "healthcheck"]
ENTRYPOINT ["tini", "--", "ems-relay"]
CMD ["container"]
