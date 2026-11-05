# Handoff: Granty + Przetargi PL (prototyp)

Dokument do wklejenia w nowe repo. Stan ustaleń z Cloud Agent chat (październik–listopad 2026).  
Cel produktu: wyszukiwarka **dofinansowań / grantów dla MŚP w Polsce** (+ opcjonalnie przetargi).

---

## 1. Co zbudowano

Prototyp w Pythonie (FastAPI + SQLite + scrapery):

- sync wielu źródeł → lokalna baza
- API JSON + surowy UI HTML (wygląd celowo byle jaki)
- osobne tabele: **granty** (`calls`) vs **przetargi** (`tenders`)

Repo w chacie żyło pod `/agent/granty-msp` (git lokalny, commity `e79feb8`, `23462c5`).  
**Na końcu sesji katalog zniknął z VM** — ten handoff + historia chatu to źródło do odtworzenia.

Stack:

```
Python 3.12, FastAPI, uvicorn, httpx, BeautifulSoup, openpyxl, Jinja2, SQLite
```

Uruchomienie (docelowe):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.sync --grants-only   # lub pełny sync
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- UI granty: `GET /`
- UI przetargi: `GET /tenders`
- API: `/api/calls`, `/api/tenders`, `/api/stats`
- Sync: `POST /api/sync?sources=xlsx,portal,feng,govpl,sedia,bzp,ted`

---

## 2. Architektura

```
Źródła zewnętrzne
  → scrapery (httpx) + normalize
  → SQLite (calls | tenders | sync_runs)
  → FastAPI (/api/*) + HTML
```

```mermaid
flowchart TB
  subgraph SRC["Źródła"]
    MFiPR_X["MFiPR XLSX"]
    MFiPR_P["MFiPR GetNabory"]
    FENG["FENG harmonogram XLSX"]
    GOV["gov.pl NFOŚiGW/MRiRW"]
    SEDIA["SEDIA F&T API"]
    BZP["BZP e-Zamówienia"]
    TED["TED API"]
  end
  subgraph ETL["app/scraper"]
    SYNC["sync.py"]
  end
  subgraph DB["data/grants.db"]
    CALLS[(calls)]
    TENDERS[(tenders)]
  end
  MFiPR_X & MFiPR_P & FENG & GOV & SEDIA --> SYNC --> CALLS
  BZP & TED --> SYNC --> TENDERS
  CALLS --> API["FastAPI"]
  TENDERS --> API
```

**Ważne:** granty i przetargi to **różne źródła i różne tabele**. Nie mieszać w jednym feedzie bez filtra `typ`.

---

## 3. Źródła danych i sposób pulla

### 3.1 Granty → `calls`

| Kod sync | `source` w DB | Skąd | Jak |
|---|---|---|---|
| `xlsx` | `xlsx_national`, `xlsx_regional`, `xlsx_kpo`, `xlsx_interreg` | https://www.funduszeunijne.gov.pl/aktualne-nabory | HTML → linki `.xlsx` → openpyxl |
| `portal` | `portal_ajax` | https://www.funduszeunijne.gov.pl/strony/skorzystaj/nabory/ | `POST …/FiltersSurface/GetNabory` (HTML partial); captcha token można puste; filtry MŚP (`3756=657`), status, FENG (`10502=3740`) |
| `feng` | `feng_harmonogram`, `feng_paih` | nowoczesnagospodarka.gov.pl + FE PAIH | najnowszy XLSX harmonogramu FENG (PARP, NCBR, BGK, FNP) + granty PAIH |
| `govpl` | `nfosigw`, `mrirw` | gov.pl NFOŚiGW / MRiRW | scrape list `div.title a` |
| `sedia` | `sedia` | EU Funding & Tenders | `POST https://api.tech.ec.europa.eu/search-api/prod/rest/search?apiKey=SEDIA` multipart; **`type=1`**, status `31094501/02`, okres 2021–27 |

WWW **PARP / BGK** bywa za Incapsula/Cloudflare → nie scrapować na siłę; FENG XLSX pokrywa te instytucje.

