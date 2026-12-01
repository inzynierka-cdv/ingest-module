# ingest-module

Bezstanowy serwis ingestu dla wyszukiwarki grantów MŚP (lewa część [docs/architecture_graph.png](docs/architecture_graph.png)).
Pobiera surowe pliki ze źródeł zewnętrznych i odkłada je **bez transformacji** do landing zone.
Normalizacja, statusy naborów, deduplikacja rekordów itd. są w warstwie bronze/silver (inne repo).



```
Cloud Scheduler --POST /pull/{source}--> ingest --GET/POST--> źródła (funduszeunijne.gov.pl, nowoczesnagospodarka.gov.pl, ...)
system zewn.  --POST /webhooks/{source}-->  |
                                            +--PUT landing/{source}/{YYYY-MM-DD}/{run_ts}_{plik}--> LANDING_BASE_URL
                                            +--> metadane: watermarks, file_registry, ingest_runs (SQLAlchemy)
```

## Źródła (`contracts/*.yaml`)

| source | konektor | co ląduje |
|---|---|---|
| `xlsx` | `mfipr_xlsx` | strona `aktualne-nabory` (HTML) + każdy podlinkowany `.xlsx` MFiPR |
| `portal` | `mfipr_portal` | kolejne strony partiala HTML z `FiltersSurface/GetNabory` (domyślnie MŚP, planowane + aktualne) |
| `feng` | `feng` | aktualny XLSX harmonogramu FENG oraz harmonogramu grantów FENG PAIH |
| `example_push` | — (webhook) | szablon źródła push, domyślnie wyłączony |

Kontrakt opisuje URL-e, parametry, oczekiwane formaty, limit rozmiaru, opóźnienie między requestami
i (opcjonalnie) konfigurację webhooka. Nowe źródło pull = nowy plik YAML + klasa w `app/connectors/` zarejestrowana w `registry.py`.

## Zasady zapisu

- **Landing**: `landing/{source}/{YYYY-MM-DD}/{run_ts}_{nazwa}`; `PUT` z surowym body i nagłówkami
  `X-Ingest-Sha256`, `X-Ingest-Run-Id`, `X-Ingest-Source`, `X-Ingest-Source-Url`, `X-Ingest-Format`, `X-Ingest-Dataset`,
  `X-Ingest-Original-Filename` (wartości percent-encoded). `LANDING_AUTH_TOKEN` -> `Authorization: Bearer`.
- **Kwarantanna**: plik, który nie przejdzie sanity checku (puste body, za duży, zły format, brak sygnatury ZIP w XLSX,
  strona Incapsula/Cloudflare zamiast treści), idzie do `quarantine/{source}/{date}/...` + `*.error.json`.
- **Przyrostowość**: sha256 każdego pliku w `file_registry`; ta sama treść dla źródła ląduje tylko raz (`skipped_duplicate`).
  Pliki pobierane są warunkowo (`If-None-Match` / `If-Modified-Since` z kursora watermarka) -> `files_not_modified`.
- **Błędy**: martwy link pojedynczego pliku = rekord `fetch_failed` i status przebiegu `partial`; błąd zapisu do sinka
  blokuje przesunięcie watermarka; wyjątek konektora = `failed` (HTTP 502, więc Scheduler ponowi).

## Uruchomienie lokalne

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
copy .env.example .env            # SINK=local -> pliki w ./data/sink

.\.venv\Scripts\python -m scripts.pull xlsx portal feng   # albo: all
.\.venv\Scripts\uvicorn app.main:app --reload --port 8080
```

albo `docker compose up --build` (dane w `./data`).

## API

| endpoint | opis |
|---|---|
| `GET /health` | status + lista źródeł |
| `POST /pull/{source}?trigger=schedule\|manual` | synchroniczny przebieg; 200 (`success`/`partial`), 502 (`failed`), 409 (już trwa / źródło wyłączone) |
| `POST /webhooks/{source}` | body zapisywane as-is; wymaga `X-Signature: sha256=<hmac_sha256(secret, body)>`, opcjonalnie `X-Filename` |
| `GET /runs?source=&limit=` | dziennik przebiegów |
| `GET /runs/{id}` | przebieg + pliki z rejestru |

Jeśli ustawiony jest `INGEST_API_TOKEN`, `/pull` i `/runs` wymagają `Authorization: Bearer <token>`.

Przykład webhooka:

```bash
BODY='{"hello":"world"}'
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$WEBHOOK_SECRET_EXAMPLE" | sed 's/^.* //')
curl -X POST localhost:8080/webhooks/example_push -H "Content-Type: application/json" \
     -H "X-Signature: sha256=$SIG" -d "$BODY"
```

## Konfiguracja (env)

Zobacz [.env.example](.env.example). Najważniejsze: `SINK` (`local`/`http`), `LANDING_BASE_URL` (na razie placeholder
`https://landing.placeholder.invalid`), `DATABASE_URL` (SQLite lokalnie; na Cloud Run podpiąć Postgres, np.
`postgresql+psycopg://...` + dodać sterownik do `requirements.txt`), `INGEST_API_TOKEN`.

## Cloud Run + Cloud Scheduler

```bash
gcloud run deploy ingest-module --source . --region europe-central2 \
  --no-allow-unauthenticated \
  --set-env-vars SINK=http,LANDING_BASE_URL=https://landing.placeholder.invalid,DATABASE_URL=...

for SRC in xlsx portal feng; do
  gcloud scheduler jobs create http ingest-$SRC --location europe-central2 \
    --schedule "0 6 * * *" --time-zone "Europe/Warsaw" \
    --http-method POST --uri "https://<cloud-run-url>/pull/$SRC?trigger=schedule" \
    --oidc-service-account-email scheduler-invoker@<project>.iam.gserviceaccount.com \
    --attempt-deadline 30m
done
```

Uwaga: SQLite na Cloud Run jest ulotny (znika z instancją) - do produkcji ustawić `DATABASE_URL` na Postgres.
Z tego samego powodu blokada "jeden przebieg na źródło naraz" działa tylko w obrębie wspólnej bazy.

## Testy

```powershell
.\.venv\Scripts\python -m pytest
```
