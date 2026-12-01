#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
action=install
case ${1:-} in
    --check|--repair|--update) action=${1#--}; shift;;
    -h|--help) echo 'Usage: ./install.sh [--check | --repair | --update] [--scope user|system]'; exit 0;;
esac
exec python3 -m scripts.flatpak_install "$action" "$@"
