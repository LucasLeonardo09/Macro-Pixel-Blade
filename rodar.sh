#!/bin/sh
# Linux: cria o ambiente Python na primeira vez e abre o macro.
cd "$(dirname "$0")" || exit 1
if [ ! -f .venv/.pronto ]; then
    python3 -m venv .venv && ./.venv/bin/pip install -q -r requirements.txt && touch .venv/.pronto || exit 1
fi
exec ./.venv/bin/python MacroPIXELBLADE/MacroPIXELBLADE.py
