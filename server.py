import io
import os
import re
import time
import zlib
import struct
import threading
from urllib.parse import quote_plus
from datetime import datetime
from zoneinfo import ZoneInfo
from flask import Flask, jsonify, Response, request, send_from_directory, redirect
from playwright.sync_api import sync_playwright

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_FILENAME = "logo.jpg"
TZ_ROMA = ZoneInfo("Europe/Rome")


def ora_italia() -> datetime:
    return datetime.now(TZ_ROMA)


def crea_png_fallback(size: int = 192) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", size, size, 8, 2, 0, 0, 0)
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            nx = (x - size / 2) / (size / 2)
            ny = (y - size / 2) / (size / 2)
            dist = (nx * nx + ny * ny) ** 0.5
            if 0.68 <= dist <= 0.86:
                raw.extend((56, 189, 248))
            elif dist < 0.68:
                raw.extend((18, 22, 36))
            else:
                raw.extend((9, 11, 18))

    idat = zlib.compress(bytes(raw), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


GIRONI = [
    {
        "id": "64141",
        "nome": "Serie D Femminile",
        "short": "Serie D",
        "url": "https://public.fipavonline.it/gironi/64141",
    },
    {
        "id": "64617",
        "nome": "Seconda Divisione Femminile",
        "short": "2ª Divisione",
        "url": "https://public.fipavonline.it/gironi/64617",
    },
    {
        "id": "64512",
        "nome": "Terza Divisione",
        "short": "3ª Divisione",
        "url": "https://public.fipavonline.it/gironi/64512",
    },
    {
        "id": "64514",
        "nome": "Under 19",
        "short": "U19",
        "url": "https://public.fipavonline.it/gironi/64514",
    },
    {
        "id": "64646",
        "nome": "Under 17",
        "short": "U17",
        "url": "https://public.fipavonline.it/gironi/64646",
    },
    {
        "id": "64530",
        "nome": "Under 15",
        "short": "U15",
        "url": "https://public.fipavonline.it/gironi/64530",
    },
    {
        "id": "64549",
        "nome": "Under 14",
        "short": "U14",
        "url": "https://public.fipavonline.it/gironi/64549",
    },
]

GIRONI_MAP = {g["id"]: g for g in GIRONI}

GIRONE_STYLE = {
    "64141": ("g-seried", "#38bdf8"),
    "64617": ("g-2div", "#c084fc"),
    "64512": ("g-3div", "#fbbf24"),
    "64514": ("g-u19", "#f472b6"),
    "64646": ("g-u17", "#2dd4bf"),
    "64530": ("g-u15", "#fb923c"),
    "64549": ("g-u14", "#60a5fa"),
}

cache_dati = {
    "ultimo_aggiornamento": None,
    "gare": [],
    "classifiche": {g["id"]: [] for g in GIRONI},
    "stato": "In attesa di avvio...",
    "sincronizzazione_in_corso": True,
    "gironi_caricati": 0,
    "gironi_totali": len(GIRONI),
}

# Ultima lettura diagnostica delle due pagine Live FIPAV.
diagnostica_live = {"sassari": {}, "regionale": {}}
diagnostica_scraper_target = {}
diagnostica_girone_u17 = {}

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
    "MANUFACTURING POINT",
    "POINT SOFTWARE",
    "FEDERAZIONE ITALIANA PALLAVOLO",
    "WEB SCRAPING",
    "PRIVACY & COOKIE",
    "TUTTI I DIRITTI RISERVATI",
    "PIVA:",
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
    "VIALE ",
    "CORSO ",
    "LOC.",
    "TEL.",
    "ARBITRO",
    "ARBITRI",
    "1° ARB",
    "2° ARB",
    "1° ARBITRO",
    "2° ARBITRO",
    "SEGNAPUNTI",
    "DELEGATO",
    "COMMISSARIO",
    "GIUDICE",
    "ADDETTO",
    "GIORNATA",
    "GIRONE",
    "RISULTATO",
    "REFERTO",
    "CLASSIFICA",
    "PUNTI",
    "VINTE",
    "PERSE",
    "SET V",
    "SET P",
    "COPYRIGHT",
    "MANUFACTURING POINT",
    "POINT SOFTWARE",
    "FEDERAZIONE ITALIANA",
    "WEB SCRAPING",
    "PRIVACY",
    "COOKIE",
    "DIRITTI RISERVATI",
    "PIVA",
    "02888940786",
]

MESI_IT = {
    "GEN": "01",
    "FEB": "02",
    "MAR": "03",
    "APR": "04",
    "MAG": "05",
    "GIU": "06",
    "LUG": "07",
    "AGO": "08",
    "SET": "09",
    "OTT": "10",
    "NOV": "11",
    "DIC": "12",
}

ICONA_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <rect width="256" height="256" rx="56" fill="#090b12"/>
  <circle cx="128" cy="112" r="64" fill="#121624" stroke="#38bdf8" stroke-width="8"/>
  <text x="128" y="213" text-anchor="middle" font-family="Arial,sans-serif" font-size="22" font-weight="900" letter-spacing="2" fill="#fef3c7">JUNIOR SASSARI</text>
</svg>"""

SW_JS = """const CACHE_NAME = 'junior-risultati-home-v5';

