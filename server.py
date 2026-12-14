import os
import re
import time
import threading
from datetime import datetime
from flask import Flask, jsonify, Response
from playwright.sync_api import sync_playwright

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False

GIRONI = [
    {
        "id": "64141",
        "nome": "Serie D Femminile - Girone C",
        "short": "Serie D",
        "url": "https://public.fipavonline.it/gironi/64141",
    },
    {
        "id": "64617",
        "nome": "Seconda Divisione Femminile",
        "short": "2ª Divisione",
        "url": "https://public.fipavonline.it/gironi/64617",
    },
]

cache_dati = {
    "ultimo_aggiornamento": None,
    "gare": [],
    "stato": "In attesa di avvio...",
}

BLOCCHI_DA_SCARTARE = [
    "COMITATO REGIONALE",
    "COMITATO TERRITORIALE",
    "@FEDERVOLLEY.IT",
    "INDIETRO | CALENDARIO",
    "CALENDARIO | CLASSIFICA",
    "GARE DI OGGI",
    "CORSI ALLENATORI",
    "LOGIN",
    "SERVIZIO DATI NON È RAGGIUNGIBILE",
    "VERIFICARE CORS",
    "LOCANDINA GARA",
    "ESCOREVOLLEY",
    "IMPIANTO",
    "PALASPORT",
    "PAL.",
    "PALESTRA",
    "GARA ",
    "VIA ",
    "TEL.",
]

