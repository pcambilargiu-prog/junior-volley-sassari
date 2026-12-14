import os
import time
import threading
from datetime import datetime
from flask import Flask, jsonify, send_from_directory
from playwright.sync_api import sync_playwright

app = Flask(__name__, static_folder='.')

GIRONI = [
    {
        "id": "64141",
        "nome": "Serie D Femminile - Girone C (CR Sardegna)",
        "url": "https://public.fipavonline.it/gironi/64141"
    },
    {
        "id": "64617",
        "nome": "Seconda Divisione Femminile (CT Sassari)",
        "url": "https://public.fipavonline.it/gironi/64617"
    }
]

cache_dati = {
    "ultimo_aggiornamento": None,
    "gare": [],
    "stato": "Sincronizzazione in corso..."
}


def estrai_dati_fipav():
    global cache_dati
    while True:
        nuove_gare = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()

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

                        print(f"[DEBUG] Girone {girone['id']} -> righe trovate: {len(righe)}", flush=True)
                        if righe:
                            print(f"[DEBUG] Esempio riga 0: {righe[0][:120]}", flush=True)

                        viste = set()
                        for riga in righe:
                            testo_pulito = " | ".join([line.strip() for line in riga.split('\n') if line.strip()])
                            if not testo_pulito or testo_pulito in viste:
                                continue
                            viste.add(testo_pulito)

                            is_junior = "JUNIOR" in testo_pulito.upper()
                            is_live = any(k in testo_pulito.upper() for k in ["IN CORSO", "LIVE", "SET 1", "SET 2", "SET 3", "SET 4", "SET 5"])

                            nuove_gare.append({
                                "girone_id": girone["id"],
                                "campionato": girone["nome"],
                                "url_girone": girone["url"],
                                "raw_text": testo_pulito,
                                "is_junior": is_junior,
                                "is_live": is_live
                            })
                    except Exception as e_girone:
                        print(f"[ERRORE] Girone {girone['id']}: {e_girone}", flush=True)

                browser.close()

            print(f"[DEBUG] Totale gare raccolte: {len(nuove_gare)}", flush=True)

            cache_dati = {
                "ultimo_aggiornamento": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                "gare": nuove_gare,
                "stato": "OK"
            }
        except Exception as e:
            print(f"[ERRORE GENERALE] {e}", flush=True)
            cache_dati["stato"] = f"Errore: {str(e)}"

        time.sleep(60)


@app.route('/')
def home():
    return send_from_directory('.', 'index.html')


@app.route('/api/risultati')
def api_risultati():
    return jsonify(cache_dati)


thread_scraper = threading.Thread(target=estrai_dati_fipav, daemon=True)
thread_scraper.start()

if __name__ == '__main__':
    porta = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=porta, debug=False)
