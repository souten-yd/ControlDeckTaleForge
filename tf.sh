#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
case "${1:-}" in
  extract) shift; exec python3 -I -c 'import sys; sys.path.insert(0, "."); from backend.source_import import main; main()' "$@";;
  tests) shift; exec python3 -I -m unittest discover -s tests "$@";;
  *) printf '%s\n' 'Usage: tf.sh extract --rights-confirmed /absolute/book | tf.sh tests' >&2; exit 2;;
esac
