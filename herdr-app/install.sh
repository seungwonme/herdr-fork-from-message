#!/bin/sh
# Install the Panel Fork mod into the Herdr desktop app.
#
# Copies the two mods (panel-fork: the chooser and the worker; panel-fork-now: the instant fork to the right) into
# <app home>/mods and, when this checkout is not in the default place, records where the engine is. It does not edit
# keys.json or any other file: it prints the lines to bind.
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=$(CDPATH= cd -- "$here/.." && pwd)
app_home=${HERDR_APP_HOME:-$HOME/.config/herdr-app}
mod_dir=$app_home/mods/panel-fork
now_dir=$app_home/mods/panel-fork-now
default_repo=$HOME/.agents/plugins/herdr-fork-from-message
engine=$repo/scripts/herdr_app_fork.py

[ -f "$engine" ] || { echo "engine not found: $engine" >&2; exit 1; }
[ -d "$app_home" ] || { echo "Herdr app home not found: $app_home (start the app once)" >&2; exit 1; }

mkdir -p "$mod_dir" "$now_dir"
for file in main.js mod.json; do
    cp "$here/mods/panel-fork/$file" "$mod_dir/$file.new"
    mv -f "$mod_dir/$file.new" "$mod_dir/$file"
    cp "$here/mods/panel-fork-now/$file" "$now_dir/$file.new"
    mv -f "$now_dir/$file.new" "$now_dir/$file"
done

if [ "$repo" = "$default_repo" ]; then
    rm -f "$mod_dir/engine-path"
    echo "engine: default location ($engine)"
else
    printf '%s\n' "$engine" > "$mod_dir/engine-path"
    echo "engine: pinned to $engine (engine-path)"
fi
echo "installed: $mod_dir and $now_dir"
echo "bind these in the \"global\" section of $app_home/keys.json (this script never edits it):"
echo "    \"cmd-alt-f\": \"mod.open:panel-fork-now\",        fork right at once"
echo "    \"cmd-alt-shift-f\": \"mod.open:panel-fork\"        chooser: right, down, tab, read-only, from a message"
echo "an older binding \"cmd-alt-f\": \"mod.open:panel-fork\" now opens the chooser: change it to the first line"
echo "verify: herdr-app check $mod_dir; herdr-app check $now_dir"
