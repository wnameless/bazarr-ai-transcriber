# bazarr-ai-transcriber

**English** | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md)

Subtitles for the videos nobody subtitled.

Some shows and films never get subtitles — older TV, small releases, anything in a language
the subtitle sites don't cover. Bazarr finds nothing and the item stays "missing" forever.
This service listens to the audio on your own GPU (Whisper, ~17× realtime on an M4 Mac),
writes subtitles in the spoken language, and can then translate them into the language you
actually watch in.

- **No subtitle anywhere?** It transcribes the audio locally; the audio never leaves your machine.
- **Want it in your language?** It translates with an LLM account you already have
  (the Gemini, Claude or ChatGPT command-line tools, or any OpenAI-compatible API), keeping names
  consistent across a whole series.
- **Hands-off.** A nightly job fills in what's still missing after a few days, so human
  subtitles always get the first chance and replace the AI ones when they appear.

It plugs into [Bazarr](https://www.bazarr.media/) as its Whisper provider and translator;
Bazarr stays your subtitle manager. *Unofficial — not affiliated with the Bazarr project.*

## How it works

It does **not** manage subtitles itself. Bazarr stays the only subtitle manager (when to
search, file names, history, upgrades); this service answers two APIs Bazarr already speaks,
plus an optional nightly job that presses Bazarr's own buttons for you:

| Bazarr setting | API served here | What it does |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice: `POST /asr`, `POST /detect-language` | Speech → original-language SRT (Whisper large-v3-turbo), re-segmented into readable cues, hallucinations removed |
| Subtitles → Translating → **Lingarr** | Lingarr: `POST /api/translate/content` | Translates a subtitle with an LLM, in batches with a glossary, names remembered per series and a check that every line stays in step |
| — | nightly gap filler | For items still missing your language after N days: ask Bazarr to translate an existing subtitle, or to fetch a Whisper transcription first |

Bazarr "downloads" the Whisper subtitle like any provider result with a fixed low score, so
human subtitles always win and replace it when they show up. That low score is also why Bazarr
never picks it on its own; the nightly gap filler is what turns "missing" into "subtitled".

## Platforms

Transcription uses [whisper.cpp](https://github.com/ggml-org/whisper.cpp) by default: one engine
for every GPU, through whichever backend your `whisper-cli` was built with. On an M4 Mac (Metal)
a 46-minute episode takes ~2.5 minutes (17× realtime). The model (`large-v3-turbo`, 1.6 GB)
downloads on first use.

| | Whisper | How to get it |
|---|---|---|
| macOS (Apple Silicon) | whisper.cpp, Metal | `brew install whisper-cpp` |
| Linux, NVIDIA / AMD / Intel GPU | whisper.cpp built with CUDA / ROCm or Vulkan / Vulkan | your distro's package, or build it (installer *in progress*) |
| Linux, NVIDIA without compiling | faster-whisper | `pip` extra `[cuda]` (brings the CUDA libraries; only the driver is needed) |
| CPU only | either | slower |
| Docker (Linux) | faster-whisper (CPU / NVIDIA) or whisper.cpp (CPU / Vulkan) | community example in [`examples/docker`](examples/docker) |

NVIDIA/AMD/Intel paths are written to spec but not yet tested on real hardware — reports welcome.

## Install

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

`install.sh` works on macOS and Linux, installs [uv](https://docs.astral.sh/uv/) if needed, and
runs the service in the background: a launchd agent on macOS (starts at login), a systemd user
service on Linux (with linger, so it starts at boot without anyone logging in). Re-running it is
how you update or change answers; the config file is never overwritten.

Whisper engine choices (the installer detects the GPU and suggests one):

| `--whisper` | for | notes |
|---|---|---|
| `whisper.cpp` | macOS (Metal), or any machine that already has `whisper-cli` | macOS: offers `brew install whisper-cpp` |
| `faster-whisper-cuda` | Linux + NVIDIA | pip only, needs just the NVIDIA driver |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD or Intel / AMD ROCm | compiles whisper.cpp into `~/.local/bin` ([`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)) |
| `faster-whisper` | CPU only | ~3× realtime on 9 CPU cores; whisper.cpp on the CPU was ~1.4× |
| `skip` | translation only | |

Then open <http://127.0.0.1:6769/>: on a fresh install the **Setup** wizard opens by itself.

1. **Bazarr**: URL + API key, tested on the spot (the key goes to a chmod-600 file, not the config).
2. **Whisper**: checks `whisper-cli`, downloads the model with progress, does a test run and shows
   which backend it really uses (e.g. "Apple GPU (Metal)", "NVIDIA GPU (CUDA)", or a CPU warning).
3. **Translation engine**: pick agy / claude / codex / an OpenAI-compatible API and translate two
   test lines, which proves the login, the model name and the quota in one go.
4. **Point Bazarr here**: works out the URL Bazarr should use (`host.docker.internal` from a Docker
   Desktop / OrbStack container, the Docker bridge on Linux, the LAN/VPN address when Bazarr is on
   another machine; never a public address), enables Bazarr's Whisper provider and its Lingarr
   translator with that URL, and sets the target language and nightly schedule. If this service has
   to listen beyond localhost it can switch over, create a token and restart itself.

The service listens on port 6769 (next to Bazarr's 6767). Bazarr's Whisper provider suggests `http://127.0.0.1:9000`, the port of the older whisper-asr-webservice; the Setup wizard's last step fills in the right address for you.

## Updates

The service checks this repository's **GitHub Releases** every 12 hours (`update.check`; tagged
releases only, never the branch tip) and shows new ones on the web UI with their notes. For a copy
installed with `install.sh` whose git checkout has no local changes, the banner has an **Update**
button: it checks out the release tag, re-runs `./install.sh --yes` (same answers as before) and
waits for the service to come back on the new version, and **rolls back** to the previous checkout
if it doesn't. Progress and the log are in the data folder (`update.json`, `update.json.log`).

By hand: `git fetch --tags && git checkout <tag> && ./install.sh --yes`.
Docker or other installs only get the notice; update them the way you installed them.

## Web UI and config

<http://127.0.0.1:6769/> — running jobs with progress, engine and fallback status, the
nightly queue (Run now / Pause / Process now / Skip), history, and a **Settings** tab.

The config file (`~/.config/bazarr-ai-transcriber/config.yaml`, see
[`config.example.yaml`](config.example.yaml)) is the source of truth. The Settings tab
edits that same file in place, keeping its comments, so editing by hand keeps working; a
save based on an outdated copy of the file is refused instead of overwriting it. Saved
changes apply without a restart (except `server.*`).

Every setting can also be set by environment variable — `BAT_HOST`, `BAT_PORT`, `BAT_TOKEN`,
`BAT_DATA_DIR`, `BAT_CONFIG`, or `BAT__<section>__<key>=<yaml>` for anything else
(`BAT__translate__engine=openai`). Those win over the file and show as locked in the UI.

The UI is available in English, 繁體中文, 简体中文, Deutsch, Français, Español and Português
(Brasil); it follows the browser's language and can be switched from the header. Strings live
in [`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n), one JSON file per language with
`en.json` as the source. To add a language, copy `en.json` to `<code>.json` (a BCP 47 tag),
translate the values and set `_meta.name` / `_meta.locale`; keys you leave out fall back to
English. Language names come from the browser (`Intl.DisplayNames`).

## Security

- Listens on `127.0.0.1` by default. The service runs AI tools under your account, so don't
  expose it to the internet.
- If you bind it to a LAN / Docker-bridge address, set `server.token`: the web UI asks for it
  once, and Bazarr sends it from the Lingarr "API key" field.
- Bazarr's Whisper provider can't send a token, so `/asr` is protected only by
  `server.allow` (private address ranges by default).

## Translation engines

| engine | auth | model setting | notes |
|---|---|---|---|
| `agy` | Antigravity CLI login | glob over `agy models`, e.g. `gemini-[0-9]*-hydrogen` + `effort: medium` | deletes the conversations it creates |
| `claude` | Claude Code login | `sonnet` / `opus` / `haiku` | `--no-session-persistence`, no tools |
| `codex` | Codex CLI login | glob over `codex debug models` | `--ephemeral`, read-only sandbox |
| `openai` | API key (file or env var) | any id from `/v1/models` | OpenAI, DeepSeek, Gemini API, OpenRouter, Ollama, LiteLLM |

- Globs resolve to the newest matching version. Pin a digit (`gemini-[0-9]*-neon`, not
  `gemini-*-neon`) so they can't match unrelated models.
- `quota_fallback` switches to cheaper engines when one runs out of quota, with a cooldown.
- Subscription CLIs are only driven through their official headless modes. Whether scripted
  use fits your plan is between you and the provider — check their terms.

Subtitles are sent in numbered batches (80 cues by default) with a glossary of names built
once per file. Names chosen for one episode are remembered for the series
(`series-glossary.json` in the data folder, editable) and reused in the next ones. Each
translated line also echoes the first words of its source line, so a batch where the model
re-flowed sentences across cues (every subtitle one line late, which an id check can't catch)
is redone. Bigger batches are faster but make that re-flowing more likely.

- `codex` defaults to the `luna` tier, which works with a free ChatGPT account.
- The line check is on by default only for the `openai` engine (`check_alignment: auto`): local and small models are the ones that shift lines, and it adds about 30% to translation time. Set `on` or `off` to force it.
- Local OpenAI-compatible servers: if a small model copies the source or pads its answer with
  whitespace, set `json_mode: object`; for thinking models also set `effort: none`.

## License

MIT
