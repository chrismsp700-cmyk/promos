"""Lee las páginas oficiales de promos (Copec, Shell, Aramco), las convierte a JSON
con Claude y escribe promos.json, que la app AutoDocs descarga sola."""
import json, os, re, sys, time, datetime, urllib.request

SOURCES = {
    "Copec": "https://ww2.copec.cl/personas/promociones",
    "Shell": "https://goplus.shell.cl/beneficios/",
    "Aramco": "https://www.aramcoestaciones.cl/alianzas-y-beneficios",
}
MODEL = "openai/gpt-4.1-mini"   # gratis vía GitHub Models (sin clave: usa el GITHUB_TOKEN del workflow)
API = "https://models.github.ai/inference/chat/completions"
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

def ask(prompt):
    req = urllib.request.Request(API, data=json.dumps(
        {"model": MODEL, "temperature": 0, "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Content-Type": "application/json",
                 "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["choices"][0]["message"]["content"]

def extract(st, text, today):
    items = []
    for c in chunks(text):
        raw = ask(PROMPT.format(today=today, st=st, text=c))
        i, j = raw.find("["), raw.rfind("]")
        if i >= 0 <= j:
            items += json.loads(raw[i:j + 1])
        time.sleep(5)            # respeta el límite de consultas por minuto
    seen, uniq = set(), []
    for p in items:
        k = json.dumps([p.get("pm"), p.get("d"), p.get("days")], sort_keys=True) if isinstance(p, dict) else None
        if k and k not in seen:
            seen.add(k); uniq.append(p)
    return uniq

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
            meta[st] = {"ok": False, "error": str(e)[:120], "kept_previous": len(old)}
            print(f"{st}: FALLÓ ({e}); se conservan {len(old)} anteriores", file=sys.stderr)
    json.dump({"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
               "meta": meta, "promos": promos}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
