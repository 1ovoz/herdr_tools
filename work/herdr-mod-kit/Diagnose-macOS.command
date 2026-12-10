#!/bin/sh
set -eu
exec python3 -I -B -X utf8 "$(dirname "$0")/kit.py" diagnose "$@"
