"""
Radar Elecciones · bot
- Lee los resultados oficiales y los guarda en datos.json (la página los lee de ahí).
- Avisa por Telegram cuando las mesas escrutadas pasan el 30%, 50% y 80%.
- Trae videos (YouTube) y notas oficiales (RSS) para "Lo que se dice".
Solo usa librerías que ya vienen con Python (no hay que instalar nada).
"""
import json, os, re, sys, urllib.request, urllib.parse, xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ------------------------------------------------------------------
# CONFIGURACIÓN (lo que cambia en cada elección)
# ------------------------------------------------------------------
PAIS = "España"
TOTAL_BANCAS = 350
AVISOS = [30, 50, 80]                     # % de mesas escrutadas
PAGINA = "https://viveclickcaba-sketch.github.io/ELECCIONES/"
MAX_PARTIDOS = 7                          # el resto va a "Otros"

# Resultados oficiales: web del Ministerio del Interior (resultados.29neleccionesgenerales.es)
BASE = "https://resultados.29neleccionesgenerales.es/backend-difu"
AMBITO_ESPANA = "00000000000000000000000b"   # España (total)
ELECCION = 2                                 # 2 = Congreso
ORDEN = 1
MOMENTO_NOCHE = 1                            # 1 = escrutinio
FUENTE_RESULTADOS = f"{BASE}/scope/data/getScopeData/{AMBITO_ESPANA}/{ORDEN}/{ELECCION}/{MOMENTO_NOCHE}/0"
FUENTE_PARTIDOS = f"{BASE}/nomenclator/getPartidosColorAgrup"

# Canales oficiales de YouTube (channel_id) y fuentes RSS de notas oficiales.
CANALES_YOUTUBE = {
    "La Moncloa": "UCzJtDQ9b_Uq1tA5W_tMiMUQ",
    "Ministerio del Interior": "UCBnSjxsoq23KHxv6df0e-hg",
}
FUENTES_NOTAS = {
    "La Moncloa": "https://www.lamoncloa.gob.es/Paginas/rss.aspx?tipo=42",
    "La Moncloa · Ministerios": "https://www.lamoncloa.gob.es/Paginas/rss.aspx?tipo=2",
}
PALABRAS_NOTAS = ["elecci", "escrutinio", "votaci", "29n", "29-n", "jornada electoral", "participaci"]

# ------------------------------------------------------------------
TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
AQUI = os.path.dirname(os.path.abspath(__file__))
DATOS = os.path.join(AQUI, "datos.json")
ESTADO = os.path.join(AQUI, "estado.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*",
      "Referer": "https://resultados.29neleccionesgenerales.es/"}


