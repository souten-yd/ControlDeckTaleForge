#!/bin/sh
# Single entry point. Python: $TF_PYTHON, else ./.venv, else python3.
set -eu
cd -- "$(dirname -- "$0")"
if [ -n "${TF_PYTHON:-}" ]; then PY="$TF_PYTHON"
elif [ -x .venv/bin/python ]; then PY=.venv/bin/python
else PY=python3; fi
case "${1:-}" in
  bootstrap) python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt;;
  serve|doctor) cmd=$1; shift; exec "$PY" -I -c 'import sys; sys.path.insert(0, "."); from backend.__main__ import main; main(sys.argv[1:])' "$cmd" "$@";;
  import) shift; exec "$PY" -I -c 'import sys; sys.path.insert(0, "."); from backend.novel_import_cli import main; main()' "$@";;
  package-audio) shift; exec "$PY" -I -c 'import sys; sys.path.insert(0, "."); from backend.audio_package import main; main()' "$@";;
  ui-build) shift; exec node frontend/build.mjs "$@";;
  script-test) exec "$PY" -I -c 'import sys; sys.path.insert(0, "."); from tests.script_player import main; main()';;
  tests) shift; exec "$PY" -I -m unittest discover -s tests -t . "$@";;
  *) printf '%s\n' 'Usage: tf.sh bootstrap | serve | doctor | ui-build [--check | --demo /abs/out.html] | import --rights-confirmed /abs/book.txt|.epub | tests | script-test | package-audio --help' >&2; exit 2;;
esac
