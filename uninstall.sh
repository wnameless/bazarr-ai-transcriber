#!/usr/bin/env bash
# Stop and remove the bazarr-ai-transcriber service.
#   ./uninstall.sh           asks whether to keep your settings (in a terminal; keeps them otherwise)
#   ./uninstall.sh --keep    keeps the config, API key files, history, series names and models
#   ./uninstall.sh --purge   deletes those too
# Kept settings come back as they were when you run ./install.sh again.
# Bazarr's own settings are not touched: if it still points at this service, switch its
# Whisper provider / translator off in Bazarr.
set -euo pipefail
APP=bazarr-ai-transcriber
cfgdir="${XDG_CONFIG_HOME:-$HOME/.config}/$APP"
purge=
case "${1:-}" in
  --purge) purge=1 ;;
  --keep) purge=0 ;;
  "") ;;
  *) echo "usage: $0 [--keep | --purge]" >&2; exit 2 ;;
esac

if [ "$(uname -s)" = Darwin ]; then
  data="$HOME/Library/Application Support/$APP"
  logs="$HOME/Library/Logs/$APP"
else
  data="${XDG_DATA_HOME:-$HOME/.local/share}/$APP"
  logs=""
fi

# ask before touching anything, so Ctrl+C here leaves everything as it was
if [ -z "$purge" ]; then
  purge=0
  if [ -t 0 ]; then
    echo "Your settings and data:"
    echo "  $cfgdir  (config, API key files)"
    echo "  $data  (history, series names, Whisper model)"
    read -r -p "Delete them too? Keep them to reinstall later with everything as it was. [y/N] " a
    case "$a" in [yY]*) purge=1 ;; esac
  fi
fi

if [ "$(uname -s)" = Darwin ]; then
  label=local.$APP
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
elif command -v systemctl >/dev/null; then
  systemctl --user disable --now "$APP" 2>/dev/null || true
  rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$APP.service"
  systemctl --user daemon-reload 2>/dev/null || true
fi
command -v uv >/dev/null && uv tool uninstall "$APP" 2>/dev/null || true

if [ $purge = 1 ]; then
  rm -rf "$cfgdir" "$data" ${logs:+"$logs"}
  echo "removed the service, config, data and models"
else
  echo "removed the service. Kept: $cfgdir (config, API keys), $data (history, models)"
  echo "run ./install.sh to get it back as it was, or delete those too with: ./uninstall.sh --purge"
fi
echo "If Bazarr still uses this service, switch off its Whisper provider and Lingarr translator in Bazarr."