### 3.2 Przetargi → `tenders`

| Kod | `source` | Skąd | Jak |
|---|---|---|---|
| `bzp` | `bzp` | https://ezamowienia.gov.pl/mo-board/api/v1/notice | GET JSON, cursor `SearchAfter`; limit **30 req/min/IP** → delay ~2.2 s + retry na 403 |
| `ted` | `ted` | https://api.ted.europa.eu/v3/notices/search | POST JSON, PL (`place-of-performance` / `buyer-country`), `scope=ACTIVE`; pole tytułu: `title-proc` |

### 3.3 Przykładowy raw grant (XLSX krajowy)

Źródło: `NABORY_Krajowe_Programy_*.xlsx`, sheet `Aktualne_konkurencyjne`.

`raw_json` (przykład SMART konsorcja):

```json
{
  "source_url": "https://www.funduszeunijne.gov.pl/media/176380/NABORY_Krajowe_Programy_pazdziernik_13.xlsx",
  "sheet": "Aktualne_konkurencyjne",
  "row": 4,
  "values": [
    "1.1",
    "Ścieżka SMART (nabór dla konsorcjów)",
    "FENG",
    "konkurencyjny",
    "2026-08-07",
    "2026-10-16",
    "Wsparcie projektów B+R …",
    "Narodowe Centrum Badań i Rozwoju",
    "350",
    "https://www.funduszeunijne.gov.pl/nabory/…",
    "Konsorcja przedsiębiorstw, …"
  ]
}
```

Po normalizacji m.in.: `budget_mln_pln=350`, `institution=NCBR`, `for_sme=1`, `status=open` (uwaga: status bywa zły — patrz §5).

---

## 4. Struktura plików (do odtworzenia)

```
granty-msp/
  README.md
  requirements.txt
  .gitignore          # .venv, data/*.db
  app/
    main.py           # FastAPI
    db.py             # SQLite: calls, tenders, sync_runs
    templates/
      index.html      # granty + filtr typ
      tenders.html
    scraper/
      sync.py
      normalize.py
      xlsx_tables.py
      portal_ajax.py
      feng_harmonogram.py
      govpl_nabory.py
      sedia.py
      bzp.py
      ted.py
  scripts/
    sync.py           # CLI
  data/
    grants.db         # generowane
```

`requirements.txt`:

```
fastapi>=0.115.0
uvicorn[standard]>=0.32.0
httpx>=0.27.0
beautifulsoup4>=4.12.0
lxml>=5.0.0
openpyxl>=3.1.0
jinja2>=3.1.0
python-multipart>=0.0.9
```

---

## 5. Znane limity / bugi

1. **`status=open` bywa kłamstwem** — parser XLSX oznacza „aktualne” sheet jako open **bez** porównania `end_date` z dziś. Przykład: rekord #86 Lubelskie, `end_date=2026-10-01`, strona naboru = zamknięty.  
   → Fix: wyliczać status z dat (`end < today → closed`).
2. **`for_sme` częściowo heurystyka** (tekst grupy docelowej / filtr portalu). Nie traktować jako 100% pewne.
3. **Duplikaty** portal ↔ xlsx ↔ feng możliwe (brak twardej deduplikacji po URL).
4. **SEDIA** w prototypie: tylko `type=1`. Brak `type=8` (cascade / FSTP).
5. **Brak pola `forma_wsparcia`** (wszystko wygląda jak „dotacja”).
6. Portal FE: wynik `GetNabory` to HTML, nie JSON; paginacja `/strona=N`.
7. BZP: rate limit 30/min — bez delay sync pada na 403.

Dane z oficjalnych źródeł są **realne** (nie mocki); warstwa tagów/statusów jest nasza i niedoskonała.

---

## 6. Soft money / API — wnioski z helper doc (4.10.2026)

Dokument użytkownika (mapa soft money). Kluczowe:

