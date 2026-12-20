import html
import re
import time
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = "https://emisoras.ec"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": f"{BASE_URL}/",
    "Accept": "*/*",
}

PROVINCIAS_OBJETIVO = ["Tungurahua", "Guayas", "Pichincha"]

CLAVES_PROVINCIA = {
    "Tungurahua": ("tungurahua", "ambato", "baños", "banos", "pelileo", "píllaro", "pillaro", "quero", "cevallos", "mocha", "patate", "tisaleo", "unamuncho"),
    "Guayas": ("guayas", "guayaquil", "milagro", "daule", "durán", "duran", "samborondón", "samborondon", "playas", "balzar", "el empalme", "naranjal", "naranjito", "yaguachi"),
    "Pichincha": ("pichincha", "quito", "cayambe", "sangolquí", "sangolqui", "rumiñahui", "ruminahui", "mejía", "mejia", "machachi", "pedro moncayo", "tabacundo", "puerto quito", "san miguel de los bancos"),
}

JSON_STREAM_KEY_REGEX = re.compile(
    r'"(?:streamUrl|stream_url|audioUrl|audio_url|stream)"\s*:\s*"(https?://[^"]+)"',
    re.IGNORECASE
)

# Se añadió laradio, envivo y senal para capturar enlaces como cap.asambleanacional.gob.ec/laradio
FALLBACK_STREAM_REGEX = re.compile(
    r'https?://[^\s"\'<>\\]+?(?:'
    r':\d{2,5}(?:/[^\s"\'<>\\]*)?|'
    r'/\d{4,5}(?:/[^\s"\'<>\\]*)?|'
    r'\.(?:mp3|aac|m3u8|pls|ogg|opus)(?:\?[^\s"\'<>\\]*)?|'
    r'/[^\s"\'<>\\]*(?:stream|live|laradio|radio|listen|proxy|icecast|shoutcast|envivo|senal)[^\s"\'<>\\]*|'
    r'(?:zeno\.fm|zenolive\.com|surfernetwork\.com|radio\.cedia\.org\.ec|usuarios\.space|listen\.mixlr\.com|mixlr\.com|laut\.fm|radioking\.com|caster\.fm|mcvhost\.com|radiostreaming\.pro)/[^\s"\'<>\\]+'
    r')',
    re.IGNORECASE
)

EXCLUDED_DOMAINS = (
    "emisoras.ec", "google", "facebook", "twitter", "instagram", "youtube",
    "apple.com", "play.google", "w3.org", "schema.org", ".js", ".css",
    ".png", ".jpg", ".svg", ".webp"
)

PARAMS_TEMPORALES = {"zt", "token", "jwt", "expires", "exp", "sig", "hdnea"}

session = requests.Session()
session.headers.update(HEADERS)
adapter = HTTPAdapter(pool_connections=25, pool_maxsize=25)
session.mount("https://", adapter)
session.mount("http://", adapter)


def limpiar_url_temporal(url):
    """Elimina tokens JWT/temporales (?zt=...) preservando el ';' de Shoutcast."""
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url
        qs = parse_qs(parsed.query, keep_blank_values=True)
        qs_limpio = {k: v for k, v in qs.items() if k.lower() not in PARAMS_TEMPORALES}
        nueva_query = urlencode(qs_limpio, doseq=True)
        return urlunparse(parsed._replace(query=nueva_query))
    except Exception:
        return url


def obtener_todas_las_emisoras_sitemap():
    """Obtiene todas las URLs de emisoras desde sitemap-stations-1.xml."""
    urls_emisoras = []
    vistos = set()
    for idx in range(1, 5):
        try:
            resp = session.get(f"{BASE_URL}/sitemap-stations-{idx}.xml", timeout=15)
            if resp.status_code != 200:
                break
            locs = re.findall(r'<loc>(https?://emisoras\.ec/[^<]+)</loc>', resp.text)
            for loc in locs:
                clean = loc.rstrip("/")
                if clean not in vistos:
                    vistos.add(clean)
                    urls_emisoras.append(clean)
        except Exception:
            break
    return urls_emisoras


