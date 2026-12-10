# Napisownia - installacja (Windows).
# Uruchom WYCIĄGNIĘTYM katalogiem pakietu (tam gdzie leży .venv lub go tworzy):
#   powershell -ExecutionPolicy Bypass -File install.ps1
#
# Skrypt tworzy wirtualne srodowisko .venv, instaluje zaleznosci (pyproject.toml)
# i kopiuje .env, jesli nie masz jeszcze wlasnego.
#
# Wymagany: Python 3.10+ (https://www.python.org/downloads/) z zaznaczonym
# checkboxem "Add python.exe to PATH" przy instalacji.
#
# Uruchomienie po instalacji (z tego samego katalogu):
#   .venv\Scripts\python.exe run.py
#
# Aby zmienic port/haslo/db: edytuj plik .env (patrz .env.example).

$ErrorActionPreference = "Stop"

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }

Write-Host "[install] tworzenie wirtualnego srodowiska .venv ..." -ForegroundColor Cyan
& $py -m venv .venv

$vpy = Join-Path $here ".venv\Scripts\python.exe"

Write-Host "[install] instalacja zaleznosci (requirements.txt) ..." -ForegroundColor Cyan
& $vpy -m pip install --upgrade pip
& $vpy -m pip install -r (Join-Path $here "requirements.txt")
& $vpy -m pip install -e (Join-Path $here ".")

# --- konfiguracja (opcjonalnie) ---
$envFile  = Join-Path $here ".env"
$envEx    = Join-Path $here ".env.example"
if (-not (Test-Path $envFile) -and (Test-Path $envEx)) {
    Write-Host "[install] brak .env - kopiowanie .env.example -> .env (do uzupelnienia)" -ForegroundColor Yellow
    Copy-Item $envEx $envFile
}

Write-Host ""
Write-Host "[install] gotowe. Uruchom serwer z tego katalogu:" -ForegroundColor Green
Write-Host "    .venv\Scripts\python.exe run.py"
