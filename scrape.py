"""Lee las páginas oficiales de promos (Copec, Shell, Aramco), las convierte a JSON
con Claude y escribe promos.json, que la app AutoDocs descarga sola."""
import json, os, re, sys, time, datetime, subprocess, urllib.request, urllib.error, urllib.parse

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

ENDPOINTS = [API, "https://models.inference.ai.azure.com/chat/completions"]   # el 2.º es el endpoint clásico, de respaldo

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None

def _post(url, payload, token, hops=5):
    """POST que sigue redirecciones reenviando cuerpo y clave. Nunca lanza: devuelve (estado, url_final, cuerpo, cadena)."""
    opener = urllib.request.build_opener(_NoRedirect)
    chain = [url]
    for _ in range(hops):
        req = urllib.request.Request(url, data=payload.encode("utf-8"), method="POST", headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json"})
        try:
            r = opener.open(req, timeout=120)
            return r.status, url, r.read().decode("utf-8", "replace"), chain + ["headers:" + str({k: v for k, v in r.headers.items() if k.lower() in ("server", "via", "content-type", "x-github-request-id", "x-ratelimit-remaining", "retry-after")})]
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                url = urllib.parse.urljoin(url, e.headers["Location"])
                chain.append("%s %s" % (e.code, url))
                continue
            return e.code, url, body, chain + ["headers:" + str(dict(e.headers.items()))[:300]]
        except Exception as e:
            return 0, url, "%s: %s" % (type(e).__name__, e), chain
    return 0, url, "demasiadas redirecciones", chain

def _curl(url, payload, token):
    r = subprocess.run(
        ["curl", "-sS", "-L", "--post301", "--post302", "--post303", "--max-time", "120", "-w", "\nHTTP:%{http_code} URL:%{url_effective}",
         url, "-H", "Accept: application/vnd.github+json", "-H", "Authorization: Bearer " + token,
         "-H", "X-GitHub-Api-Version: 2022-11-28", "-H", "Content-Type: application/json", "--data-binary", "@-"],
        input=payload, capture_output=True, text=True)
    out = r.stdout
    body, _, tail = out.rpartition("\nHTTP:")
    return tail.strip(), body if body else (r.stderr.strip() or out)

def ask(prompt):
    """Consulta a GitHub Models. Si todo falla, el error trae el detalle de cada intento."""
    payload = json.dumps({"model": MODEL, "temperature": 0, "messages": [{"role": "user", "content": prompt}]})
    token = os.environ["GITHUB_TOKEN"]
    diag = []
    for url in ENDPOINTS:
        for attempt in range(2):
            status, final, body, chain = _post(url, payload, token)
            try:
                return json.loads(body)["choices"][0]["message"]["content"] or ""
            except Exception:
                diag.append("urllib %s | HTTP %s | %s | %r" % (" > ".join(chain), status, final, body[:150]))
                if status == 429 and attempt == 0:
                    time.sleep(30); continue
                break
        tail, body = _curl(url, payload, token)
        try:
            return json.loads(body)["choices"][0]["message"]["content"] or ""
        except Exception:
            diag.append("curl %s | %s | %r" % (url, tail, body[:150]))
    raise RuntimeError("Respuesta inesperada de GitHub Models || " + " || ".join(diag))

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
    json.dump({"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
               "meta": meta, "promos": promos}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