def detectar_provincia(soup):
    """Identifica si la emisora pertenece a Tungurahua, Guayas o Pichincha."""
    zona_ubicacion = []
    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        if any(p in href for p in ["/tungurahua", "/guayas", "/pichincha"]):
            zona_ubicacion.append(href)

    h1 = soup.find("h1")
    if h1 and h1.parent:
        zona_ubicacion.append(h1.parent.get_text(" ", strip=True).lower())

    meta_desc = soup.find("meta", attrs={"name": "description"})
    if meta_desc and meta_desc.get("content"):
        zona_ubicacion.append(meta_desc["content"].lower())

    texto_eval = " ".join(zona_ubicacion)

    for prov, claves in CLAVES_PROVINCIA.items():
        if any(re.search(rf'\b{re.escape(c)}\b', texto_eval) for c in claves):
            return prov
    return None


def verificar_stream(url):
    """
    Comprueba que la señal realmente devuelva audio o playlist HLS válida.
    Reintenta sin Referer si el servidor (ej. globalhost1/Shoutcast) lo rechaza.
    """
    url_limpia = limpiar_url_temporal(url)
    intentos_headers = [
        HEADERS,
        {"User-Agent": USER_AGENT, "Accept": "*/*"},
    ]
    for hdrs in intentos_headers:
        try:
            with requests.get(url_limpia, headers=hdrs, stream=True, timeout=10, allow_redirects=True, verify=False) as r:
                if r.status_code not in (200, 206):
                    continue

                content_type = r.headers.get("Content-Type", "").lower()
                if any(bad in content_type for bad in ["text/html", "application/json", "application/xml"]):
                    continue

                es_hls = ".m3u8" in url_limpia.lower() or ".m3u8" in r.url.lower() or "mpegurl" in content_type

                chunk = b""
                for parte in r.iter_content(chunk_size=512):
                    if parte:
                        chunk += parte
                    if len(chunk) >= 512:
                        break

                if not chunk:
                    continue

                if es_hls:
                    inicio_txt = chunk.decode("utf-8", errors="ignore").lstrip()
                    if "#EXTM3U" not in inicio_txt:
                        continue
                else:
                    if len(chunk) < 128:
                        continue
                    inicio_lower = chunk[:100].lstrip().lower()
                    if inicio_lower.startswith((b"<!doctype", b"<html", b"<head", b"{")):
                        continue

                return url_limpia

        except requests.exceptions.ConnectionError as e:
            if "icy 200 ok" in str(e).lower():
                return url_limpia
        except Exception:
            continue
    return None

STREAMS_POPULARES_BLOQUEADOS = {
    "laotrafm.makrodigital.com": ("otra",),
    "streamingecuador.net:8035": ("nueva única", "nueva unica"),
    "urbanafm.makrodigital.com": ("urbana",),
}


def extraer_streams_emisora(titulo, soup, raw_html):
    """Extrae el stream propio de la emisora evitando enlaces globales del pie de página."""
    titulo_lower = titulo.lower()
    candidatos = []

    # 1. Etiquetas HTML directas del reproductor
    for el in soup.find_all(attrs={"data-stream": True}):
        candidatos.append(el["data-stream"])
    for el in soup.find_all(attrs={"data-url": True}):
        candidatos.append(el["data-url"])
    for tag in soup.find_all(["audio", "source"]):
        if tag.get("src"):
            candidatos.append(tag["src"])

    # 2. Desescapar JSON de Next.js (\" -> " y \/ -> /)
    texto_limpio = (
        html.unescape(raw_html)
        .replace('\\"', '"')
        .replace(r"\/", "/")
        .replace("\\u002F", "/")
    )

    for marcador in ['"popularStations"', '"similarStations"', '"relatedStations"', '"topStations"']:
        idx = texto_limpio.find(marcador)
        if idx != -1:
            texto_limpio = texto_limpio[:idx]

    # 3. Prioridad estricta: si hay claves JSON de stream, tomar solo esas
    json_matches = JSON_STREAM_KEY_REGEX.findall(texto_limpio)
    if json_matches:
        candidatos.extend(json_matches)
    else:
        candidatos.extend(FALLBACK_STREAM_REGEX.findall(texto_limpio))

    vistos = set()
    urls_limpias = []

    for c in candidatos:
        # Cambio clave: sin ';' en rstrip para no romper streams Shoutcast (/;)
        c_clean = limpiar_url_temporal(c.strip().rstrip(".,)"))
        if not c_clean.startswith("http") or c_clean in vistos:
            continue
        if any(ex in c_clean.lower() for ex in EXCLUDED_DOMAINS):
            continue

        es_popular_ajena = False
        for dominio, palabras_validas in STREAMS_POPULARES_BLOQUEADOS.items():
            if dominio in c_clean.lower() and not any(p in titulo_lower for p in palabras_validas):
                es_popular_ajena = True
                break
        if es_popular_ajena:
            continue

        vistos.add(c_clean)
        urls_limpias.append(c_clean)

    return urls_limpias


