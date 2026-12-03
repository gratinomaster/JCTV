#!/usr/bin/env python3
"""Coleta os canais G1 ao vivo e gera lista2.m3u.

O script usa somente Selenium (com Selenium Manager para localizar o Chrome/
Chromium e o driver) e a biblioteca padrão. Os streams são aceitos apenas
quando aparecem como URLs .m3u8 nos eventos de rede do Chrome.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


# =========================
# ESTADOS DO BRASIL
# =========================
ESTADOS_BRASIL = [
    "ac", "al", "ap", "am", "ba", "ce", "df", "es", "go", "ma",
    "mt", "ms", "mg", "pa", "pb", "pr", "pe", "pi", "rj", "rn",
    "rs", "ro", "rr", "sc", "sp", "se", "to",
]

GRUPO_AO_VIVO = "GLOBO AO VIVO"
ARQUIVO_SAIDA = Path("lista2.m3u")

# Todos os limites são finitos para que uma página/um player travado não
# mantenha o runner preso indefinidamente.
PAGE_LOAD_TIMEOUT = 30
BODY_WAIT_TIMEOUT = 10
LIVE_LINK_WAIT_TIMEOUT = 5
PLAYER_WAIT_TIMEOUT = 10
PLAY_WAIT_TIMEOUT = 3
STREAM_WAIT_TIMEOUT = 30
STREAM_POLL_INTERVAL = 0.25


# =========================
# DRIVER
# =========================
def criar_driver() -> webdriver.Chrome:
    """Cria o Chrome headless usando Selenium Manager padrão.

    Não é usado caminho de driver nem webdriver-manager: o Selenium instalado
    no runner resolve o navegador/driver disponível na máquina.
    """
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    # O G1 mantém recursos de publicidade/telemetria pendentes; DOMContentLoaded
    # é suficiente para localizar cards e deixa a captura de Network continuar.
    options.set_capability("pageLoadStrategy", "eager")
    options.add_argument("--autoplay-policy=no-user-gesture-required")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )

    # O log de performance expõe os eventos CDP sem o proxy obsoleto do
    # selenium-wire. A filtragem abaixo usa especificamente requestWillBeSent.
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

    # Sem Service(path): webdriver.Chrome() aciona o Selenium Manager padrão.
    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
    try:
        # A habilitação explícita torna a intenção clara; o capability acima é
        # o que faz esses eventos aparecerem em get_log("performance").
        driver.execute_cdp_cmd("Network.enable", {})
    except WebDriverException:
        # Alguns drivers já habilitam o domínio pelo capability e não aceitam
        # a chamada duplicada. A captura por performance log continua válida.
        pass
    return driver


# =========================
# NAVEGAÇÃO E LINKS AO VIVO
# =========================
def _parar_carregamento(driver: Any) -> None:
    """Tenta interromper uma navegação que excedeu o timeout."""
    try:
        driver.execute_script("window.stop();")
    except Exception:
        pass


def _abrir_pagina(driver: Any, url: str) -> bool:
    """Abre uma URL com timeout já configurado e trata carregamento pendente."""
    try:
        driver.get(url)
        return True
    except TimeoutException as exc:
        _parar_carregamento(driver)
        print(f"  Aviso: timeout ao abrir {url}: {exc}")
        # G1 mantém requisições de anúncios/telemetria abertas por mais tempo
        # que o DOM. Se o documento já tem body, ainda é seguro inspecioná-lo;
        # retornar False aqui descartava páginas úteis após um timeout parcial.
        try:
            if driver.find_elements(By.TAG_NAME, "body"):
                return True
        except WebDriverException:
            pass
    except WebDriverException as exc:
        print(f"  Aviso: não foi possível abrir {url}: {exc}")
    return False


def _eh_link_ao_vivo(href: str | None) -> bool:
    """Valida uma página editorial G1 ao vivo, não um link genérico de menu."""
    if not href:
        return False
    try:
        parsed = urlsplit(href)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    path = unquote(parsed.path).lower().rstrip("/")
    return (
        parsed.scheme in {"http", "https"}
        and host == "g1.globo.com"
        and "/ao-vivo/" in path
        and path.endswith(".ghtml")
    )


def _links_ao_vivo_no_dom(driver: Any) -> list[str]:
    """Lê âncoras atuais do feed G1, inclusive o atributo ``data-mrf-link``.

    O feed observado em dezembro de 2026 ainda publica cards como
    ``a.feed-post-link[data-mrf-layout-anchor]``, mas não renderiza mais
    ``span.bstn-aovivo-label``. A busca é deliberadamente limitada a âncoras
    e a páginas G1 .ghtml; não transforma JSON, texto ou URL de player em
    página editorial.
    """
    links: list[str] = []
    try:
        anchors = driver.find_elements(
            By.CSS_SELECTOR,
            "a[href*='/ao-vivo/'], a[data-mrf-link*='/ao-vivo/']",
        )
    except WebDriverException:
        return links

    for anchor in anchors:
        for atributo in ("href", "data-mrf-link"):
            try:
                href = anchor.get_attribute(atributo)
            except WebDriverException:
                href = None
            if _eh_link_ao_vivo(href):
                links.append(href)
                break
    return sorted(set(links))


def _avaliar_pagina_ao_vivo(driver: Any) -> tuple[bool | None, str]:
    """Distingue cobertura textual/encerrada de uma página com player.

    ``None`` significa que o player ainda pode aparecer durante o wait;
    ``False`` é uma rejeição definitiva. A evidência final continua sendo um
    manifesto HLS observado em Network, nunca o HTML ou um ``href``.
    """
    try:
        body_text = driver.find_element(By.TAG_NAME, "body").text.lower()
        source = driver.page_source.lower()
    except WebDriverException:
        return None, "DOM ainda indisponível"

    if "encerrada" in body_text or "transmissão encerrada" in body_text:
        return False, "cobertura textual/encerrada"

    if re.search(
        r'"cobertura"\s*:\s*\{\s*"islive"\s*:\s*false',
        source,
        re.IGNORECASE,
    ):
        return False, "cobertura marcada isLive=false"

    # Não usar div[class*=video]: no feed atual há wrappers de vídeo ocultos
    # também em coberturas sem transmissão. Estes marcadores exigem um player
    # oficial/custom element, iframe de player ou controle dedicado.
    seletores_player = (
        "video",
        "bs-player",
        "[data-testid*='player' i]",
        "[data-component*='player' i]",
        "[id*='player' i]",
        "[class*='player' i]",
        "iframe[src*='player' i]",
    )
    for seletor in seletores_player:
        try:
            if driver.find_elements(By.CSS_SELECTOR, seletor):
                return True, f"marcador de player: {seletor}"
        except WebDriverException:
            continue

    return None, "aguardando player oficial"


def buscar_links_ao_vivo(driver: Any, url: str) -> list[str]:
    """Encontra âncoras G1 /ao-vivo/*.ghtml na página de um estado."""
    links: list[str] = []
    if not _abrir_pagina(driver, url):
        return links

    try:
        WebDriverWait(driver, BODY_WAIT_TIMEOUT).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
    except Exception as exc:
        print(f"  Aviso: corpo não carregou em {url}: {exc}")
        return links

    # O feed é preenchido depois do body. Aguarde somente alguns segundos e
    # siga vazio quando o estado não publica cobertura ao vivo no momento.
    try:
        WebDriverWait(driver, LIVE_LINK_WAIT_TIMEOUT).until(
            lambda current: _links_ao_vivo_no_dom(current)
        )
    except TimeoutException:
        pass

    links.extend(_links_ao_vivo_no_dom(driver))
    return sorted(set(links))


# =========================
# CLICA PLAY (SE EXISTIR)
# =========================
def clicar_play(driver: Any) -> bool:
    """Tenta iniciar o player usando os seletores do fluxo original."""
    seletores = [
        "button.poster__play-wrapper",
        ".play-button",
        "[aria-label='Play']",
        ".video-player__play-button",
        ".vjs-big-play-button",
    ]

    for seletor in seletores:
        try:
            wait = WebDriverWait(driver, PLAY_WAIT_TIMEOUT)
            btn = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, seletor)))
            driver.execute_script("arguments[0].click();", btn)
            print("   Botão de play clicado.")
            return True
        except Exception:
            # Continua para o próximo seletor; alguns players iniciam sozinhos.
            pass

    print("   Nenhum botão de play encontrado ou clicável.")
    return False


# =========================
# LOGS DE REDE DO SELENIUM NATIVO
# =========================
def limpar_logs_desempenho(driver: Any) -> None:
    """Descarta eventos de uma página anterior antes de abrir outro canal."""
    try:
        driver.get_log("performance")
    except Exception:
        pass


def _payload_performance(entry: Any) -> Mapping[str, Any] | None:
    """Extrai o payload CDP de uma entrada de performance log."""
    if isinstance(entry, Mapping):
        raw: Any = entry.get("message", entry)
    else:
        raw = entry

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None

    if not isinstance(raw, Mapping):
        return None

    # Formato normal: {"message": {"method": ..., "params": ...}}.
    payload = raw.get("message", raw)
    if not isinstance(payload, Mapping):
        return None
    return payload


def _url_de_request_will_be_sent(entry: Any) -> str | None:
    """Retorna a URL somente de um evento Network.requestWillBeSent."""
    payload = _payload_performance(entry)
    if not payload or payload.get("method") != "Network.requestWillBeSent":
        return None

    params = payload.get("params")
    if not isinstance(params, Mapping):
        return None
    request = params.get("request")
    if not isinstance(request, Mapping):
        return None
    url = request.get("url")
    return url if isinstance(url, str) else None


def _eh_url_http(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _eh_m3u8(url: str) -> bool:
    """Aceita somente uma URL HTTP(S) cujo caminho termina em .m3u8.

    O teste é deliberadamente feito no path, não em toda a URL: assim uma
    página HTML com ``?next=.m3u8`` não é confundida com um manifesto HLS.
    """
    if not _eh_url_http(url):
        return False
    try:
        path = unquote(urlsplit(url).path).lower().rstrip("/")
    except ValueError:
        return False
    return path.endswith(".m3u8")


def _eh_thumbnail_globo(url: str) -> bool:
    """Valida thumbnail JPG/JPEG do host de vídeo original da Globo."""
    if not _eh_url_http(url):
        return False
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        path = unquote(parsed.path).lower().rstrip("/")
    except ValueError:
        return False
    return "video.glbimg.com" in host and path.endswith((".jpg", ".jpeg"))


def extrair_urls_rede(entries: Iterable[Any]) -> tuple[str | None, str | None]:
    """Extrai (manifesto HLS, thumbnail) de eventos CDP mockáveis.

    Apenas ``Network.requestWillBeSent`` é considerado. A função não consulta
    href da página, não monta URLs e não aceita URL de página como HLS.
    """
    m3u8_url: str | None = None
    thumbnail_url: str | None = None

    for entry in entries:
        url = _url_de_request_will_be_sent(entry)
        if not url:
            continue

        if m3u8_url is None and _eh_m3u8(url):
            m3u8_url = url
            print(f"   Stream M3U8 encontrado: {m3u8_url}")

        if thumbnail_url is None and _eh_thumbnail_globo(url):
            thumbnail_url = url
            print(f"   Thumbnail encontrado: {thumbnail_url}")

    return m3u8_url, thumbnail_url


def capturar_streams(
    driver: Any,
    tempo_max_espera: float = STREAM_WAIT_TIMEOUT,
) -> tuple[str | None, str | None]:
    """Aguarda e captura o primeiro HLS e thumbnail vistos nos logs nativos."""
    inicio = time.monotonic()
    print("   Aguardando captura do stream .m3u8")

    while time.monotonic() - inicio < tempo_max_espera:
        try:
            entries = driver.get_log("performance")
        except Exception:
            entries = []

        m3u8_url, thumbnail_url = extrair_urls_rede(entries)
        if m3u8_url:
            return m3u8_url, thumbnail_url

        time.sleep(min(STREAM_POLL_INTERVAL, max(0.0, tempo_max_espera)))

    return None, None


# =========================
# PLAYLIST M3U
# =========================
def _cabecalho_epg_anterior(caminho: Path) -> str:
    """Preserva o cabeçalho #EXTM3U/EPG de uma playlist existente."""
    try:
        with caminho.open("r", encoding="utf-8") as arquivo:
            for linha in arquivo:
                limpa = linha.rstrip("\r\n")
                if limpa.lstrip().startswith("#EXTM3U"):
                    return limpa
                # Não procure o cabeçalho depois que já começou uma entrada.
                if limpa.strip() and not limpa.lstrip().startswith("#"):
                    break
    except (FileNotFoundError, OSError, UnicodeError):
        pass
    return "#EXTM3U"


def gerar_arquivo_m3u(
    resultados: list[dict[str, Any]],
    nome_arquivo: str | os.PathLike[str] = ARQUIVO_SAIDA,
) -> bool:
    """Escreve a playlist atomicamente, sem tocar no arquivo em caso vazio."""
    if not resultados:
        print("\nNenhum stream foi extraído com sucesso; playlist preservada.")
        return False

    destino = Path(nome_arquivo)
    cabecalho = _cabecalho_epg_anterior(destino)
    fd, temporario = tempfile.mkstemp(
        prefix=f".{destino.name}.",
        suffix=".tmp",
        dir=str(destino.parent),
        text=True,
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as arquivo:
            arquivo.write(cabecalho + "\n")
            for item in resultados:
                grupo = item.get("grupo") or GRUPO_AO_VIVO
                titulo = item.get("titulo") or "G1 ao vivo"
                m3u8 = item.get("m3u8")
                if not isinstance(m3u8, str) or not _eh_m3u8(m3u8):
                    raise ValueError("resultado contém URL que não é manifesto .m3u8")

                extinf = f'#EXTINF:-1 group-title="{grupo}"'
                thumbnail = item.get("thumbnail")
                if isinstance(thumbnail, str) and _eh_thumbnail_globo(thumbnail):
                    extinf += f' tvg-logo="{thumbnail}"'
                arquivo.write(f"{extinf},{titulo}\n{m3u8}\n")
            arquivo.flush()
            os.fsync(arquivo.fileno())

        os.replace(temporario, destino)
    except Exception:
        try:
            os.unlink(temporario)
        except FileNotFoundError:
            pass
        raise

    print(f"\nArquivo gerado com sucesso: {destino} ({len(resultados)} canais)")
    return True


# =========================
# MAIN
# =========================
def main() -> int:
    driver: Any | None = None
    links_ao_vivo: list[str] = []
    resultados: list[dict[str, Any]] = []

    try:
        driver = criar_driver()
        print("\nCOLETANDO LINKS AO VIVO DOS PORTAIS G1\n")

        for estado in ESTADOS_BRASIL:
            url = f"https://g1.globo.com/{estado}"
            links = buscar_links_ao_vivo(driver, url)
            if links:
                print(f"  {estado.upper()}: {len(links)} link(s) encontrado(s).")
                links_ao_vivo.extend(links)
            else:
                print(f"  {estado.upper()}: Nenhum link 'AO VIVO' encontrado.")

        links_ao_vivo = sorted(set(links_ao_vivo))
        if not links_ao_vivo:
            print("\nNenhum link 'AO VIVO' encontrado em nenhum estado.")
            return 1

        print(f"\nEXTRAINDO STREAMS (.m3u8) DE {len(links_ao_vivo)} LINKS\n")
        for link in links_ao_vivo:
            print(f"Abrindo: {link}")
            limpar_logs_desempenho(driver)

            if not _abrir_pagina(driver, link):
                continue

            try:
                WebDriverWait(driver, PLAYER_WAIT_TIMEOUT).until(
                    lambda current: _avaliar_pagina_ao_vivo(current)[0] is not None
                )
            except TimeoutException:
                estado, motivo = _avaliar_pagina_ao_vivo(driver)
                print(f"  Aviso: página sem player ao vivo em {link}: {motivo}")
                continue

            estado, motivo = _avaliar_pagina_ao_vivo(driver)
            if estado is not True:
                print(f"  Aviso: candidato rejeitado em {link}: {motivo}")
                continue

            clicar_play(driver)
            m3u8, thumbnail = capturar_streams(driver)
            if not m3u8:
                print("   Falha ao capturar o stream M3U8.")
                continue

            try:
                titulo = driver.title.split(" | ")[0].strip()
            except Exception:
                titulo = "G1 ao vivo"
            if not titulo:
                titulo = "G1 ao vivo"

            print(f"   Sucesso. Título: {titulo}")
            resultados.append(
                {
                    "titulo": titulo,
                    "m3u8": m3u8,
                    "thumbnail": thumbnail,
                    "grupo": GRUPO_AO_VIVO,
                }
            )
    except Exception as exc:
        print(f"\nFalha na coleta: {exc}")
        return 1
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception as exc:
                print(f"Aviso ao encerrar o navegador: {exc}")

    # A chamada só acontece após a coleta e nunca com lista vazia. Assim, em
    # zero streams, o arquivo anterior permanece intacto e o processo falha.
    if not resultados:
        print("\nNenhum stream foi extraído com sucesso; lista2.m3u não foi sobrescrita.")
        return 1

    try:
        if not gerar_arquivo_m3u(resultados, ARQUIVO_SAIDA):
            return 1
    except Exception as exc:
        print(f"\nFalha ao escrever {ARQUIVO_SAIDA}: {exc}")
        return 1
    return 0


# =========================
# EXECUÇÃO
# =========================
if __name__ == "__main__":
    sys.exit(main())
