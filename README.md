# Napisownia — System wyświetlania tekstów piosenek

Lokalny, cross-platform system do wyświetlania tekstów piosenek na zewnętrznym ekranie lub projektorze przez HDMI, działający **bez połączenia z Internetem**.

**Architektura:** Python + FastAPI + SQLite + WebSocket + HTML/CSS/JS. Laptop = serwer + baza danych + źródło prawdy o stanie prezentacji. Klienci (laptop, telefony) łączą się lokalną siecią Wi-Fi.

---

## Widoki

| URL | Opis |
|-----|------|
| `GET /control` | Panel operatora (za hasłem) — wybierz piosenki, zarządzaj kolejką, podgląd |
| `GET /display` | Ekran HDMI — wyświetla tekst bieżącego slajdu na projektorze |
| `GET /reader` | Czytnik na telefonie — ten sam slajd z własnym stylem tekstu |
| `GET /qrcode` | Strona z kodami QR — połączenie WiFi + link do Readera |
| `GET /ws` | WebSocket — synchronizacja stanu między wszystkimi widokami |

---

## Wymagania sprzętowe

### Serwer (laptop hostujący Napisownię)
- Procesor: dowolny współczesny (x86_64, arm64/Apple Silicon)
- Pamięć RAM: **2 GB** minimum (zalecane 4 GB)
- Przestrzeń dyskowa: **500 MB** (system operacyjny + aplikacja + bazy danych)
- Interfejs sieciowy: Ethernet (zalecane) lub Wi-Fi (tryb routera/access point)
- Port HDMI (lub adapter) do podłączenia projektoru/monitora

### Wyposażenie dodatkowe
- **Projektor lub monitor HDMI** — podłączony do laptopa przez HDMI
- **Smartfon/tablet** — jako czytnik (Reader) — dowolne urządzenie z przeglądarką
- **Router/access point** — do utworzenia lokalnej sieci Wi-Fi (tryb offline)

### Sieć
- Połączenie z Internetem **NIE jest wymagane** — system działa w trybie offline
- Sieć lokalna (LAN) — wszystkie urządzenia (serwer + klienci) na tej samej sieci
- Adres IP serwera — znany operatorowi (do skonfigurowania w QR kodzie)

---

## Wymagania systemowe (software)

- **System operacyjny:** Linux, macOS, Windows (WSL2)
- **Python:** wersja 3.10 lub nowsza (zalecane 3.12+)
- **Biblioteki Python:**
  - FastAPI ≥ 0.115 — framework webowy
  - Uvicorn ≥ 0.30 — serwer ASGI
  - SQLAlchemy ≥ 2.0 — warstwa dostępu do bazy danych
  - Pydantic ≥ 2.7 — walidacja danych
  - Jinja2 ≥ 3.1 — szablony HTML (jeśli używane)
  - qrcode ≥ 7.4 z Pillow — generowanie kodów QR (opcjonalne, wymagane dla `/qrcode`)

---

## Instalacja i uruchomienie

### Krok 1: Pobranie zależności

```bash
# Utwórz wirtualne środowisko Python
python3 -m venv .venv

# Aktywuj środowisko
. .venv/bin/activate              # Linux/macOS
# .venv\Scripts\activate          # Windows
```

### Krok 2: Instalacja pakietów

```bash
pip install -e ".[dev]"
# ALTERNATYWNY (jeśli brak dev):
pip install -r requirements.txt
```

### Krok 3: Konfiguracja

Skopiuj przykładowy plik konfiguracyjny:

```bash
cp scripts/example.env .env
```

Edytuj plik `.env` i ustaw odpowiednie wartości (szczegóły poniżej).

### Krok 4: Uruchomienie serwera

```bash
python run.py
```

Domyślny adres: **http://0.0.0.0:8000**

Z opcją auto-reload (tylko podczas developmetu):

```bash
python run.py --reload
```

### Krok 5: Otworzenie widoków

- **Panel operatora:** http://localhost:8000/control
- **Ekran główny (HDMI):** http://localhost:8000/display
- **Czytnik na telefonie:** http://localhost:8000/reader
- **Kody QR:** http://localhost:8000/qrcode

