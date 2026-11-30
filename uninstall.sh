#!/usr/bin/env bash
# Stop and remove the bazarr-ai-transcriber service.
#   ./uninstall.sh           keeps the config, API key files, history and downloaded models
#   ./uninstall.sh --purge   deletes those too
# Bazarr's own settings are not touched: if it still points at this service, switch its
# Whisper provider / translator off in Bazarr.
set -euo pipefail
APP=bazarr-ai-transcriber
cfgdir="${XDG_CONFIG_HOME:-$HOME/.config}/$APP"
purge=0
[ "${1:-}" = --purge ] && purge=1

if [ "$(uname -s)" = Darwin ]; then
  label=local.$APP
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
  data="$HOME/Library/Application Support/$APP"
  logs="$HOME/Library/Logs/$APP"
else
  if command -v systemctl >/dev/null; then
    systemctl --user disable --now "$APP" 2>/dev/null || true
    rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$APP.service"
    systemctl --user daemon-reload 2>/dev/null || true
  fi
  data="${XDG_DATA_HOME:-$HOME/.local/share}/$APP"
  logs=""
fi
command -v uv >/dev/null && uv tool uninstall "$APP" 2>/dev/null || true

if [ $purge = 1 ]; then
  rm -rf "$cfgdir" "$data" ${logs:+"$logs"}
  echo "removed the service, config, data and models"
else
  echo "removed the service. Kept: $cfgdir (config, API keys), $data (history, models)"
  echo "delete those too with: ./uninstall.sh --purge"
fi
