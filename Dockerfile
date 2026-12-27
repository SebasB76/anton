# Anton on Hermes Agent's official image: one container, one gateway, all state in the volume /opt/data.
# The base is pinned by digest: a Hermes update reaches Anton only when this line changes and the E2E passes on it.
FROM nousresearch/hermes-agent:latest@sha256:9774f4f39a9bb8c2f68ce728ed5e99ddbad282163be56764afacf88ed952b784

USER root

# The WhatsApp bridge's Node deps: the image ships bridge.js without them.
RUN cd /opt/hermes/scripts/whatsapp-bridge && \
    npm ci --no-audit --omit=dev --fetch-retries=5 && \
    npm cache clean --force

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
RUN uv venv --python /opt/hermes/.venv/bin/python /opt/anton/whisper && \
    uv pip install --no-cache --python /opt/anton/whisper/bin/python faster-whisper==1.2.1 && \
    /opt/anton/whisper/bin/python -c "from faster_whisper import download_model; download_model('small', output_dir='/opt/anton/whisper/models/small')" && \
    chmod -R a+rX /opt/anton/whisper && rm -rf /root/.cache

COPY anton /opt/anton/anton
COPY deploy /opt/anton/deploy
RUN chmod 0755 /opt/anton/deploy/*.sh && install -m 0755 /opt/anton/deploy/cont-init.sh /etc/cont-init.d/019-anton

# MALLOC_ARENA_MAX: glibc's per-thread arenas let the gateway's threads hold freed memory that never shrinks.
ENV HERMES_HOME=/opt/data \
    ANTON_PORT=8080 \
    ANTON_BAILEYS_DIR=/opt/hermes/scripts/whatsapp-bridge/node_modules \
    ANTON_WHISPER_PYTHON=/opt/anton/whisper/bin/python \
    GATEWAY_ALLOW_ALL_USERS=false \
    MALLOC_ARENA_MAX=2

# Anton's pages and its admin API: Coolify's proxy publishes this port on ANTON_PUBLIC_URL.
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=10s --start-period=5m --retries=3 \
    CMD ["/opt/hermes/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=5)"]

# Hermes' s6 tree supervises the gateway; `gateway run` marks it to start on a fresh volume.
CMD ["gateway", "run"]
