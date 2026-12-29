FROM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM docker.io/library/python:3.14-slim-trixie
COPY --from=uv /uv /usr/local/bin/uv
LABEL org.opencontainers.image.source="https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer" org.opencontainers.image.licenses="Apache-2.0"
WORKDIR /opt/sendspin-zigbee-visualizer
ENV UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml uv.lock LICENSE NOTICE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/ src/
COPY providers/sendspin_zigbee_visualizer/ /opt/companion/sendspin_zigbee_visualizer/
ENV PYTHONPATH=/opt/sendspin-zigbee-visualizer/src
RUN .venv/bin/python -c "from sendspin_zigbee_visualizer.lamps import Lights"
ENTRYPOINT ["/opt/sendspin-zigbee-visualizer/.venv/bin/python", "-m", "sendspin_zigbee_visualizer", "--data-dir", "/data"]
