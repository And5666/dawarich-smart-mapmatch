# Trace server + web app. Build from the repository root (the engine lives in ../mapmatch):
#   docker build -f trace/Dockerfile -t trace .
FROM docker.io/library/python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY trace/server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10111 -M -s /usr/sbin/nologin trace \
 && mkdir -p /data/uploads && chown trace /data /data/uploads
# The map-matching engine (stdlib only) and its rail data, from this repository.
COPY mapmatch/__init__.py ./mapmatch/__init__.py
COPY mapmatch/engine ./mapmatch/engine
COPY data/rail_shapes.json.gz data/rail_stations.json.gz ./mmdata/
ENV RAIL_DATA_DIR=/srv/mmdata TRACE_WEB_DIR=/srv/web TRACE_UPLOADS=/data/uploads
COPY trace/server/geo ./geo
COPY trace/server/trace ./trace
COPY trace/web ./web
COPY mapmatch/portal/static/vendor/maplibre-gl.js mapmatch/portal/static/vendor/maplibre-gl.css mapmatch/portal/static/vendor/LICENSE.maplibre ./web/lib/
USER trace
VOLUME /data
EXPOSE 8095
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/healthz', timeout=4)"
CMD ["uvicorn", "trace.app:app", "--host", "0.0.0.0", "--port", "8095", "--proxy-headers", "--forwarded-allow-ips", "*"]
