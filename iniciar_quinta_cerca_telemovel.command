#!/bin/bash
# Arranca a Quinta da Cerca em modo seguro (HTTPS) para abrir no telemóvel.
cd "$(dirname "$0")"
if [ -d ".venv" ]; then
    source .venv/bin/activate
fi
echo ""
echo "No telemóvel (mesmo wifi), abre:"
echo "  https://$(scutil --get LocalHostName).local:8443"
echo "  ou https://$(ipconfig getifaddr en0):8443"
echo ""
python3 app.py --https || python app.py --https
