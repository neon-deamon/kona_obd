#!/usr/bin/env sh
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install -q -r requirements.txt
# optional für Bluetooth-LE-Adapter
.venv/bin/python -c "import bleak" 2>/dev/null || .venv/bin/python -m pip install -q -r requirements-ble.txt 2>/dev/null || true
exec .venv/bin/python -m konadash "$@"
