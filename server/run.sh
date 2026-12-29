#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
exec /usr/bin/python3 -I -S memory.py "$@"
