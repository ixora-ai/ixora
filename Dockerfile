# Builder stage — full image with all build tools for source compilation
# (needed on ppc64le where pre-built wheels don't exist for many packages)
FROM python:3.12-bookworm AS builder

RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.local/bin:$PATH"

WORKDIR /build
COPY requirements.txt ./
# Install primp from IBM's ppc64le wheel index (no PyPI wheel for Power), then the rest
RUN uv pip install primp --extra-index-url=https://wheels.developerfirst.ibm.com/ppc64le/linux-1.0.0 --system \
    && uv pip sync requirements.txt --system

# Runtime stage — slim image with only what's needed to run
FROM python:3.12-slim-bookworm

# Copy installed packages from builder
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

# Copy app code
COPY --chown=${USER}:${USER} . .

USER ${USER}

EXPOSE 8000

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
CMD ["chill"]
