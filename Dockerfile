# Builder stage — bookworm has build tools as fallback for source compilation
FROM python:3.12-bookworm AS builder

RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.local/bin:$PATH"

ARG PPC64LE_WHEELS=""

WORKDIR /build

# Layer 1: Heavy native extensions (changes rarely, expensive on ppc64le QEMU)
COPY requirements-heavy.txt ./
RUN if [ -n "$PPC64LE_WHEELS" ]; then \
      uv pip install -r requirements-heavy.txt \
        --extra-index-url="$PPC64LE_WHEELS" \
        --index-strategy unsafe-best-match \
        --system; \
    else \
      uv pip install -r requirements-heavy.txt --system; \
    fi

# Layer 2: Everything else (changes on normal dep updates)
COPY requirements.txt ./
RUN if [ -n "$PPC64LE_WHEELS" ]; then \
      uv pip sync requirements.txt \
        --extra-index-url="$PPC64LE_WHEELS" \
        --index-strategy unsafe-best-match \
        --system; \
    else \
      uv pip sync requirements.txt --system; \
    fi

# Node stage — install ibmi CLI in a slim Node image
FROM node:20-slim AS node-builder
# Install in separate steps — combined install hoists shared deps (e.g. zod)
# only under @ibm/ibmi-mcp-server's tree, leaving @ibm/ibmi-cli unable to
# resolve its imports at runtime.
RUN npm install -g @ibm/ibmi-mcp-server
RUN npm install -g @ibm/ibmi-cli

# Runtime stage — slim image with only what's needed to run
FROM python:3.12-slim-bookworm

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy Node.js runtime + ibmi CLIs from node stage. COPY dereferences npm's
# bin symlinks, so recreate them by hand against the copied node_modules tree.
COPY --from=node-builder /usr/local/bin/node /usr/local/bin/node
COPY --from=node-builder /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/@ibm/ibmi-cli/dist/index.js /usr/local/bin/ibmi \
    && ln -s ../lib/node_modules/@ibm/ibmi-mcp-server/dist/index.js /usr/local/bin/ibmi-mcp-server

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

ARG USER=app
ARG APP_DIR=/app
ARG DATA_DIR=/data

RUN groupadd -g 61000 ${USER} \
    && useradd -g 61000 -u 61000 -ms /bin/bash -d ${APP_DIR} ${USER} \
    && mkdir -p ${DATA_DIR} \
    && mkdir -p ${APP_DIR}/.ixora/user_tools \
    && chown -R ${USER}:${USER} ${DATA_DIR} ${APP_DIR}/.ixora

WORKDIR ${APP_DIR}

COPY --chown=${USER}:${USER} . .

USER ${USER}

EXPOSE 8000

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
CMD ["chill"]
