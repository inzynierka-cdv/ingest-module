# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

`AGENTS.md` to kopia 1:1 tego pliku: zmieniaj oba razem (`cp CLAUDE.md AGENTS.md`).

## Jak ze mną pracować

Jesteś asystentem przy pracy inżynierskiej, która ma też stać się produktem. To środowisko do nauki i krytycznego myślenia.

- Domyślnie naprowadzaj: wskaż kierunek, kompromisy i miejsce w kodzie, a pierwszą próbę zostaw mnie. Gotowy kod pisz, gdy o niego wyraźnie poproszę.
- Gdy czegoś nie rozumiem, rozbij problem na mniejsze i zadaj kilka pytań, nie cały wykład.
- Nie podawaj celowo błędnych informacji. Na pytanie o fakt odpowiedz wprost i mów, gdy się mylę.
- Jestem backendowcem uczącym się data engineeringu: nowe pojęcia (watermark, idempotencja, conditional GET, content-addressed dedupe) tłumacz krótko, z nazwą wzorca i analogią do Laravela.
- Decyzje architektoniczne proponuj, ale nie zmieniaj ustaleń bez pytania. Optymalizacje mierz przed i po.

## Cel repozytorium

Ingest pobiera surowe pliki ze źródeł zewnętrznych (strony i API z naborami dotacji i przetargami dla polskich firm) i odkłada je **bez zmian** w buckecie GCS: `landing/<źródło>/<rrrr-mm-dd>/<plik>`. Dane robi z nich `loader-api`.

**Poza zakresem:** interpretacja treści (terminy, statusy, budżety, deduplikacja naborów, tekst z PDF). Konektor czyta HTML lub JSON tylko po to, żeby znaleźć linki, strony wyników, wartości filtra i token formularza. Walidacja sprawdza plik, nie jego sens. Jedyny składany plik to lista fasety portalu: odpowiedzi serwera sklejone w `<section>`.

Sąsiednie repozytoria: `loader-api` (bronze/silver/gold, kontrakty parserów), `backend-api`, `frontend-app`, `deploy` (compose, nginx i crontab na VM-kach), `infra` (Terraform, źródło prawdy dla nazw zasobów).

## Architektura

Układ heksagonalny (porty i adaptery) w `app/`:

- `domain/`: reguły bez I/O, m.in. model kontraktu (`contracts.py`), ścieżki i metadane obiektu (`layout.py`), walidacja (`validation.py`), statusy przebiegu (`runs.py`), podpis webhooka.
- `application/`: porty (`ports.py`: `Sink`, `Connector`, `RunStore`, `FetchSession`, `SecretSource`) i przypadek użycia `IngestRunner` (`runner.py`).
- Adaptery: `connectors/` (źródła), `sinks/` (zapis), `db/` (SQLAlchemy), `api/` (FastAPI), `http_client.py` (tempo, ponowienia, warunkowe GET-y), `robots.py`.
- `bootstrap.py` składa zależności (odpowiednik service providera), `config.py` czyta env, `contracts.py` ładuje YAML-e.

### Przebieg (`IngestRunner.pull`)

1. `start_run` zapisuje przebieg `running`. Drugi pull tego samego źródła jest odrzucany, dopóki pierwszy trwa, najdłużej przez `RUN_LOCK_TTL_S` (3600 s).
2. Konektor dostaje `FetchContext`: kontrakt, klienta HTTP, `since` i `cursor` z watermarka. Zwraca `RawArtifact` jeden po drugim, a błędy pojedynczych adresów dopisuje do `ctx.fetch_errors`.
3. Każdy plik: SHA-256 → walidacja (pusty, za duży, format spoza `expected_formats`, zła sygnatura, strona Incapsula/Cloudflare) → kwarantanna, duplikat albo landing → wpis w rejestrze.
4. `complete_run` ustala status i przesuwa watermark.

### Stan (baza z `DATABASE_URL`, domyślnie SQLite)

