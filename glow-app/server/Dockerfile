# Glow Studio backend: ffmpeg + Whisper (offline) + headless Chromium renderer + FastAPI.
# Build:  docker build -t glow-server .
# Run:    docker run -d --name glow -p 8080:8080 -v glow-data:/data -e ANTHROPIC_API_KEY=sk-ant-... glow-server
FROM mcr.microsoft.com/playwright:v1.49.1-jammy

RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pip python3-venv ffmpeg curl bzip2 \
    && rm -rf /var/lib/apt/lists/*

# Node side of the renderer (the browsers themselves ship with the base image)
RUN mkdir -p /opt/node-tools && cd /opt/node-tools && npm init -y >/dev/null && npm i playwright@1.49.1
ENV PW_NODE_MODULES=/opt/node-tools/node_modules/

WORKDIR /srv
COPY requirements.txt .
RUN python3 -m pip install --no-cache-dir -r requirements.txt

# Whisper large-v3-turbo (int8, ~560 MB) from GitHub releases, baked into the image => fully offline at runtime
RUN mkdir -p models && cd models \
    && curl -fsSL -o turbo.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-turbo.tar.bz2 \
    && tar xjf turbo.tar.bz2 && rm turbo.tar.bz2

COPY app app
COPY engine engine
COPY assets assets

ENV GLOW_DATA=/data GLOW_MODELS=/srv/models GLOW_RESOLUTION=4k
VOLUME /data
EXPOSE 8080
CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
