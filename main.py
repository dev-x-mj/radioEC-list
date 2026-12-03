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

PROVINCIAS_RUTAS = {
    "Tungurahua": ["/tungurahua", "/ambato", "/banos", "/pelileo", "/quero"],
    "Guayas": ["/guayas", "/guayaquil", "/milagro", "/daule"],
    "Pichincha": ["/pichincha", "/quito", "/cayambe", "/sangolqui"],
}

RUTAS_IGNORADAS = {
    "/", "/emisoras-de-radio", "/podcasts", "/las-mas-sonadas", "/canciones",
    "/favoritos", "/contacto", "/widgets", "/privacidad", "/terminos",
    "/quienes-somos", "/agregar-emisora",
    "/azuay", "/pichincha", "/guayas", "/loja", "/chimborazo", "/manabi",
    "/tungurahua", "/imbabura", "/canar", "/el-oro", "/los-rios",
    "/santo-domingo-de-los-tsachilas", "/esmeraldas", "/carchi", "/pastaza",
    "/cotopaxi", "/zamora-chinchipe", "/bolivar", "/morona-santiago",
    "/santa-elena", "/sucumbios", "/napo", "/orellana", "/galapagos",
    "/ambato", "/banos", "/pelileo", "/quero", "/unamuncho", "/quito",
    "/guayaquil", "/cuenca", "/gualaceo", "/riobamba", "/latacunga",
    "/machala", "/ibarra", "/otavalo", "/manta", "/portoviejo", "/tulcan",
    "/guaranda", "/azogues", "/quevedo", "/babahoyo", "/santo-domingo",
    "/puyo", "/macas", "/nueva-loja", "/milagro", "/daule", "/salinas",
    "/la-libertad", "/cayambe", "/sangolqui", "/rumiahui", "/chone",
    "/jipijapa", "/pasaje", "/santa-rosa", "/huaquillas", "/catamayo",
    "/zamora", "/tena", "/coca", "/puerto-ayora", "/san-cristobal"
}

# Expresión regular exacta de main_2.py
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
    "apple.com", "play.google", "w3.org", "schema.org", ".js", ".css", ".png", ".jpg", ".svg", ".webp"
)


def obtener_enlaces_emisoras():
    """Recorre todas las páginas (?page=1, 2, 3...) de Tungurahua, Guayas y Pichincha."""
    mapa_emisoras = {}

    for provincia, rutas in PROVINCIAS_RUTAS.items():
        for ruta in rutas:
            for page in range(1, 15):
                url = f"{BASE_URL}{ruta}" if page == 1 else f"{BASE_URL}{ruta}?page={page}"
                try:
                    resp = requests.get(url, headers=HEADERS, timeout=15)
                    if resp.status_code != 200:
                        break

                    soup = BeautifulSoup(resp.text, "html.parser")
                    nuevas_en_pagina = 0

                    for a in soup.find_all("a", href=True):
                        href = a["href"].split("#")[0].split("?")[0].rstrip("/")
                        if href.startswith("/") and len(href.strip("/").split("/")) == 1:
                            if href.lower() not in RUTAS_IGNORADAS:
                                full_url = BASE_URL + href
                                if full_url not in mapa_emisoras:
                                    mapa_emisoras[full_url] = provincia
                                    nuevas_en_pagina += 1

                    if nuevas_en_pagina == 0:
                        break

                    time.sleep(0.15)
                except Exception as e:
                    print(f"[AVISO] No se pudo leer el índice {url}: {e}")
                    break

    return mapa_emisoras


def verificar_stream(url):
    """Verificación exacta de main_2.py: valida SSL y flujo real de audio/playlist."""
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


def procesar_emisora(url_pagina, provincia):
    try:
        r = requests.get(url_pagina, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return None

        soup = BeautifulSoup(r.text, "html.parser")

        h1 = soup.find("h1")
        titulo = h1.get_text(strip=True) if h1 else url_pagina.split("/")[-1].replace("-", " ").title()

        og_img = soup.find("meta", property="og:image")
        logo = og_img["content"] if og_img and og_img.get("content") else ""

        # Buscar en r.text manteniendo estrictamente el orden original de main_2.py
        candidatos = STREAM_REGEX.findall(r.text)

        vistos = set()
        urls_limpias = []
        for c in candidatos:
            c_clean = c.rstrip(".,;)")
            if c_clean not in vistos and not any(ex in c_clean.lower() for ex in EXCLUDED_DOMAINS):
                vistos.add(c_clean)
                urls_limpias.append(c_clean)

        for stream_url in urls_limpias:
            url_activa = verificar_stream(stream_url)
            if url_activa:
                return {
                    "titulo": titulo,
                    "logo": logo,
                    "stream": url_activa,
                    "provincia": provincia
                }
    except Exception:
        pass
    return None


def main():
    inicio = time.time()
    print("1. Recolectando enlaces de Tungurahua, Guayas y Pichincha...")
    mapa_emisoras = obtener_enlaces_emisoras()
    print(f"   Se encontraron {len(mapa_emisoras)} páginas únicas para analizar.")

    print("2. Extrayendo y verificando streams en paralelo...")
    resultados = []
    streams_vistos = {}

    with ThreadPoolExecutor(max_workers=10) as executor:
        futuros = {
            executor.submit(procesar_emisora, url, provincia): url
            for url, provincia in mapa_emisoras.items()
        }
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

    orden_provincias = list(PROVINCIAS_RUTAS.keys())
    resultados.sort(key=lambda x: (
        orden_provincias.index(x["provincia"]) if x["provincia"] in orden_provincias else 999,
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