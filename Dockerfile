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

# Runtime stage — slim image with only what's needed to run
FROM python:3.12-slim-bookworm

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

ARG USER=app
ARG APP_DIR=/app
ARG DATA_DIR=/data

RUN groupadd -g 61000 ${USER} \
    && useradd -g 61000 -u 61000 -ms /bin/bash -d ${APP_DIR} ${USER} \
    && mkdir -p ${DATA_DIR} \
    && chown -R ${USER}:${USER} ${DATA_DIR}

WORKDIR ${APP_DIR}

COPY --chown=${USER}:${USER} . .

USER ${USER}

EXPOSE 8000

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
CMD ["chill"]
