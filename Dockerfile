FROM python:3.12-slim-bookworm

# Install uv (matches what agnohq/python:3.12 provided)
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -LsSf https://astral.sh/uv/install.sh | sh \
    && mv /root/.local/bin/uv /usr/local/bin/uv \
    && mv /root/.local/bin/uvx /usr/local/bin/uvx \
    && apt-get purge -y curl \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Environment variables that actually matter
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

ARG USER=app
ARG APP_DIR=/app
ARG DATA_DIR=/data

# Create user
RUN groupadd -g 61000 ${USER} \
    && useradd -g 61000 -u 61000 -ms /bin/bash -d ${APP_DIR} ${USER} \
    && mkdir -p ${DATA_DIR} \
    && chown -R ${USER}:${USER} ${DATA_DIR}

WORKDIR ${APP_DIR}

# Install dependencies first (better layer caching)
# Build tools needed for packages without pre-built ppc64le wheels (httptools, etc.)
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc g++ python3-dev make autoconf automake libtool \
    && uv pip sync requirements.txt --system \
    && apt-get purge -y gcc g++ python3-dev make autoconf automake libtool \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Copy app code
COPY --chown=${USER}:${USER} . .

USER ${USER}

EXPOSE 8000

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
CMD ["chill"]