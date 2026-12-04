#!/usr/bin/env bash

root="$(dirname "$(readlink -f "$0")")"

exec nix develop "$root" --command env PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}" python -m dayscape "$@"