HTML_RIGHE = [
    "<!DOCTYPE html>",
    "<html lang='it'>",
    "<head>",
    "  <meta charset='UTF-8' />",
    "  <meta name='viewport' content='width=device-width, initial-scale=1.0' />",
    "  <title>Junior Volley Sassari - Risultati & Calendario</title>",
    "  <style>",
    "    :root { --bg:#090d16; --surface:#111827; --surface-2:#192234; --border:rgba(255,255,255,.08); --text:#f3f4f6; --muted:#9ca3af; --primary:#3b82f6; --junior:#10b981; --junior-bg:rgba(16,185,129,.14); --live:#ef4444; }",
    "    * { box-sizing:border-box; margin:0; padding:0; }",
    "    body { font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:radial-gradient(circle at top,#131c31 0%,var(--bg) 55%); color:var(--text); min-height:100vh; padding:16px 14px 40px; }",
    "    .container { max-width:680px; margin:0 auto; }",
    "    .hero { background:linear-gradient(135deg,#172554 0%,#0f172a 70%); border:1px solid rgba(96,165,250,.25); border-radius:20px; padding:18px; margin-bottom:14px; }",
    "    .hero-top { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:10px; }",
    "    .club-badge { font-size:11px; font-weight:700; letter-spacing:.06em; text-transform:uppercase; color:#93c5fd; background:rgba(59,130,246,.16); padding:4px 10px; border-radius:999px; }",
    "    .status-pill { display:inline-flex; align-items:center; gap:6px; font-size:12px; color:#d1fae5; background:rgba(16,185,129,.14); border:1px solid rgba(16,185,129,.28); padding:4px 10px; border-radius:999px; }",
    "    .dot { width:7px; height:7px; border-radius:50%; background:var(--junior); }",
    "    h1 { font-size:22px; font-weight:800; margin-bottom:4px; }",
    "    .subtitle { font-size:13px; color:#cbd5e1; margin-bottom:12px; }",
    "    .meta-bar { display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; padding-top:10px; border-top:1px solid rgba(255,255,255,.08); font-size:12px; color:var(--muted); }",
    "    .controls { display:flex; flex-direction:column; gap:10px; margin-bottom:16px; }",
    "    .filters { display:flex; gap:8px; overflow-x:auto; padding-bottom:4px; }",
    "    .filter-btn { border:1px solid var(--border); background:var(--surface); color:#cbd5e1; padding:9px 14px; border-radius:999px; font-size:13px; font-weight:600; white-space:nowrap; cursor:pointer; }",
    "    .filter-btn.active { background:var(--primary); color:#fff; border-color:var(--primary); }",
    "    .toolbar { display:flex; justify-content:space-between; align-items:center; gap:8px; }",
    "    .count-label { font-size:12px; color:var(--muted); }",
    "    .refresh-btn { border:1px solid var(--border); background:var(--surface-2); color:var(--text); padding:6px 12px; border-radius:10px; font-size:12px; font-weight:600; cursor:pointer; }",
    "    .matches { display:flex; flex-direction:column; gap:10px; }",
    "    .card { background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:14px; }",
    "    .card.junior { border-color:rgba(16,185,129,.35); background:linear-gradient(180deg,rgba(16,185,129,.06) 0%,var(--surface) 45%); }",
    "    .card-top { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:10px; font-size:12px; color:var(--muted); }",
    "    .badges { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }",
    "    .badge { font-size:11px; font-weight:700; padding:3px 8px; border-radius:999px; background:var(--surface-2); color:#cbd5e1; }",
    "    .badge.junior { background:var(--junior-bg); color:#6ee7b7; }",
    "    .badge.live { background:rgba(239,68,68,.18); color:#fca5a5; }",
    "    .match-row { display:flex; justify-content:space-between; align-items:center; gap:10px; }",
    "    .teams { display:flex; flex-direction:column; gap:6px; flex:1; min-width:0; }",
    "    .team { font-size:15px; font-weight:700; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }",
    "    .score-box { font-size:18px; font-weight:800; padding:8px 12px; border-radius:12px; background:var(--surface-2); border:1px solid var(--border); min-width:64px; text-align:center; }",
    "    .parziali { margin-top:10px; padding-top:8px; border-top:1px solid var(--border); font-size:12px; color:var(--muted); }",
    "    .empty { text-align:center; padding:32px 18px; background:var(--surface); border:1px dashed var(--border); border-radius:16px; color:var(--muted); font-size:14px; }",
    "  </style>",
    "</head>",
    "<body>",
    "  <div class='container'>",
    "    <section class='hero'>",
    "      <div class='hero-top'><span class='club-badge'>Junior Volley Sassari</span><span class='status-pill'><span class='dot'></span><span id='stato-testo'>Connessione...</span></span></div>",
    "      <h1>Risultati &amp; Calendario</h1>",
    "      <p class='subtitle'>Gironi FIPAV sincronizzati automaticamente</p>",
    "      <div class='meta-bar'><span id='ultimo-agg'>Aggiornamento: in attesa</span><span>FIPAV Online</span></div>",
    "    </section>",
    "    <section class='controls'>",
    "      <div class='filters' id='filtri'>",
    "        <button class='filter-btn active' data-filter='tutte'>Tutte</button>",
    "        <button class='filter-btn' data-filter='junior'>Junior Sassari</button>",
    "        <button class='filter-btn' data-filter='64141'>Serie D</button>",
    "        <button class='filter-btn' data-filter='64617'>2ª Divisione</button>",
    "      </div>",
    "      <div class='toolbar'><span class='count-label' id='conteggio'>Caricamento gare...</span><button class='refresh-btn' id='btn-aggiorna' type='button'>Aggiorna</button></div>",
    "    </section>",
    "    <main class='matches' id='lista-gare'><div class='empty'>Caricamento dati in corso...</div></main>",
    "  </div>",
    "  <script>",
    "    let gareCache = []; let filtroAttivo = 'tutte';",
    "    function pulisci(s) { return (s || '').replace(/\\s+/g, ' ').trim(); }",
    "    function renderGare() {",
    "      const lista = document.getElementById('lista-gare');",
    "      const conteggio = document.getElementById('conteggio');",
    "      const filtrate = gareCache.filter(g => {",
    "        if (!pulisci(g.casa) || !pulisci(g.ospite)) return false;",
    "        if (filtroAttivo === 'junior') return Boolean(g.is_junior);",
    "        if (filtroAttivo === '64141' || filtroAttivo === '64617') return String(g.girone_id) === filtroAttivo;",
    "        return true;",
    "      });",
    "      conteggio.textContent = filtrate.length + (filtrate.length === 1 ? ' gara' : ' gare');",
    "      if (!filtrate.length) { lista.innerHTML = '<div class=\"empty\">Nessuna gara trovata per questo filtro.</div>'; return; }",
    "      lista.innerHTML = filtrate.map(g => {",
    "        const dataOra = [pulisci(g.data), pulisci(g.ora)].filter(Boolean).join(' · ');",
    "        const parz = pulisci(g.parziali);",
    "        return '<article class=\"card ' + (g.is_junior ? 'junior' : '') + '\">' +",
    "          '<div class=\"card-top\"><span>' + (dataOra || 'Data da definire') + '</span><div class=\"badges\">' +",
    "          (g.is_live ? '<span class=\"badge live\">LIVE</span>' : '') +",
    "          (g.is_junior ? '<span class=\"badge junior\">Junior Sassari</span>' : '') +",
    "          '<span class=\"badge\">' + (pulisci(g.campionato_short) || pulisci(g.campionato)) + '</span></div></div>' +",
    "          '<div class=\"match-row\"><div class=\"teams\"><div class=\"team\">' + pulisci(g.casa) + '</div><div class=\"team\">' + pulisci(g.ospite) + '</div></div>' +",
    "          '<div class=\"score-box\">' + (pulisci(g.score) || '-') + '</div></div>' +",
    "          (parz ? '<div class=\"parziali\">Parziali: ' + parz + '</div>' : '') + '</article>';",
    "      }).join('');",
    "    }",
    "    async function caricaRisultati() {",
    "      const statoEl = document.getElementById('stato-testo');",
    "      const aggEl = document.getElementById('ultimo-agg');",
    "      try {",
    "        const res = await fetch('/api/risultati', { cache: 'no-store' });",
    "        if (!res.ok) throw new Error('HTTP ' + res.status);",
    "        const data = await res.json();",
    "        gareCache = Array.isArray(data.gare) ? data.gare : [];",
    "        statoEl.textContent = data.stato || 'OK';",
    "        if (data.ultimo_aggiornamento) aggEl.textContent = 'Aggiornamento: ' + data.ultimo_aggiornamento;",
    "        renderGare();",
    "      } catch (e) {",
    "        statoEl.textContent = 'Errore caricamento';",
    "        document.getElementById('lista-gare').innerHTML = '<div class=\"empty\">Impossibile caricare i dati al momento.</div>';",
    "      }",
    "    }",
    "    document.querySelectorAll('.filter-btn').forEach(btn => {",
    "      btn.addEventListener('click', () => {",
    "        document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));",
    "        btn.classList.add('active'); filtroAttivo = btn.dataset.filter; renderGare();",
    "      });",
    "    });",
    "    document.getElementById('btn-aggiorna').addEventListener('click', caricaRisultati);",
    "    caricaRisultati(); setInterval(caricaRisultati, 30000);",
    "  </script>",
    "</body>",
    "</html>",
]

