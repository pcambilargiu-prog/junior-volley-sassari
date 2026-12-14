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


def esc_html(valore) -> str:
    s = str(valore or "")
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def costruisci_html() -> str:
    gare = cache_dati.get("gare") or []
    stato = esc_html(cache_dati.get("stato") or "OK")
    agg = esc_html(cache_dati.get("ultimo_aggiornamento") or "in attesa")

    righe_html = [
        "<!DOCTYPE html>",
        "<html lang='it'>",
        "<head>",
        "  <meta charset='UTF-8' />",
        "  <meta name='viewport' content='width=device-width, initial-scale=1.0' />",
        "  <title>Junior Volley Sassari</title>",
        "  <style>",
        "    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #090d16; color: #f3f4f6; margin: 0; padding: 16px; }",
        "    .box { max-width: 680px; margin: 0 auto; }",
        "    .top { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 12px; }",
        "    .btn { display: inline-block; background: #2563eb; color: #fff; text-decoration: none; border-radius: 10px; padding: 8px 14px; font-weight: 700; }",
        "    .muted { color: #9ca3af; font-size: 12px; }",
        "    .card { background: #111827; border: 1px solid rgba(255,255,255,0.1); border-radius: 14px; padding: 14px; margin-bottom: 10px; }",
        "    .titolo { font-weight: 700; font-size: 15px; margin-top: 4px; }",
        "  </style>",
    ]

    if not gare:
        righe_html.append("  <meta http-equiv='refresh' content='5' />")

    righe_html.extend([
        "</head>",
        "<body>",
        "  <div class='box'>",
        "    <div class='top'>",
        "      <div>",
        "        <h2 style='margin:0;'>Junior Volley Sassari</h2>",
        f"        <div class='muted'>Stato: {stato}</div>",
        "      </div>",
        "      <a class='btn' href='/'>Aggiorna</a>",
        "    </div>",
        f"    <div class='muted' style='margin-bottom:12px;'>Aggiornamento: {agg} · Totale gare: {len(gare)}</div>",
    ])

    if not gare:
        righe_html.append("    <div class='card muted'>Raccolta dati in corso, ricaricamento automatico ogni 5 secondi...</div>")
    else:
        for g in gare:
            camp = esc_html(g.get("campionato_short") or "")
            data = esc_html(g.get("data") or "")
            ora = esc_html(g.get("ora") or "")
            casa = esc_html(g.get("casa") or "")
            ospite = esc_html(g.get("ospite") or "")
            score = esc_html(g.get("score") or "")
            parz = esc_html(g.get("parziali") or "")

            meta_parti = [p for p in [camp, data, ora] if p]
            meta_str = " · ".join(meta_parti)
            score_str = f" ({score})" if score else ""

            righe_html.append("    <div class='card'>")
            righe_html.append(f"      <div class='muted'>{meta_str}</div>")
            righe_html.append(f"      <div class='titolo'>{casa} - {ospite}{score_str}</div>")
            if parz:
                righe_html.append(f"      <div class='muted' style='margin-top:4px;'>Parziali: {parz}</div>")
            righe_html.append("    </div>")

    righe_html.extend([
        "  </div>",
        "</body>",
        "</html>",
    ])
    return "\n".join(righe_html)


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
    return Response(costruisci_html(), mimetype="text/html; charset=utf-8")


@app.route("/api/risultati")
def api_risultati():
    garantisci_scraper()
    return jsonify(cache_dati)


if __name__ == "__main__":
    garantisci_scraper()
    porta = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=porta, debug=False)
