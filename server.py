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
            squadre.append