def leer(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def cargar(path, defecto):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def guardar(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def telegram(texto):
    if not TOKEN or not CHAT:
        print("Falta TELEGRAM_TOKEN o TELEGRAM_CHAT_ID")
        return False
    data = urllib.parse.urlencode({
        "chat_id": CHAT, "text": texto, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data=data, timeout=20)
        return True
    except Exception as e:
        print("Error al mandar a Telegram:", e)
        return False


def esc_html(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def coma(x, dec=1):
    return f"{x:.{dec}f}".replace(".", ",")


# ------------------------------------------------------------------
# RESULTADOS
# ------------------------------------------------------------------
def pro(v):
    """Los números oficiales vienen como {"pro": provisional, "def": definitivo}."""
    if isinstance(v, dict):
        return v.get("pro") or 0
    return v or 0


def nombres_partidos():
    """Devuelve {codigo: (siglas, color)} de la convocatoria actual del Congreso."""
    data = json.loads(leer(FUENTE_PARTIDOS))
    elec = next(e for e in data["elecciones"] if e["eleccion"] == ELECCION)
    convs = elec["convocatoria"]
    actual = max(convs.keys(), key=lambda k: (k[-2:], k[:2]))   # "11-26" es más nueva que "07-23"
    return {c: (p.get("siglas") or p.get("nombre"), p.get("color")) for c, p in convs[actual]["partidos"].items()}


def leer_resultados():
    """Devuelve {"escrutado", "participacion", "partidos": [{"n","c","p","b"}]} o None."""
    raw = json.loads(leer(FUENTE_RESULTADOS))
    esc = raw["scope"]["escrutinio"]
    escrutado = float(pro(esc.get("porcMesasEscrutadas")))
    if escrutado <= 0:
        return {"escrutado": 0}
    nombres = nombres_partidos()
    partidos = []
    for p in esc.get("partidos") or []:
        porc, bancas = float(pro(p.get("porcentaje"))), int(pro(p.get("cargos")))
        if porc <= 0 and bancas <= 0:
            continue
        sig, color = nombres.get(str(p.get("codigo")), (f"Partido {p.get('codigo')}", None))
        partidos.append({"n": sig, "c": color, "p": round(porc, 2), "b": bancas})
    return {"escrutado": round(escrutado, 2),
            "participacion": round(float(pro(esc.get("participacion"))), 2),
            "partidos": partidos}


def ordenar_partidos(partidos):
    partidos = sorted(partidos, key=lambda p: (p.get("b", 0), p.get("p", 0)), reverse=True)
    top, resto = partidos[:MAX_PARTIDOS], partidos[MAX_PARTIDOS:]
    if resto:
        top.append({"n": "Otros", "c": "#888888",
                    "p": round(sum(p.get("p", 0) for p in resto), 2),
                    "b": sum(p.get("b", 0) for p in resto)})
    return top


def mensaje_aviso(nivel, r):
    lineas = [f"🗳️ <b>{PAIS}: {nivel}% de mesas escrutadas</b>",
              f"(van {coma(r['escrutado'])}% · participación {coma(r.get('participacion', 0))}%)", ""]
    for p in r["partidos"]:
        lineas.append(f"<b>{esc_html(p['n'])}</b>  {coma(p['p'])}% · {p['b']} bancas")
    lineas += ["", f"Mayoría absoluta: {TOTAL_BANCAS // 2 + 1} bancas", f"👉 {PAGINA}"]
    return "\n".join(lineas)


# ------------------------------------------------------------------
# LO QUE SE DICE
# ------------------------------------------------------------------
ATOM = "{http://www.w3.org/2005/Atom}"
YT = "{http://www.youtube.com/xml/schemas/2015}"


def traer_videos():
    out = []
    for canal, cid in CANALES_YOUTUBE.items():
        try:
            root = ET.fromstring(leer(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
            for e in root.findall(f"{ATOM}entry")[:5]:
                out.append({"id": e.findtext(f"{YT}videoId"), "titulo": e.findtext(f"{ATOM}title"),
                            "canal": canal, "fecha": e.findtext(f"{ATOM}published")})
        except Exception as ex:
            print("Video", canal, ex)
    out.sort(key=lambda v: v.get("fecha") or "", reverse=True)
    return out[:6]


def traer_notas():
    out = []
    for fuente, url in FUENTES_NOTAS.items():
        try:
            root = ET.fromstring(leer(url))
            for it in root.iter("item"):
                titulo = (it.findtext("title") or "").strip()
                if not any(k in titulo.lower() for k in PALABRAS_NOTAS):
                    continue
                fecha = it.findtext("pubDate") or ""
                try:
                    fecha = datetime.strptime(fecha[:25].strip(), "%a, %d %b %Y %H:%M:%S").replace(tzinfo=timezone.utc).isoformat()
                except Exception:
                    pass
                out.append({"titulo": titulo, "url": (it.findtext("link") or "").strip(), "fuente": fuente, "fecha": fecha})
        except Exception as ex:
            print("Notas", fuente, ex)
    out.sort(key=lambda n: n.get("fecha") or "", reverse=True)
    return out[:6]


# ------------------------------------------------------------------
# RESPALDO: CARGA POR TELEGRAM
# Si la compu no está prendida, se le manda al bot un mensaje así:
#   52,3 · PP 33,4 135 · PSOE 29,1 110 · VOX 15,2 55 · part 66,1
# (% de mesas escrutadas, después cada partido con % y bancas; "part" es opcional)
# ------------------------------------------------------------------
NUM = r"(\d+(?:[.,]\d+)?)"
AYUDA = ("Para cargar resultados a mano mandame un mensaje así:\n\n"
         "<code>52,3 · PP 33,4 135 · PSOE 29,1 110 · VOX 15,2 55 · part 66,1</code>\n\n"
         "Primero el % de mesas escrutadas, después cada partido con su % y sus bancas. "
         "\"part\" (participación) es opcional. Puede ir todo en una línea o un partido por renglón.")


def num(x):
    return float(x.replace(",", "."))


def interpretar_manual(texto):
    t = re.sub(r"[·;\n]", " | ", texto)
    m = re.match(r"\s*" + NUM + r"\s*%?", t)
    if not m:
        return None
    resto = t[m.end():]
    part = None
    mp = re.search(r"part\w*\.?\s*:?\s*" + NUM, resto, re.I)
    if mp:
        part = num(mp.group(1))
        resto = resto[:mp.start()] + " | " + resto[mp.end():]
    partidos = []
    for mm in re.finditer(r"([A-Za-zÁÉÍÓÚÜÑáéíóúüñ][^\d|]*?)\s+" + NUM + r"\s*%?\s+(\d+)", resto):
        partidos.append({"n": mm.group(1).strip(" :-"), "c": None, "p": num(mm.group(2)), "b": int(mm.group(3))})
    if not partidos:
        return None
    r = {"escrutado": num(m.group(1)), "partidos": partidos}
    if part is not None:
        r["participacion"] = part
    return r


def leer_telegram(estado):
    """Devuelve el último mensaje con resultados que mandaste al bot (o None)."""
    if not TOKEN or not CHAT:
        return None
    url = f"https://api.telegram.org/bot{TOKEN}/getUpdates?timeout=0&offset={estado.get('tg_offset', 0)}"
    try:
        data = json.loads(leer(url))
    except Exception as e:
        print("No pude leer Telegram:", e)
        return None
    ultimo = None
    for u in data.get("result", []):
        estado["tg_offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != CHAT:
            continue
        texto = (msg.get("text") or "").strip()
        if not texto:
            continue
        r = interpretar_manual(texto)
        if r:
            ultimo = r
        else:
            telegram("🤔 No entendí ese mensaje.\n\n" + AYUDA)
    return ultimo


# ------------------------------------------------------------------
def main():
    if "prueba" in sys.argv:
        try:
            r = leer_resultados()
            n = len(nombres_partidos())
            fuente = f"✅ Acceso a los datos oficiales: OK ({n} candidaturas, {coma(r['escrutado'])}% escrutado)"
        except Exception as e:
            fuente = f"⚠️ No pude leer los datos oficiales: {e}"
        ok = telegram(f"✅ <b>Radar Elecciones conectado</b>\n{fuente}\nTe voy a avisar al "
                      f"{', '.join(str(a) + '%' for a in AVISOS)} de mesas escrutadas.\n👉 {PAGINA}")
        print(fuente)
        print("Mensaje de prueba enviado" if ok else "No se pudo enviar")
        return

    datos = cargar(DATOS, {})
    estado = cargar(ESTADO, {"avisados": []})
    cambio = False

    # 1) Resultados oficiales (desde GitHub suelen estar bloqueados; los lee la compu)
    try:
        r = leer_resultados()
    except Exception as e:
        print("No se pudieron leer los resultados oficiales:", e)
        r = None
    if r and r.get("escrutado", 0) > 0:
        r["partidos"] = ordenar_partidos(r["partidos"])
        datos.update({"total": TOTAL_BANCAS, "escrutado": r["escrutado"],
                      "participacion": r.get("participacion", 0), "partidos": r["partidos"]})
        cambio = True
        nuevos = [a for a in AVISOS if r["escrutado"] >= a and a not in estado["avisados"]]
        if nuevos and telegram(mensaje_aviso(max(nuevos), r)):
            estado["avisados"] += nuevos

    # 2) Respaldo: lo que mandaste por Telegram
    m = leer_telegram(estado)
    if m:
        datos.update({"total": TOTAL_BANCAS, "escrutado": m["escrutado"], "partidos": m["partidos"]})
        if "participacion" in m:
            datos["participacion"] = m["participacion"]
        cambio = True
        telegram(f"✅ Página actualizada: {coma(m['escrutado'])}% escrutado, {len(m['partidos'])} partidos.\n👉 {PAGINA}")

    if cambio:
        datos["actualizado"] = datetime.now(timezone.utc).isoformat()
        datos["videos"] = traer_videos() or datos.get("videos", [])
        datos["notas"] = traer_notas() or datos.get("notas", [])
        guardar(DATOS, datos)
    else:
        print("Sin novedades.")
    guardar(ESTADO, estado)


if __name__ == "__main__":
    main()
