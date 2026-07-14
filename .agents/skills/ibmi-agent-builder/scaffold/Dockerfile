# IBM i Agent Workbench — API image.
#
# Three stages:
#   1. python-deps  — install the workbench's Python dependencies with uv
#   2. ibmi-cli     — install the standalone @ibm/ibmi-cli npm package
#   3. runtime      — slim Python image combining both; `ibmi` on PATH
#
# The CLI and @ibm/ibmi-mcp-server release in lockstep, so IBMI_CLI_VERSION
# tracks an ibmi-mcp-server tag (without the `v`).

# ── Stage 1: Python dependencies ─────────────────────────────────────────────
FROM python:3.12-bookworm AS python-deps
RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.local/bin:${PATH}"
WORKDIR /build
COPY requirements.txt ./
RUN uv pip install --system -r requirements.txt

# ── Stage 2: ibmi CLI ────────────────────────────────────────────────────────
FROM node:20-slim AS ibmi-cli
ARG IBMI_CLI_VERSION=0.5.1
RUN npm install -g "@ibm/ibmi-cli@${IBMI_CLI_VERSION}"

# ── Stage 3: runtime ─────────────────────────────────────────────────────────
FROM python:3.12-slim-bookworm

# Python deps
COPY --from=python-deps /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=python-deps /usr/local/bin /usr/local/bin

# Node runtime + ibmi CLI (COPY dereferences npm's bin symlink, so recreate it)
COPY --from=ibmi-cli /usr/local/bin/node /usr/local/bin/node
COPY --from=ibmi-cli /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/@ibm/ibmi-cli/dist/index.js /usr/local/bin/ibmi

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY . .

EXPOSE 8000

# compose.yaml overrides this with a --reload variant for local development.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
