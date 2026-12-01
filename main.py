import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://emisoras.ec"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Expresión regular mejorada para streams de audio (Shoutcast, Icecast, Zeno, HLS)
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

def obtener_enlaces_emisoras(rutas_objetivo):
    enlaces = set()
    for ruta in rutas_objetivo:
        url = f"{BASE_URL}{ruta}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"].split("#")[0].split("?")[0]
                # Filtrar rutas individuales de emisoras
                if href.startswith("/") and len(href.strip("/").split("/")) == 1:
                    if href not in ["/", "/podcasts", "/canciones", "/favoritos", "/contacto", "/widgets", "/privacidad", "/terminos"]:
                        enlaces.add(BASE_URL + href)
        except Exception as e:
            print(f"[AVISO] No se pudo leer el índice {url}: {e}")
    return sorted(enlaces)

def verificar_stream(url):
    """Comprueba rápidamente si el enlace responde y entrega datos de audio/playlist."""
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=6, allow_redirects=True) as r:
            if r.status_code in (200, 206):
                content_type = r.headers.get("Content-Type", "").lower()
                # Validar que sea audio, m3u8 o stream binario genérico (Icecast suele devolver audio/mpeg o application/octet-stream)
                if any(t in content_type for t in ["audio", "mpegurl", "octet-stream", "ogg", "aac", "mp3"]):
                    # Intentar leer 64 bytes para confirmar flujo activo
                    chunk = next(r.iter_content(chunk_size=64), None)
                    if chunk:
                        return r.url # Devuelve la URL final tras posibles redirecciones
    except Exception:
        pass
    return None

def procesar_emisora(url_pagina):
    try:
        r = requests.get(url_pagina, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return None
        
        soup = BeautifulSoup(r.text, "html.parser")
        
        # Extraer nombre limpio
        h1 = soup.find("h1")
        titulo = h1.get_text(strip=True) if h1 else url_pagina.split("/")[-1].replace("-", " ").title()
        
        # Extraer logo
        og_img = soup.find("meta", property="og:image")
        logo = og_img["content"] if og_img and og_img.get("content") else ""

        # Buscar posibles URLs en todo el HTML/Scripts
        candidatos = STREAM_REGEX.findall(r.text)
        
        # Limpiar y deduplicar candidatos manteniendo el orden
        vistos = set()
        urls_limpias = []
        for c in candidatos:
            c_clean = c.rstrip(".,;)")
            if c_clean not in vistos and not any(ex in c_clean.lower() for ex in EXCLUDED_DOMAINS):
                vistos.add(c_clean)
                urls_limpias.append(c_clean)

        # Probar cada candidato hasta dar con el stream operativo
        for stream_url in urls_limpias:
            url_activa = verificar_stream(stream_url)
            if url_activa:
                return {
                    "titulo": titulo,
                    "logo": logo,
                    "stream": url_activa
                }
    except Exception:
        pass
    return None

def main():
    inicio = time.time()
    # Puedes agregar más ciudades aquí: "/quito", "/guayaquil", "/cuenca", "/ambato", etc.
    rutas = ["/", "/ambato", "/quito", "/guayaquil"]
    
    print("1. Recolectando enlaces de emisoras...")
    enlaces = obtener_enlaces_emisoras(rutas)
    print(f"   Se encontraron {len(enlaces)} páginas únicas para analizar.")

    print("2. Extrayendo y verificando streams en paralelo...")
    resultados = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        futuros = {executor.submit(procesar_emisora, url): url for url in enlaces}
        for futuro in as_completed(futuros):
            data = futuro.result()
            if data:
                resultados.append(data)
                print(f"   [OK] {data['titulo']} -> {data['stream']}")

    # Ordenar alfabéticamente por nombre de emisora
    resultados.sort(key=lambda x: x["titulo"].lower())

    # Escribir archivo M3U
    archivo_salida = "radios_ecuador.m3u"
    with open(archivo_salida, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for item in resultados:
            f.write(f'#EXTINF:-1 tvg-logo="{item["logo"]}" group-title="Radios Ecuador" radio="true",{item["titulo"]}\n')
            f.write(f'{item["stream"]}\n')

    duracion = round(time.time() - inicio, 2)
    print(f"\n¡Listo! {len(resultados)} radios activas guardadas en '{archivo_salida}' en {duracion}s.")

if __name__ == "__main__":
    main()