---

## Konfiguracja (zmienn środowiskowych / plik `.env`)

Wszystkie ustawienia ładują się z pliku `.env` (w głównym katalogu projektu) lub z zmiennych środowiskowych.

### Podstawowe ustawienia

| Zmienna | Opis | Domyślna wartość |
|---------|------|-------------------|
| `NAPISOWNIA_PASSWORD` | Hasło dostępu do panelu Control | `admin` |
| `NAPISOWNIA_DB_PATH` | Ścieżka do bazy danych SQLite | `./data/napisownia.db` |
| `NAPISOWNIA_HOST` | Adres IP nasłuchiwania serwera | `0.0.0.0` |
| `NAPISOWNIA_PORT` | Port TCP serwera | `8000` |

### Ustawienia sesji

| Zmienna | Opis | Domyślna wartość |
|---------|------|-------------------|
| `NAPISOWNIA_SESSION_SECRET` | Klucz szyfrujący sesje (pusty = wygenerowany losowo) | `""` |
| `NAPISOWNIA_SESSION_TTL` | Czas ważności sesji w sekundach | `43200` (12 godzin) |

### Ustawienia QR (strona `/qrcode`)

| Zmienna | Opis | Domyślna wartość |
|---------|------|-------------------|
| `NAPISOWNIA_WIFI_SSID` | Nazwa sieci WiFi do wyświetlenia | `Napisownia` |
| `NAPISOWNIA_WIFI_PASSWORD` | Hasło sieci WiFi do wyświetlenia | `change-me` |
| `NAPISOWNIA_READER_URL` | Zewnętrzny adres URL readera (opcjonalny; gdy puste — używany adres z żądania HTTP) | (puste) |

> **Uwaga:** `NAPISOWNIA_READER_URL` służy do zastąpienia automatycznie wykrywanego adresu. Gdy jest ustawione (np. `http://192.168.1.100:8000`), QR kod wygeneruje link pod ten adres — przydatne gdy QR kod jest skanowany przez urządzenie na innym hostie (inny niż ten na którym działa serwer).

### Tytuł spotkania

| Zmienna | Opis | Domyślna wartość |
|---------|------|-------------------|
| `NAPISOWNIA_TITLE` | Tytuł wyświetlany na ekranie głównym oraz na stronie QR | `Napisownia` |

Przykład konfiguracji (`scripts/example.env`):

```bash
# Podstawowe ustawienia serwera
NAPISOWNIA_PASSWORD=change-me
NAPISOWNIA_DB_PATH=./data/napisownia.db
NAPISOWNIA_HOST=0.0.0.0
NAPISOWNIA_PORT=8000

# QR — kody WiFi (nadpisuje domyślne)
NAPISOWNIA_WIFI_SSID=Napisownia
NAPISOWNIA_WIFI_PASSWORD=change-me

# QR — zewnętrzny adres readera (opcjonalnie; domyślnie używany localhost z requestu)
# NAPISOWNIA_READER_URL=http://192.168.1.100:8000

# Tytuł spotkania (wyświetlany na ekranie głównym oraz na stronie QR)
NAPISOWNIA_TITLE="Napisownia"
```

---

## Struktura projektu

```
napisownia/
├── napisownia/              # Kod źródłowy aplikacji
│   ├── core/                # Warstwa infrastruktury: baza danych, konfiguracja, zarządzanie stanem
│   ├── domain/              # Modele domenowe i reguły biznesowe (piosenki, wydarzenia)
│   ├── api/                 # REST API + WebSocket + serwowanie widoków HTML
│   ├── services/            # Usługi biznesowe (prezentacja, druk)
│   └── __init__.py
├── tests/                   # Testy automatyczne
├── scripts/                 # Skrypty pomocnicze i przykładowe pliki konfiguracyjne
├── data/                    # Baza danych SQLite (tworzona automatycznie)
├── pyproject.toml           # Konfiguracja projektu (zależności, skrypty)
├── requirements.txt         # Lista zależności (alternatywna instalacja)
├── uv.lock                  # Zablokowane wersje zależności (uv)
└── run.py                   # Punkt wejścia — uruchamia serwer
```

