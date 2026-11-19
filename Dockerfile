# Stage 1: install Python deps in a normal Python image
FROM python:3.12-slim AS builder

WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --target=/build/deps -r requirements.txt

# Stage 2: GDAL image with deps copied in
FROM ghcr.io/osgeo/gdal:ubuntu-small-3.9.3

WORKDIR /app

# Copy pre-built Python packages
COPY --from=builder /build/deps /usr/local/lib/python3.12/dist-packages/
COPY app/ ./app/

ENV DATA_DIR=/data
ENV PYTHONPATH=/usr/local/lib/python3.12/dist-packages

EXPOSE 8123

CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8123"]
