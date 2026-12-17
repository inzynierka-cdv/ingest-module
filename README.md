# ingest-module

Bezstanowy serwis ingestu dla wyszukiwarki grantów MŚP (lewa część [docs/architecture_graph.png](docs/architecture_graph.png); graf rysuje `docs/architecture_graph.py`, zob. niżej).
Pobiera surowe pliki ze źródeł zewnętrznych i odkłada je **bez transformacji** do landing zone.
Normalizacja, statusy naborów, deduplikacja rekordów itd. są w warstwie bronze/silver (inne repo).

Warstwy w `app/`: `domain` (reguły bez I/O), `application` (przebieg pull/push przez porty), `db` i `sinks` (adaptery), `api` (FastAPI). Składanie zależności jest w `bootstrap.py`.

```
cron (vm-ingest) --POST /pull?source=...--> ingest --GET/POST--> wybrane albo wszystkie włączone źródła
system zewn.  --POST /webhooks/{source}-->  |
                                            +--> gs://{BUCKET_NAME}/landing/{source}/{data}/{plik}
                                            +--> metadane: watermarks, file_registry, ingest_runs (SQLAlchemy)
```

Landing to bucket GCS z diagramu (`inzynierka-cdv-landing`, `europe-central2`). Przy `SINK=gcs` ingest zapisuje do niego bezpośrednio przez API Cloud Storage, a `object_uri` to `gs://...`. Zapis jest tylko-do-utworzenia (`if_generation_match=0`): istniejący obiekt nie jest nadpisywany, a konto `sa-ingest` ma w IAM wyłącznie `roles/storage.objectCreator`. Nowy plik wystawia zdarzenie `OBJECT_FINALIZE` na temat Pub/Sub `landing-events`, który loader (repo `loader-api`) czyta przez subskrypcję pull i wczytuje do bronze/silver. `SINK=local` zostawia te same ścieżki w `./data/sink`, do pracy bez dostępu do GCP.

## Źródła (`contracts/*.yaml`)

