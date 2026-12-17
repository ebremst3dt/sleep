# PomeGrant: the web app, and the login in front of rolekeeper's API. Build it from the
# root of the repository, because it uses the types of the rest of it:
# The base of the last stage is only for amd64, which a Mac has to ask for:
#   docker build --platform linux/amd64 -f gui/Dockerfile -t rolekeeper-gui .

FROM --platform=$BUILDPLATFORM node:22-slim AS web
WORKDIR /web
COPY gui/web/package.json gui/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY gui/web/ ./
RUN npm run build

FROM artifactory.kim.karolinska.se/kar-local-docker/kardapp/kim-base-images/kim-python-3-13:latest AS base

FROM base AS packages
USER 0
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_SYSTEM_CERTS=1 \
    UV_PYTHON_DOWNLOADS=never
COPY gui/requirements.txt ./
RUN uv venv /opt/venv \
    && uv pip install --python /opt/venv -r requirements.txt

FROM base
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    POME_STATIC_DIR=/app/static
WORKDIR /app
COPY --from=packages /opt/venv /opt/venv
COPY *.py ./
COPY postgres ./postgres
COPY reconciling ./reconciling
COPY storing ./storing
COPY gui/__init__.py ./gui/__init__.py
COPY gui/server ./gui/server
COPY --from=web /web/dist ./static
USER 2401:2401
EXPOSE 8100
CMD ["uvicorn", "gui.server.app:app", "--host", "0.0.0.0", "--port", "8100"]