| Forma | W API? | Gdzie |
|---|---|---|
| Dotacje UE (Horizon, LIFE, …) | tak | SEDIA `type=1` |
| Lump sum / EIC blended | tak (jako `typesOfAction`) | SEDIA |
| **Kaskadowe granty FSTP** | tak | SEDIA **`type=8`** (~1.6k; ~184 open/forthcoming — potwierdzone live) |
| Oferta PARP | prawdopodobnie | API PARP (dane.gov.pl #4350, token, CC BY 4.0) |
| Historia de minimis | tak | SUDOP UOKiK (#6068) |
| Lista beneficjentów 2021–27 | tak (XLSX/CSV) | dane.gov.pl #13939 |
| Pożyczki / gwarancje / InvestEU | nie | scraping |
| Przetargi | tak, ale to nie soft money | SEDIA `type=2`, TED, BZP |

**Potwierdzone live (Cloud Agent):**

- SEDIA `type=0/1/2/8` totals OK  
- statusy `31094501` forthcoming-ish, `31094502` open-ish, `31094503` closed  
- datasety #4350, #6068, #13939 istnieją na `api.dane.gov.pl`

**Rekomendowany schemat `Nabór`:**

- `forma_wsparcia`: `dotacja` | `dotacja_ryczałtowa` | `grant_kaskadowy` | `nagroda` | `grant+equity` | `pożyczka` | `pożyczka_z_umorzeniem` | `gwarancja` | `bon` | `dofinansowanie_usługi` | `ulga_podatkowa`
- `źródło_danych`: `api` | `scraping` | `plik`
- `kwota_min` / `kwota_max`

**Pułapki SEDIA:** multipart + `Content-Type: application/json` na częściach; limity ~10k; daty filtr lokalnie; cache + backoff.

---

## 7. Priorytet kolejnych kroków

1. Odtworzyć kod w nowym repo (z tego handoffu + historii chatu / commitów).
2. Fix statusów po `end_date`.
3. Dodać SEDIA **`type=8`** (cascade) — wyróżnik MŚP.
4. Pole `support_form` / `forma_wsparcia` + kwoty z `budgetOverview` gdzie da się.
5. Ingest listy beneficjentów #13939 (matching „firmy jak Ty”).
6. Token API PARP + sprawdzenie zakresu (#4350).
7. SUDOP — check de minimis po NIP (kwalifikowalność).
8. Dedup po URL między xlsx/portal/feng.
9. (Później) pożyczki/gwarancje — świadomie scraping, nie API.

---

## 8. Komendy sync (CLI)

```bash
python -m scripts.sync                 # wszystko
python -m scripts.sync --grants-only   # xlsx,portal,feng,govpl,sedia
python -m scripts.sync --tenders-only  # bzp,ted
python -m scripts.sync --feng-only
python -m scripts.sync --sedia-only
python -m scripts.sync --bzp-only --tender-days 3
```

Default sources w kodzie:  
`xlsx, portal, feng, govpl, sedia, bzp, ted`.

---

## 9. Kontekst produktu (DLACZEGO)

- Brak jednego oficjalnego API „wszystkie granty MŚP PL”.
- Rdzeń krajowy = MFiPR (XLSX miesięczne + portal nabory).
- PARP/NCBR najłatwiej przez **harmonogram FENG XLSX**, nie przez ich WWW.
- Unia centralna = SEDIA (publiczny `apiKey=SEDIA`).
- Przetargi dodane na życzenie (BZP + TED) — osobna ścieżka od grantów.

---

## 10. Checklist odtworzenia w nowym repo

- [ ] Utworzyć strukturę z §4
- [ ] Wkleić/zaimplementować scrapery wg §3
- [ ] `scripts.sync` + FastAPI jak wyżej
- [ ] Pierwszy sync `--grants-only`, sprawdzić `/api/stats`
- [ ] Naprawić status vs `end_date`
- [ ] Dodać SEDIA type=8 + `forma_wsparcia`
- [ ] Nie commitować `.venv/` ani `data/*.db`

---

*Handoff wygenerowany z rozmowy Cloud Agent „Dofinansowania i granty api” (bc-01a183ce-…).  
Owner rozmowy: Kacper Żarna.*