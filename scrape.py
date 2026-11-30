"""Lee las páginas oficiales de promos (Copec, Shell, Aramco), las convierte a JSON
con Claude y escribe promos.json, que la app AutoDocs descarga sola."""
import json, os, re, sys, time, datetime, subprocess, urllib.request, urllib.error, urllib.parse

SOURCES = {
    "Copec": "https://ww2.copec.cl/personas/promociones",
    "Shell": "https://goplus.shell.cl/beneficios/",
    "Aramco": "https://www.aramcoestaciones.cl/alianzas-y-beneficios",
}
API = "https://api.groq.com/openai/v1/chat/completions"
MODELS_API = "https://api.groq.com/openai/v1/models"
PREFER = ["gpt-oss-120b", "llama-3.3-70b", "llama-4-maverick", "llama-4-scout", "gpt-oss-20b", "llama-3.1-8b", "llama"]   # orden de preferencia
SKIP = ("whisper", "tts", "guard", "orpheus", "playai", "embed", "safeguard", "allam", "compound")
_models_cache = []
CHUNK = 12000                    # el plan gratis limita el tamaño de cada consulta; se parte el texto
OUT = "promos.json"

PROMPT = """Hoy es {today}. Del texto de la página de promociones de {st} (Chile), extrae los descuentos
en combustible ligados a un medio de pago, tarjeta, banco, billetera o app, que se repitan por día de la semana
o valgan todos los días. Ignora sorteos, puntos, tiendas, códigos de un solo uso y promos ya vencidas.
Responde SOLO un arreglo JSON, sin texto extra. Cada elemento:
{{"pm": "medio de pago o entidad, corto", "d": "oferta corta, ej: $100/L, tope $5.000", "days": [0-6, donde 0=domingo], "valid_to": "YYYY-MM-DD o null"}}
Si no hay ninguna, responde []. No inventes nada que no esté en el texto.

TEXTO:
{text}"""

def normalize(items, station, today):
    """Valida lo que devolvió el modelo. Solo deja promos bien formadas y vigentes."""
    out = []
    for p in items if isinstance(items, list) else []:
        if not isinstance(p, dict):
            continue
        pm, d = str(p.get("pm") or "").strip()[:40], str(p.get("d") or "").strip()[:60]
        days = sorted({int(x) for x in (p.get("days") or []) if str(x).lstrip("-").isdigit() and 0 <= int(x) <= 6})
        vt = p.get("valid_to")
        if vt:
            try:
                datetime.date.fromisoformat(str(vt))
            except ValueError:
                vt = None
            else:
                if str(vt) < today:
                    continue
        if pm and d and days:
            out.append({"st": station, "pm": pm, "d": d, "days": days, "valid_to": vt or None})
    return out[:60]

