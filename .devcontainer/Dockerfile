FROM python:3.11.11-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHROME=/usr/bin/chromium

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    gnupg \
    ffmpeg \
    chromium \
    fonts-dejavu-core \
    fonts-noto-core \
    fonts-noto-cjk \
    fonts-liberation \
    procps \
    nano \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.6.14

RUN uv pip install --system --no-cache \
    Pillow==11.1.0 \
    requests==2.32.3 \
    numpy==2.2.3 \
    scipy==1.15.2 \
    opencv-python-headless==4.11.0.86 \
    imageio==2.37.0 \
    imageio-ffmpeg==0.6.0 \
    pytest==8.3.5 \
    anthropic==2.25.0

RUN uv pip install --system --no-cache \
    kokoro-onnx==0.4.7 \
    faster-whisper==1.1.1

WORKDIR /workspace
