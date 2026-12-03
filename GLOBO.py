from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import concurrent.futures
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


def extract_globoplay_data(url):
    driver = None
    try:
        driver = webdriver.Chrome(options=options)
        driver.set_page_load_timeout(40)
        driver.set_script_timeout(20)
        driver.get(url)

        wait = WebDriverWait(driver, 20)

        # tenta clicar no botão play se existir
        try:
            play_button = wait.until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, "button.poster__play-wrapper"))
            )
            play_button.click()
        except:
            pass

        # aguarda o player carregar
        time.sleep(10)

        title = driver.title

        # captura requisições da página
        log_entries = driver.execute_script(
            "return window.performance.getEntriesByType('resource');"
        )

        m3u8_url = None
        thumbnail_url = None

        for entry in log_entries:
            name = entry.get("name", "")

            if urlsplit(name).path.lower().endswith(".m3u8") and not m3u8_url:
                m3u8_url = name

            if ".jpg" in name and not thumbnail_url:
                thumbnail_url = name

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
