# Docker (community example)

Not an officially supported install: the native installer (`./install.sh`) is. This folder shows
that the service runs fine in a container, and is a starting point if that's how you run things.
On a Mac, use the native install: containers there can't use the GPU (Metal).

```sh
cd examples/docker
docker compose up -d --build     # then open http://127.0.0.1:6769/ and run the Setup tab
```

## Images (Dockerfile targets)

| target | Whisper | GPU | notes |
|---|---|---|---|
| `cpu` (default) | faster-whisper | — | ~450 MB, model downloads on first use |
| `cuda` | faster-whisper | NVIDIA | needs the NVIDIA Container Toolkit; uncomment the `deploy:` block |
| `whispercpp` | whisper.cpp | CPU, or AMD / Intel with `WHISPER_CPP_BACKEND=vulkan` | pass `/dev/dri`; a portable build (`GGML_NATIVE=OFF`) |

Tested: `cpu` and `whispercpp` (CPU) on arm64 Linux, transcribing a real clip. `cuda` and
`vulkan` are written to spec but untested on real GPUs.

## Configuration

Everything the native install keeps in `~/.config` and `~/.local/share` lives in two volumes:
`/config` (`config.yaml`, API key files) and `/data` (history, Whisper models, Hugging Face cache).
The Settings tab writes `/config/config.yaml`; any setting can also come from the environment:

| variable | meaning |
|---|---|
| `BAT_PUBLIC_URL` | the URL Bazarr should call, suggested by the Setup wizard (e.g. `http://bazarr-ai-transcriber:6769`) |
| `BAT_TOKEN` | `server.token`: required by the web UI and the translation API (Bazarr sends it from Lingarr's "API key") |
| `BAT__<section>__<key>` | any setting as YAML, e.g. `BAT__translate__engine=openai`, `BAT__asr__model=small` |

Settings set this way show as locked on the Settings tab.

## Connecting Bazarr

Put both containers on one Docker network and use the container name: Bazarr's Whisper provider
endpoint and Lingarr URL become `http://bazarr-ai-transcriber:6769`. The Setup tab's last step
does that for you. Keep the published port on `127.0.0.1` (the web UI is for you, Bazarr talks over
the container network). `server.allow` already accepts the private ranges Docker uses.

## Translation engines

- **OpenAI-compatible APIs** (OpenAI, DeepSeek, Gemini API, OpenRouter, a local Ollama...) work as
  is: pick `openai` in the Setup tab and paste the key; it is stored in `/config`.
- **claude / codex CLIs** need to be installed in the image and signed in once. Extend the image:

  ```dockerfile
  FROM bazarr-ai-transcriber:local
  USER root
  RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm \
      && npm install -g @anthropic-ai/claude-code @openai/codex && rm -rf /var/lib/apt/lists/*
  USER bat
  ```

  mount a volume on `/home/bat` (logins live in `~/.claude`, `~/.codex`), then sign in inside the
  container once: `docker exec -it bazarr-ai-transcriber claude` (then `/login`), or
  `docker exec -it bazarr-ai-transcriber codex login`. Copying these folders from a Mac usually
  doesn't work: macOS keeps the tokens in the Keychain.
- **agy (Antigravity)**: install it the same way if a Linux build is available to you, and keep
  `~/.gemini` on the volume. Untested in containers.

## Updates

The web UI tells you when a new release is out, but a container never updates itself: rebuild
from the new tag (`git pull && docker compose up -d --build`). The restart button works because
the image sets `BAT_SUPERVISED=1` and compose restarts the container.
