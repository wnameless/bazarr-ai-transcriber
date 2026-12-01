#!/usr/bin/env bash
# Install or update bazarr-ai-transcriber as a background service (macOS launchd / Linux systemd --user).
#
#   ./install.sh                 interactive: asks for the port, autostart and Whisper engine
#   ./install.sh --yes           take the defaults (or what the last install chose) without asking
#   ./install.sh --port 9100 --autostart no --whisper faster-whisper-cuda
#   ./install.sh uninstall [--purge]    (same as ./uninstall.sh)
#
# Re-running is safe: the config file is never overwritten, and the previous answers are the
# defaults (stored in ~/.config/bazarr-ai-transcriber/install.env).
# --whisper: whisper.cpp | build-cuda | build-vulkan | build-hip | build-cpu |
#            faster-whisper | faster-whisper-cuda | skip
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
APP=bazarr-ai-transcriber
os="$(uname -s)"
cfgdir="${XDG_CONFIG_HOME:-$HOME/.config}/$APP"
config="$cfgdir/config.yaml"
state="$cfgdir/install.env"

if [ "${1:-}" = uninstall ]; then shift; exec "$here/uninstall.sh" "$@"; fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

# ---------------- options (previous install's answers are the defaults) ----------------
PORT="" AUTOSTART="" WHISPER="" EXTRAS="" YES=0
# shellcheck disable=SC1090
[ -f "$state" ] && . "$state"
while [ $# -gt 0 ]; do
  case $1 in
    --yes|-y) YES=1 ;;
    --port) PORT=$2; shift ;;
    --autostart) AUTOSTART=$2; shift ;;
    --whisper) WHISPER=$2; EXTRAS=""; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
  shift
done
interactive() { [ "$YES" = 0 ] && [ -t 0 ]; }
ask() {  # ask "question" default
  if interactive; then
    local a; read -r -p "$1 [$2] " a; printf '%s' "${a:-$2}"
  else printf '%s' "$2"; fi
}

case $os in
  Darwin) [ "$(uname -m)" = arm64 ] || warn "Intel Mac: whisper.cpp runs on the CPU here (slow)." ;;
  Linux) ;;
  *) die "unsupported OS: $os (macOS and Linux only; see examples/docker for containers)" ;;
esac

# ---------------- uv ----------------
step "uv (Python package manager)"
if ! have uv; then
  [ -x "$HOME/.local/bin/uv" ] && export PATH="$HOME/.local/bin:$PATH"
fi
if ! have uv; then
  say "uv is needed to install the service: https://docs.astral.sh/uv/"
  if [ "$(ask 'Install uv now with its official installer (curl https://astral.sh/uv/install.sh | sh)?' y)" = y ]; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
  fi
  have uv || die "install uv, then run ./install.sh again"
fi
say "uv $(uv --version | awk '{print $2}')"

# ---------------- port / autostart ----------------
step "Service"
PORT=$(ask "Port for the web UI and Bazarr's requests?" "${PORT:-6769}")
case $PORT in ''|*[!0-9]*) die "port must be a number" ;; esac
if [ "$os" = Darwin ]; then q="Start automatically when you log in (and restart if it crashes)?"
else q="Start automatically at boot, even before you log in (systemd user service + linger)?"; fi
AUTOSTART=$(ask "$q (yes/no)" "${AUTOSTART:-yes}")
case $AUTOSTART in y|Y|yes) AUTOSTART=yes ;; n|N|no) AUTOSTART=no ;; *) die "--autostart yes|no" ;; esac

# ---------------- Whisper ----------------
step "Whisper (speech recognition)"
gpu=none
if [ "$os" = Linux ]; then
  if have nvidia-smi && nvidia-smi -L >/dev/null 2>&1; then gpu=nvidia
  elif [ -e /dev/kfd ] || (have lspci && lspci 2>/dev/null | grep -Ei 'vga|3d|display' | grep -qi 'amd|ati'); then gpu=amd
  elif have lspci && lspci 2>/dev/null | grep -Ei 'vga|3d|display' | grep -qi intel; then gpu=intel
  fi
  say "GPU: $gpu"
fi
if [ -z "$WHISPER" ]; then
  if have whisper-cli; then default=whisper.cpp
  elif [ "$os" = Darwin ]; then default=whisper.cpp
  else case $gpu in nvidia) default=faster-whisper-cuda ;; amd|intel) default=build-vulkan ;; *) default=faster-whisper ;; esac
  fi
  if interactive && [ "$os" = Linux ] && ! have whisper-cli; then
    say "  faster-whisper-cuda  NVIDIA GPU, pip only (no compiling; just the NVIDIA driver)"
    say "  build-cuda           whisper.cpp for NVIDIA (needs the CUDA toolkit to compile)"
    say "  build-vulkan         whisper.cpp for AMD / Intel GPUs (needs Vulkan headers + glslc)"
    say "  build-hip            whisper.cpp for AMD via ROCm (needs ROCm)"
    say "  faster-whisper       CPU only, pip only        build-cpu   whisper.cpp on the CPU"
    say "  skip                 no speech recognition (translation only)"
  fi
  WHISPER=$(ask "Whisper engine?" "$default")
