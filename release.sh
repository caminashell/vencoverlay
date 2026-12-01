#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ ${1:-} == --verify || ${1:-} == --verify-sources ]]; then
    [[ $# == 2 ]] || exit 2
    archive=$(realpath -- "$2")
    cd -- "$ROOT"
    if [[ $1 == --verify ]]; then
        exec python3 -m scripts.release_package --verify "$archive"
    fi
    exec python3 -m scripts.release_sources --verify "$archive"
fi
cd -- "$ROOT"
case ${1:-} in
    --audit-licences) exec python3 -m scripts.release_licences audit;;
    --collect-sources) exec python3 -m scripts.release_sources;;
    *) exec python3 -m scripts.release_package "$@";;
esac
