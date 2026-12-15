import os
import re
import time
import threading
from datetime import datetime
from flask import Flask, jsonify, Response, request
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

PAROLE_SCARTO_RIGA = [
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
    "CLASSIFICA",
    "GIORNATA",
    "GIRONE",
]

PAROLE_SCARTO_SQUADRA = [
    "GARA ",
    "PARZIALI",
    "IMPIANTO",
    "PALASPORT",
    "PAL.",
    "PALESTRA",
    "VIA ",
    "PIAZZA ",
    "TEL.",
    "ARBITRO",
    "1° ARB",
    "2° ARB",
    "SEGNAPUNTI",
    "DELEGATO",
    "COMMISSARIO",
    "GIUDICE",
    "GIORNATA",
    "GIRONE",
    "RISULTATO",
    "REFERTO",
]


def esc_html(valore) -> str:
    s = str(valore or "")
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def pulisci_testo(valore) -> str:
    return re.sub(r"\s+", " ", str(valore or "")).strip()


def sembra_data_o_ora(pezzo: str) -> bool:
    p = pulisci_testo(pezzo).upper()
    if not p:
        return True
    if re.match(r"^(LUN|MAR|MER|GIO|VEN|SAB|DOM)\b", p):
        return True
    if re.search(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", p):
        return True
    if re.fullmatch(r"\d{1,2}[:.]\d{2}", p):
        return True
    if re.fullmatch(r"[0-3]\s*[-–]\s*[0-3]", p):
        return True
    if re.fullmatch(r"[\d/:.\-\s·•]+", p):
        return True
    return False


def sembra_non_squadra(pezzo: str) -> bool:
    p = pulisci_testo(pezzo)
    if len(p) < 3:
        return True
    if sembra_data_o_ora(p):
        return True
    p_up = p.upper()
    if p_up == "GARA":
        return True
    if any(k in p_up for k in PAROLE_SCARTO_SQUADRA):
        return True
    return False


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
    if any(b in upper for b in PAROLE_SCARTO_RIGA):
        return {}

    m_data = re.search(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b", testo)
    data_str = m_data.group(1) if m_data else ""

    m_ora = re.search(r"\b(\d{1,2}[:.]\d{2})\b", testo)
    ora_str = m_ora.group(1).replace(".", ":") if m_ora else ""

    m_score = re.search(r"\b([0-3]\s*[-–]\s*[0-3])\b", testo)
    score_str = m_score.group(1).replace(" ", "") if m_score else ""

    m_parziali = re.search(r"Parziali:\s*\|?\s*([^|]+)", testo, re.IGNORECASE)
    parziali_str = pulisci_testo(m_parziali.group(1)) if m_parziali else ""

    parti = [pulisci_testo(p) for p in testo.split(" | ") if pulisci_testo(p)]
    squadre = [p for p in parti if not sembra_non_squadra(p)]

    if len(squadre) < 2:
        return {}

    casa = squadre[0]
    ospite = squadre[1]

    is_live = any(
        k in upper
        for k in ["IN CORSO", "LIVE", "SET 1", "SET 2", "SET 3", "SET 4", "SET 5"]
    )
    if is_live:
        stato_gara = "live"
    elif score_str:
        stato_gara = "finita"
    else:
        stato_gara = "prossima"

    is_junior = any("JUNIOR" in x.upper() for x in [casa, ospite, testo])

    return {
        "data": data_str,
        "ora": ora_str,
        "casa": casa,
        "ospite": ospite,
        "score": score_str,
        "parziali": parziali_str,
        "stato_gara": stato_gara,
        "is_live": is_live,
        "is_junior": is_junior,
        "timestamp": estrai_timestamp(testo),
    }


def render_card_html(g: dict) -> str:
    camp = esc_html(g.get("campionato_short") or "")
    data = esc_html(g.get("data") or "")
    ora = esc_html(g.get("ora") or "")
    casa = esc_html(g.get("casa") or "")
    ospite = esc_html(g.get("ospite") or "")
    score = esc_html(g.get("score") or "")
    parz = esc_html(g.get("parziali") or "")
    is_live = bool(g.get("is_live"))
    is_junior = bool(g.get("is_junior"))

    meta_parti = [p for p in [camp, data, ora] if p]
    meta_str = " · ".join(meta_parti) if meta_parti else "Data da definire"

    badge_live = "<span class='badge live'>LIVE</span>" if is_live else ""
    badge_junior = "<span class='badge junior'>Junior Sassari</span>" if is_junior else ""
    score_box = f"<div class='score'>{score}</div>" if score else "<div class='score empty-score'>vs</div>"
    parz_html = f"<div class='parziali'>Parziali: {parz}</div>" if parz else ""

    card_class = "card junior" if is_junior else "card"
    if is_live:
        card_class += " live"

    return (
        f"<article class='{card_class}'>"
        f"  <div class='card-top'>"
        f"    <span class='meta'>{meta_str}</span>"
        f"    <div class='badges'>{badge_live}{badge_junior}</div>"
        f"  </div>"
        f"  <div class='match-row'>"
        f"    <div class='teams'>"
        f"      <div class='team'>{casa}</div>"
        f"      <div class='team'>{ospite}</div>"
        f"    </div>"
        f"    {score_box}"
        f"  </div>"
        f"  {parz_html}"
        f"</article>"
    )


def render_sezione_html(titolo: str, gare_sez: list) -> list:
    if not gare_sez:
        return []
    out = [
        f"<div class='sec-head'><span>{esc_html(titolo)}</span><span class='sec-count'>{len(gare_sez)}</span></div>",
        "<div class='sec-list'>",
    ]
    for g in gare_sez:
        out.append(render_card_html(g))
    out.append("</div>")
    return out


def costruisci_html(filtro: str = "tutte", solo_junior: bool = False, ordine: str = "giocate") -> str:
    gare_all = cache_dati.get("gare") or []
    stato = esc_html(cache_dati.get("stato") or "OK")
    agg = esc_html(cache_dati.get("ultimo_aggiornamento") or "in attesa")

    filtro_val = filtro if filtro in {"tutte", "64141", "64617"} else "tutte"
    ordine_val = ordine if ordine in {"giocate", "prossime"} else "giocate"

    filtrate = []
    for g in gare_all:
        if solo_junior and not g.get("is_junior"):
            continue
        if filtro_val != "tutte" and str(g.get("girone_id")) != filtro_val:
            continue
        filtrate.append(g)

    live_gare = [g for g in filtrate if g.get("stato_gara") == "live"]
    prossime_gare = sorted(
        [g for g in filtrate if g.get("stato_gara") == "prossima"],
        key=lambda x: x.get("timestamp", float("inf")),
    )
    finita_gare = sorted(
        [g for g in filtrate if g.get("stato_gara") == "finita"],
        key=lambda x: x.get("timestamp", float("inf")),
        reverse=True,
    )

    righe = [
        "<!DOCTYPE html>",
        "<html lang='it'>",
        "<head>",
        "  <meta charset='UTF-8' />",
        "  <meta name='viewport' content='width=device-width, initial-scale=1.0' />",
        "  <title>Junior Volley Sassari - Risultati & Calendario</title>",
        "  <style>",
        "    :root { --bg:#090d16; --surface:#111827; --surface-2:#192234; --border:rgba(255,255,255,0.09); --text:#f3f4f6; --muted:#9ca3af; --accent:#2563eb; --junior:#10b981; --live:#ef4444; }",
        "    * { box-sizing:border-box; margin:0; padding:0; }",
        "    body { font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:radial-gradient(circle at top,#142038 0%,var(--bg) 58%); color:var(--text); min-height:100vh; padding:16px 14px 42px; }",
        "    .box { max-width:680px; margin:0 auto; }",
        "    .hero { background:linear-gradient(135deg,#172554 0%,#0f172a 75%); border:1px solid rgba(96,165,250,0.24); border-radius:20px; padding:16px; margin-bottom:14px; }",
        "    .top { display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:8px; }",
        "    .club { font-size:11px; font-weight:700; letter-spacing:0.06em; text-transform:uppercase; color:#93c5fd; }",
        "    .btn { display:inline-block; background:var(--accent); color:#fff; text-decoration:none; border-radius:10px; padding:8px 13px; font-size:13px; font-weight:700; }",
        "    h1 { font-size:21px; font-weight:800; margin-bottom:6px; }",
        "    .muted { color:var(--muted); font-size:12px; }",
        "    .chips { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; }",
        "    .chip { display:inline-block; text-decoration:none; color:#cbd5e1; background:var(--surface); border:1px solid var(--border); padding:8px 12px; border-radius:999px; font-size:12px; font-weight:700; }",
        "    .chip.active { background:var(--accent); color:#fff; border-color:var(--accent); }",
        "    .chip.junior-chip.active { background:var(--junior); color:#052e16; border-color:var(--junior); }",
        "    .sec-head { display:flex; justify-content:space-between; align-items:center; margin:16px 0 8px; font-size:13px; font-weight:800; letter-spacing:0.04em; text-transform:uppercase; color:#cbd5e1; }",
        "    .sec-count { background:var(--surface-2); color:#e5e7eb; padding:2px 8px; border-radius:999px; font-size:11px; }",
        "    .sec-list { display:flex; flex-direction:column; gap:10px; }",
        "    .card { background:var(--surface); border:1px solid var(--border); border-radius:15px; padding:13px; }",
        "    .card.junior { border-color:rgba(16,185,129,0.36); }",
        "    .card.live { border-color:rgba(239,68,68,0.55); background:linear-gradient(180deg,rgba(239,68,68,0.08) 0%,var(--surface) 50%); }",
        "    .card-top { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:8px; }",
        "    .meta { font-size:12px; color:var(--muted); }",
        "    .badges { display:flex; gap:5px; flex-wrap:wrap; }",
        "    .badge { font-size:10px; font-weight:800; padding:3px 7px; border-radius:999px; text-transform:uppercase; }",
        "    .badge.live { background:rgba(239,68,68,0.2); color:#fca5a5; }",
        "    .badge.junior { background:rgba(16,185,129,0.18); color:#6ee7b7; }",
        "    .match-row { display:flex; justify-content:space-between; align-items:center; gap:10px; }",
        "    .teams { display:flex; flex-direction:column; gap:4px; flex:1; min-width:0; }",
        "    .team { font-size:14px; font-weight:700; line-height:1.25; }",
        "    .score { min-width:58px; text-align:center; font-size:16px; font-weight:800; padding:7px 10px; border-radius:11px; background:var(--surface-2); border:1px solid var(--border); }",
        "    .empty-score { font-size:12px; color:var(--muted); font-weight:700; }",
        "    .parziali { margin-top:8px; padding-top:7px; border-top:1px solid var(--border); font-size:12px; color:var(--muted); }",
        "    .empty-box { background:var(--surface); border:1px dashed var(--border); border-radius:15px; padding:24px 16px; text-align:center; color:var(--muted); font-size:13px; margin-top:10px; }",
        "  </style>",
    ]

    if not gare_all:
        righe.append("  <meta http-equiv='refresh' content='5' />")

    jr_flag = "1" if solo_junior else "0"
    jr_toggle = "0" if solo_junior else "1"
    ord_toggle = "prossime" if ordine_val == "giocate" else "giocate"
    ord_label = "Ordine: Giocate prima" if ordine_val == "giocate" else "Ordine: Prossime prima"
    curr_href = f"/?filtro={filtro_val}&junior={jr_flag}&ordine={ordine_val}"

    def link_filtro(val: str) -> str:
        return f"/?filtro={val}&junior={jr_flag}&ordine={ordine_val}"

    righe.extend([
        "</head>",
        "<body>",
        "  <div class='box'>",
        "    <section class='hero'>",
        "      <div class='top'>",
        "        <span class='club'>Junior Volley Sassari</span>",
        f"        <a class='btn' href='{curr_href}'>Aggiorna</a>",
        "      </div>",
        "      <h1>Risultati &amp; Calendario</h1>",
        f"      <div class='muted'>Stato: {stato} · Aggiornamento: {agg}</div>",
        "    </section>",
        "    <nav class='chips'>",
        f"      <a class='chip {'active' if filtro_val == 'tutte' else ''}' href='{link_filtro('tutte')}'>Tutte</a>",
        f"      <a class='chip {'active' if filtro_val == '64141' else ''}' href='{link_filtro('64141')}'>Serie D</a>",
        f"      <a class='chip {'active' if filtro_val == '64617' else ''}' href='{link_filtro('64617')}'>2ª Divisione</a>",
        f"      <a class='chip junior-chip {'active' if solo_junior else ''}' href='/?filtro={filtro_val}&junior={jr_toggle}&ordine={ordine_val}'>Junior Sassari</a>",
        f"      <a class='chip' href='/?filtro={filtro_val}&junior={jr_flag}&ordine={ord_toggle}'>{ord_label}</a>",
        "    </nav>",
    ])

    prefisso = "" if filtro_val == "tutte" else ("Serie D · " if filtro_val == "64141" else "2ª Divisione · ")

    if not gare_all:
        righe.append("    <div class='empty-box'>Sincronizzazione in corso dai gironi FIPAV, attendi qualche secondo...</div>")
    elif not filtrate:
        righe.append("    <div class='empty-box'>Nessuna partita trovata con questo filtro.</div>")
    else:
        righe.extend(render_sezione_html(f"{prefisso}In corso / Live", live_gare))
        if ordine_val == "giocate":
            righe.extend(render_sezione_html(f"{prefisso}Risultati già giocati", finita_gare))
            righe.extend(render_sezione_html(f"{prefisso}Prossime partite", prossime_gare))
        else:
            righe.extend(render_sezione_html(f"{prefisso}Prossime partite", prossime_gare))
            righe.extend(render_sezione_html(f"{prefisso}Risultati già giocati", finita_gare))

    righe.extend([
        "  </div>",
        "</body>",
        "</html>",
    ])
    return "\n".join(righe)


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
                            testo = " | ".join([pulisci_testo(line) for line in riga.split("\n") if pulisci_testo(line)])
                            if not testo:
                                continue
                            info = analizza_gara(testo)
                            if not info:
                                continue
                            chiave = (
                                girone["id"],
                                info["casa"].upper(),
                                info["ospite"].upper(),
                                info["data"],
                                info["score"],
                            )
                            if chiave in viste:
                                continue
                            viste.add(chiave)
                            nuove_gare.append({
                                "girone_id": girone["id"],
                                "campionato": girone["nome"],
                                "campionato_short": girone["short"],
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
    filtro = request.args.get("filtro", "tutte")
    solo_junior = request.args.get("junior", "0") == "1"
    ordine = request.args.get("ordine", "giocate")
    return Response(
        costruisci_html(filtro=filtro, solo_junior=solo_junior, ordine=ordine),
        mimetype="text/html; charset=utf-8",
    )


@app.route("/api/risultati")
def api_risultati():
    garantisci_scraper()
    return jsonify(cache_dati)


if __name__ == "__main__":
    garantisci_scraper()
    porta = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=porta, debug=False)