fi
asr_engine=whisper.cpp
case $WHISPER in
  whisper.cpp)
    if ! have whisper-cli; then
      if [ "$os" = Darwin ] && have brew; then
        if [ "$(ask 'Install whisper.cpp with Homebrew (brew install whisper-cpp)?' y)" = y ]; then brew install whisper-cpp; fi
      fi
      have whisper-cli || warn "whisper-cli not found: install whisper.cpp (macOS: brew install whisper-cpp), then check the Setup page."
    fi ;;
  build-cuda|build-vulkan|build-hip|build-cpu)
    "$here/scripts/build-whisper-cpp.sh" "${WHISPER#build-}" "$HOME/.local" \
      || die "building whisper.cpp failed (see above). Fix it, or re-run with --whisper faster-whisper[-cuda]"
    export PATH="$HOME/.local/bin:$PATH" ;;
  faster-whisper)      EXTRAS="[faster-whisper]"; asr_engine=faster-whisper ;;
  faster-whisper-cuda) EXTRAS="[cuda]";           asr_engine=faster-whisper ;;
  skip) asr_engine="" ;;
  *) die "unknown --whisper $WHISPER" ;;
esac

# ---------------- install the package ----------------
step "Installing $APP"
uv tool install --force --python 3.12 -e "$here$EXTRAS"
bin="$(uv tool dir --bin)/$APP"
[ -x "$bin" ] || die "install failed: $bin missing"

mkdir -p "$cfgdir"
if [ ! -f "$config" ]; then cp "$here/config.example.yaml" "$config"; say "created $config"; fi
"$bin" --config "$config" config set server.port "$PORT" >/dev/null
[ -n "$asr_engine" ] && "$bin" --config "$config" config set asr.engine "$asr_engine" >/dev/null

# where the service looks for agy / claude / codex / whisper-cli: this shell's PATH + the usual places
svc_path="$(uv tool dir --bin):$HOME/.local/bin"
[ "$os" = Darwin ] && svc_path="$svc_path:/opt/homebrew/bin:/usr/local/bin"
svc_path="$svc_path:$PATH:/usr/bin:/bin"
svc_path="$(printf '%s' "$svc_path" | tr ':' '\n' | awk 'NF && !seen[$0]++' | paste -sd: -)"

# ---------------- service ----------------
step "Background service"
if [ "$os" = Darwin ]; then
  label=local.$APP
  plist="$HOME/Library/LaunchAgents/$label.plist"
  logdir="$HOME/Library/Logs/$APP"
  mkdir -p "$logdir" "$(dirname "$plist")"
  if [ "$AUTOSTART" = yes ]; then auto=true sup=1; else auto=false sup=0; fi
  sed -e "s|__BIN__|$bin|" -e "s|__CONFIG__|$config|" -e "s|__LOG__|$logdir/server.log|" -e "s|__HOME__|$HOME|" \
      -e "s|__PATH__|$svc_path|" -e "s|__AUTOSTART__|$auto|g" -e "s|__SUPERVISED__|$sup|" \
      "$here/launchd/$label.plist" > "$plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  # bootout returns before the old instance is gone; bootstrap then fails with "5: Input/output error"
  for _ in 1 2 3 4 5 6 7 8 9 10; do launchctl bootstrap "gui/$(id -u)" "$plist" 2>/dev/null && break; sleep 1; done
  launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1 || die "launchctl bootstrap failed"
  [ "$AUTOSTART" = no ] && launchctl kickstart "gui/$(id -u)/$label"
  logs="$logdir/server.log"
  [ "$AUTOSTART" = yes ] && say "starts at login. For a server that should run after a reboot without anyone"
  [ "$AUTOSTART" = yes ] && say "logging in, turn on automatic login (System Settings > Users & Groups)."
else
  have systemctl || die "systemd not found: run '$bin --config $config' yourself (or under your init system)"
  unitdir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  mkdir -p "$unitdir"
  sed -e "s|__BIN__|$bin|" -e "s|__CONFIG__|$config|" -e "s|__PATH__|$svc_path|" \
      "$here/systemd/$APP.service" > "$unitdir/$APP.service"
  # sessions without a user bus (su, some ssh / container shells): point at the user's runtime dir, and if
  # the per-user systemd isn't running at all, linger starts it
  if ! systemctl --user show-environment >/dev/null 2>&1; then
    export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if ! systemctl --user show-environment >/dev/null 2>&1; then
      loginctl enable-linger "$USER" 2>/dev/null || sudo -n loginctl enable-linger "$USER" 2>/dev/null || true
      for _ in 1 2 3 4 5; do systemctl --user show-environment >/dev/null 2>&1 && break; sleep 1; done
    fi
  fi
  systemctl --user daemon-reload || die "systemctl --user doesn't work in this session. Run 'sudo loginctl enable-linger $USER', log in again (not via su) and retry."
  if [ "$AUTOSTART" = yes ]; then
    systemctl --user enable "$APP" >/dev/null
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
      loginctl enable-linger "$USER" 2>/dev/null || sudo -n loginctl enable-linger "$USER" 2>/dev/null \
        || warn "couldn't enable linger: run 'sudo loginctl enable-linger $USER' so it starts at boot"
    fi
  else
    systemctl --user disable "$APP" >/dev/null 2>&1 || true
  fi
  systemctl --user restart "$APP"
  logs="journalctl --user -u $APP -f"
fi

cat > "$state" <<EOF
# written by install.sh: the answers the next install / update reuses
PORT=$PORT
AUTOSTART=$AUTOSTART
WHISPER=$WHISPER
EXTRAS="$EXTRAS"
SOURCE="$here"
EOF

# ---------------- done ----------------
step "Checking"
ok=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
"$bin" --config "$config" check || true
if [ $ok = 1 ]; then
  say ""
  say "Running: http://127.0.0.1:$PORT/  -- open it: the Setup tab connects Bazarr and tests everything."
  say "Logs:    $logs"
else
  die "the service didn't answer on port $PORT. Logs: $logs"
fi
