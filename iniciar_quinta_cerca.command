#!/bin/bash
cd "$(dirname "$0")"
# Ativa o ambiente virtual se existir
if [ -d ".venv" ]; then
    source .venv/bin/activate
fi
# Tenta executar com python3 primeiro, se falhar tenta com python
python3 app.py || python app.py