self.addEventListener('install', event => {
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const nomi = await caches.keys();
    await Promise.all(nomi.filter(nome => nome.startsWith('junior-risultati-home-') && nome !== CACHE_NAME).map(nome => caches.delete(nome)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;

  const url = new URL(event.request.url);
  const isHomeNavigation =
    event.request.mode === 'navigate' &&
    url.origin === self.location.origin &&
    url.pathname === '/';

  if (isHomeNavigation) {
    // Le pagine filtrate (in particolare Classifiche) devono essere
    // sempre richieste al server: non sono la home da mostrare dalla cache.
    const hasViewParams = ['filtro', 'junior', 'sezione', 'live', 'squadra']
      .some(nome => url.searchParams.has(nome));
    if (hasViewParams) {
      event.respondWith(
        fetch(event.request).catch(() => caches.match(event.request))
      );
      return;
    }

    const networkPromise = fetch(event.request).then(async risposta => {
      if (risposta.ok) {
        const html = await risposta.clone().text();
        const paginaCompleta =
          !html.includes("data-sync-in-corso='1'") &&
          !html.includes('Stato: Errore:');
        if (paginaCompleta) {
          const cache = await caches.open(CACHE_NAME);
          // Conserva sempre l'ultima home completa sotto un URL stabile,
          // anche quando il browser aggiunge parametri anti-cache.
          const htmlRapida = html
            .replace(/data-gironi-caricati='\d+'/,
                     "data-gironi-caricati='0'")
            .replace("data-sync-in-corso='0'", "data-sync-in-corso='1'");
          const intestazioni = new Headers(risposta.headers);
          await cache.put(
            new Request(url.origin + '/'),
            new Response(htmlRapida, {
              status: risposta.status,
              statusText: risposta.statusText,
              headers: intestazioni
            })
          );
        }
      }
      return risposta;
    }).catch(() => null);

    // La richiesta di rete aggiorna la cache anche mentre viene mostrata
    // subito la pagina completa dell'ultimo accesso.
    event.waitUntil(networkPromise.then(() => undefined));

    event.respondWith((async () => {
      const cache = await caches.open(CACHE_NAME);
      const chiave = new Request(url.origin + '/');
      let salvata = await cache.match(chiave);

      // Recupera anche le vecchie copie salvate con parametri _auto/_progress.
      if (!salvata) {
        const chiavi = (await cache.keys()).reverse();
        for (const richiesta of chiavi) {
          const salvataPrecedente = await cache.match(richiesta);
          const urlPrecedente = new URL(richiesta.url);
          if (salvataPrecedente && urlPrecedente.origin === url.origin && urlPrecedente.pathname === '/') {
            salvata = salvataPrecedente;
            await cache.put(chiave, salvata.clone());
            break;
          }
        }
      }

      if (salvata) return salvata;
      const risposta = await networkPromise;
      if (risposta) return risposta;
      throw new Error('Home non disponibile');
    })());
    return;
  }

  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
"""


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


def pulisci_nome_squadra(valore) -> str:
    s = pulisci_testo(valore)
    s = re.sub(r"\s+[VPGvpg]$", "", s).strip()
    return s


def chiave_confronto_squadra(valore) -> str:
    s = pulisci_nome_squadra(valore).upper()
    s = re.sub(r"[^A-Z0-9ÀÈÉÌÒÙ]+", " ", s).strip()
    return re.sub(r"\s+", " ", s)


def allinea_orientamento_gara(gara, riferimento) -> bool:
    """Allinea una gara Live all'ordine casa/ospite della fonte del girone."""
    casa = chiave_confronto_squadra(gara.get("casa"))
    ospite = chiave_confronto_squadra(gara.get("ospite"))
    casa_ref = chiave_confronto_squadra(riferimento.get("casa"))
    ospite_ref = chiave_confronto_squadra(riferimento.get("ospite"))

    if casa == casa_ref and ospite == ospite_ref:
        return True
    if casa != ospite_ref or ospite != casa_ref:
        return False

    gara["casa"], gara["ospite"] = riferimento["casa"], riferimento["ospite"]

    def inverti_coppie(valore):
        return re.sub(
            r"(\d{1,2})\s*([-–/])\s*(\d{1,2})",
            lambda m: f"{m.group(3)}{m.group(2)}{m.group(1)}",
            str(valore or ""),
        )

    gara["score"] = inverti_coppie(gara.get("score"))
    gara["parziali"] = inverti_coppie(gara.get("parziali"))
    return True


def squadra_corrisponde(nome_gara: str, nome_filtro: str) -> bool:
    cg = chiave_confronto_squadra(nome_gara)
    cf = chiave_confronto_squadra(nome_filtro)
    if not cg or not cf:
        return False
    if cg == cf:
        return True
    if len(cf) >= 5 and (cf in cg or cg in cf):
        return True
    return False


def estrai_data_testuale(testo: str) -> str:
    m_num = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b", testo)
    if m_num:
        g = int(m_num.group(1))
        m = int(m_num.group(2))
        a = int(m_num.group(3))
        if a < 100:
            a += 2000
        if 1 <= g <= 31 and 1 <= m <= 12:
            return f"{g:02d}/{m:02d}/{a:04d}"

    m_mese = re.search(
        r"\b(\d{1,2})\s+(GEN|FEB|MAR|APR|MAG|GIU|LUG|AGO|SET|OTT|NOV|DIC)[A-Z]*\b",
        testo.upper(),
    )
    if m_mese:
        g = int(m_mese.group(1))
        m_str = MESI_IT.get(m_mese.group(2), "01")
        if 1 <= g <= 31:
            return f"{g:02d}/{m_str}/2026"

    return ""


def estrai_ora_testuale(testo: str) -> str:
    candidati = re.findall(r"(?<!\d)(\d{1,2})[:.](\d{2})(?!\d)", testo)
    for h_s, m_s in candidati:
        h = int(h_s)
        m = int(m_s)
        if 0 <= h <= 23 and 0 <= m <= 59:
            if h >= 6 or m in {0, 15, 30, 45}:
                return f"{h:02d}:{m:02d}"
    return ""


def sembra_data_o_ora(pezzo: str) -> bool:
    p = pulisci_testo(pezzo).upper()
    if not p:
        return True
    if re.match(r"^(LUN|MAR|MER|GIO|VEN|SAB|DOM)\b", p):
        return True
    if estrai_data_testuale(p):
        return True
    if re.fullmatch(r"(?:ORE\s*)?\d{1,2}[:.]\d{2}", p):
        return True
    if re.fullmatch(r"[0-3]\s*[-–]\s*[0-3]", p):
        return True
    if re.fullmatch(r"\d{1,2}\s*[-–]\s*\d{1,2}", p):
        return True
    if re.fullmatch(r"[\d/:.\-\s·•]+", p):
        return True
    return False


def sembra_nome_persona_arbitro(pezzo: str) -> bool:
    p = pulisci_testo(pezzo)
    p_up = p.upper()
    if any(k in p_up for k in ["ARB", "SEGNAPUNTI", "DELEGATO", "GIUDICE", "COMMISSARIO"]):
        return True
    if "/" in p and len(p.split("/")) == 2:
        sx, dx = [x.strip() for x in p.split("/", 1)]
        if len(sx.split()) <= 3 and len(dx.split()) <= 3:
            return True
    parole_societa = [
        "VOLLEY", "PALLAVOLO", "ASD", "SSD", "POL.", "POLISPORTIVA", "VIRTUS",
        "CUS", "LIBERTAS", "JUNIOR", "SASSARI", "CAGLIARI", "OLBIA", "ALGHERO",
        "ORISTANO", "NUORO", "TORRES", "QUARTU", "SELARGIUS", "ASSEMINI", "CLUB",
        "SPORT", "TEAM", "SCUOLA", "GRUPPO", "UNIONE",
    ]
    if any(w in p_up for w in parole_societa):
        return False
    if re.fullmatch(r"[A-ZÀÈÉÌÒÙ][a-zàèéìòù']+\s+[A-ZÀÈÉÌÒÙ]\.?", p):
        return True
    if re.fullmatch(r"[A-ZÀÈÉÌÒÙ]\.?\s+[A-ZÀÈÉÌÒÙ][a-zàèéìòù']+", p):
        return True
    return False


def sembra_non_squadra(pezzo: str) -> bool:
    p = pulisci_testo(pezzo)
    if len(p) < 3 or len(p) > 85:
        return True
    if sembra_data_o_ora(p):
        return True
    if sembra_nome_persona_arbitro(p):
        return True
    p_up = p.upper()
    if p_up == "GARA":
        return True
    if any(k in p_up for k in PAROLE_SCARTO_SQUADRA):
        return True
    return False


def estrai_parziali(testo: str) -> str:
    m_parziali = re.search(r"Parziali:\s*\|?\s*([^|]+)", testo, re.IGNORECASE)
    if m_parziali:
        return pulisci_testo(m_parziali.group(1))
    set_matches = re.findall(r"\b(\d{1,2}\s*[-–]\s*\d{1,2})\b", testo)
    parz_validi = []
    for sm in set_matches:
        nums = [int(n) for n in re.findall(r"\d+", sm)]
        if len(nums) == 2:
            a, b = nums[0], nums[1]
            if max(a, b) >= 10 and max(a, b) <= 45 and abs(a - b) >= 1:
                parz_validi.append(f"{a}-{b}")
    if len(parz_validi) >= 2:
        return ", ".join(parz_validi[:5])
    return ""


def calcola_timestamp(data_str: str, ora_str: str) -> float:
    data_norm = estrai_data_testuale(data_str)
    if not data_norm:
        return float("inf")
    parti_d = data_norm.split("/")
    giorno = int(parti_d[0])
    mese = int(parti_d[1])
    anno = int(parti_d[2])
    m_ora = re.search(r"\b(\d{1,2})[:.](\d{2})\b", ora_str or "")
    ora = int(m_ora.group(1)) if m_ora else 0
    minuti = int(m_ora.group(2)) if m_ora else 0
    try:
        return datetime(anno, mese, giorno, ora, minuti, tzinfo=TZ_ROMA).timestamp()
    except ValueError:
        return float("inf")


def analizza_gara(testo: str, data_fallback: str = "", ora_fallback: str = "") -> dict:
    upper = testo.upper()
    if any(b in upper for b in PAROLE_SCARTO_RIGA):
        return {}

    data_esplicita = estrai_data_testuale(testo)
    data_indefinita = bool(
        re.search(
            r"(DATA\s+DA\s+(DEFINIRE|STABILIRE|ASSEGNARE)|DA\s+DEFINIRE|DA\s+STABILIRE|DA\s+PROGRAMMARE|NON\s+DEFINITA|NESSUNA\s+DATA)",
            upper,
        )
    )
    if data_esplicita:
        data_str = data_esplicita
    elif data_indefinita:
        data_str = "--/--/----"
    else:
        data_str = estrai_data_testuale(data_fallback) or "--/--/----"

    ora_esplicita = estrai_ora_testuale(testo)
    if ora_esplicita:
        ora_str = ora_esplicita
    elif data_indefinita:
        ora_str = ""
    else:
        ora_str = estrai_ora_testuale(ora_fallback)

    m_score = re.search(r"\b([0-3]\s*[-–]\s*[0-3])\b", testo)
    score_str = m_score.group(1).replace(" ", "") if m_score else ""

    parziali_str = estrai_parziali(testo)
    if not score_str and parziali_str:
        coppie = re.findall(r"(\d{1,2})\s*[/–-]\s*(\d{1,2})", parziali_str)
        if len(coppie) >= 3:
            sc, so = 0, 0
            for c_str, o_str in coppie:
                c_i, o_i = int(c_str), int(o_str)
                if c_i > o_i:
                    sc += 1
                elif o_i > c_i:
                    so += 1
            if max(sc, so) == 3 and min(sc, so) <= 2:
                score_str = f"{sc}-{so}"

    parti = [pulisci_testo(p) for p in testo.split(" | ") if pulisci_testo(p)]
    squadre = [pulisci_nome_squadra(p) for p in parti if not sembra_non_squadra(p)]
    squadre = [p for p in squadre if len(p) >= 3]

    if len(squadre) < 2:
        return {}

    casa = squadre[0]
    ospite = squadre[1]
    if casa.upper() == ospite.upper():
        return {}

    ts = calcola_timestamp(data_str, ora_str)
    is_live = any(
        k in upper
        for k in ["IN CORSO", "LIVE", "SET 1", "SET 2", "SET 3", "SET 4", "SET 5"]
    )

    # FIPAV può mostrare il punteggio dei set (es. 0-1) insieme
    # al parziale del set in corso (es. 24-14), senza la parola LIVE.
    # In questo caso il numero di parziali supera quello dei set già conclusi.
    coppie_parziali = re.findall(r"(\d{1,2})\s*[/–-]\s*(\d{1,2})", parziali_str)
    set_conclusi = 0
    if score_str:
        m_set = re.fullmatch(r"([0-3])\s*[-–]\s*([0-3])", score_str)
        if m_set:
            set_conclusi = int(m_set.group(1)) + int(m_set.group(2))

    if not is_live and coppie_parziali and len(coppie_parziali) > set_conclusi:
        ultimo_a, ultimo_b = (int(n) for n in coppie_parziali[-1])
        obiettivo_set = 15 if set_conclusi == 4 else 25
        ultimo_set_finito = max(ultimo_a, ultimo_b) >= obiettivo_set and abs(ultimo_a - ultimo_b) >= 2
        if not ultimo_set_finito:
            is_live = True

    # Una gara è conclusa solo quando una squadra ha vinto almeno 3 set.
    # Un punteggio dei set inferiore a 3, o i soli punti del set in corso,
    # indicano una partita ancora da giocare/live, mai una gara conclusa.
    m_score_finale = re.fullmatch(r"([0-3])\s*[-–]\s*([0-3])", score_str) if score_str else None
    set_casa_finali = int(m_score_finale.group(1)) if m_score_finale else 0
    set_ospite_finali = int(m_score_finale.group(2)) if m_score_finale else 0

    if m_score_finale and max(set_casa_finali, set_ospite_finali) >= 3:
        stato_gara = "finita"
        is_live = False
    elif is_live or score_str or parziali_str:
        stato_gara = "live"
        is_live = True
    else:
        stato_gara = "prossima"
        is_live = False

    is_passata_senza_referto = (
        stato_gara == "prossima"
        and data_str != "--/--/----"
        and ts != float("inf")
        and ts < (ora_italia().timestamp() - 86400)
    )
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
        "is_passata_senza_referto": is_passata_senza_referto,
        "timestamp": ts,
    }


def normalizza_righe_classifica(righe_celle: list) -> list:
    righe_classifica = []
    viste_sq = set()
    for celle in righe_celle:
        if not isinstance(celle, list):
            continue
        parti = [pulisci_testo(c) for c in celle if pulisci_testo(c)]
        if len(parti) < 2:
            continue
        joined_up = " ".join(parti).upper()
        if any(k in joined_up for k in PAROLE_SCARTO_RIGA + PAROLE_SCARTO_SQUADRA):
            continue
        if all(re.fullmatch(r"[A-ZÀÈÉÌÒÙ°.#\s]+", p.upper()) and len(p) <= 12 for p in parti):
            continue

        numeri = []
        squadra = ""
        posizione = ""
        for p in parti:
            if re.fullmatch(r"\d{1,2}\.?", p) and not posizione and not squadra:
                posizione = p.rstrip(".")
            elif re.fullmatch(r"-?\d{1,3}", p):
                numeri.append(p)
            elif not sembra_non_squadra(p) and len(p) >= 3:
                if not squadra:
                    squadra = pulisci_nome_squadra(p)

        if squadra and len(squadra) >= 3 and len(numeri) >= 2:
            chiave = squadra.upper()
            if chiave in viste_sq:
                continue
            viste_sq.add(chiave)
            righe_classifica.append({
                "pos": posizione or str(len(righe_classifica) + 1),
                "squadra": squadra,
                "punti": numeri[0],
                "giocate": numeri[1] if len(numeri) > 1 else "-",
                "vinte": numeri[2] if len(numeri) > 2 else "-",
                "perse": numeri[3] if len(numeri) > 3 else "-",
                "is_junior": "JUNIOR" in chiave,
            })
    return righe_classifica[:24]


def render_card_html(g: dict) -> str:
    gid = str(g.get("girone_id") or "")
    girone_cls, _ = GIRONE_STYLE.get(gid, ("g-seried", "#38bdf8"))
    camp = esc_html(g.get("campionato_short") or "")
    data_raw = (g.get("data") or "").strip()
    ora_raw = (g.get("ora") or "").strip()

    data_label = esc_html(data_raw) if data_raw else "--/--/----"
    ora_label = f"Ore {esc_html(ora_raw)}" if ora_raw else "Ora da definire"
    casa = esc_html(g.get("casa") or "")
    ospite = esc_html(g.get("ospite") or "")
    score = esc_html(g.get("score") or "")
    parz = esc_html(g.get("parziali") or "")
    is_live = bool(g.get("is_live"))
    is_junior = bool(g.get("is_junior"))
    is_passata_no_ref = bool(g.get("is_passata_senza_referto"))
    stato_gara = g.get("stato_gara") or "prossima"

    meta_parti = [p for p in [camp, data_label, ora_label] if p]
    meta_str = " · ".join(meta_parti)

    if is_live:
        badge_stato = "<span class='badge live'>● LIVE</span>"
        stato_cls = "st-live"
    elif stato_gara == "finita":
        badge_stato = "<span class='badge done'>Giocata</span>"
        stato_cls = "st-done"
    elif is_passata_no_ref:
        badge_stato = "<span class='badge warn'>Data passata · Da verificare</span>"
        stato_cls = "st-next"
    else:
        badge_stato = "<span class='badge next'>Da giocare</span>"
        stato_cls = "st-next"

    badge_junior = "<span class='badge junior'>Junior Sassari</span>" if is_junior else ""
    score_box = f"<div class='score'>{score}</div>" if score else "<div class='score empty-score'>VS</div>"
    parz_html = f"<div class='parziali'>Parziali: {parz}</div>" if parz else ""

    card_class = f"card {girone_cls} {stato_cls}"
    if is_junior:
        card_class += " junior"

    return (
        f"<article class='{card_class}'>"
        f"  <div class='card-top'>"
        f"    <div class='meta-group'><span class='meta'>{meta_str}</span>{badge_stato}</div>"
        f"    <div class='badges'>{badge_junior}</div>"
        f"  </div>"
        f"  <div class='match-row'>"
        f"    <div class='teams'>"
        f"      <div class='team'><span>{casa}</span></div>"
        f"      <div class='team'><span>{ospite}</span></div>"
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


def render_classifica_html(
    titolo: str,
    righe_c: list,
    girone_id: str = "",
    jr_flag: str = "0",
    live_flag: str = "0",
) -> list:
    if not righe_c:
        return [
            f"<div class='sec-head'><span>{esc_html(titolo)}</span><span class='sec-count'>0</span></div>",
            "<div class='empty-box'>Classifica non disponibile al momento per questo girone.</div>",
        ]
    gid = str(girone_id)
    tot_righe = len(righe_c)
    out = [
        f"<div class='sec-head'><span>{esc_html(titolo)}</span><span class='sec-count'>{tot_righe}</span></div>",
        "<div class='table-wrap'><table class='tbl'><thead><tr><th>#</th><th>Squadra</th><th>Pt</th><th>G</th><th>V</th><th>P</th></tr></thead><tbody>",
    ]
    for idx, r in enumerate(righe_c):
        classi_riga = []
        if r.get("is_junior"):
            classi_riga.append("jr-row")

        if gid == "64141":
            if idx == 0:
                classi_riga.append("ev-promo")
            elif idx == 1:
                classi_riga.append("ev-po")
            elif tot_righe >= 4 and idx >= tot_righe - 3:
                classi_riga.append("ev-ret")
        elif gid == "64617":
            if idx in {0, 1}:
                classi_riga.append("ev-promo")
            elif tot_righe >= 3 and idx >= tot_righe - 2:
                classi_riga.append("ev-ret")
        elif gid in {"64512", "64514", "64530"}:
            if idx in {0, 1}:
                classi_riga.append("ev-po")
        elif gid in {"64646", "64549"}:
            if idx == 0:
                classi_riga.append("ev-po")

        sq_nome = pulisci_nome_squadra(r.get("squadra"))
        sq_link = (
            f"/?filtro={quote_plus(gid)}&junior={jr_flag}&sezione=giocate"
            f"&live={live_flag}&squadra={quote_plus(sq_nome)}"
        )
        tr_attr = f" class='{' '.join(classi_riga)}'" if classi_riga else ""
        out.append(
            f"<tr{tr_attr}>"
            f"<td>{esc_html(r.get('pos'))}</td>"
            f"<td class='sq-cell'><a class='sq-link' href='{sq_link}' title='Vedi risultati giocate in questa categoria'>{esc_html(sq_nome)}</a></td>"
            f"<td class='pt-cell'>{esc_html(r.get('punti'))}</td>"
            f"<td>{esc_html(r.get('giocate'))}</td>"
            f"<td>{esc_html(r.get('vinte'))}</td>"
            f"<td>{esc_html(r.get('perse'))}</td>"
            f"</tr>"
        )
    out.append("</tbody></table>")

    if gid == "64141":
        out.append(
            "<div class='legenda-cat'>"
            "<span class='leg-item'><span class='leg-dot dot-promo'></span>Promossa in Serie C</span>"
            "<span class='leg-item'><span class='leg-dot dot-po'></span>Partecipante ai play-off</span>"
            "<span class='leg-item'><span class='leg-dot dot-ret'></span>Retrocesse in Prima Divisione</span>"
            "</div>"
        )
    elif gid == "64617":
        out.append(
            "<div class='legenda-cat'>"
            "<span class='leg-item'><span class='leg-dot dot-promo'></span>Promosse in Prima Divisione</span>"
            "<span class='leg-item'><span class='leg-dot dot-ret'></span>Retrocesse in Terza Divisione</span>"
            "</div>"
        )
    elif gid in {"64512", "64514", "64530", "64646", "64549"}:
        out.append(
            "<div class='legenda-cat'>"
            "<span class='leg-item'><span class='leg-dot dot-po'></span>Accedono ai play-off</span>"
            "</div>"
        )

    out.append("</div>")
    return out


def costruisci_html(
    filtro: str = "tutte",
    solo_junior: bool = False,
    sezione: str = "tutte",
    solo_live: bool = False,
    squadra: str = "",
) -> str:
    gare_all = cache_dati.get("gare") or []
    classifiche = cache_dati.get("classifiche") or {}
    # Durante la sincronizzazione mantieni visibili tutti i dati già presenti
    # in cache. Un nuovo ciclo FIPAV non deve nascondere le classifiche valide
    # dei gironi che non sono ancora stati riletti.
    stato = esc_html(cache_dati.get("stato") or "OK")
    agg = esc_html(cache_dati.get("ultimo_aggiornamento") or "in attesa")

    filtro_val = filtro if (filtro == "tutte" or filtro in GIRONI_MAP) else "tutte"
    sez_val = sezione if sezione in {"tutte", "giocate", "da_giocare", "classifiche"} else "tutte"
    squadra_val = pulisci_nome_squadra(squadra)

    filtrate = []
    for g in gare_all:
        if solo_junior and not g.get("is_junior"):
            continue
        if filtro_val != "tutte" and str(g.get("girone_id")) != filtro_val:
            continue
        if solo_live and not g.get("is_live"):
            continue
        if squadra_val and not (
            squadra_corrisponde(g.get("casa"), squadra_val)
            or squadra_corrisponde(g.get("ospite"), squadra_val)
        ):
            continue
        filtrate.append(g)

    live_gare = sorted(
        [g for g in filtrate if g.get("stato_gara") == "live"],
        key=lambda x: x.get("timestamp", float("inf")),
    )
    finita_gare = sorted(
        [g for g in filtrate if g.get("stato_gara") == "finita"],
        key=lambda x: x.get("timestamp", float("inf")),
        reverse=True,
    )
    prossime_gare = sorted(
        [g for g in filtrate if g.get("stato_gara") == "prossima"],
        key=lambda x: x.get("timestamp", float("inf")),
    )

    righe = [
        "<!DOCTYPE html>",
        "<html lang='it'>",
        "<head>",
        "  <meta charset='UTF-8' />",
        "  <meta name='viewport' content='width=device-width, initial-scale=1.0' />",
        "  <meta name='theme-color' content='#090b12' />",
        "  <link rel='manifest' href='/manifest.json' />",
        "  <link rel='icon' type='image/jpeg' href='/logo.jpg?v=20261217b' />",
        "  <link rel='apple-touch-icon' href='/logo.jpg?v=20261217b' />",
        "  <title>Risultati</title>",
        "  <style>",
        "    :root { --bg:#090b12; --surface:#121624; --surface-2:#1b2236; --border:rgba(255,255,255,0.13); --text:#f8fafc; --muted:#cbd5e1; --junior:#10b981; --live:#f43f5e; }",        "    * { box-sizing:border-box; margin:0; padding:0; }",
        "    @keyframes heroShift { 0% { background-position:0% 50%; } 50% { background-position:100% 50%; } 100% { background-position:0% 50%; } }",
        "    body { font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background-color:var(--bg); background-image:radial-gradient(circle at 12% 8%,rgba(245,158,11,0.22),transparent 36%),radial-gradient(circle at 88% 14%,rgba(168,85,247,0.24),transparent 38%),radial-gradient(circle at 75% 78%,rgba(45,212,191,0.18),transparent 42%),radial-gradient(circle at 22% 85%,rgba(244,63,94,0.16),transparent 40%); color:var(--text); min-height:100vh; padding:16px 14px 48px; }",
        "    .box { max-width:680px; margin:0 auto; }",
        "    .hero { position:relative; overflow:hidden; background:linear-gradient(125deg,rgba(245,158,11,0.28),rgba(168,85,247,0.34),rgba(56,189,248,0.25),rgba(18,22,36,0.95)); background-size:240% 240%; animation:heroShift 11s ease infinite; border:1px solid rgba(251,191,36,0.38); border-radius:24px 10px 24px 10px; padding:18px; margin-bottom:12px; box-shadow:0 18px 38px rgba(0,0,0,0.62); }",
        "    .top { display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:12px; }",
        "    .brand-row { display:flex; align-items:center; gap:12px; }",
        "    .hero-logo { width:56px; height:56px; object-fit:cover; border-radius:50%; border:2px solid #fde68a; background:#ffffff; flex-shrink:0; box-shadow:0 6px 16px rgba(0,0,0,0.45); }",
        "    .club { display:inline-flex; align-items:center; gap:6px; font-size:11px; font-weight:800; letter-spacing:0.09em; text-transform:uppercase; color:#fde68a; background:rgba(9,11,18,0.65); border:1px solid rgba(251,191,36,0.35); padding:4px 10px; border-radius:8px; }",
        "    .btn { display:inline-flex; align-items:center; gap:6px; background:linear-gradient(135deg,#f59e0b,#ec4899); color:#090b12; text-decoration:none; border-radius:10px; padding:8px 14px; font-size:12px; font-weight:900; text-transform:uppercase; letter-spacing:0.04em; flex-shrink:0; }",
        "    h1 { font-size:22px; font-weight:900; letter-spacing:-0.02em; line-height:1.15; margin-top:4px; }",
        "    .muted { color:var(--muted); font-size:12px; line-height:1.4; margin-top:8px; }",
        "    .menu-bar { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; margin-bottom:10px; }",
        "    .menu-item { text-align:center; text-decoration:none; color:#e2e8f0; background:rgba(18,22,36,0.9); border:1px solid var(--border); padding:10px 6px; border-radius:12px 6px 12px 6px; font-size:12px; font-weight:800; }",
        "    .menu-item.active { background:linear-gradient(135deg,#2dd4bf,#a855f7); color:#090b12; border-color:#f0abfc; }",
        "    .chips { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; }",
        "    .chip { display:inline-flex; align-items:center; gap:6px; text-decoration:none; color:#e2e8f0; background:rgba(18,22,36,0.9); border:1px solid var(--border); padding:7px 12px; border-radius:999px; font-size:12px; font-weight:700; }",
        "    .chip.active { background:linear-gradient(135deg,#8b5cf6,#ec4899); color:#fff; border-color:#f9a8d4; }",
        "    .chip.live-chip.active { background:#e11d48; color:#fff; border-color:#fda4af; }",
        "    .chip.junior-chip.active { background:#059669; color:#ecfdf5; border-color:#6ee7b7; }",
        "    .sq-banner { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; background:rgba(56,189,248,0.14); border:1px solid rgba(56,189,248,0.42); border-radius:14px; padding:12px 14px; margin-bottom:12px; }",
        "    .sq-banner-title { font-size:13px; font-weight:800; color:#f8fafc; }",
        "    .sq-banner-sub { font-size:12px; color:#cbd5e1; margin-top:2px; }",
        "    .sq-actions { display:flex; gap:8px; flex-wrap:wrap; }",
        "    .sq-back { text-decoration:none; font-size:12px; font-weight:800; padding:6px 11px; border-radius:9px; background:rgba(9,11,18,0.75); color:#fde68a; border:1px solid rgba(251,191,36,0.38); }",
        "    .sec-head { display:flex; justify-content:space-between; align-items:center; margin:18px 2px 9px; font-size:12px; font-weight:900; letter-spacing:0.07em; text-transform:uppercase; color:#fde68a; }",
        "    .sec-count { background:rgba(245,158,11,0.16); border:1px solid rgba(251,191,36,0.32); color:#fef3c7; padding:2px 9px; border-radius:999px; font-size:11px; font-weight:800; }",
        "    .sec-list { display:flex; flex-direction:column; gap:11px; }",
        "    .card { position:relative; background:linear-gradient(145deg,rgba(27,34,54,0.95) 0%,rgba(18,22,36,0.96) 100%); border:1px solid var(--border); border-left:5px solid #38bdf8; border-radius:8px 16px 16px 8px; padding:13px 14px; box-shadow:0 10px 22px rgba(0,0,0,0.45); }",
        "    .card.g-seried { border-left-color:#38bdf8; }",
        "    .card.g-2div { border-left-color:#c084fc; }",
        "    .card.g-3div { border-left-color:#fbbf24; }",
        "    .card.g-u19 { border-left-color:#f472b6; }",
        "    .card.g-u17 { border-left-color:#2dd4bf; }",
        "    .card.g-u15 { border-left-color:#fb923c; }",
        "    .card.g-u14 { border-left-color:#60a5fa; }",
        "    .card.st-live { border-color:rgba(244,63,94,0.55); background:linear-gradient(95deg,rgba(244,63,94,0.16),rgba(18,22,36,0.96) 42%); }",
        "    .card.junior { box-shadow:0 10px 22px rgba(0,0,0,0.45), inset 0 0 0 1px rgba(16,185,129,0.28); }",
        "    .card-top { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:10px; flex-wrap:wrap; }",
        "    .meta-group { display:inline-flex; align-items:center; gap:8px; flex-wrap:wrap; }",
        "    .meta { font-size:12px; font-weight:700; color:#e2e8f0; }",
        "    .badges { display:flex; gap:6px; flex-wrap:wrap; }",
        "    .badge { font-size:10px; font-weight:800; padding:3px 8px; border-radius:6px; text-transform:uppercase; letter-spacing:0.04em; }",
        "    .badge.live { background:rgba(244,63,94,0.22); color:#fecdd3; border:1px solid rgba(251,113,133,0.45); }",
        "    .badge.done { background:rgba(168,85,247,0.22); color:#e9d5ff; border:1px solid rgba(216,180,254,0.35); }",
        "    .badge.next { background:rgba(45,212,191,0.16); color:#99f6e4; border:1px solid rgba(94,234,212,0.32); }",
        "    .badge.warn { background:rgba(245,158,11,0.2); color:#fde68a; border:1px solid rgba(251,191,36,0.4); }",
        "    .badge.junior { background:rgba(16,185,129,0.2); color:#6ee7b7; border:1px solid rgba(52,211,153,0.35); }",
        "    .match-row { display:flex; justify-content:space-between; align-items:center; gap:12px; }",
        "    .teams { display:flex; flex-direction:column; gap:6px; flex:1; min-width:0; }",
        "    .team { display:flex; align-items:center; font-size:14px; font-weight:700; line-height:1.25; color:#f8fafc; }",
        "    .score { min-width:64px; text-align:center; font-size:17px; font-weight:900; padding:9px 11px; border-radius:10px; background:var(--surface-2); border:1px solid rgba(216,180,254,0.35); color:#fff; }",
        "    .empty-score { font-size:11px; letter-spacing:0.08em; color:var(--muted); background:rgba(9,11,18,0.7); border-color:var(--border); }",
        "    .parziali { margin-top:9px; padding-top:8px; border-top:1px dashed rgba(255,255,255,0.16); font-size:12px; color:#f5d0fe; }",
        "    .table-wrap { background:var(--surface); border:1px solid var(--border); border-radius:14px; overflow-x:auto; }",
        "    .tbl { width:100%; border-collapse:collapse; font-size:13px; }",
        "    .tbl th { text-align:left; padding:10px 8px; font-size:11px; text-transform:uppercase; color:var(--muted); border-bottom:1px solid var(--border); }",
        "    .tbl td { padding:10px 8px; border-bottom:1px solid rgba(255,255,255,0.08); }",
        "    .tbl tr.jr-row { background:rgba(16,185,129,0.14); }",
        "    .tbl tr.ev-promo { background:rgba(16,185,129,0.22); box-shadow:inset 4px 0 0 #10b981; }",
        "    .tbl tr.ev-po { background:rgba(245,158,11,0.22); box-shadow:inset 4px 0 0 #f59e0b; }",
        "    .tbl tr.ev-ret { background:rgba(244,63,94,0.20); box-shadow:inset 4px 0 0 #fb7185; }",
        "    .legenda-cat { display:flex; flex-wrap:wrap; gap:12px; padding:10px 12px; border-top:1px solid var(--border); background:rgba(9,11,18,0.45); font-size:12px; color:#e2e8f0; }",
        "    .leg-item { display:inline-flex; align-items:center; gap:7px; font-weight:600; }",
        "    .leg-dot { width:12px; height:12px; border-radius:3px; flex-shrink:0; }",
        "    .dot-promo { background:#10b981; }",
        "    .dot-po { background:#f59e0b; }",
        "    .dot-ret { background:#fb7185; }",
        "    .sq-cell { font-weight:700; }",
        "    .sq-link { color:#f8fafc; text-decoration:none; border-bottom:1px dashed rgba(148,163,184,0.55); padding-bottom:1px; }",
        "    .sq-link:hover { color:#7dd3fc; border-bottom-color:#7dd3fc; }",
        "    .pt-cell { font-weight:900; color:#fcd34d; }",
        "    .empty-box { background:rgba(18,22,36,0.88); border:1px dashed rgba(255,255,255,0.25); border-radius:14px; padding:26px 16px; text-align:center; color:var(--muted); font-size:13px; margin-top:12px; }",
        "  </style>",
    ]

    ha_dati = bool(gare_all) or any(bool(v) for v in classifiche.values())
    # Il refresh automatico usa un parametro univoco per evitare che
    # il service worker mostri una copia HTML precedente della home.

    jr_flag = "1" if solo_junior else "0"
    jr_toggle = "0" if solo_junior else "1"
    live_flag = "1" if solo_live else "0"
    live_toggle = "0" if solo_live else "1"
    sq_q = f"&squadra={quote_plus(squadra_val)}" if squadra_val else ""
    curr_href = f"/?filtro={filtro_val}&junior={jr_flag}&sezione={sez_val}&live={live_flag}{sq_q}"

    def mk_url(f_v=filtro_val, j_v=jr_flag, s_v=sez_val, l_v=live_flag, sq_v=squadra_val) -> str:
        sq_part = f"&squadra={quote_plus(sq_v)}" if sq_v else ""
        return f"/?filtro={f_v}&junior={j_v}&sezione={s_v}&live={l_v}{sq_part}"

    righe.extend([
        "</head>",
        "<body>",
        f"  <div class='box' data-gironi-caricati='{int(cache_dati.get('gironi_caricati') or 0)}' data-sync-in-corso='{'1' if cache_dati.get('sincronizzazione_in_corso') else '0'}'>",
        "    <section class='hero'>",
        "      <div class='top'>",
        "        <div class='brand-row'>",
        "          <img class='hero-logo' src='/logo.jpg' alt='Logo Junior Volley Sassari' />",
        "          <div>",
        "            <span class='club'>Junior Volley Sassari</span>",
        "            <h1>Risultati &amp; Calendario</h1>",
        "          </div>",
        "        </div>",
        "      </div>",
        f"      <div class='muted'>Stato: {stato} · Aggiornamento: {agg}</div>",
        "    </section>",
        "    <nav class='menu-bar'>",
        f"      <a class='menu-item {'active' if sez_val == 'tutte' else ''}' href='{mk_url(s_v='tutte')}'>Tutte</a>",
        f"      <a class='menu-item {'active' if sez_val == 'giocate' else ''}' href='{mk_url(s_v='giocate')}'>Giocate</a>",
        f"      <a class='menu-item {'active' if sez_val == 'da_giocare' else ''}' href='{mk_url(s_v='da_giocare')}'>Da giocare</a>",
        f"      <a class='menu-item {'active' if sez_val == 'classifiche' else ''}' href='{mk_url(s_v='classifiche')}'>Classifiche</a>",
        "    </nav>",
        "    <nav class='chips'>",
        f"      <a class='chip {'active' if filtro_val == 'tutte' else ''}' href='{mk_url(f_v='tutte')}'>Tutti i gironi</a>",
    ])

    for g in GIRONI:
        gid = g["id"]
        g_short = esc_html(g["short"])
        act_cls = "active" if filtro_val == gid else ""
        righe.append(f"      <a class='chip {act_cls}' href='{mk_url(f_v=gid)}'>{g_short}</a>")

    righe.extend([
        f"      <a class='chip live-chip {'active' if solo_live else ''}' href='{mk_url(l_v=live_toggle)}'>● Live</a>",
        f"      <a class='chip junior-chip {'active' if solo_junior else ''}' href='{mk_url(j_v=jr_toggle)}'>Junior Sassari</a>",
        "      <a class='chip' href='/calendario-junior.pdf?v=20261219c'>Apri PDF</a>",
        "    </nav>",
    ])

    if squadra_val:
        cat_label = GIRONI_MAP[filtro_val]["short"] if filtro_val in GIRONI_MAP else "Tutti i gironi"
        righe.extend([
            "    <div class='sq-banner'>",
            "      <div>",
            f"        <div class='sq-banner-title'>Squadra: {esc_html(squadra_val)} · {esc_html(cat_label)}</div>",
            f"        <div class='sq-banner-sub'>Risultati partite già effettuate: {len(finita_gare)}</div>",
            "      </div>",
            "      <div class='sq-actions'>",
            f"        <a class='sq-back' href='{mk_url(s_v='classifiche', sq_v='')}'>Torna alla classifica</a>",
            f"        <a class='sq-back' href='{mk_url(sq_v='')}'>Rimuovi squadra</a>",
            "      </div>",
            "    </div>",
        ])

    if sez_val == "classifiche":
        gironi_da_mostrare = GIRONI if filtro_val == "tutte" else [GIRONI_MAP[filtro_val]]
        for g in gironi_da_mostrare:
            gid = g["id"]
            righe.extend(
                render_classifica_html(
                    f"Classifica · {g['short']}",
                    classifiche.get(gid) or [],
                    girone_id=gid,
                    jr_flag=jr_flag,
                    live_flag=live_flag,
                )
            )
    elif not gare_all and not cache_dati.get("sincronizzazione_in_corso"):
        righe.append("    <div class='empty-box'>Nessuna partita disponibile al momento.</div>")
    elif not filtrate:
        if squadra_val:
            msg_vuoto = f"Nessuna partita già effettuata trovata per {esc_html(squadra_val)} in questa categoria."
        elif solo_live:
            msg_vuoto = "Nessuna partita live in questo momento."
        else:
            msg_vuoto = "Nessuna partita trovata con questo filtro."
        righe.append(f"    <div class='empty-box'>{msg_vuoto}</div>")
    else:
        if not squadra_val:
            righe.extend(render_sezione_html("In corso / Live", live_gare))
        if sez_val == "giocate":
            righe.extend(render_sezione_html("Partite già giocate (dalle più recenti)", finita_gare))
        elif sez_val == "da_giocare":
            righe.extend(render_sezione_html("Partite da giocare (ordine crescente di data)", prossime_gare))
        else:
            righe.extend(render_sezione_html("Partite già giocate (dalle più recenti)", finita_gare))
            if not squadra_val:
                righe.extend(render_sezione_html("Partite da giocare (ordine crescente di data)", prossime_gare))

    righe.extend([
        "    <script>",
        "      if ('serviceWorker' in navigator) {",
        "        window.addEventListener('load', () => {",
        "          navigator.serviceWorker.register('/sw.js?v=5', { updateViaCache: 'none' }).catch(() => {});",
        "        });",
        "      }",
        "      if (document.querySelector('.box')?.dataset.syncInCorso === '1') {",
        "        let ultimoGironeMostrato = Number(document.querySelector('.box')?.dataset.gironiCaricati || 0);",
        "        async function controllaCaricamentoProgressivo() {",
        "          try {",
        "            const risposta = await fetch('/api/risultati?_progress=' + Date.now(), { cache: 'no-store' });",
        "            if (risposta.ok) {",
        "              const dati = await risposta.json();",
        "              const caricati = Number(dati.gironi_caricati || 0);",
        "              const sincronizzazioneTerminata = !dati.sincronizzazione_in_corso;",
        "              if (caricati > ultimoGironeMostrato || sincronizzazioneTerminata) {",
        "                const url = new URL(window.location.href);",
        "                url.searchParams.set('_progress', Date.now().toString());",
        "                const pagina = await fetch(url.pathname + url.search + url.hash, { cache: 'no-store' });",
        "                if (pagina.ok) {",
        "                  const html = await pagina.text();",
        "                  const documento = new DOMParser().parseFromString(html, 'text/html');",
        "                  const nuovoBox = documento.querySelector('.box');",
        "                  const boxAttuale = document.querySelector('.box');",
        "                  if (nuovoBox && boxAttuale) {",
        "                    boxAttuale.innerHTML = nuovoBox.innerHTML;",
        "                    boxAttuale.dataset.gironiCaricati = nuovoBox.dataset.gironiCaricati || String(caricati);",
        "                    boxAttuale.dataset.syncInCorso = nuovoBox.dataset.syncInCorso || (sincronizzazioneTerminata ? '0' : '1');",
        "                    ultimoGironeMostrato = caricati;",
        "                  }",
        "                }",
        "                if (sincronizzazioneTerminata) return;",
        "              }",
        "            }",
        "          } catch (e) {}",
        "          setTimeout(controllaCaricamentoProgressivo, 500);",
        "        }",
        "        setTimeout(controllaCaricamentoProgressivo, 500);",
        "      }",
        "      setTimeout(function refreshAutomatico() {",
        "        const url = new URL(window.location.href);",
        "        url.searchParams.set('_auto', Date.now().toString());",
        "        window.location.replace(url.pathname + url.search + url.hash);",
        "      }, 30000);",
        "    </script>",
        "  </div>",
        "</body>",
        "</html>",
    ])
    return "\n".join(righe)


def raccogli_righe_pagina(page) -> list:
    return page.evaluate("""() => {
        const items = [];
        for (const el of document.querySelectorAll('tr, .match-row, .gara-item, mat-row, .card, div, li')) {
            const txt = el.innerText ? el.innerText.trim() : '';
            if (txt.length > 5 && txt.length < 400) {
                items.push(txt);
            }
        }
        return items;
    }""")


def raccogli_gare_match_cards(page) -> list:
    """Legge le gare dalla struttura semantica delle schede FIPAV."""
    return page.evaluate("""() => Array.from(document.querySelectorAll('.match-card')).map(card => {
        const fatti = Array.from(card.querySelectorAll('.match-facts span'))
            .map(el => (el.innerText || '').trim());
        const squadre = Array.from(card.querySelectorAll('.match-teams > .team'))
            .map(el => (el.querySelector('span')?.innerText || el.innerText || '').trim());
        const score = (card.querySelector('.match-teams > .score strong')?.innerText || '').trim();
        const parziali = (card.querySelector('.match-teams > .score .set-scores')?.innerText || '')
            .replace(/^Parziali:\\s*/i, '').trim();
        if (squadre.length !== 2 || !squadre[0] || !squadre[1]) return null;
        return { data_ora: fatti[0] || '', casa: squadre[0], ospite: squadre[1],
                 score, parziali };
    }).filter(Boolean)""")

 
def raccogli_celle_tabelle(page) -> list:
    return page.evaluate("""() => {
        const rows = [];
        for (const tr of document.querySelectorAll('table tr')) {
            const cells = Array.from(tr.querySelectorAll('th, td')).map(c => c.innerText ? c.innerText.trim() : '');
            if (cells.length >= 2) {
                rows.push(cells);
            }
        }
        return rows;
    }""")


def diagnostica_struttura_gare_pagina(page) -> dict:
    """Raccoglie struttura DOM e celle delle gare Junior/Sunshine senza alterare lo scraping."""
    return page.evaluate("""() => {
        const normalizza = el => (el.innerText || '').trim().replace(/\\s+/g, ' ');
        const intestazioni = [];
        for (const table of document.querySelectorAll('table')) {
            const headers = Array.from(table.querySelectorAll('tr:first-child th, tr:first-child td'))
                .map(c => normalizza(c));
            if (headers.length) intestazioni.push(headers);
        }
        const righe = [];
        const viste = new Set();
        for (const el of document.querySelectorAll('tr, [role="row"], .match-row, .gara-item')) {
            const testo = normalizza(el);
            if (!/JUNIOR|SUNSHINE/i.test(testo) || viste.has(testo)) continue;
            viste.add(testo);
            righe.push({
                tag: el.tagName,
                classe: typeof el.className === 'string' ? el.className : '',
                celle: Array.from(el.querySelectorAll(':scope > td, :scope > th'))
                    .map(c => normalizza(c)),
                testo: testo.slice(0, 700)
            });
            if (righe.length >= 15) break;
        }
        const target = Array.from(document.querySelectorAll('body *'))
            .map(el => ({
                el,
                testo: normalizza(el)
            }))
            .filter(x =>
                x.testo.length > 10 &&
                x.testo.length < 2500 &&
                /ASD SUNSHINE SASSARI/i.test(x.testo) &&
                /ASD JUNIOR VOLLEY/i.test(x.testo) &&
                /3\\s*[–-]\\s*1/.test(x.testo)
            )
            .sort((a, b) => a.testo.length - b.testo.length)
            .slice(0, 5)
            .map(x => ({
                tag: x.el.tagName,
                classe: typeof x.el.className === 'string' ? x.el.className : '',
                testo: x.testo.slice(0, 1200),
                html: x.el.outerHTML.slice(0, 7000),
                figli: Array.from(x.el.children).slice(0, 12).map(c => ({
                    tag: c.tagName,
                    classe: typeof c.className === 'string' ? c.className : '',
                    testo: normalizza(c).slice(0, 300)
                }))
            }));
        return { intestazioni, righe, partita_target: target };
    }""")




def diagnostica_live_dom_girone(page) -> dict:
    """Fotografa in modo compatto la struttura DOM delle gare e gli indicatori LIVE."""
    return page.evaluate("""() => {
        const norm = el => (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const selectors = [
            '.match-card', '.match-row', '.gara-item', '.game-card',
            '[class*=match]', '[class*=gara]', '[class*=game]',
            '[class*=live]', '[data-match]', '[data-gara]'
        ];
        const conteggi = {};
        for (const sel of selectors) {
            try { conteggi[sel] = document.querySelectorAll(sel).length; }
            catch (_) { conteggi[sel] = -1; }
        }
        const candidati = [];
        const visti = new Set();
        for (const el of document.querySelectorAll('body *')) {
            const testo = norm(el);
            if (!testo || testo.length > 1800 || testo.length < 8) continue;
            const classe = typeof el.className === 'string' ? el.className : '';
            const rilevante = /\\b(live|in corso|set [1-5]|gara \\d+)\\b/i.test(testo) ||
                /live|match|gara|game/i.test(classe);
            if (!rilevante) continue;
            const key = el.tagName + '|' + classe + '|' + testo;
            if (visti.has(key)) continue;
            visti.add(key);
            candidati.push({
                tag: el.tagName, classe: classe.slice(0, 180),
                testo: testo.slice(0, 650),
                html: el.outerHTML.slice(0, 2200)
            });
            if (candidati.length >= 24) break;
        }
        const schede = Array.from(document.querySelectorAll('.match-card')).map(card => {
            const facts = Array.from(card.querySelectorAll('.match-facts span')).map(norm);
            const teams = Array.from(card.querySelectorAll('.match-teams > .team')).map(norm);
            const scoreEl = card.querySelector('.match-teams > .score');
            const score = scoreEl ? norm(scoreEl) : '';
            const statusEls = Array.from(card.querySelectorAll('[class*=live], [class*=status], [class*=state], [class*=score]'));
            return {
                data: facts.join(' | '), squadre: teams, score,
                classi_stato: statusEls.map(el => ({
                    classe: typeof el.className === 'string' ? el.className : '',
                    testo: norm(el).slice(0, 180),
                    html: el.outerHTML.slice(0, 700)
                })).slice(0, 8),
                html_score: scoreEl ? scoreEl.outerHTML.slice(0, 1800) : ''
            };
        });
        const body = norm(document.body);
        return {
            url: location.href,
            titolo: document.title,
            conteggi_selettori: conteggi,
            indicatori_live: candidati,
            schede_con_punteggio_non_finale: schede.filter(s => {
                const m = s.score.match(/([0-3])\\s*[-–]\\s*([0-3])/);
                return m && Math.max(Number(m[1]), Number(m[2])) < 3;
            }).slice(0, 20),
            schede_con_indicatori_stato: schede.filter(s =>
                s.classi_stato.length || /live|in corso/i.test(s.score)
            ).slice(0, 20),
            testo_body_inizio: body.slice(0, 5000),
            testo_body_fine: body.slice(-2500)
        };
    }""")

def diagnostica_blocchi_live(testo: str, solo_serie_d: bool = False) -> dict:
    """Mostra perché i blocchi FIPAV vengono eventualmente scartati."""
    righe = [pulisci_testo(x) for x in str(testo or "").splitlines()]
    righe = [x for x in righe if x]
    categorie = [(r"SERIE\s+D", "64141")] if solo_serie_d else [
        (r"\bU\s*19\s*F?\b", "64514"), (r"\bU\s*17\s*F?\b", "64646"),
        (r"\bU\s*15\s*F?\b", "64530"), (r"\bU\s*14\s*F?\b", "64549"),
        (r"SERIE\s+D", "64141"),
        (r"2\s*D\s*F|2\s*[ªA]\s*DIVISIONE|SECONDA\s+DIVISIONE", "64617"),
        (r"3\s*[ªA]\s*DIVISIONE|TERZA\s+DIVISIONE|3DFU", "64512"),
    ]
    indici = [i for i, x in enumerate(righe) if re.match(r"^Gara\s+\d+\b", x, re.I)]
    dettagli = []
    for pos, inizio in enumerate(indici):
        fine = indici[pos + 1] if pos + 1 < len(indici) else len(righe)
        blocco = righe[inizio:fine]
        intestazione = ""
        for indice in range(inizio - 1, max(-1, inizio - 7), -1):
            if re.search(r"\bGirone\s+[A-Z0-9]+", righe[indice], re.I):
                intestazione = " ".join(righe[max(0, indice - 2):indice + 1])
                break
        gid = next((g for p, g in categorie if re.search(p, intestazione, re.I)), "")
        score_i = next((i for i, x in enumerate(blocco) if re.fullmatch(r"[0-3]\s*[–-]\s*[0-3]", x)), None)
        dash_i = next((i for i, x in enumerate(blocco) if re.fullmatch(r"[–—-]", x)), None)
        parz_i = next((i for i, x in enumerate(blocco) if x.lower().startswith("parziali:")), None)
        sep = score_i if score_i is not None else (dash_i if dash_i is not None else parz_i)
        casa = ospite = data = ""
        if sep is not None:
            candidati = []
            for x in blocco[max(1, sep - 6):sep]:
                up = x.upper()
                if any(k in up for k in ("IMPIANTO", "PALAZZETTO", "PALESTRA", "PALASPORT", "VIA ", "PIAZZA ", "VIALE ", "CORSO ")):
                    continue
                if not sembra_non_squadra(x):
                    candidati.append(pulisci_nome_squadra(x))
            casa = candidati[-1] if candidati else ""
            for x in blocco[sep + 1:]:
                if x.lower().startswith(("parziali:", "escore", "arbitri", "arbitro")):
                    continue
                if not sembra_non_squadra(x):
                    ospite = pulisci_nome_squadra(x)
                    break
        for x in righe[max(0, inizio - 4):inizio] + blocco:
            data = estrai_data_testuale(x)
            if data:
                break
        if not gid: motivo = "categoria/girone non riconosciuto"
        elif sep is None: motivo = "punteggio/separatore non trovato"
        elif not casa or not ospite: motivo = "nomi squadre non riconosciuti"
        elif not data: motivo = "data non riconosciuta"
        else: motivo = "struttura riconosciuta"
        dettagli.append({"gara": blocco[0], "intestazione": intestazione, "girone_id": gid,
                         "score": blocco[score_i] if score_i is not None else "",
                         "casa": casa, "ospite": ospite, "data": data, "esito": motivo,
                         "estratto": " | ".join(blocco[:16])[:900]})
    return {"blocchi_gara": len(indici), "dettagli": dettagli[:8]}


def analizza_pagina_live_sassari(testo: str, solo_serie_d: bool = False) -> list:
    """Legge le gare Live FIPAV del C.T. Sassari o, se richiesto, la sola Serie D regionale."""
    righe = [pulisci_testo(x) for x in str(testo or "").splitlines()]
    righe = [x for x in righe if x]
    risultati = []

    categorie = [
        (r"SERIE\s+D", "64141"),
    ] if solo_serie_d else [
        (r"\bU\s*19\s*F?\b", "64514"),
        (r"\bU\s*17\s*F?\b", "64646"),
        (r"\bU\s*15\s*F?\b", "64530"),
        (r"\bU\s*14\s*F?\b", "64549"),
        (r"SERIE\s+D", "64141"),
        (r"2\s*D\s*F|2\s*[ªA]\s*DIVISIONE|SECONDA\s+DIVISIONE", "64617"),
        (r"3\s*[ªA]\s*DIVISIONE|TERZA\s+DIVISIONE|3DFU", "64512"),
    ]

    indici_gare = [
        i for i, riga in enumerate(righe)
        if re.match(r"^Gara\s+\d+\b", riga, re.IGNORECASE)
    ]

    for posizione, inizio in enumerate(indici_gare):
        fine = indici_gare[posizione + 1] if posizione + 1 < len(indici_gare) else len(righe)
        blocco = righe[inizio:fine]
        if not re.search(r"\d+", blocco[0]):
            continue

        # FIPAV mostra l'intestazione del girone una sola volta:
        # tutte le gare successive appartengono allo stesso girone finché
        # non compare una nuova intestazione.
        intestazione = ""
        # La diagnostica ricostruisce correttamente l'intestazione usando
        # anche le righe immediatamente precedenti a "Girone X".
        # La pagina regionale separa spesso "Serie D Femminile" e "Girone C"
        # su righe diverse: leggere soltanto la riga del girone faceva scartare
        # le gare prima ancora di analizzare punteggio e squadre.
        for indice in range(inizio - 1, max(-1, inizio - 7), -1):
            if re.search(r"\bGirone\s+[A-Z0-9]+", righe[indice], re.IGNORECASE):
                intestazione = " ".join(righe[max(0, indice - 2):indice + 1])
                break

        girone_id = ""
        for pattern, gid in categorie:
            if re.search(pattern, intestazione, re.IGNORECASE):
                girone_id = gid
                break
        if not girone_id:
            continue

        # Il Live territoriale contiene più gironi della stessa categoria.
        # Per l'Under 17 Junior è valido soltanto U17F - Girone A (64646):
        # non assegnare a questo ID le gare di altri gironi U17.
        if girone_id == "64646":
            match_girone = re.search(r"\\bGirone\\s+([A-Z0-9]+)", intestazione, re.IGNORECASE)
            if not match_girone or match_girone.group(1).upper() != "A":
                continue

        indice_score = next(
            (i for i, riga in enumerate(blocco)
             if re.fullmatch(r"[0-3]\s*[–-]\s*[0-3]", riga)),
            None,
        )
        indice_trattino = next(
            (i for i, riga in enumerate(blocco)
             if re.fullmatch(r"[–—-]", riga)),
            None,
        )
        indice_parziali = next(
            (i for i, riga in enumerate(blocco)
             if riga.lower().startswith("parziali:")),
            None,
        )

        separatore = indice_score
        if separatore is None:
            separatore = indice_trattino if indice_trattino is not None else indice_parziali
        if separatore is None:
            continue

        score = ""
        set_casa = set_ospite = 0
        if indice_score is not None:
            m_score = re.search(r"([0-3])\s*[–-]\s*([0-3])", blocco[indice_score])
            if not m_score:
                continue
            set_casa, set_ospite = int(m_score.group(1)), int(m_score.group(2))
            score = f"{set_casa}-{set_ospite}"

        # Esclude esplicitamente le righe dell'impianto, che possono
        # contenere "Palazzetto" e sembrare erroneamente nomi di squadra.
        candidati = []
        for riga in blocco[max(1, separatore - 6):separatore]:
            upper = riga.upper()
            if any(k in upper for k in ("IMPIANTO", "PALAZZETTO", "PALESTRA", "PALASPORT", "VIA ", "PIAZZA ", "VIALE ", "CORSO ")):
                continue
            if not sembra_non_squadra(riga):
                candidati.append(pulisci_nome_squadra(riga))
        casa = candidati[-1] if candidati else ""

        ospite = ""
        for riga in blocco[separatore + 1:]:
            if riga.lower().startswith(("parziali:", "escore", "arbitri", "arbitro")):
                continue
            if not sembra_non_squadra(riga):
                ospite = pulisci_nome_squadra(riga)
                break
        if not casa or not ospite or casa.upper() == ospite.upper():
            continue

        # La data e l'ora sono pubblicate da FIPAV prima della riga "Gara",
        # quindi vanno cercate anche nelle righe immediatamente precedenti.
        is_junior = "JUNIOR" in " ".join(blocco).upper()
        data_str = ""
        ora_str = ""
        righe_contesto = righe[max(0, inizio - 4):inizio] + blocco
        for riga in righe_contesto:
            data_estratta = estrai_data_testuale(riga)
            if data_estratta:
                data_str = data_estratta
                ora_str = estrai_ora_testuale(riga)
                break
        if not data_str:
            continue

        # Acquisisce la riga dei parziali per intero, inclusi i punti del set in corso.
        parziali = ""
        if indice_parziali is not None:
            contenuto = blocco[indice_parziali].split(":", 1)[1].strip()
            # FIPAV può pubblicare "Parziali:" e i punteggi nella riga seguente.
            if not contenuto and indice_parziali + 1 < len(blocco):
                contenuto = blocco[indice_parziali + 1]
            coppie = re.findall(r"(\d{1,2})\s*[/–—-]\s*(\d{1,2})", contenuto)
            if coppie:
                parziali = " · ".join(f"{a}-{b}" for a, b in coppie[:5])

        finita = max(set_casa, set_ospite) >= 3
        # Il separatore "-" tra le squadre compare anche nelle gare future:
        # senza punteggio dei set né parziali, la partita non è ancora iniziata.
        in_corso = not finita and (indice_score is not None or bool(parziali))
        stato = "finita" if finita else "live" if in_corso else "prossima"
        girone = GIRONI_MAP[girone_id]

        risultati.append({
            "girone_id": girone_id,
            "campionato": girone["nome"],
            "campionato_short": girone["short"],
            "data": data_str,
            "ora": ora_str,
            "casa": casa,
            "ospite": ospite,
            "score": score,
            "parziali": parziali,
            "stato_gara": stato,
            "is_live": in_corso,
            "is_junior": is_junior,
            "is_passata_senza_referto": False,
            "timestamp": calcola_timestamp(data_str, ora_str),
            "_gruppo_live": f"{girone_id}|{intestazione}",
        })

    # Le categorie configurate in GIRONI sono già i gironi che contengono
    # squadre Junior. Non filtrare in base alla presenza della gara Junior
    # nella pagina Live: se la Junior non sta giocando, le altre gare del
    # suo girone devono comunque comparire.
    for gara in risultati:
        gara.pop("_gruppo_live", None)
    return risultati

def estrai_dati_fipav():
    global cache_dati, _ciclo_in_corso, _cicli_completati
    while True:
        # Usa un nuovo dizionario a ogni ciclo: quello pubblicato in cache_dati
        # non deve essere svuotato mentre si prepara il refresh successivo.
        nuove_classifiche = {
            g["id"]: list((cache_dati.get("classifiche") or {}).get(g["id"], []))
            for g in GIRONI
        }
        cache_dati["stato"] = "Sincronizzazione in corso..."
        cache_dati["sincronizzazione_in_corso"] = True
        cache_dati["gironi_caricati"] = 0
        with _lock:
            _ciclo_in_corso = True
        inizio_intervallo = time.perf_counter()
        nuove_gare = []
        # Le classifiche precedenti sono già state copiate nel nuovo dizionario.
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

                tempi_acquisizione = {"gironi": {}, "live_sassari": None, "live_regionale": None}
                inizio_ciclo = time.perf_counter()
                gironi_completati = 0
                for girone in GIRONI:
                    inizio_girone = time.perf_counter()
                    try:
                        page.goto(girone["url"], wait_until="domcontentloaded", timeout=35000)
                        try:
                            page.wait_for_function(
                                """() => {
                                    const body = document.body?.innerText || "";
                                    return /Gara\\s+\\d+/i.test(body)
                                        || document.querySelectorAll(".match-card").length > 0
                                        || document.querySelectorAll("table tbody tr").length > 1;
                                }""",
                                timeout=3500,
                            )
                        except Exception:
                            pass
                        righe = raccogli_righe_pagina(page)
                        # Acquisire le gare prima di eventuali clic sulla scheda Classifica:
                        # il cambio scheda sostituisce il calendario nel DOM.
                        match_cards = raccogli_gare_match_cards(page)
                        target_diag = {
                            "girone_id": girone["id"],
                            "schede_totali": len(match_cards),
                            "schede_target": [],
                        } if girone["id"] == "64617" else None

                        celle_tab = raccogli_celle_tabelle(page)
                        diagnostica_live.setdefault("gironi", {})[girone["id"]] = {
                            "nome": girone["nome"],
                            "struttura_gare": diagnostica_struttura_gare_pagina(page),
                            **({"struttura_live_dom": diagnostica_live_dom_girone(page)} if girone["id"] == "64141" else {}),
                            "righe_testuali_rilevanti": [
                                r for r in righe
                                if "JUNIOR" in r.upper() or "SUNSHINE" in r.upper()
                            ][:12],
                        }
                        classif = normalizza_righe_classifica(celle_tab)
                        if not classif:
                            classif = normalizza_righe_classifica([r.split(" | ") for r in righe])

                        if not classif:
                            for loc in [
                                page.get_by_role("tab", name=re.compile("classifica", re.I)).first,
                                page.get_by_role("link", name=re.compile("classifica", re.I)).first,
                                page.get_by_text(re.compile("classifica", re.I)).first,
                            ]:
                                try:
                                    if loc.count() > 0:
                                        loc.click(timeout=2500)
                                        page.wait_for_timeout(2000)
                                        celle_tab_2 = raccogli_celle_tabelle(page)
                                        classif = normalizza_righe_classifica(celle_tab_2)
                                        if not classif:
                                            righe_2 = raccogli_righe_pagina(page)
                                            classif = normalizza_righe_classifica([r.split(" | ") for r in righe_2])
                                        if classif:
                                            break
                                except Exception:
                                    continue

                        # Accetta la nuova classifica solo se è completa almeno quanto
                        # quella già conservata. Le risposte FIPAV parziali non devono
                        # sostituire una classifica valida con poche righe.
                        classifica_precedente = nuove_classifiche.get(girone["id"], [])
                        if classif and len(classif) >= len(classifica_precedente):
                            nuove_classifiche[girone["id"]] = classif

                        if match_cards:
                            for card in match_cards:
                                target_card = (
                                    target_diag is not None
                                    and re.search(r"ASD SUNSHINE SASSARI", f"{card.get('casa', '')} {card.get('ospite', '')}", re.I)
                                    and re.search(r"ASD JUNIOR VOLLEY", f"{card.get('casa', '')} {card.get('ospite', '')}", re.I)
                                )
                                target_entry = None
                                if target_card:
                                    target_entry = {
                                        "data_ora": card.get("data_ora", ""),
                                        "casa_raw": card.get("casa", ""),
                                        "ospite_raw": card.get("ospite", ""),
                                        "score_raw": card.get("score", ""),
                                        "parziali_raw": card.get("parziali", ""),
                                        "esito": "scheda raccolta",
                                    }
                                    target_diag["schede_target"].append(target_entry)
                                testo_card = " | ".join([
                                    card.get("data_ora", ""),
                                    card.get("casa", ""),
                                    card.get("score", ""),
                                    ("Parziali: " + card.get("parziali", "")) if card.get("parziali") else "",
                                    card.get("ospite", ""),
                                ])
                                # Le schede .match-card forniscono già campi separati:
                                # non passare dal parser del testo appiattito, che può scartare
                                # o reinterpretare una gara valida.
                                data_str = estrai_data_testuale(card.get("data_ora", "")) or "--/--/----"
                                ora_str = estrai_ora_testuale(card.get("data_ora", ""))
                                score_raw = pulisci_testo(card.get("score", ""))
                                m_score_card = re.search(r"([0-3])\s*[-–]\s*([0-3])", score_raw)
                                score_str = (
                                    f"{m_score_card.group(1)}-{m_score_card.group(2)}"
                                    if m_score_card else ""
                                )
                                parziali_str = pulisci_testo(card.get("parziali", ""))
                                casa = pulisci_nome_squadra(card["casa"])
                                ospite = pulisci_nome_squadra(card["ospite"])
                                if not casa or not ospite or casa.upper() == ospite.upper():
                                    if target_entry is not None:
                                        target_entry["esito"] = "scartata: nomi squadre non validi dopo pulizia"
                                        target_entry["casa_pulita"] = casa
                                        target_entry["ospite_pulita"] = ospite
                                    continue
                                if target_entry is not None:
                                    target_entry["casa_pulita"] = casa
                                    target_entry["ospite_pulita"] = ospite
                                m_score_finale = re.fullmatch(r"([0-3])-([0-3])", score_str) if score_str else None
                                if m_score_finale and max(int(m_score_finale.group(1)), int(m_score_finale.group(2))) >= 3:
                                    stato_gara = "finita"
                                    is_live = False
                                elif score_str or parziali_str:
                                    stato_gara = "live"
                                    is_live = True
                                else:
                                    stato_gara = "prossima"
                                    is_live = False
                                timestamp = calcola_timestamp(data_str, ora_str)
                                info = {
                                    "data": data_str,
                                    "ora": ora_str,
                                    "casa": casa,
                                    "ospite": ospite,
                                    "score": score_str,
                                    "parziali": parziali_str,
                                    "stato_gara": stato_gara,
                                    "is_live": is_live,
                                    "is_junior": "JUNIOR" in f"{casa} {ospite}".upper(),
                                    "is_passata_senza_referto": (
                                        stato_gara == "prossima"
                                        and data_str != "--/--/----"
                                        and timestamp != float("inf")
                                        and timestamp < (ora_italia().timestamp() - 86400)
                                    ),
                                    "timestamp": timestamp,
                                }
                                chiave = (
                                    girone["id"], info["casa"].upper(), info["ospite"].upper(),
                                    info["data"], info["score"],
                                )
                                if chiave in viste:
                                    if target_entry is not None:
                                        target_entry["esito"] = "non inserita: duplicato"
                                    continue
                                viste.add(chiave)
                                nuove_gare.append({
                                    "girone_id": girone["id"],
                                    "campionato": girone["nome"],
                                    "campionato_short": girone["short"],
                                    **info,
                                })
                                if target_entry is not None:
                                    target_entry["esito"] = "inserita in nuove_gare"
                                    target_entry["dati_normalizzati"] = {
                                        "data": info["data"],
                                        "ora": info["ora"],
                                        "score": info["score"],
                                        "parziali": info["parziali"],
                                    }
                        else:
                            ultima_data_girone = ""
                            ultima_ora_girone = ""
                            for riga in righe:
                                testo = " | ".join([pulisci_testo(line) for line in riga.split("\\n") if pulisci_testo(line)])
                                if not testo:
                                    continue
                                data_riga = estrai_data_testuale(testo)
                                if data_riga:
                                    ultima_data_girone = data_riga
                                ora_riga = estrai_ora_testuale(testo)
                                if ora_riga:
                                    ultima_ora_girone = ora_riga

                                info = analizza_gara(
                                    testo,
                                    data_fallback=ultima_data_girone,
                                    ora_fallback=ultima_ora_girone,
                                )
                                if not info:
                                    continue
                                chiave = (
                                    girone["id"], info["casa"].upper(), info["ospite"].upper(),
                                    info["data"], info["score"],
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
                        if girone["id"] == "64646":
                            global diagnostica_girone_u17
                            diagnostica_girone_u17 = {
                                "letto_il": ora_italia().strftime("%d/%m/%Y %H:%M:%S"),
                                "girone_richiesto": girone["id"],
                                "url_richiesto": girone["url"],
                                "url_effettivo": page.url,
                                "titolo_pagina": page.title(),
                                "percorso_parser": "match-card" if match_cards else "fallback-righe",
                                "numero_match_card": len(match_cards),
                                "match_cards": [
                                    {
                                        "data_ora": c.get("data_ora", ""),
                                        "casa": c.get("casa", ""),
                                        "ospite": c.get("ospite", ""),
                                        "score": c.get("score", ""),
                                        "parziali": c.get("parziali", ""),
                                    } for c in match_cards[:80]
                                ],
                                "righe_fallback": [str(x)[:350] for x in righe[:35]] if not match_cards else [],
                                "inizio_pagina": (page.locator("body").inner_text(timeout=5000) or "")[:1600],
                                "gare_importate": [
                                    {
                                        "data": g.get("data", ""),
                                        "ora": g.get("ora", ""),
                                        "casa": g.get("casa", ""),
                                        "ospite": g.get("ospite", ""),
                                        "score": g.get("score", ""),
                                    } for g in nuove_gare if g.get("girone_id") == "64646"
                                ],
                            }

                        # Durante il primo avvio non pubblicare cache parziali:
                        # gare e classifiche saranno rese visibili insieme al termine
                        # dell'intero ciclo di acquisizione.
                        if target_diag is not None:
                            diagnostica_scraper_target = dict(target_diag)
                        tempi_acquisizione["gironi"][girone["id"]] = round(time.perf_counter() - inizio_girone, 2)
                    except Exception as e_girone:
                        tempi_acquisizione["gironi"][girone["id"]] = round(time.perf_counter() - inizio_girone, 2)
                        if girone["id"] == "64617":
                            diagnostica_scraper_target = {
                                "girone_id": girone["id"],
                                "errore": str(e_girone),
                            }
                        print(f"[ERRORE GIRONE {girone['id']}] {e_girone}", flush=True)

                    # Pubblica progressivamente soltanto le partite del girone appena letto.
                    # Le classifiche pubbliche restano intatte fino al termine del ciclo:
                    # una risposta FIPAV incompleta non può farle sparire durante il refresh.
                    gironi_completati += 1
                    girone_id_completato = girone["id"]
                    gare_altri_gironi = [
                        gara for gara in (cache_dati.get("gare") or [])
                        if str(gara.get("girone_id") or "") != girone_id_completato
                    ]
                    gare_girone_aggiornate = [
                        gara for gara in nuove_gare
                        if str(gara.get("girone_id") or "") == girone_id_completato
                    ]
                    cache_dati = {
                        **cache_dati,
                        "gare": sorted(
                            gare_altri_gironi + gare_girone_aggiornate,
                            key=lambda gara: gara["timestamp"]
                        ),
                        "stato": "Sincronizzazione in corso...",
                        "sincronizzazione_in_corso": True,
                        "gironi_caricati": gironi_completati,
                        "gironi_totali": len(GIRONI),
                    }


                # Fonte dedicata alle partite del giorno e ai punteggi Live del C.T. Sassari.
                inizio_live_sassari = time.perf_counter()
                try:
                    page.goto(f"https://public.fipavonline.it/live?comi=19094&_={int(time.time())}",
                              wait_until="domcontentloaded", timeout=35000)
                    try:
                        page.wait_for_function(
                            """() => /Gara\\s+\\d+/i.test(document.body?.innerText || "")""",
                            timeout=6500,
                        )
                    except Exception:
                        pass
                    testo_live = page.locator("body").inner_text(timeout=10000)
                    diagnostica_live["sassari"] = {
                        "letto_il": ora_italia().strftime("%d/%m/%Y %H:%M:%S"),
                        "url": "https://public.fipavonline.it/live?comi=19094",
                        "caratteri": len(testo_live),
                        "righe": len(testo_live.splitlines()),
                        "anteprima": testo_live[:1400],
                    }
                    gare_live = analizza_pagina_live_sassari(testo_live)
                    diagnostica_live["sassari"]["gare_riconosciute"] = len(gare_live)
                    diagnostica_live["sassari"]["analisi_blocchi"] = diagnostica_blocchi_live(testo_live)
                    for gara_live in gare_live:
                        chiave_live = (
                            gara_live["girone_id"],
                            chiave_confronto_squadra(gara_live["casa"]),
                            chiave_confronto_squadra(gara_live["ospite"]),
                            gara_live["data"],
                        )
                        sostituita = False
                        for idx, gara_esistente in enumerate(nuove_gare):
                            chiave_esistente = (
                                gara_esistente["girone_id"],
                                chiave_confronto_squadra(gara_esistente["casa"]),
                                chiave_confronto_squadra(gara_esistente["ospite"]),
                                gara_esistente["data"],
                            )
                            if (
                                chiave_esistente[0] == chiave_live[0]
                                and chiave_esistente[3] == chiave_live[3]
                                and allinea_orientamento_gara(gara_live, gara_esistente)
                            ):
                                nuove_gare[idx] = gara_live
                                sostituita = True
                                break
                        if not sostituita:
                            nuove_gare.append(gara_live)
                except Exception as e_live:
                    print(f"[ERRORE LIVE SASSARI] {e_live}", flush=True)
                finally:
                    tempi_acquisizione["live_sassari"] = round(time.perf_counter() - inizio_live_sassari, 2)

                # Fonte Live regionale: la Serie D Femminile appartiene al Comitato Regionale Sardegna.
                inizio_live_regionale = time.perf_counter()
                try:
                    page.goto(f"https://public.fipavonline.it/live?comi=19000&_={int(time.time())}",
                              wait_until="domcontentloaded", timeout=35000)
                    try:
                        page.wait_for_function(
                            """() => /Gara\\s+\\d+/i.test(document.body?.innerText || "")""",
                            timeout=6500,
                        )
                    except Exception:
                        pass
                    testo_live_regionale = page.locator("body").inner_text(timeout=10000)
                    diagnostica_live["regionale"] = {
                        "letto_il": ora_italia().strftime("%d/%m/%Y %H:%M:%S"),
                        "url": "https://public.fipavonline.it/live?comi=19000",
                        "caratteri": len(testo_live_regionale),
                        "righe": len(testo_live_regionale.splitlines()),
                        "anteprima": testo_live_regionale[:1400],
                    }
                    gare_live_regionali = analizza_pagina_live_sassari(
                        testo_live_regionale, solo_serie_d=True
                    )
                    diagnostica_live["regionale"]["gare_riconosciute"] = len(gare_live_regionali)
                    diagnostica_live["regionale"]["analisi_blocchi"] = diagnostica_blocchi_live(testo_live_regionale, solo_serie_d=True)
                    for gara_live in gare_live_regionali:
                        chiave_live = (
                            gara_live["girone_id"],
                            chiave_confronto_squadra(gara_live["casa"]),
                            chiave_confronto_squadra(gara_live["ospite"]),
                            gara_live["data"],
                        )
                        sostituita = False
                        for idx, gara_esistente in enumerate(nuove_gare):
                            chiave_esistente = (
                                gara_esistente["girone_id"],
                                chiave_confronto_squadra(gara_esistente["casa"]),
                                chiave_confronto_squadra(gara_esistente["ospite"]),
                                gara_esistente["data"],
                            )
                            if (
                                chiave_esistente[0] == chiave_live[0]
                                and chiave_esistente[3] == chiave_live[3]
                                and allinea_orientamento_gara(gara_live, gara_esistente)
                            ):
                                nuove_gare[idx] = gara_live
                                sostituita = True
                                break
                        if not sostituita:
                            nuove_gare.append(gara_live)
                except Exception as e_live_regionale:
                    print(f"[ERRORE LIVE REGIONALE SERIE D] {e_live_regionale}", flush=True)
                finally:
                    tempi_acquisizione["live_regionale"] = round(time.perf_counter() - inizio_live_regionale, 2)

                tempi_acquisizione["totale_secondi"] = round(time.perf_counter() - inizio_ciclo, 2)
                diagnostica_live["tempi_acquisizione"] = tempi_acquisizione

            nuove_gare.sort(key=lambda g: g["timestamp"])
            cache_dati = {
                "ultimo_aggiornamento": ora_italia().strftime("%d/%m/%Y %H:%M:%S"),
                "gare": nuove_gare,
                "classifiche": nuove_classifiche,
                "stato": "OK",
                "sincronizzazione_in_corso": False,
                "gironi_caricati": len(GIRONI),
                "gironi_totali": len(GIRONI),
            }
        except Exception as e:
            print(f"[ERRORE] {e}", flush=True)
            cache_dati["stato"] = f"Errore: {str(e)}"
            cache_dati["sincronizzazione_in_corso"] = False
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass
            with _lock:
                _cicli_completati += 1
                _ciclo_in_corso = False

        # Se è arrivata una richiesta manuale durante il ciclo, avvia
        # subito il successivo senza alterare la cadenza automatica.
        with _lock:
            richiesta_manual = _richiesta_aggiornamento.is_set()
            if richiesta_manual:
                _richiesta_aggiornamento.clear()
        if not richiesta_manual:
            attesa = max(0, 60 - (time.perf_counter() - inizio_intervallo))
            _richiesta_aggiornamento.wait(timeout=attesa)
            # La richiesta che ha sbloccato l'attesa sarà soddisfatta
            # dal ciclo che sta per iniziare.
            with _lock:
                _richiesta_aggiornamento.clear()


_lock = threading.Lock()
_avviato = False
_ciclo_in_corso = False
_richiesta_aggiornamento = threading.Event()
_cicli_completati = 0


def garantisci_scraper():
    global _avviato
    with _lock:
        if not _avviato:
            _avviato = True
            threading.Thread(target=estrai_dati_fipav, daemon=True).start()


@app.route("/logo.jpg")
@app.route("/Logo.jpg")
def logo_jpg():
    percorso = os.path.join(BASE_DIR, LOGO_FILENAME)
    if os.path.isfile(percorso):
        return send_from_directory(BASE_DIR, LOGO_FILENAME, mimetype="image/jpeg")
    return Response(ICONA_SVG, mimetype="image/svg+xml")


@app.route("/logo.png")
def logo_png():
    percorso_jpg = os.path.join(BASE_DIR, LOGO_FILENAME)
    if os.path.isfile(percorso_jpg):
        return send_from_directory(BASE_DIR, LOGO_FILENAME, mimetype="image/jpeg")
    return Response(crea_png_fallback(192), mimetype="image/png")


@app.route("/icon.svg")
def icon_svg():
    return Response(ICONA_SVG, mimetype="image/svg+xml")


@app.route("/sw.js")
def service_worker():
    resp = Response(SW_JS, mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/manifest.json")
def manifest_json():
    manifest = {
        "name": "Risultati",
        "short_name": "Risultati",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#090b12",
        "theme_color": "#090b12",
        "icons": [
            {
                "src": "/logo.jpg?v=20261217b",
                "sizes": "128x128",
                "type": "image/jpeg",
                "purpose": "any",
            }
        ],
    }
    return jsonify(manifest)


@app.route("/")
def home():
    garantisci_scraper()
    filtro = request.args.get("filtro", "tutte")
    solo_junior = request.args.get("junior", "0") == "1"
    sezione = request.args.get("sezione", "tutte")
    solo_live = request.args.get("live", "0") == "1"
    squadra = request.args.get("squadra", "")
    return Response(
        costruisci_html(
            filtro=filtro,
            solo_junior=solo_junior,
            sezione=sezione,
            solo_live=solo_live,
            squadra=squadra,
        ),
        mimetype="text/html; charset=utf-8",
    )


def crea_pdf_calendario_junior():
    """Genera una pagina fissa per ogni mese, senza suddivisioni automatiche."""
    from collections import defaultdict
    from io import BytesIO
    from datetime import date, timedelta
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.utils import simpleSplit

    gare = [
        g for g in (cache_dati.get("gare") or [])
        if g.get("is_junior")
        or "JUNIOR VOLLEY" in str(g.get("casa", "")).upper()
        or "JUNIOR VOLLEY" in str(g.get("ospite", "")).upper()
    ]
    if not gare:
        return None

    palette = {
        "64141": ("#0284C7", "#E0F2FE"),
        "64617": ("#9333EA", "#F3E8FF"),
        "64512": ("#B45309", "#FEF3C7"),
        "64514": ("#BE185D", "#FCE7F3"),
        "64646": ("#0F766E", "#CCFBF1"),
        "64530": ("#C2410C", "#FFEDD5"),
        "64549": ("#1D4ED8", "#DBEAFE"),
    }
    giorni = ["Lunedì", "Martedì", "Mercoledì", "Giovedì",
              "Venerdì", "Sabato", "Domenica"]
    mesi = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
            "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
    gare_per_data = defaultdict(list)
    mesi_presenti = set()

    for gara in gare:
        try:
            d = datetime.strptime(gara.get("data", ""), "%d/%m/%Y").date()
        except (TypeError, ValueError):
            ts = gara.get("timestamp")
            if not ts:
                continue
            d = datetime.fromtimestamp(float(ts), TZ_ROMA).date()
        gare_per_data[d].append(gara)
        mesi_presenti.add((d.year, d.month))

    if not gare_per_data:
        return None

    buffer = BytesIO()
    larghezza, altezza = landscape(A4)
    pdf = canvas.Canvas(buffer, pagesize=(larghezza, altezza), pageCompression=1)
    pdf.setTitle("Calendario mensile Junior Volley")

    margine_x = 18
    margine_basso = 18
    larghezza_griglia = larghezza - 2 * margine_x
    col_w = larghezza_griglia / 7
    y_testa = altezza - 18

    # Turni domenicali alternati: prima domenica di turno 17 gennaio 2027,
    # poi ogni 14 giorni fino all'ultima data presente nel calendario.
    prima_domenica_turno = date(2027, 1, 17)
    ultima_data_calendario = max(gare_per_data)

    for anno, mese in sorted(mesi_presenti):
        primo = date(anno, mese, 1)
        inizio = primo - timedelta(days=primo.weekday())
        prossimo_mese = date(anno + (mese == 12), 1 if mese == 12 else mese + 1, 1)
        ultimo = prossimo_mese - timedelta(days=1)
        # La griglia mantiene l'allineamento dei giorni della settimana,
        # ma mostra soltanto le date appartenenti al mese corrente.
        settimane = ((ultimo - inizio).days + 7) // 7

        pdf.setFillColor(colors.HexColor("#172554"))
        pdf.setFont("Helvetica-Bold", 16)
        pdf.drawCentredString(larghezza / 2, y_testa - 16,
                              f"CALENDARIO JUNIOR VOLLEY · {mesi[mese-1].upper()} {anno}")
        pdf.setFillColor(colors.HexColor("#64748B"))
        pdf.setFont("Helvetica", 6.5)
        aggiornamento = str(cache_dati.get("ultimo_aggiornamento") or "non disponibile")
        pdf.drawCentredString(larghezza / 2, y_testa - 29,
                              f"Partite disputate e da disputare · aggiornamento: {aggiornamento}")

        intest_h = 17
        y_intest_top = y_testa - 37
        y_intest_bottom = y_intest_top - intest_h
        pdf.setFillColor(colors.HexColor("#334155"))
        pdf.rect(margine_x, y_intest_bottom, larghezza_griglia, intest_h, fill=1, stroke=0)
        pdf.setFillColor(colors.white)
        pdf.setFont("Helvetica-Bold", 7.5)
        for i, nome in enumerate(giorni):
            pdf.drawCentredString(margine_x + i * col_w + col_w / 2,
                                  y_intest_bottom + 5.5, nome)

        griglia_top = y_intest_bottom
        griglia_bottom = margine_basso
        riga_h = (griglia_top - griglia_bottom) / settimane

        for settimana in range(settimane):
            y_top = griglia_top - settimana * riga_h
            y_bottom = y_top - riga_h
            for colonna in range(7):
                x = margine_x + colonna * col_w
                d = inizio + timedelta(days=settimana * 7 + colonna)
                domenica_di_turno = (
                    d.month == mese
                    and d >= prima_domenica_turno
                    and d <= ultima_data_calendario
                    and (d - prima_domenica_turno).days % 14 == 0
                )
                pdf.setFillColor(
                    colors.HexColor("#FFF7ED") if domenica_di_turno else colors.white
                )
                pdf.rect(x, y_bottom, col_w, riga_h, fill=1, stroke=0)
                pdf.setStrokeColor(
                    colors.HexColor("#F59E0B") if domenica_di_turno
                    else colors.HexColor("#CBD5E1")
                )
                pdf.setLineWidth(0.8 if domenica_di_turno else 0.45)
                pdf.rect(x, y_bottom, col_w, riga_h, fill=0, stroke=1)

                # Le celle fuori dal mese restano vuote: niente date né gare
                # del mese precedente o successivo nella pagina corrente.
                if d.month != mese:
                    continue

                pdf.setFillColor(colors.HexColor("#334155"))
                pdf.setFont("Helvetica-Bold", 7.5)
                pdf.drawString(x + 4, y_top - 11, str(d.day))
                if domenica_di_turno:
                    pdf.setFillColor(colors.HexColor("#9A3412"))
                    pdf.setFont("Helvetica-Bold", 5.5)
                    pdf.drawRightString(x + col_w - 4, y_top - 11, "DI TURNO")

                eventi = sorted(
                    gare_per_data.get(d, []),
                    key=lambda g: str(g.get("ora") or "99:99")
                )
                if not eventi:
                    continue

                # Riduce gradualmente il testo per far rientrare tutte le gare
                # nella stessa casella, mantenendo sempre il mese su una pagina.
                fs = 5.2
                inner_w = col_w - 10
                available_h = riga_h - 19
                prepared = []
                while True:
                    prepared = []
                    totale_h = 0
                    for g in eventi:
                        gid = str(g.get("girone_id", ""))
                        colore_hex, sfondo_hex = palette.get(gid, ("#475569", "#F1F5F9"))
                        casa = str(g.get("casa") or "")
                        ospite = str(g.get("ospite") or "")
                        ora = str(g.get("ora") or "Orario da definire")
                        categoria = str(g.get("campionato_short") or g.get("campionato") or "")
                        intestazione = f"{ora} · {categoria}".strip(" ·")
                        # Mantiene l'ordine ufficiale: squadra di casa per prima,
                        # squadra ospite per seconda, indipendentemente da Junior.
                        riga_squadra = f"{casa} - {ospite}"
                        stato = g.get("stato_gara")
                        dettaglio = ""
                        if stato == "finita" and g.get("score"):
                            dettaglio = str(g.get("score"))
                        elif stato == "live":
                            dettaglio = "IN CORSO"

                        linee = (
                            simpleSplit(intestazione, "Helvetica-Bold", fs, inner_w - 6)
                            + simpleSplit(riga_squadra, "Helvetica-Bold", fs, inner_w - 6)
                        )
                        if dettaglio:
                            linee += simpleSplit(dettaglio, "Helvetica-Bold", fs, inner_w - 6)
                        leading = fs * 1.18
                        card_h = max(15, len(linee) * leading + 5)
                        prepared.append((colore_hex, sfondo_hex, linee, leading, card_h))
                        totale_h += card_h + 2
                    if totale_h <= available_h or fs <= 3.4:
                        break
                    fs -= 0.3

                cursor_y = y_top - 16
                for colore_hex, sfondo_hex, linee, leading, card_h in prepared:
                    card_top = cursor_y
                    card_bottom = card_top - card_h
                    pdf.setFillColor(colors.HexColor(sfondo_hex))
                    pdf.roundRect(x + 3, card_bottom, col_w - 6, card_h,
                                  2, fill=1, stroke=0)
                    pdf.setStrokeColor(colors.HexColor(colore_hex))
                    pdf.setLineWidth(0.65)
                    pdf.roundRect(x + 3, card_bottom, col_w - 6, card_h,
                                  2, fill=0, stroke=1)
                    pdf.setFillColor(colors.HexColor(colore_hex))
                    pdf.rect(x + 3, card_bottom, 2, card_h, fill=1, stroke=0)
                    text_y = card_top - 3 - fs
                    for n, linea in enumerate(linee):
                        pdf.setFillColor(colors.HexColor(colore_hex) if n == 0
                                         else colors.HexColor("#1E293B"))
                        pdf.setFont("Helvetica-Bold", fs)
                        pdf.drawString(x + 7, text_y, linea)
                        text_y -= leading
                    cursor_y = card_bottom - 2

        pdf.showPage()

    pdf.save()
    return buffer.getvalue()


@app.route("/calendario-junior.pdf")
def calendario_junior_pdf():
    garantisci_scraper()
    pdf = crea_pdf_calendario_junior()
    if not pdf:
        return Response(
            "Il calendario non è ancora disponibile: attendi il completamento della sincronizzazione e riprova.",
            status=503, mimetype="text/plain; charset=utf-8"
        )
    return Response(
        pdf, mimetype="application/pdf",
        headers={
            "Content-Disposition": "inline; filename=calendario-junior-mensile.pdf",
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }
    )


@app.route("/aggiorna")
def aggiorna_subito():
    """Richiede un ciclo FIPAV e attende proprio il ciclo attivato dal pulsante."""
    global _cicli_completati
    garantisci_scraper()

    # Se una sincronizzazione è già in corso, quella non soddisfa la
    # richiesta manuale: attendiamo anche il ciclo successivo.
    with _lock:
        cicli_target = _cicli_completati + (2 if _ciclo_in_corso else 1)
        _richiesta_aggiornamento.set()

    scadenza = time.monotonic() + 150
    while time.monotonic() < scadenza:
        with _lock:
            completato = _cicli_completati >= cicli_target
        if completato and cache_dati.get("ultimo_aggiornamento"):
            destinazione = request.args.get("return", "/")
            if not destinazione.startswith("/") or destinazione.startswith("//"):
                destinazione = "/"
            return redirect(destinazione)
        time.sleep(0.25)

    return Response(
        "Aggiornamento non completato entro il tempo previsto. Riprova tra poco.",
        status=504, mimetype="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.route("/api/risultati")
def api_risultati():
    garantisci_scraper()
    return jsonify(cache_dati)


def pagina_diagnostica_tempi():
    """Pagina breve con i tempi di acquisizione FIPAV, senza il JSON completo."""
    html = """<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tempi acquisizione FIPAV</title>
<style>
body{font-family:Arial,sans-serif;background:#090b12;color:#f8fafc;margin:0;padding:20px}
main{max-width:620px;margin:auto}h2{font-size:21px;margin:4px 0 8px}
p{color:#94a3b8;font-size:14px}table{width:100%;border-collapse:collapse;margin-top:18px}
td{padding:12px 9px;border-bottom:1px solid #263244}
td:last-child{text-align:right;font-weight:bold;font-variant-numeric:tabular-nums}
#stato{margin-top:16px;color:#94a3b8;font-size:13px}
</style>
</head>
<body><main>
<h2>Tempi acquisizione FIPAV</h2>
<p>Valori dell’ultimo ciclo completo. La pagina si aggiorna automaticamente.</p>
<table id="tabella"><tbody><tr><td>In attesa della prima rilevazione…</td></tr></tbody></table>
<div id="stato"></div>
</main>
<script>
const nomi={"64141":"Serie D","64617":"Seconda Divisione","64512":"Terza Divisione","64514":"Under 19","64646":"Under 17","64530":"Under 15","64549":"Under 14"};
async function aggiorna(){
 try{
  const r=await fetch("/api/diagnostica-live?_"+Date.now(),{cache:"no-store"});
  const d=await r.json();const t=d.tempi_acquisizione;
  if(!t){document.getElementById("stato").textContent="Rilevazione non ancora disponibile: attendi un ciclo completo.";return;}
  const righe=[];
  for(const id of ["64141","64617","64512","64514","64646","64530","64549"])
   if(t.gironi&&t.gironi[id]!==undefined)righe.push([nomi[id],t.gironi[id]]);
  if(t.live_sassari!==null&&t.live_sassari!==undefined)righe.push(["Live Sassari",t.live_sassari]);
  if(t.live_regionale!==null&&t.live_regionale!==undefined)righe.push(["Live Regionale",t.live_regionale]);
  if(t.totale_secondi!==undefined)righe.push(["TOTALE CICLO",t.totale_secondi]);
  document.querySelector("#tabella tbody").innerHTML=righe.map(x=>"<tr><td>"+x[0]+"</td><td>"+Number(x[1]).toFixed(2)+" s</td></tr>").join("")||"<tr><td>Rilevazione in corso…</td></tr>";
  document.getElementById("stato").textContent="Ultimo controllo: "+new Date().toLocaleTimeString("it-IT");
 }catch(e){document.getElementById("stato").textContent="Dati temporaneamente non disponibili.";}
}
aggiorna();setInterval(aggiorna,10000);
</script>
</body></html>"""
    return Response(html, mimetype="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"})


@app.route("/diagnostica-tempi")
def pagina_tempi_acquisizione():
    garantisci_scraper()
    return pagina_diagnostica_tempi()


@app.route("/api/diagnostica-live")
def api_diagnostica_live():
    garantisci_scraper()
    return jsonify(diagnostica_live)


@app.route("/api/diagnostica-u17")
def api_diagnostica_u17():
    garantisci_scraper()
    return jsonify(diagnostica_girone_u17)

@app.route("/api/diagnostica-gare-estranee-u17")
def api_diagnostica_gare_estranee_u17():
    """Cerca in tutta la cache le due gare U17 segnalate come estranee."""
    garantisci_scraper()
    gare = cache_dati.get("gare") or []
    coppie = [
        ("ORION", "SORSO"),
        ("TORRES", "CENTRO STORICO CASTELSARDO"),
    ]
    parole = ("ORION", "SORSO", "TORRES", "CENTRO STORICO CASTELSARDO")

    def testo_gara(g):
        return " ".join(str(g.get(k) or "") for k in ("casa", "ospite")).upper()

    risultati = []
    candidate = []
    conteggi = {}
    for g in gare:
        testo = testo_gara(g)
        if any(parola in testo for parola in parole):
            candidate.append({
                "girone_id": str(g.get("girone_id") or ""),
                "campionato": g.get("campionato", ""),
                "campionato_short": g.get("campionato_short", ""),
                "data": g.get("data", ""),
                "ora": g.get("ora", ""),
                "casa": g.get("casa", ""),
                "ospite": g.get("ospite", ""),
                "score": g.get("score", ""),
                "stato_gara": g.get("stato_gara", ""),
            })
            gid = str(g.get("girone_id") or "senza_girone")
            conteggi[gid] = conteggi.get(gid, 0) + 1
        for prima, seconda in coppie:
            if prima in testo and seconda in testo:
                risultati.append({
                    "coppia": prima + " - " + seconda,
                    "girone_id": str(g.get("girone_id") or ""),
                    "campionato": g.get("campionato", ""),
                    "campionato_short": g.get("campionato_short", ""),
                    "data": g.get("data", ""),
                    "ora": g.get("ora", ""),
                    "casa": g.get("casa", ""),
                    "ospite": g.get("ospite", ""),
                    "score": g.get("score", ""),
                    "stato_gara": g.get("stato_gara", ""),
                })
    return jsonify({
        "letto_il": ora_italia().strftime("%d/%m/%Y %H:%M:%S"),
        "ultimo_aggiornamento_cache": cache_dati.get("ultimo_aggiornamento"),
        "stato_scraper": cache_dati.get("stato", ""),
        "totale_gare_cache": len(gare),
        "gare_esatte_trovate": risultati,
        "candidate_con_squadre_segnalate": candidate,
        "conteggi_candidate_per_girone": conteggi,
        "nota": "La ricerca riguarda tutta la cache, non soltanto il girone U17 64646."
    })


@app.route("/api/diagnostica-seried")
def api_diagnostica_serie_d():
    """Restituisce solo i dati essenziali della diagnostica LIVE del Girone C."""
    garantisci_scraper()
    dati = diagnostica_live.get("gironi", {}).get("64141", {})
    dom = dati.get("struttura_live_dom", {})
    regionale = diagnostica_live.get("regionale", {})
    gare_serie_d = [
        {
            "data": g.get("data", ""),
            "ora": g.get("ora", ""),
            "casa": g.get("casa", ""),
            "ospite": g.get("ospite", ""),
            "score": g.get("score", ""),
            "parziali": g.get("parziali", ""),
            "stato_gara": g.get("stato_gara", ""),
            "is_live": g.get("is_live", False),
        }
        for g in cache_dati.get("gare", [])
        if str(g.get("girone_id", "")) in ("64141", "64124", "64139")
    ]
    return jsonify({
        "girone": dati.get("nome", "Serie D Femminile"),
        "fonte_live_regionale": {
            "letto_il": regionale.get("letto_il", ""),
            "url": regionale.get("url", ""),
            "caratteri": regionale.get("caratteri", 0),
            "righe": regionale.get("righe", 0),
            "anteprima": regionale.get("anteprima", "")[:2400],
            "gare_riconosciute": regionale.get("gare_riconosciute", 0),
            "analisi_blocchi": regionale.get("analisi_blocchi", [])[:8],
        },
        "gare_serie_d_in_cache": gare_serie_d,
        "ultimo_aggiornamento": cache_dati.get("ultimo_aggiornamento"),
        "stato_scraper": cache_dati.get("stato", ""),
        "url_fipav": dom.get("url", ""),
        "titolo_pagina": dom.get("titolo", ""),
        "conteggi_selettori": dom.get("conteggi_selettori", {}),
        "indicatori_live": [
            {"classe": x.get("classe", ""), "testo": x.get("testo", "")}
            for x in dom.get("indicatori_live", [])[:12]
        ],
        "schede_con_punteggio_non_finale": dom.get("schede_con_punteggio_non_finale", [])[:20],
        "schede_con_indicatori_stato": dom.get("schede_con_indicatori_stato", [])[:20],
        "testo_pagina": (dom.get("testo_body_inizio", "") or "")[:1800],
    })


@app.route("/api/diagnostica-sunshine-junior")
def api_diagnostica_sunshine_junior():
    """Cerca le due squadre nei dati estratti e nella diagnostica DOM, senza imporre il punteggio."""
    garantisci_scraper()
    partite_cache = []
    for gara in cache_dati.get("gare", []):
        casa = gara.get("casa", "")
        ospite = gara.get("ospite", "")
        contiene_sunshine = squadra_corrisponde(casa, "ASD SUNSHINE SASSARI") or squadra_corrisponde(ospite, "ASD SUNSHINE SASSARI")
        contiene_junior = squadra_corrisponde(casa, "ASD JUNIOR VOLLEY") or squadra_corrisponde(ospite, "ASD JUNIOR VOLLEY")
        if contiene_sunshine and contiene_junior:
            partite_cache.append(dict(gara))

    partite_dom = []
    for girone_id, dati in diagnostica_live.get("gironi", {}).items():
        struttura = dati.get("struttura_gare", {})
        for partita in struttura.get("partita_target", []):
            testo = str(partita.get("testo", ""))
            if (
                re.search(r"ASD SUNSHINE SASSARI", testo, re.I)
                and re.search(r"ASD JUNIOR VOLLEY", testo, re.I)
            ):
                partite_dom.append({
                    "girone_id": girone_id,
                    "girone": dati.get("nome", ""),
                    "tag": partita.get("tag", ""),
                    "classe": partita.get("classe", ""),
                    "testo": testo,
                    "html": partita.get("html", ""),
                    "figli": partita.get("figli", []),
                })

    return jsonify({
        "stato_scraper": cache_dati.get("stato", ""),
        "ultimo_aggiornamento": cache_dati.get("ultimo_aggiornamento"),
        "diagnostica_acquisizione_scraper": diagnostica_scraper_target,
        "partite_trovate": len(partite_cache),
        "partite_cache": partite_cache,
        "partite_dom_trovate": len(partite_dom),
        "partite_dom": partite_dom,
        "messaggio": (
            "Partita individuata nei dati dell'app."
            if partite_cache else
            "Le due squadre non risultano ancora insieme nei dati estratti; controllare stato e ultimo aggiornamento."
        )
    })


@app.route("/api/diagnostica-pdf-sunshine-junior")
def api_diagnostica_pdf_sunshine_junior():
    """Mostra i dati esatti che il generatore PDF usa per Sunshine-Junior."""
    garantisci_scraper()
    partite = []
    for gara in cache_dati.get("gare", []):
        casa = str(gara.get("casa") or "")
        ospite = str(gara.get("ospite") or "")
        contiene_sunshine = squadra_corrisponde(casa, "ASD SUNSHINE SASSARI") or squadra_corrisponde(ospite, "ASD SUNSHINE SASSARI")
        contiene_junior = squadra_corrisponde(casa, "ASD JUNIOR VOLLEY") or squadra_corrisponde(ospite, "ASD JUNIOR VOLLEY")
        if contiene_sunshine and contiene_junior:
            partite.append({
                "data": gara.get("data", ""),
                "ora": gara.get("ora", ""),
                "girone_id": gara.get("girone_id", ""),
                "casa_cache": casa,
                "ospite_cache": ospite,
                "riga_esatta_pdf": f"{casa} - {ospite}",
                "score": gara.get("score", ""),
                "stato_gara": gara.get("stato_gara", ""),
            })
    return jsonify({
        "stato": cache_dati.get("stato", ""),
        "ultimo_aggiornamento": cache_dati.get("ultimo_aggiornamento"),
        "partite_sunshine_junior": partite,
    })


if __name__ == "__main__":
    garantisci_scraper()
    porta = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=porta, debug=False)