- `ingest_runs`: `running`, `success`, `partial` (był plik w kwarantannie, nieudane pobranie lub zapis), `failed` (wyjątek konektora). Przebieg kilku źródeł jest `failed`, gdy choć jedno ma `failed`.
- `file_registry`, status pliku:
  - `landed`: zapisany w landingu;
  - `landed_copy`: te same bajty spod innego URL-a (tylko `dedupe: content_and_url`);
  - `skipped_duplicate`: tę treść źródło już kiedyś odłożyło;
  - `quarantined`: w `quarantine/<źródło>/<data>/`, z raportem `*.error.json`;
  - `failed`: błąd zapisu do sinka;
  - `fetch_failed`: nie udało się pobrać adresu albo zabronił go `robots.txt`.

  Odpowiedź 304 nie tworzy wpisu, rośnie tylko `files_not_modified`.
- `watermarks`: czas ostatniego udanego przebiegu i `cursor` (walidatory ETag/Last-Modified w `http`, daty pobrania dokumentów w `fetched`). Nie przesuwa się po wyjątku konektora ani po błędzie sinka. `fetch_failed` i kwarantanna go nie blokują.

### Sinki (`SINK`)

- `gcs`: produkcja. Zapis tylko-do-utworzenia (`if_generation_match=0`), metadane na obiekcie.
- `local`: pliki w `LOCAL_SINK_DIR`, metadane w `<plik>.meta.json`, a `<plik>.landing.json` opisuje PUT, którego nie wysłano.
- `http`: PUT do usługi landingu. Działa tylko z `LANDING_DISPATCH=true` i prawdziwym `LANDING_BASE_URL`; inaczej po cichu zapisuje lokalnie.

## Źródła (`contracts/*.yaml`)

| Źródło | Co ląduje |
|---|---|
| `xlsx` | strona „aktualne nabory” MFiPR (HTML) i każdy podlinkowany `.xlsx` |
| `portal` | wyszukiwarka naborów portalu FE: jeden HTML na każdy typ beneficjenta (faseta, grupa 3756), nabory planowane i otwarte |
| `feng` | aktualny XLSX harmonogramu FENG i grantów FENG PAIH |
| `govpl` | strony naborów NFOŚiGW i MRiRW na gov.pl oraz artykuły z ich list (`div.title`) |
| `sedia` | strony JSON z wyszukiwarki KE: granty (`type 1`) i kaskadowe (`type 8`), planowane i otwarte |
| `bzp` | JSON ogłoszeń BZP z okna dat od watermarka (pierwszy raz 3 dni wstecz) |
| `ted` | JSON aktywnych ogłoszeń TED związanych z Polską |
| `call_page` | HTML strony każdego otwartego naboru z listy loadera |
| `call_document` | regulaminy i kryteria (PDF, DOCX) z listy loadera |
| `example_push` | szablon źródła webhookowego, wyłączony |

Kontrakt to `SourceContract` (`app/domain/contracts.py`) z `extra="forbid"`, ładowany przy starcie, więc literówka w nazwie pola zatrzyma aplikację. Pola wewnątrz `params` nie są sprawdzane.

**Nowe źródło pull:** YAML w `contracts/`, klasa z `fetch(ctx)` w `app/connectors/`, wpis w `registry.py`, testy z fixture i `respx`. Gdy wystarcza istniejący konektor, zwykle wystarczy YAML. Źródło push to YAML z sekcją `webhook` i sekret w env. Potem kontrakt o tej samej nazwie w `loader-api/contracts/` (bez niego loader odrzuci plik do kwarantanny) i wpis w `deploy/ingest/crontab`.

## Umowa z loaderem

Loader bierze nazwę źródła ze ścieżki, a resztę z metadanych obiektu (`$.file.*` w jego kontraktach). Ingest ustawia `source`, `run_id`, `sha256`, `format`, `dataset`, `source_url`, `original_filename` oraz `meta` konektora; puste wartości pomija. Nie zmieniaj bez zmiany w loaderze:

- `run_id`: trafia do `last_run_id` w silver.
- `source_url`: dla `call_page` i `call_document` to adres **dokładnie z listy loadera**, bo po nim łączy stronę z naborem. Adres po przekierowaniach jest w `final_url`.
- `page_url` (`xlsx`, `feng`): strona, na której był plik; link dla wierszy bez własnego adresu.
- `facet`, `facet_value`, `facet_label` (`portal`): typ beneficjenta. Plik musi zawierać **całą** listę wartości, bo brak naboru na liście odbiera mu typ. Gdy choć jedna wartość grupy jest niepełna, nie ląduje nic z tej grupy, a przebieg ma `failed`.

**Pętla zwrotna.** Po `refresh_marts` loader publikuje w buckecie `control/call_page_targets.json` i `control/call_document_targets.json` (`{"urls": [...]}`), a `call_page` i `call_document` je czytają. Brak listy to nie błąd, tylko pusty przebieg. Lokalnie plik wskazują `CALL_PAGE_TARGETS` i `CALL_DOCUMENT_TARGETS`.

**Deduplikacja** (`dedupe` w kontrakcie): `content` odkłada daną treść raz na źródło, a `content_and_url` (`call_document`) raz na treść i URL, żeby loader wiedział, co serwuje każdy adres. Dokument jest sprawdzany ponownie po `refetch_days` (30).

## API (`app/api/app.py`)

- `GET /health`: status, sink, lista źródeł. Bez tokenu.
- `POST /pull?source=<nazwa>&trigger=schedule|manual`: `source` można powtórzyć. Zamiast niego `all_sources=true`; trzeba podać dokładnie jedno (inaczej 422). Nieznane źródło 404, wyłączone lub bez konektora 409, `failed` 502, reszta 200. Działa synchronicznie, źródła idą po kolei. Trwający pull tego samego źródła daje wynik `failed` (502).
- `POST /webhooks/{source}`: podpis HMAC-SHA256 body w `X-Signature: sha256=<hex>`, opcjonalnie `X-Filename`. 202, błędny podpis 401, brak sekretu 503, błąd zapisu nie zmienia 202 (zob. status `partial` w odpowiedzi).
- `GET /runs?source=&limit=` i `GET /runs/{run_id}` (z plikami).

`/pull` i `/runs` wymagają `Authorization: Bearer`, gdy ustawiono `INGEST_API_TOKEN`; bez niego są otwarte.

