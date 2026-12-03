import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://emisoras.ec"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Excepciones manuales (emisoras con HLS complejo o que solo tienen botón externo)
STREAMS_MANUALES = {
    "alfa radio": "https://d2i2w89786qpc0.cloudfront.net/0/index.m3u8",
    # "galaxia": "https://URL_DIRECTA_SI_LA_AGREGAS",
}

REGIONES_RUTAS = {
    "Tungurahua": ["/ambato"],
    "Pichincha": ["/quito"],
    "Guayas": ["/guayaquil"],
    "Azuay": ["/cuenca", "/gualaceo"],
    "Chimborazo": ["/riobamba"],
    "Cotopaxi y El Oro": ["/latacunga", "/machala"],
    "Imbabura": ["/ibarra", "/otavalo"],
    "Loja": ["/loja"],
    "Manabí": ["/manta", "/portoviejo"],
    "Carchi": ["/tulcan"],
    "Esmeraldas y Galápagos": ["/esmeraldas"],
    "Bolívar y Cañar": ["/guaranda", "/azogues"],
    "Los Ríos": ["/quevedo", "/babahoyo"],
    "Otras provincias": ["/santo-domingo", "/puyo", "/macas", "/nueva-loja", "/santa-elena"],
    "Nacionales / Destacadas": ["/"],
}

RUTAS_IGNORADAS = {
    "/", "/podcasts", "/canciones", "/favoritos", "/contacto", "/widgets",
    "/privacidad", "/terminos", "/quienes-somos", "/agregar-emisora",
    "/ambato", "/quito", "/guayaquil", "/cuenca", "/gualaceo", "/riobamba",
    "/latacunga", "/machala", "/ibarra", "/otavalo", "/loja", "/manta",
    "/portoviejo", "/tulcan", "/esmeraldas", "/guaranda", "/azogues",
    "/quevedo", "/babahoyo", "/santo-domingo", "/puyo", "/macas",
    "/nueva-loja", "/santa-elena", "/milagro"
}

STREAM_REGEX = re.compile(
    r'https?://[^\s"\'<>\\]+?(?:'
    r':\d{4,5}(?:/[^\s"\'<>\\]*)?|'
    r'\.(?:mp3|aac|m3u8|pls|ogg)(?:\?[^\s"\'<>\\]*)?|'
    r'/(?:stream|live|radio|listen)[^\s"\'<>\\]*|'
    r'zeno\.fm/[^\s"\'<>\\]+'
    r')',
    re.IGNORECASE
)

EXCLUDED_DOMAINS = (
    "google", "facebook", "twitter", "instagram", "youtube",
    "apple.com", "play.google", "w3.org", "schema.org", ".js", ".css",
    ".png", ".jpg", ".svg", ".webp"
)


def obtener_enlaces_por_region():
    mapa_emisoras = {}
    for region, rutas in REGIONES_RUTAS.items():
        for ruta in rutas:
            url = f"{BASE_URL}{ruta}"
            try:
                resp = requests.get(url, headers=HEADERS, timeout=15)
                if resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup.find_all(["footer", "nav"]):
                    tag.decompose()

                for a in soup.find_all("a", href=True):
                    href = a["href"].split("#")[0].split("?")[0].rstrip("/")
                    if href.startswith("/") and len(href.strip("/").split("/")) == 1:
                        if href.lower() not in RUTAS_IGNORADAS:
                            full_url = BASE_URL + href
                            if full_url not in mapa_emisoras:
                                mapa_emisoras[full_url] = region
            except Exception as e:
                print(f"[AVISO] No se pudo leer {url}: {e}")
    return mapa_emisoras


def verificar_stream(url):
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=6, allow_redirects=True) as r:
            if r.status_code in (200, 206):
                content_type = r.headers.get("Content-Type", "").lower()
                if any(t in content_type for t in ["audio", "mpegurl", "octet-stream", "ogg", "aac", "mp3"]):
                    chunk = next(r.iter_content(chunk_size=64), None)
                    if chunk:
                        return r.url
    except Exception:
        pass
    return None


