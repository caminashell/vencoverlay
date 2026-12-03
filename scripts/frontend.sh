#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source scripts/prerequisites.sh
UPSTREAM=https://github.com/Vendicated/Vencord.git
WORK="$ROOT/build/vencord-dev"
CHECKOUT="$WORK/source"
PLUGIN="$ROOT/plugin/vencoverlay"
mode=${1:---check}
[[ $# -le 1 ]] || die 'Expected one frontend command.'
case "$mode" in
    -h|--help)
        printf '%s\n' 'Usage: bash scripts/frontend.sh [--setup | --check | --report | --typecheck | --lint | --build]' \
            '--setup: obtain upstream Vencord and install frozen dependencies.' \
            '--check / --report: inspect local readiness without downloads.' \
            '--typecheck / --lint / --build: validate or build the current plugin locally.'
        exit 0;;
    --setup|--check|--report|--typecheck|--lint|--build) ;;
    *) die "Unknown frontend command: $mode";;
esac
for path in "$ROOT/build" "$WORK" "$CHECKOUT"; do
    [[ ! -L "$path" ]] || die "Refusing symlinked path: $path"
done
check_tools() {
    for tool in git node pnpm; do
        command -v "$tool" >/dev/null || die "Missing $tool. Install frontend prerequisites."
    done
    node -e 'if (Number(process.versions.node.split(".")[0]) < 22) process.exit(1)' \
        || die 'Node.js 22 or newer is required.'
}
check_source() {
    local changes
    [[ -f "$WORK/managed" && -d "$CHECKOUT/.git" ]] || die 'Managed Vencord checkout missing; run ./setup.sh --frontend.'
    [[ $(git -C "$CHECKOUT" config --get remote.origin.url) == "$UPSTREAM" ]] \
        || die 'Unexpected Vencord origin.'
    [[ $(git -C "$CHECKOUT" branch --show-current) == main ]] \
        || die 'Expected upstream main. Move the old generated checkout aside and rerun setup.'
    changes=$(git -C "$CHECKOUT" status --porcelain --untracked-files=all)
    [[ -z $changes ]] \
        || die 'Vencord checkout contains local changes.'
}
fingerprint() {
    (cd "$CHECKOUT"; sha256sum package.json pnpm-lock.yaml pnpm-workspace.yaml)
    node --version
    pnpm --version
}
check_ready() {
    check_tools
    check_source
    [[ -x "$CHECKOUT/node_modules/.bin/tsc" && -x "$CHECKOUT/node_modules/.bin/oxlint" ]] \
        || die 'Frontend dependencies missing; run ./setup.sh --frontend.'
    [[ -f "$WORK/dependencies.ready" && $(cat "$WORK/dependencies.ready") == "$(fingerprint)" ]] \
        || die 'Frontend dependencies need synchronising; run ./setup.sh --frontend.'
}
stage_plugin() {
    local plugins="$CHECKOUT/src/userplugins" target="$CHECKOUT/src/userplugins/vencoverlay"
    [[ -f "$PLUGIN/index.ts" && -f "$PLUGIN/native.ts" ]] || die 'VencOverlay plugin source missing.'
    for path in "$PLUGIN" "$CHECKOUT/src" "$plugins" "$target"; do
        [[ ! -L "$path" ]] || die "Refusing symlinked plugin path: $path"
    done
    [[ -z $(find "$PLUGIN" -type l -print -quit) ]] || die 'Refusing symlinks in plugin source.'
    mkdir -p "$plugins"
    [[ -z $(find "$plugins" -mindepth 1 -maxdepth 1 ! -name vencoverlay -print -quit) ]] \
        || die 'Unexpected userplugins in managed checkout.'
    rm -rf -- "$target"
    cp -r -- "$PLUGIN" "$target"
    python3 - "$target" <<'PYTHON'
import sys
from pathlib import Path
from scripts.artifacts import stamp_plugin_version

stamp_plugin_version(Path("pyproject.toml"), Path(sys.argv[1]))
PYTHON
}
lint_plugin() {
    local files=()
    shopt -s globstar nullglob
    files=(src/userplugins/vencoverlay/**/*.{ts,tsx,js,jsx,mts,cts,mjs,cjs})
    ((${#files[@]})) || die 'No plugin source files to lint.'
    node_modules/.bin/oxlint --deny-warnings "${files[@]}"
}
if [[ $mode == --check || $mode == --report ]]; then
    check_ready
    printf 'Vencord: %s\nNode.js: %s\npnpm: %s\nCheckout: %s\n' \
        "$(git -C "$CHECKOUT" rev-parse --short HEAD)" "$(node --version)" "$(pnpm --version)" "$CHECKOUT"
    exit 0
fi
[[ $EUID != 0 ]] || die 'Run frontend operations as your normal user.'
mkdir -p "$ROOT/build"
[[ ! -L "$ROOT/build/.vencord-dev.lock" ]] || die 'Refusing symlinked frontend lock.'
exec 9>>"$ROOT/build/.vencord-dev.lock"
flock -n 9 || die 'Another frontend operation is running.'
if [[ $mode == --setup ]]; then
    check_tools
    if [[ ! -e "$WORK" ]]; then
        mkdir "$WORK"
        touch "$WORK/managed"
    fi
    [[ -f "$WORK/managed" ]] || die "Refusing unmanaged frontend directory: $WORK"
    if [[ ! -e "$CHECKOUT" ]]; then
        git clone --branch main "$UPSTREAM" "$CHECKOUT"
    else
        check_source
        git -C "$CHECKOUT" pull --ff-only origin main
    fi
    check_source
    [[ $(git -C "$CHECKOUT" rev-parse HEAD) == $(git -C "$CHECKOUT" rev-parse origin/main) ]] \
        || die 'Local Vencord revision differs from upstream main.'
    rm -f -- "$WORK/dependencies.ready"
    (cd "$CHECKOUT"; pnpm install --frozen-lockfile)
    fingerprint > "$WORK/dependencies.ready"
    stage_plugin
    check_ready
    log 'Frontend development environment ready'
    exit 0
fi
check_ready
stage_plugin
cd "$CHECKOUT"
case "$mode" in
    --typecheck) python3 "$ROOT/scripts/plugin_modal.py" node_modules/.bin/tsc --noEmit;;
    --lint) lint_plugin;;
    --build)
        python3 "$ROOT/scripts/plugin_modal.py" node_modules/.bin/tsc --noEmit
        lint_plugin
        node "$ROOT/scripts/source-build.mjs"
        python3 "$ROOT/scripts/plugin_modal.py" pnpm build
        printf 'Local Vencord build: %s/dist\n' "$CHECKOUT";;
esac