def page_text(url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(locale="es-CL")
        pg.goto(url, wait_until="networkidle", timeout=60000)
        t = pg.inner_text("body")
        b.close()
    return re.sub(r"\n{3,}", "\n\n", t).strip()[:40000]

def chunks(text, n=CHUNK, maxn=4):
    out, cur = [], ""
    for para in text.split("\n\n"):
        if cur and len(cur) + len(para) > n:
            out.append(cur); cur = ""
        cur += para[:n] + "\n\n"
    if cur.strip():
        out.append(cur)
    return out[:maxn]

def pick_models(key):
    """Pregunta a Groq qué modelos de chat hay hoy y los ordena por preferencia (los nombres cambian con el tiempo)."""
    if _models_cache:
        return _models_cache
    forced = (os.environ.get("GROQ_MODEL") or "").strip()
    req = urllib.request.Request(MODELS_API, headers={"Authorization": "Bearer " + key, "User-Agent": "promos-bot/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        ids = [m["id"] for m in json.loads(r.read().decode("utf-8")).get("data", []) if m.get("id")]
    print("Modelos disponibles en Groq:", ids)
    ids = [i for i in ids if not any(x in i.lower() for x in SKIP)]
    def rank(i):
        for n, p in enumerate(PREFER):
            if p in i.lower():
                return n
        return len(PREFER)
    ordered = ([forced] if forced else []) + sorted(ids, key=lambda i: (rank(i), i))
    _models_cache.extend(ordered[:3])
    return _models_cache

def ask(prompt):
    """Consulta a Groq (API compatible con OpenAI). Si falla, el error trae estado y respuesta para diagnosticar."""
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Falta el secreto GROQ_API_KEY (Settings > Secrets and variables > Actions)")
    try:
        models = pick_models(key)
    except Exception as e:
        raise RuntimeError("No pude listar los modelos de Groq: %s: %s" % (type(e).__name__, e))
    if not models:
        raise RuntimeError("Groq no devolvió ningún modelo de chat para esta clave")
    diag = []
    for model in models:
        payload = json.dumps({"model": model, "temperature": 0, "messages": [{"role": "user", "content": prompt}]})
        for attempt in range(3):
            req = urllib.request.Request(API, data=payload.encode("utf-8"), method="POST", headers={
                "Authorization": "Bearer " + key, "Content-Type": "application/json",
                "Accept": "application/json", "User-Agent": "promos-bot/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                diag.append("%s HTTP %s %r" % (model, e.code, body[:150]))
                if e.code == 429 and attempt < 2:
                    wait = e.headers.get("retry-after")
                    time.sleep(min(int(wait) if wait and wait.isdigit() else 20, 60)); continue
                break
            except Exception as e:
                diag.append("%s %s: %s" % (model, type(e).__name__, e))
                break
    raise RuntimeError("Groq falló || " + " || ".join(diag))

def extract(st, text, today):
    items = []
    for c in chunks(text):
        raw = ask(PROMPT.format(today=today, st=st, text=c))
        print("  respuesta del modelo:", repr(raw[:200]))
        m = re.search(r"\[.*\]", raw, re.S)
        if m:
            try:
                items += json.loads(m.group(0))
            except ValueError as e:
                print("  no pude leer el JSON:", e)
        time.sleep(5)            # respeta el límite de consultas por minuto
    seen, uniq = set(), []
    for p in items:
        k = json.dumps([p.get("pm"), p.get("d"), p.get("days")], sort_keys=True) if isinstance(p, dict) else None
        if k and k not in seen:
            seen.add(k); uniq.append(p)
    return uniq

def load_manual(today):
    """Promos de manual.json (no dependen de la IA). Devuelve (promos, cadenas_con_lista_oficial).
    Si un elemento trae "replace": true, se descarta lo automático de esa cadena."""
    try:
        items = json.load(open("manual.json", encoding="utf-8"))
        items = items.get("promos", []) if isinstance(items, dict) else items
    except Exception:
        return [], set()
    out, rep = [], set()
    for p in items if isinstance(items, list) else []:
        if isinstance(p, dict) and p.get("st"):
            st = str(p["st"])[:30]
            if p.get("replace"):
                rep.add(st.lower())
            out += normalize([p], st, today)
    return out, rep

def main():
    today = datetime.date.today().isoformat()
    try:
        prev = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        prev = {"promos": [], "meta": {}}
    promos, meta = [], {}
    for st, url in SOURCES.items():
        try:
            text = page_text(url)
            print("%s: texto de la página: %d caracteres. Inicio: %r" % (st, len(text), text[:150]))
            got = normalize(extract(st, text, today), st, today)
            print(f"{st}: {len(text)} caracteres de texto, {len(got)} promos")
            if not got:
                raise RuntimeError("0 promos")
            promos += got
            meta[st] = {"ok": True, "n": len(got)}
        except Exception as e:
            # si falla una fuente, conserva lo último bueno de esa cadena (sin vencidas)
            old = normalize([p for p in prev.get("promos", []) if p.get("st") == st], st, today)
            promos += old
            meta[st] = {"ok": False, "error": (type(e).__name__ + ": " + str(e))[:900], "kept_previous": len(old)}
            print(f"{st}: FALLÓ ({e}); se conservan {len(old)} anteriores", file=sys.stderr)
    man, rep = load_manual(today)
    key = lambda p: (p["st"].lower(), p["pm"].lower(), tuple(p["days"]))
    mk = {key(p) for p in man}
    promos = [p for p in promos if p["st"].lower() not in rep and key(p) not in mk] + man   # lo manual manda sobre lo automático
    if man:
        meta["Manual"] = {"ok": True, "n": len(man)}
    json.dump({"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
               "meta": meta, "promos": promos}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
