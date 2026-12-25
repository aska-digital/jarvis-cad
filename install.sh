#!/bin/bash
# Set up cad, and the add-on that lets Jarvis control FreeCAD while it is open.
#
#   ./install.sh            both
#   ./install.sh --control  only the add-on, its settings and its key
#   ./install.sh --undo     take all of it away again (~/Designs is never touched)
#
# Needs: sudo pacman -S --needed freecad uv librsvg
# Run it again after an update that brings a new FreeCAD version (1.1 to 1.2): each version has its own folder.
set -euo pipefail
umask 022
repo=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
share=$HOME/.local/share
app=$share/jarvis-cad                       # cad runs from this copy, not from the git checkout
link=$HOME/.local/bin/cad
config=$share/jarvis/freecad-mcp.json       # read by Jarvis (--mcp-config); holds the key

fail() { echo "$*" >&2; exit 1; }

undo() {
  [[ -L $link && $(readlink "$link") == "$app"/* ]] && rm -f "$link"
  rm -rf "$app" "$share"/FreeCAD/*/Mod/FreeCADMCP "$share"/FreeCAD/*/freecad_mcp_settings.json "$config"
  echo "cad and the FreeCAD add-on are removed. Your designs are where they were."
}

install_cad() {
  if [[ -e $link || -L $link ]] && [[ $(readlink "$link") != "$app"/* ]]; then
    fail "There is already another cad command at $link. Move it away first."
  fi
  rm -rf "$app.new"
  mkdir -p "$app.new" "$HOME/.local/bin"
  cp -r "$repo/bin" "$repo/lib" "$app.new/"
  rm -rf "$app.new/lib/cad/__pycache__" "$app"
  mv "$app.new" "$app"
  ln -sfn "$app/bin/cad" "$link"
  "$link" list >/dev/null || fail "cad was installed, but does not start."
  echo "cad is ready. Try: cad list"
}

install_control() {
  local freecad data
  freecad=$(command -v freecadcmd || command -v FreeCADCmd) || fail "FreeCAD is not installed. Install the package freecad, then run this again."
  data=$("$freecad" --get-config UserAppData | grep -m1 '^/') || fail "FreeCAD did not say where it keeps its settings."
  mkdir -p "$data/Mod" "$share/jarvis"
  rm -rf "$data/Mod/FreeCADMCP.new"
  cp -r "$repo/freecad-mcp-addon/FreeCADMCP" "$data/Mod/FreeCADMCP.new"
  rm -rf "$data/Mod/FreeCADMCP"
  mv "$data/Mod/FreeCADMCP.new" "$data/Mod/FreeCADMCP"
  # Without a key, anyone with an account on this computer could run code as you through port 9875 while FreeCAD is open.
  python3 -I - "$data/freecad_mcp_settings.json" "$repo/freecad-mcp.json" "$config" <<'PYTHON'
import json, os, secrets, sys

settings_file, template, config_file = sys.argv[1:]
try:
    with open(settings_file) as f:
        old = dict(json.load(f))
except (OSError, ValueError, TypeError):
    old = {}
settings = {"auto_start_rpc": True, "allowed_ips": "127.0.0.1", **old, "remote_enabled": False,
            "auth_token": old.get("auth_token") or secrets.token_urlsafe(32)}
with open(template) as f:
    config = json.load(f)
config["mcpServers"]["freecad"]["env"] = {"FREECAD_MCP_TOKEN": settings["auth_token"]}
for path, content in ((settings_file, settings), (config_file, config)):
    if os.path.lexists(path + ".new"):
        os.unlink(path + ".new")
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(content, f, indent=2)
    os.replace(path + ".new", path)
PYTHON
  # Fetch the server now, so the first question is not slow. The version is the one in freecad-mcp.json.
  local source
  source=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["mcpServers"]["freecad"]["args"][1])' "$repo/freecad-mcp.json")
  echo "Fetching the FreeCAD server. This takes three minutes at most."
  timeout 180 uvx --from "$source" freecad-mcp --help >/dev/null 2>&1 || echo "The FreeCAD server could not be fetched now. It will be fetched when it is first used, which needs internet." >&2
  echo "The FreeCAD add-on is ready, for you only."
  if pgrep -u "$(id -u)" -xi freecad >/dev/null; then echo "FreeCAD is open. Close it and open it again so the add-on starts with its key."; fi
}

case ${1:-} in
  "") install_cad; install_control ;;
  --control) install_control ;;
  --undo) undo ;;
  *) sed -n '2,/^[^#]/{s/^# \?//p}' "$0"; [[ $1 == -h || $1 == --help ]] || exit 2 ;;
esac
