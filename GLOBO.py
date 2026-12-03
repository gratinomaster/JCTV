from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException
import concurrent.futures
import json
import time
from pathlib import Path
import os
import tempfile
from urllib.parse import urlsplit

# Configurações do Chrome
options = Options()
options.add_argument("--headless=new")
options.add_argument("--no-sandbox")
options.add_argument("--disable-gpu")
options.add_argument("--window-size=1280,720")
options.add_argument("--disable-infobars")
# window.performance não enxerga de forma confiável requisições iniciadas em
# iframes. Os eventos Network do Chrome cobrem a navegação e os frames do player.
options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

# URLs dos vídeos Globoplay
globoplay_urls = [
    "https://rdcanais.com/casadopatrao1",
    "https://ge.globo.com/motor/formula-1/video/formula-1-no-sportv-2026-12749215.ghtml",
    "https://globoplay.globo.com/v/4613774/",
    "https://globoplay.globo.com/ao-vivo/7689934/",
    "https://globoplay.globo.com/ao-vivo/7690141/",
    "https://globoplay.globo.com/ao-vivo/7813173/",
    "https://g1.globo.com/sp/campinas-regiao/ao-vivo/eptv-1-campinas-ao-vivo.ghtml",
    "https://globoplay.globo.com/ao-vivo/14164032",
    "https://globoplay.globo.com/ao-vivo/2134039/",
    "https://globoplay.globo.com/v/12749215/",
    "https://g1.globo.com/rr/roraima/video/ao-vivo-assista-o-jornal-de-roraima-1a-edicao-2923545-1739458038240.ghtml",
    "https://g1.globo.com/sp/ribeirao-preto-franca/ao-vivo/bom-dia-cidade-ribeirao-preto.ghtml",
    "https://g1.globo.com/sp/ribeirao-preto-franca/ao-vivo/eptv1.ghtml",
    "https://g1.globo.com/sp/ribeirao-preto-franca/ao-vivo/eptv-2-ribeirao-e-franca-ao-vivo.ghtml",
    "https://g1.globo.com/pe/petrolina-regiao/ao-vivo/ao-vivo-assista-ao-gr2.ghtml",
    "https://g1.globo.com/ap/ao-vivo/assista-ao-bdap-desta-sexta-feira-7.ghtml",
    "https://globoplay.globo.com/v/1328766/",
    "https://globoplay.globo.com/v/1467373/",
    "https://globoplay.globo.com/v/4064559/",
    "https://globoplay.globo.com/v/5472979/",
    "https://globoplay.globo.com/v/2135579/",
    "https://globoplay.globo.com/v/6120663/",
    "https://globoplay.globo.com/v/2145544/",
    "https://globoplay.globo.com/ao-vivo/10865071/",
    "https://globoplay.globo.com/v/4039160/",
    "https://globoplay.globo.com/v/6329086/",
    "https://globoplay.globo.com/v/11999480/",
    "https://g1.globo.com/al/alagoas/ao-vivo/assista-aos-telejornais-da-tv-gazeta-de-alagoas.ghtml",
    "https://globoplay.globo.com/ao-vivo/3667427/",
    "https://globoplay.globo.com/v/4218681/",
    "https://globoplay.globo.com/v/12945385/",
    "https://globoplay.globo.com/v/3065772/",
    "https://globoplay.globo.com/v/2923579/",
    "https://g1.globo.com/am/amazonas/ao-vivo/assista-aos-telejornais-da-rede-amazonica.ghtml",
    "https://globoplay.globo.com/v/2923546/",
    "https://globoplay.globo.com/v/2168377/",
    "https://globoplay.globo.com/v/992055/",
    "https://globoplay.globo.com/v/602497/",
    "https://globoplay.globo.com/v/8713568/",
    "https://globoplay.globo.com/v/10747444/",
    "https://globoplay.globo.com/v/10740500/",
]


def _network_messages(driver):
    """Retorna mensagens Network do Chrome, sem depender do contexto do frame."""
    try:
        entries = driver.get_log("performance")
    except WebDriverException as exc:
        print(f"[GLOBO] Não foi possível ler logs Network: {exc}")
        return []

    messages = []
    for entry in entries:
        try:
            message = json.loads(entry["message"])["message"]
        except (KeyError, TypeError, ValueError):
            continue
        if message.get("method", "").startswith("Network."):
            messages.append(message)
    return messages


def _network_url(message):
    params = message.get("params", {})
    request = params.get("request", {})
    response = params.get("response", {})
    return request.get("url", "") or response.get("url", "")


def _is_http_hls(url):
    """Aceita apenas HLS real: HTTP(S) cujo path termina em .m3u8."""
    if not url:
        return False
    parts = urlsplit(url)
    return parts.scheme in {"http", "https"} and parts.path.lower().endswith(".m3u8")


def _click_official_play(driver):
    """Clica somente em controles reconhecíveis do player oficial."""
    selectors = (
        "button.poster__play-wrapper",
        "button.media-control-button.play",
        "button[aria-label*='play' i]",
        "button[data-testid*='play' i]",
        "[role='button'][aria-label*='play' i]",
    )
    for selector in selectors:
        try:
            for element in driver.find_elements(By.CSS_SELECTOR, selector):
                if element.is_displayed() and element.is_enabled():
                    driver.execute_script("arguments[0].click();", element)
                    return selector
        except WebDriverException:
            continue
    return "none"


