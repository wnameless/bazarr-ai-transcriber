#!/bin/zsh
# Install / update bazarr-ai-transcriber as a launchd agent (macOS, Apple Silicon).
#   ./install.sh            install or update, (re)start the agent
#   ./install.sh uninstall  stop and remove the agent (config and history are kept)
set -euo pipefail
here=${0:A:h}
label=local.bazarr-ai-transcriber
plist=~/Library/LaunchAgents/$label.plist
config=~/.config/bazarr-ai-transcriber/config.yaml
logdir=~/Library/Logs/bazarr-ai-transcriber

if [[ ${1:-} == uninstall ]]; then
  launchctl bootout gui/$UID/$label 2>/dev/null || true
  rm -f $plist
  uv tool uninstall bazarr-ai-transcriber || true
  echo "removed (config kept at $config)"; exit 0
fi

uv tool install --force --python 3.12 -e "${here}"
command -v whisper-cli >/dev/null || echo "note: whisper-cli not found -- install whisper.cpp for transcription (macOS: brew install whisper-cpp)"
bin=$(uv tool dir --bin)/bazarr-ai-transcriber

mkdir -p ${config:h} $logdir
[[ -f $config ]] || { cp "$here/config.example.yaml" $config; echo "created $config"; }

sed -e "s|__BIN__|$bin|" -e "s|__CONFIG__|$config|" -e "s|__LOG__|$logdir/server.log|" \
    -e "s|__HOME__|$HOME|" -e "s|__PATH__|$(uv tool dir --bin):/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin|" \
    "$here/launchd/$label.plist" > $plist

launchctl bootout gui/$UID/$label 2>/dev/null || true
# bootout returns before the old instance is fully gone; bootstrap then fails with "5: Input/output error"
for i in {1..10}; do launchctl bootstrap gui/$UID $plist 2>/dev/null && break; sleep 1; done
launchctl print gui/$UID/$label >/dev/null || { echo "launchctl bootstrap failed" >&2; exit 1; }
echo "running: http://127.0.0.1:$(python3 -c "import yaml,os;print(yaml.safe_load(open(os.path.expanduser('$config')))['server']['port'])" 2>/dev/null || echo 9000)  (log: $logdir/server.log)"
