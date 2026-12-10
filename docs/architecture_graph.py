"""Draws docs/architecture_graph.svg, the whole data pipeline (ingest → GCS → loader → app).

Edit the boxes and arrows below and run `python docs/architecture_graph.py`; then render the PNG from the SVG
(any browser or `npx playwright screenshot`, see README). Coordinates are in pixels of a 3000 × 1500 canvas.
"""

from pathlib import Path
from xml.sax.saxutils import escape

W, H = 3000, 1500
BG, PANEL, BOX, LINE, TEXT, MUTED = "#161616", "#232a33", "#121212", "#d8d8d8", "#f2f2f2", "#a9b1bb"
NEW = "#2dd4bf"  # what the last iteration added: call pages, LLM extraction, HTTP between loader and backend
ERR, META = "#ef4444", "#a78bfa"
GROUPS = {"blue": ("#1d2633", "#3b5b8f"), "grey": ("#24272c", "#4b5563"), "amber": ("#2b2416", "#8a6a2c"),
          "violet": ("#231b33", "#6d4fb3"), "teal": ("#13282a", "#2a7f78")}

out: list[str] = []


def text(x, y, lines, size=15, color=TEXT, weight="normal", anchor="middle", italic=False):
    lines = [lines] if isinstance(lines, str) else lines
    style = ' font-style="italic"' if italic else ""
    spans = "".join(
        f'<tspan x="{x}" dy="{0 if i == 0 else size * 1.35}">{escape(line)}</tspan>' for i, line in enumerate(lines)
    )
    out.append(
        f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" '
        f'text-anchor="{anchor}"{style}>{spans}</text>'
    )


def group(x, y, w, h, title, tone="blue"):
    fill, stroke = GROUPS[tone]
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    text(x + 18, y + 30, title, size=19, weight="600", anchor="start")


def box(x, y, w, h, title, sub=(), new=False, tone=None):
    stroke = NEW if new else (tone or "#5b6573")
    out.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{BOX}" stroke="{stroke}" '
        f'stroke-width="{2.5 if new else 1.5}"/>'
    )
    sub = [sub] if isinstance(sub, str) else list(sub)
    block = 19 + len(sub) * 15 * 1.35
    top = y + (h - block) / 2 + 16
    text(x + w / 2, top, title, size=18, weight="600", color=NEW if new else TEXT)
    if sub:
        text(x + w / 2, top + 27, sub, size=14.5, color=MUTED)
    if new:
        badge(x + w - 58, y - 11)


def badge(x, y):
    out.append(f'<rect x="{x}" y="{y}" width="50" height="22" rx="11" fill="{NEW}"/>')
    text(x + 25, y + 16, "NOWE", size=12, color="#0b1f1d", weight="700")


def cylinder(x, y, w, h, title, sub=(), tone="#5b6573", fill=BOX, new=False):
    stroke = NEW if new else tone
    ry = 22
    out.append(
        f'<path d="M{x},{y + ry} a{w / 2},{ry} 0 0,1 {w},0 v{h - 2 * ry} a{w / 2},{ry} 0 0,1 {-w},0 z" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{2.5 if new else 2}"/>'
    )
    out.append(f'<path d="M{x},{y + ry} a{w / 2},{ry} 0 0,0 {w},0" fill="none" stroke="{stroke}" stroke-width="2"/>')
    sub = [sub] if isinstance(sub, str) else list(sub)
    block = 19 + len(sub) * 15 * 1.35
    top = y + ry + (h - ry - block) / 2 + 16
    text(x + w / 2, top, title, size=18, weight="600", color=NEW if new else TEXT)
    if sub:
        text(x + w / 2, top + 27, sub, size=14.5, color=MUTED)
    if new:
        badge(x + w - 70, y - 4)


