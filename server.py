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

HTML_PAGE = """<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Junior Volley Sassari • Risultati & Calendario</title>
  <style>
    :root {
      --bg: #090d16;
      --surface: #111827;
      --surface-2: #192234;
      --border: rgba(255, 255, 255, 0.08);
      --text: #f3f4f6;
      --muted: #9ca3af;
      --primary: #3b82f6;
      --junior: #10b981;
      --junior-bg: rgba(16, 185, 129, 0.14);
      --live: #ef4444;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: radial-gradient(circle at top, #131c31 0%, var(--bg) 55%);
      color: var(--text);
      min-height: 100vh;
      padding: 16px 14px 40px;
    }
    .container { max-width: 680px; margin: 0 auto; }
    .hero {
      background: linear-gradient(135deg, #172554 0%, #0f172a 70%);
      border: 1px solid rgba(96, 165, 250, 0.25);
      border-radius: 20px;
      padding: 18px;
      margin-bottom: 14px;
    }
    .hero-top {
      display: flex; align-items: center; justify-content: space-between;
      gap: 10px; margin-bottom: 10px;
    }
    .club-badge {
      font-size: 11px; font-weight: 700; letter-spacing: 0.06em;
      text-transform: uppercase; color: #93c5fd;
      background: rgba(59, 130, 246, 0.16); padding: 4px 10px; border-radius: 999px;
    }
    .status-pill {
      display: inline-flex; align-items: center; gap: 6px;
      font-size: 12px; color: #d1fae5;
      background: rgba(16, 185, 129, 0.14);
      border: 1px solid rgba(16, 185, 129, 0.28);
      padding: 4px 10px; border-radius: 999px;
    }
    .dot {
      width: 7px; height: 7px; border-radius: 50%; background: var(--junior);
    }
    h1 { font-size: 22px; font-weight: 800; margin-bottom: 4px; }
    .subtitle { font-size: 13px; color: #cbd5e1; margin-bottom: 12px; }
    .meta-bar {
      display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;
      padding-top: 10px; border-top: 1px solid rgba(255, 255, 255, 0.08);
      font-size: 12px; color: var(--muted);
    }
    .controls { display: flex; flex-direction: column; gap: 10px; margin-bottom: 16px; }
    .filters { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 4px; }
    .filter-btn {
      border: 1px solid var(--border); background: var(--surface); color: #cbd5e1;
      padding: 9px 14px; border-radius: 999px; font-size: 13px; font-weight: 600;
      white-space: nowrap; cursor: pointer;
    }
    .filter-btn.active {
      background: var(--primary); color: #ffffff; border-color: var(--primary);