| source | konektor | co ląduje |
|---|---|---|
| `xlsx` | `mfipr_xlsx` | arkusze MFiPR z [aktualnych naborów](https://funduszeeuropejskie.gov.pl/aktualne-nabory/), bez HTML indeksu |
| `portal` | `mfipr_portal` | nabory planowane i aktualne z `FiltersSurface/GetNabory`, osobno dla każdego typu beneficjenta (fasety, niżej) |
| `feng` | `feng` | aktualny XLSX harmonogramu FENG oraz harmonogramu grantów FENG PAIH |
| `govpl` | `govpl` | strony naborów NFOŚiGW i MRiRW; z listingu gov.pl także linki `div.title` |
| `sedia` | `sedia` | strony JSON z SEDIA: granty `type=1` i kaskadowe `type=8`, status planowany + otwarty |
| `bzp` | `bzp` | strony JSON ogłoszeń BZP (`ContractNotice`) z okna dat |
| `ted` | `ted` | strony JSON aktywnych ogłoszeń TED dla Polski |
| `call_page` | `call_pages` | strona każdego otwartego naboru (HTML) z listy `control/call_page_targets.json`, którą loader publikuje w buckecie po odświeżeniu martów; linki `http://` najpierw przez https |
| `call_document` | `call_documents` | regulamin i kryteria otwartych naborów (PDF, DOCX) z listy `control/call_document_targets.json` od loadera; format po sygnaturze pliku, nie po `Content-Type`; URL pobierany raz i sprawdzany ponownie po `refetch_days` (data w kursorze, `fetched`), bo zmieniony regulamin to zwykle nowy plik; `dedupe: content_and_url`: te same bajty spod innego URL-a lądują jeszcze raz jako kopia (`landed_copy`), bo instytucje wgrywają jeden dokument osobno do każdego naboru |
| `example_push` | — (webhook) | szablon źródła push, domyślnie wyłączony |

Kontrakt opisuje URL-e, parametry, oczekiwane formaty, limit rozmiaru, opóźnienie między requestami
i (opcjonalnie) konfigurację webhooka. Nowe źródło pull = nowy plik YAML + klasa w `app/connectors/` zarejestrowana w `registry.py`.

**Fasety portalu (facet harvesting).** Lista naborów portalu nie mówi, kto może składać wnioski, ale wyszukiwarka
filtruje po typie beneficjenta.
- **Wyszukiwanie.** Konektor `portal` czyta wartości grupy filtra ze strony wyszukiwarki (`facets` w kontrakcie, grupa
  3756) i szuka osobno dla każdej wartości.
- **Zapis.** Wszystkie strony wyników jednej wartości lądują jako jeden plik, czyli pełna lista tej wartości
  (`getnabory_<grupa>-<wartość>.html`). Metadane pliku to `facet`, `facet_value`, `facet_label` i `results`.
- **Kompletność.** Jeśli dla którejkolwiek wartości grupy liczba zebranych linków różni się od liczby, którą podaje
  portal, nie ląduje nic z tej grupy. Niepełna lista odebrałaby loaderowi typy naborów, których na niej zabrakło.
- **Koszt.** To ok. 260 zapytań na przebieg (ok. 13 min przy 1 s przerwy).
- **Wyłączenie.** Pusta lista `facets` wraca do pobierania stronami.

## Zasady zapisu

- **Landing**: `landing/{source}/{YYYY-MM-DD}/{run_ts}_{nazwa}`; surowe body, a w metadanych obiektu `sha256`, `run_id`,
  `source`, `source_url`, `format`, `dataset`, `original_filename`.
- **Kwarantanna**: plik, który nie przejdzie sanity checku (puste body, za duży, zły format, brak sygnatury ZIP w XLSX,
  strona Incapsula/Cloudflare zamiast treści), idzie do `quarantine/{source}/{date}/...` + `*.error.json`.
- **PARP**: `www.parp.gov.pl` i `fers.parp.gov.pl` są w `skip_hosts` stron i dokumentów naborów. Sprawdzone 15.12.2026:
  każdy adres, także `robots.txt`, `sitemap.xml`, pliki `/storage/...` i `/api/...`, zwraca skryptowi 212-bajtowe
  wyzwanie Incapsula (JavaScript). Ochrony przed botami nie obchodzimy. Nabory PARP przychodzą z portalu FE
  (`portal`) i harmonogramów (`xlsx`, `feng`), a ich regulaminy da się czytać tylko z kopii na innych hostach.
- **robots.txt**: `call_page` i `call_document` chodzą po stronach dowolnych instytucji, więc przed pierwszym
  zapytaniem do hosta w przebiegu czytają jego `robots.txt` (`app/robots.py`, RFC 9309). Ścieżka z `Disallow` nie jest
  pobierana, a `Crawl-delay` / `Request-rate` rozsuwa zapytania do tego hosta (fers.mrpips.gov.pl prosi o 5 s; kontrakt
  sam trzyma 1 s między dowolnymi zapytaniami). Brak pliku albo 4xx: wszystko dozwolone; 5xx, błąd sieci albo 429 po
  ponowieniach: host pominięty w tym przebiegu. Host, który prosi o więcej niż `max_crawl_delay_s` (30 s), jest pomijany,
  a nie pobierany szybciej. Każdy pominięty adres to rekord `fetch_failed` z powodem.
- **Przyrostowość**: sha256 każdego pliku w `file_registry`; ta sama treść dla źródła ląduje tylko raz (`skipped_duplicate`).
  Pliki pobierane są warunkowo (`If-None-Match` / `If-Modified-Since` z kursora watermarka) -> `files_not_modified`.
- **Błędy**: martwy link pojedynczego pliku = rekord `fetch_failed` i status przebiegu `partial`; błąd zapisu do sinka
  blokuje przesunięcie watermarka; wyjątek konektora = `failed` (HTTP 502, więc Scheduler ponowi).

## Uruchomienie lokalne

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
copy .env.example .env            # SINK=local -> pliki w ./data/sink; SINK=gcs -> bucket

.\.venv\Scripts\python -m scripts.pull                 # wszystkie włączone źródła
.\.venv\Scripts\python -m scripts.pull govpl          # jedno źródło, tylko do ręcznego sprawdzenia
.\.venv\Scripts\uvicorn app.main:app --reload --port 8080
```

albo `docker compose up --build` (dane w `./data`).

## API

| endpoint | opis |
|---|---|
| `GET /health` | status + lista źródeł |
| `POST /pull?source=<nazwa>&trigger=schedule\|manual` | przebieg wybranych źródeł; `source` można powtórzyć (`?source=xlsx&source=feng`), źródła idą po kolei; 200 (`success`/`partial`), 502 gdy którekolwiek ma `failed`, 404 dla nieznanego źródła, 409 dla wyłączonego lub bez konektora (wtedy nic się nie uruchamia) |
| `POST /pull?all_sources=true&trigger=...` | przebieg wszystkich włączonych źródeł z konektorem; trzeba podać dokładnie jedno z `source` i `all_sources`, inaczej 422 |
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

Zobacz [.env.example](.env.example). Najważniejsze: `SINK` (`local`/`gcs`), `BUCKET_NAME`, `PROJECT_ID`
(nazwy z Terraforma w repo `infra`; stare `GCS_BUCKET` / `GCP_PROJECT` też działają), `DATABASE_URL`, `INGEST_API_TOKEN`.
Lokalnie przy `SINK=gcs` dane logowania z `gcloud auth application-default login`, na VM-ce konto `sa-ingest`.

## Deploy (VM `vm-ingest`)

Push na `main` uruchamia [.github/workflows/deploy.yml](.github/workflows/deploy.yml): wspólny workflow z repo
`inzynierka-cdv/deploy` buduje obraz, wypycha go do Artifact Registry i przez SSH (IAP) wywołuje na VM-ce
`deploy.sh ingest <sha>`. Konfiguracja kontenera (`SINK=gcs`, `BUCKET_NAME`, `INGEST_API_TOKEN`, SQLite na wolumenie)
jest w `deploy/ingest/compose.yaml`; harmonogram (`ingest/crontab`) uruchamia kontener `cron` z tego samego repo.

## Testy

```powershell
.\.venv\Scripts\python -m pytest
```

## Graf architektury

`docs/architecture_graph.png` pokazuje cały potok (ingest → bucket → loader → aplikacja). Źródłem jest
`docs/architecture_graph.py`: zmień w nim pudełka lub strzałki, uruchom `python docs/architecture_graph.py`
(zapisuje `docs/architecture_graph.svg`), a PNG wyrenderuj z SVG, np. otwierając go w przeglądarce
albo przez Playwright w rozdzielczości 3000 × 1500.
