#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_dir"

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
python3 - <<'PY'
from pathlib import Path

for path in (*Path("scripts").glob("*.py"), *Path("tests").glob("*.py")):
    compile(path.read_text(encoding="utf-8"), str(path), "exec")
PY

bun test tests/runtime_bridge.test.ts tests/herdr_app_mod.test.ts
biome check scripts/runtime_bridge.ts tests/runtime_bridge.test.ts tests/herdr_app_mod.test.ts herdr-app/mods/panel-fork/main.js herdr-app/mods/panel-fork-now/main.js

if command -v herdr-app >/dev/null 2>&1; then
    # Check a copy under a scratch app home: the check writes type files next to the mod
    # and must not touch the real window's files either.
    app_home=$(mktemp -d)
    mkdir -p "$app_home/mods"
    cp -R herdr-app/mods/panel-fork "$app_home/mods/panel-fork"
    cp -R herdr-app/mods/panel-fork-now "$app_home/mods/panel-fork-now"
    HERDR_APP_HOME="$app_home" herdr-app check "$app_home/mods/panel-fork"
    HERDR_APP_HOME="$app_home" herdr-app check "$app_home/mods/panel-fork-now"
    rm -r "$app_home"
fi

if command -v herdr >/dev/null 2>&1; then
    herdr --version
fi
if command -v codex >/dev/null 2>&1; then
    codex --version
fi
if command -v claude >/dev/null 2>&1; then
    claude --version
fi