def procesar_emisora(url_pagina):
    try:
        r = session.get(url_pagina, timeout=10)
        if r.status_code != 200:
            return None

        soup = BeautifulSoup(r.text, "html.parser")

        provincia = detectar_provincia(soup)
        if not provincia:
            return None

        slug = url_pagina.rstrip("/").split("/")[-1]
        h1 = soup.find("h1")
        titulo = h1.get_text(strip=True) if h1 else slug.replace("-", " ").title()

        og_img = soup.find("meta", property="og:image")
        logo = og_img["content"] if og_img and og_img.get("content") else ""

        # Caso especial Alfa Radio: sub-playlist directa compatible con Tubplayer
        if "alfa" in titulo.lower() and "radio" in titulo.lower():
            stream_alfa = "https://d2i2w89786qpc0.cloudfront.net/0/index.m3u8"
            if verificar_stream(stream_alfa):
                return {
                    "titulo": titulo,
                    "logo": logo,
                    "stream": stream_alfa,
                    "provincia": provincia
                }

        urls_limpias = extraer_streams_emisora(titulo, soup, r.text)
        # Probar solo el primer enlace propio para no caer en radios vecinas si falla
        for stream_url in urls_limpias[:2]:
            url_activa = verificar_stream(stream_url)
            if url_activa:
                return {
                    "titulo": titulo,
                    "logo": logo,
                    "stream": url_activa,
                    "provincia": provincia
                }
        print(f"   [DESCARTADA - SIN SEÑAL] [{provincia}] {titulo}")
    except Exception:
        pass
    return None


def main():
    inicio = time.time()
    print("1. Descargando catálogo completo desde sitemap-stations-1.xml...")
    todas_urls = obtener_todas_las_emisoras_sitemap()
    print(f"   Se encontraron {len(todas_urls)} emisoras en Ecuador. Filtrando Tungurahua, Guayas y Pichincha...")

    resultados = []
    streams_vistos = {}

    with ThreadPoolExecutor(max_workers=20) as executor:
        futuros = {executor.submit(procesar_emisora, url): url for url in todas_urls}
        for futuro in as_completed(futuros):
            data = futuro.result()
            if data:
                url_stream = data["stream"]
                if url_stream in streams_vistos:
                    data["duplicado_de"] = streams_vistos[url_stream]
                    print(f"   [POSIBLE DUPLICADO] [{data['provincia']}] {data['titulo']} == {data['duplicado_de']} -> {url_stream}")
                else:
                    streams_vistos[url_stream] = f"{data['titulo']} ({data['provincia']})"
                    print(f"   [OK] [{data['provincia']}] {data['titulo']} -> {url_stream}")
                resultados.append(data)

    resultados.sort(key=lambda x: (
        PROVINCIAS_OBJETIVO.index(x["provincia"]),
        x["titulo"].lower()
    ))

    archivo_salida = "radios_ecuador.m3u"
    total_duplicados = 0
    with open(archivo_salida, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for item in resultados:
            if item.get("duplicado_de"):
                total_duplicados += 1
                f.write(f'# POSIBLE DUPLICADO (misma URL que: {item["duplicado_de"]})\n')
            f.write(f'#EXTINF:-1 tvg-logo="{item["logo"]}" group-title="{item["provincia"]}" radio="true",{item["titulo"]}\n')
            f.write(f'#EXTVLCOPT:http-user-agent={USER_AGENT}\n')
            f.write(f'#EXTVLCOPT:http-referrer={BASE_URL}/\n')
            f.write(f'{item["stream"]}\n')

    duracion = round(time.time() - inicio, 2)
    print(f"\n¡Listo! {len(resultados)} radios activas guardadas ({total_duplicados} marcadas como posibles duplicados) en '{archivo_salida}' en {duracion}s.")


if __name__ == "__main__":
    main()