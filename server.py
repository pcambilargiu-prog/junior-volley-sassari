import os
import re
import time
import threading
from datetime import datetime
from flask import Flask, jsonify, send_from_directory
from playwright.sync_api import sync_playwright

app = Flask(__name__, static_folder='.')

GIRONI = [
    {
        "id": "64141",
        "nome": "Serie D Femminile - Girone C",
        "short": "Serie D",
        "url": "https://public.fipavonline.it/gironi/64141"
    },
    {
        "id": "64617",
        "nome": "Seconda Divisione Femminile",
        "short": "2ª Divisione",
        "url": "https://public.fipavonline.it/gironi/64617"
    }
]

cache_dati = {
    "ultimo_aggiornamento": None,
    "gare": [],
    "stato": "In attesa di avvio..."
}

PAROLE_ESCLUSE = [
    "COMITATO REGIONALE",
    "COMITATO TERRITORIALE",
    "VIA ",
    "TEL.",
    "@FEDERVOLLEY.IT",
    "INDIETRO | CALENDARIO",
    "CALENDARIO | CLASSIFICA",
    "GARE DI OGGI",
    "CORSI ALLENATORI",
    "LOGIN",
    "SERVIZIO DATI NON È RAGGIUNGIBILE",
    "VERIFICARE CORS",
    "LOCANDINA GARA",
    "ESCOREVOLLEY"
]


def sembra_una_gara(testo: str) -> bool:
    upper = testo.upper()
    if any(p in upper for p in PAROLE_ESCLUSE):
        return False
    if upper.strip() == "ASD JUNIOR VOLLEY":
        return False

    ha_parziali = "PARZIALI" in upper or bool(re.search(r"\bSET\s*[1-5]\b", upper))
    ha_punteggio = bool(re.search(r"\b\d\s*[-–]\s*\d\b", upper))
    ha_data = bool(re.search(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", upper))
    ha_piu_campi = testo.count(" | ") >= 2 and len(testo) >= 25

    return ha_parziali or ha_punteggio or ha_data or ha_piu_campi


def estrai_timestamp(testo: str) -> float:
    match_data = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", testo)
    if not match_data:
        return float("inf")

    giorno = int(match_data.group(1))
    mese = int(match_data.group(2))
    anno_str = match_data.group(3)

    if anno_str:
        anno = int(anno_str)
        if anno < 100:
            anno += 2000
    else:
        anno = datetime.now().year

    match_ora = re.search(r"\b(\d{1,2})[:.](\d{2})\b", testo)
    ora = int(match_ora.group(1)) if match_ora else 0
    minuti = int(match_ora.group(2)) if match_ora else 0

    try:
        dt = datetime(anno, mese, giorno, ora, minuti)
        return dt.timestamp()
    except ValueError:
        return float("inf")


def analizza_gara(testo: str) -> dict:
    match_data = re.search(r"\b(\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b", testo)
    data_str = match_data.group(1) if match_data else ""

    match_ora = re.search(r"\b(\d{1,2}[:.]\d{2})\b", testo)
    ora_str = match_ora.group(1).replace(".", ":") if match_ora else ""

    match_score = re.search(r"\b([0-3]\s*[-–]\s*[0-3])\b", testo)
    score_str = match_score.group(1).replace(" ", "") if match_score else ""

    match_parziali = re.search(r"Parziali:\s*\|?\s*([^|]+)", testo, re.IGNORECASE)
    parziali_str = match_parziali.group(1).strip() if match_parziali else ""

    parti = [p.strip() for p in testo.split(" | ") if p.strip()]
    squadre = []
    for p in parti:
        p_up = p.upper()
        if any(skip in p_up for skip in ["PARZIALI", "GIRONE", "GIORNATA", "GARA", "PALESTRA", "VIA ", "ARBITRO"]):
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

    casa = squadre[0] if len(squadre) >= 1 else ""
    ospite = squadre[1] if len(squadre) >= 2 else ""

    return {
        "data": data_str,
        "ora": ora_str,
        "casa": casa,
        "ospite": ospite,
        "score": score_str,
        "parziali": parziali_str,
        "timestamp": estrai_timestamp(testo)
    }


def estrai_dati_fipav():
    global cache_dati
    cache_dati["stato"] = "Sincronizzazione in corso..."
    while True:
        nuove_gare = []
        browser = None
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--single-process"
                    ]
                )
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36",
                    locale="it-IT"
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

                        viste = set()
                        for riga in righe:
                            testo_pulito = " | ".join([line.strip() for line in riga.split('\n') if line.strip()])
                            if not testo_pulito or testo_pulito in viste:
                                continue
                            viste.add(testo_pulito)

                            if not sembra_una_gara(testo_pulito):
                                continue

                            info = analizza_gara(testo_pulito)
                            is_junior = "JUNIOR" in testo_pulito.upper()
                            is_live = any(k in testo_pulito.upper() for k in ["IN CORSO", "LIVE", "SET 1", "SET 2", "SET 3", "SET 4", "SET 5"])

                            nuove_gare.append({
                                "girone_id": girone["id"],
                                "campionato": girone["nome"],
                                "campionato_short": girone["short"],
                                "url_girone": girone["url"],
                                "raw_text": testo_pulito,
                                "is_junior": is_junior,
                                "is_live": is_live,
                                **info
                            })

                    except Exception as e_girone:
                        print(f"[ERRORE] Girone {girone['id']}: {e_girone}", flush=True)

            nuove_gare.sort(key=lambda g: g["timestamp"])
            agg_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

            cache_dati = {
                "ultimo_aggiornamento": agg_str,
                "gare": nuove_gare,
                "stato": "OK"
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
            t = threading.Thread(target=estrai_dati_fipav, daemon=True)
            t.start()


@app.route('/')
def home():
    garantisci_scraper_attivo()
    return send_from_directory('.', 'index.html')


@app.route('/api/risultati')
def api_risultati():
    garantisci_scraper_attivo()
    return jsonify(cache_dati)


if __name__ == '__main__':
    garantisci_scraper_attivo()
    porta = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=porta, debug=False)
