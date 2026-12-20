FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN pip install --no-cache-dir mcp==1.30.0

WORKDIR /app
COPY server.py /app/server.py

USER 65534:65534
EXPOSE 3000

CMD ["python", "/app/server.py"]
