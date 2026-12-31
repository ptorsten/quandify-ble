# Two images. The Bluetooth one holds the connection and rarely changes, so the bridge can be
# updated without losing the Water Grip.
FROM debian:trixie-slim AS bluetooth
RUN apt-get update && apt-get install -y --no-install-recommends bluez dbus \
    && rm -rf /var/lib/apt/lists/*
COPY docker/bluetooth.sh /
CMD ["sh", "/bluetooth.sh"]

FROM python:3.13-slim AS bridge
COPY pyproject.toml README.md LICENSE /app/
COPY src /app/src
RUN pip install --no-cache-dir --root-user-action=ignore "/app[bridge]"
# Litres left out of the total. Keep /data in a volume.
RUN mkdir /data
ENV QUANDIFY_STATE_FILE=/data/ignored.json
CMD ["quandify-ble-bridge"]
