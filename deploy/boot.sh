#!/bin/sh
# Every container start, as the hermes user: Hermes' bridge copied to the volume (Hermes runs it from there and the
# image's copy is read-only), then anton.setup makes the Hermes home Anton's.
set -u
export HOME=/opt/data HERMES_HOME=/opt/data ANTON_BRIDGE_DIR=/opt/data/scripts/whatsapp-bridge
rm -rf "$ANTON_BRIDGE_DIR"
mkdir -p /opt/data/scripts && cp -a /opt/hermes/scripts/whatsapp-bridge /opt/data/scripts/
cd /opt/anton && PYTHONPATH=/opt/anton /opt/hermes/.venv/bin/python -m anton.setup