def arrow(points, label=None, at=0, color=LINE, dashed=False, dx=0, dy=-8, both=False, anchor="middle"):
    """Orthogonal polyline; the label sits at the middle of segment `at`."""
    marker = {LINE: "a", NEW: "n", ERR: "e", META: "m"}[color]
    path = " ".join(f"{'M' if i == 0 else 'L'}{px},{py}" for i, (px, py) in enumerate(points))
    dash = ' stroke-dasharray="9 7"' if dashed else ""
    start = f' marker-start="url(#{marker}s)"' if both else ""
    out.append(
        f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2"{dash} marker-end="url(#{marker})"{start}/>'
    )
    if label:
        (x1, y1), (x2, y2) = points[at], points[at + 1]
        lx, ly = (x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy
        lines = label if isinstance(label, list) else [label]
        width = max(len(line) for line in lines) * 7.6 + 14
        height = len(lines) * 19 + 6
        left = {"middle": lx - width / 2, "start": lx - 7, "end": lx - width + 7}[anchor]
        out.append(
            f'<rect x="{left}" y="{ly - 17}" width="{width}" height="{height}" rx="4" fill="{BG}" opacity="0.92"/>'
        )
        text(lx, ly - 1, lines, size=14.5, color=color if color != LINE else TEXT, anchor=anchor)


def draw() -> str:
    text(40, 52, "Potok danych: nabory dotacji dla MŚP", size=30, weight="700", anchor="start")
    text(40, 82, "ingest-module → bucket GCS → loader-api (bronze / silver / gold) → backend-api → frontend-app",
         size=17, color=MUTED, anchor="start")
    legend()

    # Źródła zewnętrzne
    group(40, 120, 360, 1000, "Źródła zewnętrzne", "grey")
    box(65, 170, 310, 130, "Portale MFiPR i FENG",
        ["funduszeunijne.gov.pl (HTML, XLSX)", "nowoczesnagospodarka.gov.pl", "(XLSX harmonogramów)"])
    box(65, 330, 310, 100, "gov.pl", ["NFOŚiGW, MRiRW (HTML)"])
    box(65, 460, 310, 120, "API JSON", ["SEDIA (Komisja Europejska)", "BZP, TED (zamówienia publiczne)"])
    box(65, 620, 310, 140, "Strony naborów", ["witryny instytucji: gov.pl,", "IZ regionalne, BGK, CUPT,",
                                              "funduszeunijne.gov.pl…"], new=True)
    box(65, 800, 310, 90, "Systemy zewnętrzne", ["webhook push"])

    # Ingest
    group(460, 120, 480, 1000, "ingest-module (VM, bezstanowy)", "blue")
    box(490, 170, 420, 64, "Harmonogram (cron na VM)")
    box(490, 270, 420, 170, "POST /pull: konektor per źródło",
        ["portal · xlsx · feng · govpl · sedia · bzp · ted", "GET warunkowy (ETag, If-Modified-Since)",
         "XLSX / FENG: page_url = strona z linkiem", "(link naboru zamiast linku do pliku)"])
    box(490, 475, 420, 160, "call_page: strony naborów",
        ["lista z control/call_page_targets.json", "http:// → najpierw https, potem http",
         "pomija ec.europa.eu i PARP (blokada botów)"], new=True)
    box(490, 670, 420, 80, "POST /webhooks/{source}", ["podpis HMAC (X-Signature)"])
    box(490, 785, 420, 110, "Sanity check (bez parsowania)",
        ["pusty / za duży plik, zły format,", "strona Incapsula lub Cloudflare"])
    box(490, 930, 420, 64, "GET /health · GET /runs")
    text(700, 1040, "zero transformacji, zapis tylko-do-utworzenia", size=14.5, color=MUTED, italic=True)
    text(700, 1065, "(if_generation_match=0, rola objectCreator)", size=14.5, color=MUTED, italic=True)

    # GCS
    group(1000, 120, 360, 1000, "Bucket GCS (landing)", "blue")
    cylinder(1025, 190, 310, 220, "landing/{źródło}/{data}/",
             ["surowe pliki, tylko dopisywanie", "metadane: source_url, page_url,", "sha256, run_id"])
    cylinder(1025, 470, 310, 190, "control/", ["call_page_targets.json:", "URL-e otwartych naborów",
                                               "(pisze loader)"], new=True)
    cylinder(1025, 730, 310, 190, "quarantine/{źródło}/{data}/", ["pliki odrzucone", "+ *.error.json"],
             tone="#7f3b3b")

    # Usługi GCP
    group(1420, 120, 300, 1000, "Usługi zarządzane GCP", "grey")
    box(1445, 190, 250, 100, "Pub/Sub: landing-events", ["OBJECT_FINALIZE"])
    box(1445, 330, 250, 110, "subskrypcja", ["loader-landing", "PULL, ack po COMMIT"])
    box(1445, 560, 250, 120, "Cloud Scheduler", ["refresh_marts co 15 min", "extract_calls"])
    box(1445, 715, 250, 100, "Pub/Sub:", ["loader-commands"])
    box(1445, 900, 250, 130, "Vertex AI", ["Gemini 3.1 Flash Lite", "structured output (JSON)"], new=True)

    # Loader
    group(1780, 120, 720, 1000, "loader-api (VM bez publicznego IP)", "amber")
    box(1805, 170, 330, 160, "new_file", ["ops.files (hash) → kontrakt YAML", "→ parser CSV / JSON / XLSX / HTML",
                                          "→ bronze → silver", "jedna transakcja, ack po COMMIT"])
    box(1805, 365, 330, 120, "parser stron (call_page)", ["treść główna → tekst", "łączenie z ofertą po URL"],
        new=True)
    box(1805, 520, 330, 120, "refresh_marts", ["REFRESH marty gold", "+ lista stron do pobrania"])
    box(1805, 675, 330, 210, "extract_calls (LLM)",
        ["listing + tekst strony → Gemini", "walidacja cytatów (evidence)", "fakty zawsze soft: llm / inferred",
         "PKD, profile działalności, kwota,", "pula środków, instytucja"], new=True)
    box(1805, 915, 330, 100, "API: GET /offers", ["GET /offers/{id} (z page_text)"], new=True)
    text(2318, 168, "Postgres 18", size=16, color=MUTED, weight="600")
    cylinder(2165, 180, 310, 150, "bronze", ["dane 1:1 ze źródła (jsonb)", "+ _file_id, _row_num"],
             tone="#b07a45", fill="#3a2a1c")
    cylinder(2165, 365, 310, 250, "silver", ["call, offer, criterion, call_theme,", "call_page, call_pkd,",
                                             "call_activity, call_llm_detail,", "call_extraction (cache)"],
             tone="#8b8b8b", fill="#2c2c2c")
    cylinder(2165, 650, 310, 190, "gold", ["mart_offer: oferta + page_text,", "profile, budżet, instytucja;",
                                           "mart_criterion, …"], tone="#c9b33a", fill="#3d3812")
    cylinder(2165, 875, 310, 140, "ops", ["files, runs, rejected_rows"], tone="#6d4fb3", fill="#241c33")

    # Aplikacja
    group(2560, 120, 400, 1000, "Aplikacja", "grey")
    box(2585, 170, 350, 70, "Użytkownik (przeglądarka)")
    box(2585, 280, 350, 130, "frontend-app (Next.js)", ["nabory, dopasowanie, tekst strony,",
                                                        "formularz firmy z profilami"])
    box(2585, 450, 350, 210, "backend-api (FastAPI)",
        ["nabory z loadera przez HTTP", "matcher: reguły hard / soft,", "PKD, profil działalności (ACTIVITY)",
         "profil firmy: PKD + profile", "(lub wyliczone z PKD)"])
    box(2585, 720, 165, 110, "Postgres", ["użytkownicy,", "firmy, shortlisty"])
    box(2770, 720, 165, 110, "Rejestry", ["KRS, CEIDG,", "biała lista MF"])

    # Warstwa sterująca
    group(40, 1180, 2460, 250, "Warstwa sterująca (metadane)", "violet")
    box(70, 1245, 440, 150, "Kontrakty ingestu", ["contracts/*.yaml: URL-e, parametry,", "formaty, limity, skip_hosts"],
        tone=META)
    box(540, 1245, 440, 150, "Metadane ingestu (SQLAlchemy)",
        ["watermarki (kursory ETag),", "rejestr plików (sha256), przebiegi"], tone=META)
    box(1010, 1245, 440, 150, "Kontrakty loadera",
        ["contracts/*.yaml: map, clean, derive,", "value_maps, when, testy jakości"], tone=META)
    box(1480, 1245, 440, 150, "ops (loader)", ["statusy plików: RECEIVED →", "CORE_MERGED → PUBLISHED"], tone=META)
    box(1950, 1245, 520, 150, "Cache ekstrakcji LLM",
        ["klucz: nabór, hash tekstu, model,", "wersja promptu (teraz v5)"], tone=META, new=True)
    box(2560, 1245, 400, 150, "Cloud Monitoring", ["Ops Agent na obu VM:", "logi i alerty"], tone=ERR)

    flows()
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif">{defs()}'
        f'<rect width="{W}" height="{H}" fill="{BG}"/>{"".join(out)}</svg>\n'
    )


def flows():
    # 1-4: ingest
    arrow([(700, 234), (700, 270)])
    text(712, 258, "1. przebieg", size=14, color=TEXT, anchor="start")
    for y in (235, 380, 520):
        arrow([(375, y), (430, y), (430, 355), (490, 355)], color=LINE)
    text(437, 300, "2.", size=14.5, color=TEXT, anchor="start")
    arrow([(375, 690), (430, 690), (430, 555), (490, 555)], color=NEW)
    text(437, 640, "10.", size=14.5, color=NEW, anchor="start")
    arrow([(375, 845), (440, 845), (440, 710), (490, 710)], label="3.", at=1, dx=12, dy=8, anchor="start")
    arrow([(910, 355), (960, 355), (960, 300), (1025, 300)], label="4. zapis", at=2, dy=-10)
    arrow([(910, 555), (965, 555), (965, 330), (1025, 330)], color=NEW)
    arrow([(910, 710), (970, 710), (970, 360), (1025, 360)])
    arrow([(910, 840), (1025, 840)], label=["odrzucony", "plik"], color=ERR, dashed=True, dy=-26)
    arrow([(1025, 600), (945, 600), (945, 520), (910, 520)], label=["9b. lista", "URL-i"], at=1, color=NEW,
          dashed=True, dy=-6)

    # 5-6: Pub/Sub → loader
    arrow([(1335, 240), (1445, 240)], label="5. nowy plik", dy=-12)
    arrow([(1570, 290), (1570, 330)])
    arrow([(1695, 385), (1745, 385), (1745, 250), (1805, 250)], label="6. pull", at=2, dy=-10)

    # 7-8: scheduler → loader
    arrow([(1570, 680), (1570, 715)])
    text(1582, 703, "7.", size=14.5, color=TEXT, anchor="start")
    arrow([(1695, 765), (1760, 765), (1760, 580), (1805, 580)], label="8.", at=2, dy=-10)
    arrow([(1760, 765), (1760, 790), (1805, 790)], label="11.", at=1, dy=-10)

    # loader internals
    arrow([(2135, 230), (2165, 230)])
    arrow([(1970, 330), (1970, 365)], color=NEW)
    arrow([(2135, 425), (2165, 425)], color=NEW)
    arrow([(2320, 330), (2320, 365)])
    arrow([(2320, 615), (2320, 650)])
    text(2332, 640, "REFRESH (8.)", size=14.5, color=TEXT, anchor="start")
    arrow([(2135, 720), (2150, 720), (2150, 560), (2165, 560)], color=NEW)
    arrow([(2165, 800), (2150, 800), (2150, 960), (2135, 960)])
    arrow([(1805, 300), (1730, 300), (1730, 870), (1335, 870)], label="błąd w pliku: kwarantanna", at=2,
          color=ERR, dashed=True, dx=-20, dy=-12)
    arrow([(1805, 610), (1775, 610), (1775, 500), (1335, 500)], label="9a. strony otwartych naborów", at=2,
          color=NEW, dashed=True, dx=0, dy=6)
    arrow([(1805, 850), (1780, 850), (1780, 965), (1695, 965)], label="12.", at=2, color=NEW, both=True, dy=-10)

    # loader → app
    arrow([(1970, 1015), (1970, 1075), (2530, 1075), (2530, 555), (2585, 555)], label="13. GET /offers (HTTP)",
          at=1, color=NEW, dy=-8)
    arrow([(2760, 240), (2760, 280)], both=True)
    arrow([(2760, 410), (2760, 450)], both=True)
    arrow([(2667, 660), (2667, 720)], both=True)
    arrow([(2852, 660), (2852, 720)])

    # metadata
    arrow([(290, 1245), (290, 1150), (600, 1150), (600, 1120)], color=META, dashed=True)
    arrow([(760, 1245), (760, 1120)], color=META, dashed=True, both=True)
    arrow([(1230, 1245), (1230, 1150), (1900, 1150), (1900, 1120)], color=META, dashed=True)
    arrow([(1700, 1245), (1700, 1165), (2050, 1165), (2050, 1120)], color=META, dashed=True, both=True)
    arrow([(2210, 1245), (2210, 1120)], color=META, dashed=True, both=True)


def legend():
    x, y = 1500, 40
    items = [(LINE, False, "przepływ danych"), (NEW, False, "nowe: strony naborów, LLM, HTTP /offers"),
             (ERR, True, "błąd / kwarantanna"), (META, True, "metadane i konfiguracja")]
    for color, dashed, label in items:
        dash = ' stroke-dasharray="9 7"' if dashed else ""
        out.append(f'<line x1="{x}" y1="{y + 25}" x2="{x + 46}" y2="{y + 25}" stroke="{color}" stroke-width="2.5"{dash}/>')
        text(x + 56, y + 30, label, size=15, color=MUTED, anchor="start")
        x += 72 + len(label) * 8.2
    text(2960, 98, "Kroki: 1–4 pobranie, 5–6 wczytanie, 7–8 marty, 9–10 pętla stron naborów, "
         "11–12 ekstrakcja LLM, 13 odczyt", size=14.5, color=MUTED, anchor="end")


def defs() -> str:
    markers = []
    for name, color in (("a", LINE), ("n", NEW), ("e", ERR), ("m", META)):
        markers.append(
            f'<marker id="{name}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
            f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{color}"/></marker>'
            f'<marker id="{name}s" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="8" markerHeight="8" '
            f'orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{color}"/></marker>'
        )
    return f"<defs>{''.join(markers)}</defs>"


if __name__ == "__main__":
    target = Path(__file__).with_name("architecture_graph.svg")
    target.write_text(draw(), encoding="utf-8")
    print(f"wrote {target}")
