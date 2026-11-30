# syntax=docker/dockerfile:1
# Community example, not an officially supported install. Build from the repo root:
#   docker build -f examples/docker/Dockerfile --target cpu -t bazarr-ai-transcriber .
# Targets:
#   cpu         faster-whisper on the CPU (pip only)
#   cuda        faster-whisper on an NVIDIA GPU (CUDA libraries from pip; run with --gpus all)
#   whispercpp  whisper.cpp; --build-arg WHISPER_CPP_BACKEND=vulkan for AMD / Intel GPUs (pass /dev/dri)
# The translation engines that need no login (OpenAI-compatible APIs) work out of the box; for the
# claude / codex CLIs see examples/docker/README.md.

ARG PYTHON=python:3.12-slim-trixie

# ---------------- whisper.cpp build ----------------
FROM debian:trixie-slim AS whispercpp-build
ARG WHISPER_CPP_BACKEND=cpu
RUN apt-get update && apt-get install -y --no-install-recommends git cmake g++ make ca-certificates \
      $( [ "$WHISPER_CPP_BACKEND" = vulkan ] && echo libvulkan-dev glslc ) \
    && rm -rf /var/lib/apt/lists/*
COPY scripts/build-whisper-cpp.sh /usr/local/bin/build-whisper-cpp.sh
# portable build: the image may run on a different CPU than the one that built it
RUN HOME=/root GGML_NATIVE=OFF build-whisper-cpp.sh "$WHISPER_CPP_BACKEND" /opt/whisper

# ---------------- common ----------------
FROM ${PYTHON} AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    BAT_HOST=0.0.0.0 BAT_PORT=9000 BAT_CONFIG=/config/config.yaml BAT_DATA_DIR=/data HF_HOME=/data/hf \
    BAT_SUPERVISED=1
RUN useradd --create-home --uid 1000 bat && mkdir -p /config /data && chown bat:bat /config /data
WORKDIR /app
COPY pyproject.toml README.md LICENSE config.example.yaml ./
COPY bazarr_ai_transcriber ./bazarr_ai_transcriber
EXPOSE 9000
VOLUME ["/config", "/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9000/healthz', timeout=4)"
CMD ["bazarr-ai-transcriber"]

FROM base AS cpu
RUN pip install ".[faster-whisper]"
USER bat

FROM base AS cuda
RUN pip install ".[cuda]"
USER bat

FROM base AS whispercpp
ARG WHISPER_CPP_BACKEND=cpu
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
      $( [ "$WHISPER_CPP_BACKEND" = vulkan ] && echo libvulkan1 mesa-vulkan-drivers ) \
    && rm -rf /var/lib/apt/lists/*
COPY --from=whispercpp-build /opt/whisper/bin/whisper-cli /usr/local/bin/whisper-cli
RUN pip install .
USER bat