HTML_PAGE = "\n".join(HTML_RIGHE)


def estrai_timestamp(testo: str) -> float:
    m_data = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", testo)
    if not m_data:
        return float("inf")
    giorno = int(m_data.group(1))
    mese = int(m_data.group(2))
    anno = int(m_data.group(3))
    if anno < 100:
        anno += 2000
    m_ora = re.search(r"\b(\d{1,2})[:.](\d{2})\b", testo)
    ora = int(m_ora.group(1)) if m_ora else 0
    minuti = int(m_ora.group(2)) if m_ora else 0
    try:
        return datetime(anno, mese, giorno, ora, minuti).timestamp()
    except ValueError:
        return float("inf")


def analizza_gara(testo: str) -> dict:
    upper = testo.upper()
    if any(b in upper for b in BLOCCHI_DA_SCARTARE):
        return {}
    if upper.strip() == "ASD JUNIOR VOLLEY":
        return {}

    m_data = re.search(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b", testo)
    data_str = m_data.group(1) if m_data else ""

    m_ora = re.search(r"\b(\d{1,2}[:.]\d{2})\b", testo)
    ora_str = m_ora.group(1).replace(".", ":") if m_ora else ""

    m_score = re.search(r"\b([0-3]\s*[-–]\s*[0-3])\b", testo)
    score_str = m_score.group(1).replace(" ", "") if m_score else ""

    m_parziali = re.search(r"Parziali:\s*\|?\s*([^|]+)", testo, re.IGNORECASE)
    parziali_str = m_parziali.group(1).strip() if m_parziali else ""

    parti = [p.strip() for p in testo.split(" | ") if p.strip()]
    squadre = []
    for p in parti:
        p_up = p.upper()
        if any(
            k in p_up
            for k in [
                "PARZIALI",
                "GIRONE",
                "GIORNATA",
                "GARA",
                "PALESTRA",
                "PALASPORT",
                "PAL.",
                "IMPIANTO",
                "VIA ",
                "ARBITRO",
            ]
        ):
            continue
        if re.match(r"^(LUN|MAR|MER|GIO|VEN|SAB|DOM)\b", p_up):
            continue
        if re.fullmatch(r"\d{1,2}/\d{1,2}(?:/\d{2,4})?", p):
            continue
        if re.fullmatch(r"\d{1,2}[:.]\d{2}", p):
            continue
        if re.fullmatch(r"[0-3]\s*[-–]\s*[0-3]", p):
            continue
        if re.fullmatch(r"[\d/\s·\-–]+", p):
            continue
        if len(p) >= 3:
            squadre.append(p)

    if len(squadre) < 2:
        return {}

    return {
        "data": data_str,
        "ora": ora_str,
        "casa": squadre[0],
        "ospite": squadre[1],
        "score": score_str,
        "parziali": parziali_str,
        "timestamp": estrai_timestamp(testo),
    }


def estrai_dati_fipav():
    global cache_dati
    cache_dati["stato"] = "Sincronizzazione in corso..."
    while True:
        nuove_gare = []
        chiavi_viste = set()
        browser = None
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--single-process",
                    ],
                )
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36",
                    locale="it-IT",
                )
                page = context.new_page()

                for girone in GIRONI:
                    try:
                        page.goto(girone["url"], wait_until="domcontentloaded", timeout=35000)
                        page.wait_for_timeout(4000)

                        righe = page.evaluate("""() => {
                            const elementi = Array.from(document.querySelectorAll('tr, .match-row, .gara-item, mat-row, .card, div, li'));
                            return elementi
                                .map(el => el.innerText ? el.innerText.trim() : '')
                                .filter(txt => txt.length > 15 && txt.length < 400);
                        }""")

                        viste_girone = set()
                        for riga in righe:
                            testo_pulito = " | ".join([line.strip() for line in riga.split("\n") if line.strip()])
                            if not testo_pulito or testo_pulito in viste_girone:
                                continue
                            viste_girone.add(testo_pulito)

                            info = analizza_gara(testo_pulito)
                            if not info:
                                continue

                            chiave = (girone["id"], info["casa"].upper(), info["ospite"].upper(), info["score"])
                            if chiave in chiavi_viste:
                                continue
                            chiavi_viste.add(chiave)

                            is_junior = "JUNIOR" in testo_pulito.upper()
                            is_live = any(
                                k in testo_pulito.upper()
                                for k in ["IN CORSO", "LIVE", "SET 1", "SET 2", "SET 3", "SET 4", "SET 5"]
                            )

                            nuove_gare.append({
                                "girone_id": girone["id"],
                                "campionato": girone["nome"],
                                "campionato_short": girone["short"],
                                "url_girone": girone["url"],
                                "raw_text": testo_pulito,
                                "is_junior": is_junior,
                                "is_live": is_live,
                                **info,
                            })

                    except Exception as e_girone:
                        print(f"[ERRORE] Girone {girone['id']}: {e_girone}", flush=True)

            nuove_gare.sort(key=lambda g: g["timestamp"])
            cache_dati = {
                "ultimo_aggiornamento": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                "gare": nuove_gare,
                "stato": "OK",
            }
        except Exception as e:
            print(f"[ERRORE GENERALE] {e}", flush=True)
            cache_dati["stato"] = f"Errore: {str(e)}"
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass

        time.sleep(90)


_scraper_lock = threading.Lock()
_scraper_partito = False


def garantisci_scraper_attivo():
    global _scraper_partito
    with _scraper_lock:
        if not _scraper_partito:
            _scraper_partito = True
            threading.Thread(target=estrai_dati_fipav, daemon=True).start()


@app.route("/")
def home():
    garantisci_scraper_attivo()
    return Response(HTML_PAGE, mimetype="text/html; charset=utf-8")


@app.route("/api/risultati")
def api_risultati():
    garantisci_scraper_attivo()
    return jsonify(cache_dati)


if __name__ == "__main__":
    garantisci_scraper_attivo()
    porta = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=porta, debug=False)