### Szczegóły modułów

- **`core/`** — `db.py` (baza SQLite), `config.py` (konfiguracja), `state.py` (zarządzanie stanem prezentacji)
- **`domain/`** — modele danych: piosenki (`SongTable`), wydarzenia (`Event`), linki (piosenki-wydarzenia)
- **`api/`** — kontrolery REST (`control.py`, `display.py`), WebSocket (`realtime.py`), widoki HTML
- **`services/`** — logika biznesowa: `presentation.py` (prezentacja), `printing.py` (druk)

---

## Źródła piosenek

Teksty piosenek trzymamy w `piosenki/*.txt` (jeden plik = jedna piosenka), a `scripts/import_piosenki.py`
wczytuje je do bazy. Pliki są komitowane (git); baza `data/napisownia.db` jest w `.gitignore`.

### Zewnętrzne źródła do przeanalizowania

- **HalleluJah Songbook — chwalapanu.pl**
  - Indeks pieśni: <https://www.chwalapanu.pl/indeks>
  - API (odczyt tekstu + chwytów): `GET https://www.chwalapanu.pl/api/song/<slug>`
    (np. `/api/song/krolu-moj-142`) — zwraca tytuł, autorów, tekst z chwytem i metryczkę.
  - Strona to SPA (JS) — `web_extract` nic nie zwróci; czytaj przez API (curl/fetch).
  - Wzorzec importu: pobierz JSON z API → wyciągnij tytuł/zwrotki/refren/bridge → zapisz do
    `piosenki/<Tytuł>.txt` w formacie importu → `python scripts/import_piosenki.py`.
  - **Weryfikacja odczytu:** dla piosenek znanych z sieci najpierw API songbooka,
    zdjęcie/OCR tylko do tego, czego w sieci nie ma (por. „Królu mój" — model VL wygrał 3/3
    miejsc, w których RapidOCR się mylił).

---

## Testy

Odpalaj lokalnie `python -m pytest` (szybki check pojedynczego pliku) lub pełny zestaw `python -m pytest -q -n auto` (równolegle, szybszy).

---

## Przykłady użycia

### Szybki start (minimalna konfiguracja)

```bash
# Sklonuj repozytorium
git clone <repozytorium>
cd napisownia

# Utwórz środowisko i zainstaluj
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

# Uruchom serwer (domyślne ustawienia)
python run.py

# Panel operatora: http://localhost:8000/control
# Ekran HDMI: http://localhost:8000/display
# Czytnik (telefon): http://localhost:8000/reader
```

### Pełna konfiguracja (z własnym ustawieniami)

```bash
# Skopiuj przykład i edytuj
cp scripts/example.env .env
nano .env       # zmień hasło, port, adres IP, tytuł...

# Uruchom serwer z konfiguracją
python run.py
```

---

## Rozwiązywanie problemów

### Serwer nie startuje

- Sprawdź czy port 8000 nie jest zajęty: `lsof -i :8000` (Linux/macOS) lub `netstat -ano | findstr 8000` (Windows)
- Upewnij się że plik `.env` istnieje i ma poprawne wartości
- Sprawdź logi w konsoli (uruchom z flagą `--reload` dla debugowania)

### Nie można połączyć się z serwerem z telefonu

- Upewnij się że telefon i serwer są na tej samej sieci Wi-Fi
- Sprawdź czy zapora sieciowa nie blokuje portu 8000
- Spróbuj otworzyć adres IP serwera bezpośrednio: http://192.168.1.100:8000

### QR kod nie działa

- Upewnij się że zainstalowane są biblioteki: `qrcode[pil]` oraz `Pillow`
- Sprawdź czy zmienna `NAPISOWNIA_READER_URL` nie zwraca niepoprawnego adresu URL
- Spróbuj wygenerować kod QR ponownie po restarcie serwera

---

## Licencja i copyright

Project Napisownia — system lokalny do wyświetlania tekstów piosenek.

Wersja: **0.2.0**

---

## Kontakt i wsparcie

W razie pytań lub problemów — sprawdź pliki konfiguracyjne w katalogu `scripts/` oraz przykładowe ustawienia w `scripts/example.env`.