def _diagnostic_markers(driver):
    try:
        body_text = driver.find_element(By.TAG_NAME, "body").text.lower()
    except WebDriverException:
        return []

    marker_terms = (
        "assine",
        "assinatura",
        "entrar",
        "login",
        "não encontrado",
        "indisponível",
        "bad gateway",
    )
    return [term for term in marker_terms if term in body_text]


def extract_globoplay_data(url):
    driver = None
    try:
        driver = webdriver.Chrome(options=options)
        driver.set_page_load_timeout(40)
        driver.set_script_timeout(20)

        try:
            driver.get(url)
        except TimeoutException:
            print(f"[GLOBO] Timeout de navegação: {url}")
            try:
                driver.execute_script("window.stop();")
            except WebDriverException:
                pass

        try:
            WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
        except TimeoutException:
            pass

        clicked_selector = _click_official_play(driver)
        # Dá tempo para o player oficial iniciar e para o evento Network chegar
        # ao buffer do Chrome; não tenta acessar login, DRM ou conteúdo protegido.
        time.sleep(10)

        title = driver.title
        messages = _network_messages(driver)
        m3u8_url = None
        thumbnail_url = None
        document_statuses = []

        for message in messages:
            method = message.get("method", "")
            candidate = _network_url(message)
            if method in {"Network.requestWillBeSent", "Network.responseReceived"}:
                if _is_http_hls(candidate) and not m3u8_url:
                    m3u8_url = candidate

                if candidate and urlsplit(candidate).scheme in {"http", "https"}:
                    path = urlsplit(candidate).path.lower()
                    if path.endswith((".jpg", ".jpeg", ".png")) and not thumbnail_url:
                        thumbnail_url = candidate

            if method == "Network.responseReceived":
                params = message.get("params", {})
                if params.get("type") == "Document":
                    response = params.get("response", {})
                    status = response.get("status")
                    if status is not None:
                        document_statuses.append(status)

        if not m3u8_url:
            try:
                frame_count = len(driver.find_elements(By.TAG_NAME, "iframe"))
            except WebDriverException:
                frame_count = -1
            print(
                f"[GLOBO] Sem HLS: {url} | title={title!r} | "
                f"docs={document_statuses} | iframes={frame_count} | "
                f"network_events={len(messages)} | play={clicked_selector} | "
                f"markers={_diagnostic_markers(driver)}"
            )

        return title, m3u8_url, thumbnail_url

    except Exception as e:
        print(f"Erro ao processar {url}: {e}")
        return None, None, None

    finally:
        if driver:
            driver.quit()


def get_tvg_id(title):
    title_lower = (title or "").lower()
    words = title_lower.split()
    if "globonews" in title_lower:
        return "globonews"
    if "ge.globo" in title_lower or "ge-tv" in title_lower or "ge tv" in title_lower or "globo esporte" in title_lower:
        return "ge-tv"
    if "g1" in words or "jornal" in words:
        return "globonews"
    if "sportv" in title_lower:
        return "sportv"
    if "multishow" in title_lower:
        return "multishow"
    if "premiere" in title_lower:
        return "premiere"
    if "gnt" in title_lower:
        return "gnt"
    if "cbn" in title_lower:
        return ""
    return "tv-globo"


def generate_m3u():
    epg_urls = [
        "https://github.com/limaalef/BrazilTVEPG/raw/refs/heads/main/globo.xml",
        "https://github.com/limaalef/BrazilTVEPG/raw/refs/heads/main/claro.xml",
        "https://github.com/limaalef/BrazilTVEPG/raw/refs/heads/main/vivoplay.xml",
    ]
    url_tvg_line = "#EXTM3U " + " ".join(f'url-tvg="{url}"' for url in epg_urls)

    destination = Path("lista1.m3u")
    if destination.exists():
        previous_header = destination.read_text(encoding="utf-8-sig").splitlines()[0]
        if previous_header.startswith("#EXTM3U"):
            url_tvg_line = previous_header
    fd, temp_name = tempfile.mkstemp(prefix="globo-", suffix=".m3u", dir=destination.parent)
    count = 0
    with os.fdopen(fd, "w", encoding="utf-8") as output_file:
        output_file.write(url_tvg_line + "\n")

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                executor.submit(extract_globoplay_data, url): url
                for url in globoplay_urls
            }

            for future in concurrent.futures.as_completed(futures):
                url = futures[future]

                try:
                    title, m3u8_url, thumbnail_url = future.result()

                    if m3u8_url:
                        thumbnail_url = thumbnail_url or ""
                        tvg_id = get_tvg_id(title)
                        tvg_id_attr = f' tvg-id="{tvg_id}"' if tvg_id else ""

                        output_file.write(
                            f'#EXTINF:-1{tvg_id_attr} tvg-logo="{thumbnail_url}" group-title="GLOBO AO VIVO",{title}\n'
                        )
                        output_file.write(f"{m3u8_url}\n")

                        count += 1
                        print(f"Processado: {url}")

                    else:
                        print(f"M3U8 não encontrado: {url}")

                except Exception as e:
                    print(f"Erro ao finalizar {url}: {e}")

    if not count:
        os.unlink(temp_name)
        raise SystemExit("Nenhum stream Globo disponível sem login; lista1.m3u anterior preservada.")
    os.replace(temp_name, destination)
    print(f"Playlist salva com {count} streams.")


# Executa
if __name__ == "__main__":
    generate_m3u()
