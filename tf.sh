#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
case "${1:-}" in
  extract) shift; exec python3 -I backend/extract.py "$@";;
  package-audio) shift; exec python3 -I backend/audio_package.py "$@";;
  tests) shift; exec python3 -I -m unittest discover -s tests "$@";;
  *) printf '%s\n' 'Usage: tf.sh extract --rights-confirmed /absolute/book.pdf | tf.sh package-audio --help | tf.sh tests' >&2; exit 2;;
esac