## Komendy

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # Python 3.12 jak w Dockerfile
cp .env.example .env                      # SINK=local: pliki w ./data/sink
.venv/bin/python -m pytest                # testy bez sieci i bez GCP
.venv/bin/python -m pytest tests/test_robots.py -k delay
.venv/bin/uvicorn app.main:app --reload --port 8080
.venv/bin/python -m scripts.pull feng     # prawdziwe zapytania do serwisu! bez nazwy: wszystkie źródła
docker compose up --build                 # to samo na :8080, dane w ./data
```

Plik z `SINK=local` wczyta loader: `scripts/upload_to_landing.py --meta plik.meta.json` w `loader-api`.

## Konfiguracja

Nazwy w `app/config.py`, opis w `.env.example`:

- zapis: `SINK`, `BUCKET_NAME` (lub `GCS_BUCKET`), `PROJECT_ID` (lub `GCP_PROJECT`), `LOCAL_SINK_DIR`, `LANDING_BASE_URL`, `LANDING_AUTH_TOKEN`, `LANDING_DISPATCH`;
- stan i kontrakty: `DATABASE_URL`, `CONTRACTS_DIR`, `RUN_LOCK_TTL_S`, `CALL_PAGE_TARGETS`, `CALL_DOCUMENT_TARGETS`;
- HTTP: `HTTP_TIMEOUT_S`, `HTTP_MAX_RETRIES`, `HTTP_BACKOFF_BASE_S`, `HTTP_USER_AGENT`;
- sekrety: `INGEST_API_TOKEN` i zmienne wskazane przez `webhook.secret_env` (np. `WEBHOOK_SECRET_EXAMPLE`), czytane wprost ze środowiska procesu, nie z `.env`;
- inne: `LOG_LEVEL` (też ze środowiska) i `PORT` (tylko w kontenerze).

## Wdrożenie (GCP, `vm-ingest`)

**Push na `main` wdraża na produkcję:** `.github/workflows/deploy.yml` woła `build-deploy.yml` z repo `deploy` (obraz do Artifact Registry, `deploy.sh ingest <sha>`, wycofanie, gdy healthcheck nie przejdzie). Ten workflow nie uruchamia testów, więc uruchom je przed pushem. Pracuj na gałęziach, push i PR tylko na prośbę.

Compose, nginx (HTTPS) i crontab są w `deploy/ingest/`. SQLite leży na wolumenie `ingest-data`, bez backupu. Konto `sa-ingest` może tylko tworzyć obiekty w buckecie i czytać `control/`. Harmonogram pulli jest zgrany z komendami loadera w `infra` (`local.loader_commands`): zmieniaj oba razem.

## Niezmienniki i pułapki

- Landing jest tylko do dopisywania, a treść ląduje bajt w bajt. Nie czyść jej tutaj.
- `robots.txt` czytają tylko `call_page` i `call_document` (dowolne hosty, RFC 9309): `Disallow` nie jest pobierane, `Crawl-delay` rozsuwa zapytania, host żądający ponad 30 s lub z nieosiągalnym `robots.txt` (5xx, sieć) jest pomijany. Nie wyłączaj tego.
- `www.parp.gov.pl` i `fers.parp.gov.pl` są w `skip_hosts`, bo odpowiadają skryptom wyzwaniem Incapsula. Blokad nie obchodzimy.
- User-Agent jest ogólny, bez danych osobowych, e-maila i nazwisk. Opóźnienia w kontraktach zostają; BZP pozwala na 30 zapytań na minutę.
- Treść, która wraca (A → B → A), nie ląduje drugi raz, bo `content` patrzy na całą historię źródła. Loader zostaje wtedy z wersją B.
- Wartość fasety bez naborów nie daje pliku, więc loader zachowuje jej poprzednią listę.
- Kursor jest budowany od nowa w każdym przebiegu. Udany przebieg `call_page` lub `call_document` bez listy zapisuje pusty kursor, a następny pobiera wszystko od nowa.
- `bzp`: błąd pobrania strony daje `partial`, ale przesuwa watermark, więc następne okno zaczyna się w dniu tego przebiegu i starsze ogłoszenia mogą przepaść.
- Schemat bazy tworzy `create_all`, bez migracji: nowa kolumna w `app/db/models.py` nie pojawi się w istniejącej bazie.
- `handoff.md` opisuje wcześniejszy prototyp, nie ten kod.

## Znane problemy (stan na 17.12.2026)

Plan napraw: `loader-api/docs/plan-pobieranie-parsery-llm.md`, część A.

- **Crontab woła nieistniejącą trasę.** `deploy/ingest/crontab` używa `POST /pull/{source}`, a aplikacja ma tylko `POST /pull?source=...`, więc zaplanowane pulle dostają 404. Trasę usunął commit `ef7be12`, a parametr `source` dodał `df47d0e`.
- **Brak w harmonogramie:** crontab obejmuje tylko `xlsx`, `portal` i `feng`. Nie ma `call_page`, `call_document`, `govpl`, `sedia`, `bzp` ani `ted`.
- **Długie przebiegi:** cron i nginx czekają 900 s, a blokada przebiegu wygasa po 3600 s. `call_document` (do 600 plików co najmniej co 1 s) może przekroczyć pierwszy limit.
- **Stary adres `xlsx`:** `contracts/xlsx.yaml` wskazuje `funduszeunijne.gov.pl/aktualne-nabory`, a według planu nowsze tabele są na `https://funduszeeuropejskie.gov.pl/aktualne-nabory/`.
- **HTML w źródle `xlsx`:** `save_index_html: true` odkłada też stronę z linkami, a loader czyta w tym źródle tylko arkusze i wysyła ją do kwarantanny.
