# Napisownia — installacja (Linux / macOS / Windows).
# Uruchom w katalogu docelowym pakietu (tam gdzie leży .venv/ lub go tworzy):
#
#   bash install.sh          # Linux / macOS
#   powershell -ExecutionPolicy Bypass -File install.ps1   # Windows
#
# Skrypt: tworzy .venv/, instaluje zależności (pyproject.toml), kopiuje .env
# (jeśli nie ma własnego). Nie wymaga .env — działają domyślne wartości
# (port 8000, hasło "admin", db ./data/napisownia.db).
set -euo pipefail

PY="${PYTHON:-python3}"

echo "[install] tworzenie wirtualnego środowiska .venv ..."
"$PY" -m venv .venv

# shellcheck disable=SC1091
. ./.venv/bin/activate

echo "[install] instalacja zależności (pyproject.toml) ..."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -e .

# --- konfiguracja (opcjonalnie) ---
if [ ! -f .env ] && [ -f .env.example ]; then
    echo "[install] brak .env — kopiuje .env.example -> .env (do uzupełnienia)"
    cp .env.example .env
fi

echo ""
echo "[install] gotowe. Uruchom serwer:"
echo "    source .venv/bin/activate && python run.py"
echo "    (lub: NAPISOWNIA_PORT=8000 .venv/bin/python run.py)"
