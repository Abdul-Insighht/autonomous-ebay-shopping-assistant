FROM python:3.12-slim AS wheel-builder
WORKDIR /build
COPY pyproject.toml setup.py README.md LICENSE ./
COPY artemis/ ./artemis/
COPY backend/ ./backend/
COPY config/ ./config/
RUN python -m pip wheel --no-cache-dir --no-deps --wheel-dir /wheels .

FROM python:3.12-slim
WORKDIR /app
COPY --from=wheel-builder /wheels/ /wheels/
RUN pip install --no-cache-dir /wheels/artemis-*.whl "psycopg[binary]>=3.2,<4" "psycopg-pool>=3.2,<4"
ENV PYTHONUNBUFFERED=1 ARTEMIS_DATA_DIR=/data PORT=8000
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"
CMD ["uvicorn", "artemis.gateway.server:app", "--host", "0.0.0.0", "--port", "8000"]