def extraer_candidatos_ordenados(soup, raw_html):
    candidatos = []

    for el in soup.find_all(attrs={"data-stream": True}):
        candidatos.append(el["data-stream"])
    for el in soup.find_all(attrs={"data-url": True}):
        candidatos.append(el["data-url"])
    for tag in soup.find_all(["audio", "source"]):
        if tag.get("src"):
            candidatos.append(tag["src"])

    candidatos.extend(STREAM_REGEX.findall(raw_html))

    vistos = set()
    urls_limpias = []
    for c in candidatos:
        c_clean = c.strip().rstrip(".,;)")
        if c_clean.startswith("http") and c_clean not in vistos:
            if not any(ex in c_clean.lower() for ex in EXCLUDED_DOMAINS):
                vistos.add(c_clean)
                urls_limpias.append(c_clean)

    urls_limpias.sort(key=lambda u: "master.m3u8" in u.lower())
    return urls_limpias


def procesar_emisora(url_pagina, region):
    try:
        r = requests.get(url_pagina, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return None

        soup = BeautifulSoup(r.text, "html.parser")

        h1 = soup.find("h1")
        titulo = h1.get_text(strip=True) if h1 else url_pagina.split("/")[-1].replace("-", " ").title()
        titulo_lower = titulo.lower()

        og_img = soup.find("meta", property="og:image")
        logo = og_img["content"] if og_img and og_img.get("content") else ""

        # 1. Revisar si está en excepciones manuales
        for clave, url_manual in STREAMS_MANUALES.items():
            if clave in titulo_lower:
                if verificar_stream(url_manual):
                    return {
                        "titulo": titulo,
                        "logo": logo,
                        "stream": url_manual,
                        "region": region
                    }

        # 2. Ignorar emisoras que solo redirigen a su web externa ("Escuchar aquí")
        texto_pagina = soup.get_text(" ", strip=True).lower()
        if any(frase in texto_pagina for frase in ["escuchar aquí", "visitar web", "sitio web oficial"]):
            return None

        # 3. Extraer y validar stream propio
        urls_limpias = extraer_candidatos_ordenados(soup, r.text)
        for stream_url in urls_limpias:
            url_activa = verificar_stream(stream_url)
            if url_activa:
                return {
                    "titulo": titulo,
                    "logo": logo,
                    "stream": url_activa,
                    "region": region
                }
    except Exception:
        pass
    return None


def main():
    inicio = time.time()
    print("1. Recolectando enlaces de emisoras por región...")
    mapa_emisoras = obtener_enlaces_por_region()
    print(f"   Se encontraron {len(mapa_emisoras)} emisoras únicas distribuidas en regiones.")

    print("2. Extrayendo y verificando streams en paralelo...")
    resultados = []
    streams_usados = set()

    with ThreadPoolExecutor(max_workers=12) as executor:
        futuros = {
            executor.submit(procesar_emisora, url, region): url
            for url, region in mapa_emisoras.items()
        }
        for futuro in as_completed(futuros):
            data = futuro.result()
            if data:
                # Evitar que un mismo stream de respaldo se asigne a múltiples radios
                if data["stream"] in streams_usados:
                    print(f"   [OMITIDA - STREAM DUPLICADO] {data['titulo']}")
                    continue
                streams_usados.add(data["stream"])
                resultados.append(data)
                print(f"   [OK] [{data['region']}] {data['titulo']} -> {data['stream']}")

    orden_regiones = list(REGIONES_RUTAS.keys())
    resultados.sort(key=lambda x: (
        orden_regiones.index(x["region"]) if x["region"] in orden_regiones else 999,
        x["titulo"].lower()
    ))

    archivo_salida = "radios_ecuador.m3u"
    with open(archivo_salida, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for item in resultados:
            f.write(f'#EXTINF:-1 tvg-logo="{item["logo"]}" group-title="{item["region"]}" radio="true",{item["titulo"]}\n')
            f.write(f'#EXTVLCOPT:http-user-agent={USER_AGENT}\n')
            f.write(f'#EXTVLCOPT:http-referrer={BASE_URL}/\n')
            f.write(f'{item["stream"]}\n')

    duracion = round(time.time() - inicio, 2)
    print(f"\n¡Listo! {len(resultados)} radios activas guardadas por región en '{archivo_salida}' en {duracion}s.")


if __name__ == "__main__":
    main()