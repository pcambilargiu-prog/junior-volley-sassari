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

HTML_RIGHE = [
    "<!DOCTYPE html>",
    "<html lang='it'>",
    "<head>",
    "  <meta charset='UTF-8' />",
    "  <meta name='viewport' content='width=device-width, initial-scale=1.0' />",
    "  <title>Junior Volley Sassari - Risultati & Calendario</title>",
    "  <style>",
    "    body { font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:#090d16; color:#f3f4f6; margin:0; padding:16px; }",
    "    .box { max-width:680px; margin:0 auto; }",
    "    .card { background:#111827; border:1px solid rgba(255,255,255,0.1); border-radius:14px; padding:14px; margin-bottom:10px; }",
    "    .top { display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:8px; }",
    "    button { background:#2563eb; color:#fff; border:0; border-radius:10px; padding:8px 14px; font-weight:700; cursor:pointer; }",
    "    .muted { color:#9ca3af; font-size:12px; }",
    "    .gara-titolo { font-weight:700; font-size:15px; margin-top:4px; }",
    "  </style>",
    "</head>",
    "<body>",
    "  <div class='box'>",
    "    <div class='top'>",
    "      <div>",
    "        <h2 style='margin:0;'>Junior Volley Sassari</h2>",
    "        <div class='muted' id='stato'>Connessione in corso...</div>",
    "      </div>",
    "      <button type='button' id='btn-aggiorna'>Aggiorna</button>",
    "    </div>",
    "    <div class='muted' id='agg' style='margin-bottom:12px;'>Aggiornamento: in attesa</div>",
    "    <div id='lista'><div class='card muted'>Caricamento dati in corso...</div></div>",
    "  </div>",
    "  <script>",
    "    let tentativi = 0;",
    "    function esc(v) {",
    "      return String(v || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');",
    "    }",
    "    async function carica(manuale) {",
    "      const statoEl = document.getElementById('stato');",
    "      const aggEl = document.getElementById('agg');",
    "      const listaEl = document.getElementById('lista');",
    "      if (manuale) tentativi = 0;",
    "      statoEl.textContent = tentativi > 0 ? 'Connessione al server (' + tentativi + ')...' : 'Aggiornamento...';",
    "      try {",
    "        const res = await fetch('/api/risultati?t=' + Date.now(), { cache: 'no-store' });",
    "        if (!res.ok) throw new Error('HTTP ' + res.status);",
    "        const data = await res.json();",
    "        tentativi = 0;",
    "        statoEl.textContent = data.stato || 'OK';",
    "        if (data.ultimo_aggiornamento) {",
    "          aggEl.textContent = 'Aggiornamento: ' + data.ultimo_aggiornamento;",
    "        }",
    "        const gare = Array.isArray(data.gare) ? data.gare : [];",
    "        if (!gare.length) {",
    "          listaEl.innerHTML = '<div class=\\'card muted\\'>Sincronizzazione in corso o nessuna gara trovata. Riprova tra qualche secondo.</div>';",
    "          return;",
    "        }",
    "        listaEl.innerHTML = gare.map(function(g) {",
    "          const meta = [esc(g.campionato_short), esc(g.data), esc(g.ora)].filter(Boolean).join(' · ');",
    "          const match = esc(g.casa) + ' - ' + esc(g.ospite) + (g.score ? ' (' + esc(g.score) + ')' : '');",
    "          const parz = g.parziali ? '<div class=\\'muted\\' style=\\'margin-top:4px;\\'>Parziali: ' + esc(g.parziali) + '</div>' : '';",
    "          return '<div class=\\'card\\'><div class=\\'muted\\'>' + meta + '</div><div class=\\'gara-titolo\\'>' + match + '</div>' + parz + '</div>';",
    "        }).join('');",
    "      } catch (e) {",
    "        tentativi += 1;",
    "        statoEl.textContent = 'Server in avvio, riprovo...';",
    "        listaEl.innerHTML = '<div class=\\'card muted\\'>Connessione al server in corso, attendi qualche secondo...</div>';",
    "        setTimeout(function() { carica(false); }, 4000);",
    "      }",
    "    }",
    "    document.getElementById('btn-aggiorna').addEventListener('click', function() { carica(true); });",
    "    carica(true);",
    "    setInterval(function() { carica(false); }, 30000);",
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
    m_data = re.search(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b", testo)
    data_str = m_data.group(1) if m_data else ""

    m_ora = re.search(r"\b(\d{1,2}[:.]\d{2})\b", testo)
    ora_str = m_ora.group(1).replace(".", ":") if m_ora else ""

    m_score = re.search(r"\b([0-3]\s*[-–]\s*[0-3])\b", testo)
    score_str = m_score.group(1).replace(" ", "") if m_score else ""

    m_parziali = re.search(r"Parziali:\s*\|?\s*([^|]+)", testo, re.IGNORECASE)
    parziali_str = m_parziali.group(1).strip() if m_parziali else ""

    parti = [p.strip() for p in testo.split(" | ") if p.strip()]
    squadre = [p for p in parti if len(p) >= 3 and not re.fullmatch(r"[\d/:.\-\s·]+", p)]

    casa = squadre[0] if len(squadre) >= 1 else ""
    ospite = squadre[1] if len(squadre) >= 2 else ""

    if not casa or not ospite:
        return {}

    return {
        "data": data_str,
        "ora": ora_str,
        "casa": casa,
        "ospite": ospite,
        "score": score_str,
        "parziali": parziali_str,
        "timestamp": estrai_timestamp(testo),
    }


def estrai_dati_fipav():
    global cache_dati
    cache_dati["stato"] = "Sincronizzazione in corso..."
    while True:
        nuove_gare = []
        viste = set()
        browser = None
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--single-process"],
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
                            return Array.from(document.querySelectorAll('tr, .match-row, .gara-item, mat-row, .card, div, li'))
                                .map(el => el.innerText ? el.innerText.trim() : '')
                                .filter(txt => txt.length > 15 && txt.length < 400);
                        }""")
                        for riga in righe:
                            testo = " | ".join([line.strip() for line in riga.split("\n") if line.strip()])
                            if not testo:
                                continue
                            info = analizza_gara(testo)
                            if not info:
                                continue
                            chiave = (girone["id"], info["casa"].upper(), info["ospite"].upper(), info["score"])
                            if chiave in viste:
                                continue
                            viste.add(chiave)
                            nuove_gare.append({
                                "girone_id": girone["id"],
                                "campionato": girone["nome"],
                                "campionato_short": girone["short"],
                                "is_junior": "JUNIOR" in testo.upper(),
                                **info,
                            })
                    except Exception as e_girone:
                        print(f"[ERRORE GIRONE {girone['id']}] {e_girone}", flush=True)

            nuove_gare.sort(key=lambda g: g["timestamp"])
            cache_dati = {
                "ultimo_aggiornamento": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                "gare": nuove_gare,
                "stato": "OK",
            }
        except Exception as e:
            print(f"[ERRORE] {e}", flush=True)
            cache_dati["stato"] = f"Errore: {str(e)}"
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass

        time.sleep(90)


_lock = threading.Lock()
_avviato = False


def garantisci_scraper():
    global _avviato
    with _lock:
        if not _avviato:
            _avviato = True
            threading.Thread(target=estrai_dati_fipav, daemon=True).start()


@app.route("/")
def home():
    garantisci_scraper()
    return Response(HTML_PAGE, mimetype="text/html; charset=utf-8")


@app.route("/api/risultati")
def api_risultati():
    garantisci_scraper()
    return jsonify(cache_dati)


if __name__ == "__main__":
    garantisci_scraper()
    porta = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=porta, debug=False)
