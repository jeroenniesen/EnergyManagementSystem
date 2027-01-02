# Production image (SPEC §11). Reproducible from uv.lock: `uv sync --frozen` installs the exact
# resolved versions, never a fresh resolve, so the image can't silently drift from what was tested.
# `docker build .` is CI-tested (B-44).

# Stage 1 — build the React/Vite SPA (output: ems/web/static/dist).
FROM node:22-slim AS frontend
WORKDIR /app
COPY ems/web/frontend/package.json ems/web/frontend/package-lock.json ems/web/frontend/
RUN cd ems/web/frontend && npm ci
COPY ems/web/frontend ems/web/frontend
RUN cd ems/web/frontend && npm run build

# Stage 2 — lean Python 3.12 runtime serving the API + the built SPA (no runtime CDN).
FROM python:3.12-slim
ARG EMS_REVISION=unknown
LABEL org.opencontainers.image.revision="$EMS_REVISION"
LABEL org.ems.core.protocol="1" org.ems.update="1" org.ems.trial="full-1" org.ems.mini="1"
WORKDIR /app

# Official static-binary install method (no pip/pipx bootstrap needed). Pinned — not :latest —
# so the "reproducible from uv.lock" claim holds for the builder too (supply-chain review);
# bump deliberately alongside the local uv version.
COPY --from=ghcr.io/astral-sh/uv:0.11.25 /uv /usr/local/bin/uv

# Dependency layer first (cache-friendly): resolved *exactly* from uv.lock, never re-resolved
# (--frozen) and without the dev group (pytest/ruff). All runtime deps ship prebuilt wheels for
# manylinux/amd64+arm64 (checked against uv.lock), so no compiler toolchain is needed here.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY ems ./ems
COPY config.yaml ./config.yaml
COPY scripts ./scripts
RUN uv sync --frozen --no-dev && install -d -o 65532 -g 65532 -m 0700 /var/lib/ems
COPY --from=frontend /app/ems/web/static/dist ./ems/web/static/dist

# A private checkout (umask 077) gives COPY root-only files. Keep root ownership
# and grant Core's group read/traverse access inside the image only. Never touch
# the data volume. Test the final tree with the same identity as managed Core.
RUN chgrp -R 65532 ems scripts config.yaml pyproject.toml uv.lock && chmod -R u=rwX,g=rX,o= ems scripts config.yaml pyproject.toml uv.lock
USER 65532:65532
RUN .venv/bin/python -B -c 'import ems, ems.config' && \
    test -r ems/main.py && test -r scripts/pilot.yaml && test -r scripts/container-watch.yaml && \
    test -r pyproject.toml && test -r uv.lock && test -r config.yaml && test -r ems/web/static/dist/index.html && test ! -w ems/main.py
# Preserve the original default for the dev entrypoint and derived build stages.
# Both managed Core and the isolated compose pilot explicitly run as 65532:65532.
USER root

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8080
CMD ["python", "-m", "ems.main"]
