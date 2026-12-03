#!/usr/bin/env python3
"""Gera os artefatos GLOBOEPG a partir de uma fonte XMLTV real.

O script não monta uma grade sintética. Ele baixa um XMLTV publicado, valida
canais, programas, referências e timestamps, conserva os IDs e os elementos
XMLTV da fonte e somente então publica as três saídas no diretório corrente:
GLOBOEPG.xml, GLOBOEPG.xml.gz e tvg-ids.txt.

A URL primária é descoberta em lista1.m3u (url-tvg/x-tvg-url) para acompanhar
a fonte que o projeto já utiliza. A URL oficial do arquivo globo.xml do
BrazilTVEPG é usada como fallback de descoberta, nunca como fallback de dados.
Uma falha de download ou validação encerra com erro e deixa saídas anteriores
intactas.
"""

from __future__ import annotations

import csv
import gzip
import io
import logging
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Sequence
from urllib.parse import urlparse

try:
    import requests
except ImportError as exc:  # Dependência declarada pelo workflow; não instalar em runtime.
    raise SystemExit(
        "GLOBOEPG.py requer a dependência requests; instale-a antes da execução."
    ) from exc


LOG = logging.getLogger("GLOBOEPG")

DEFAULT_SOURCE_URL = (
    "https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/globo.xml"
)
SOURCE_DISCOVERY_PLAYLISTS = ("lista1.m3u",)
REQUEST_TIMEOUT = (10, 90)  # conexão, leitura
MAX_SOURCE_BYTES = 64 * 1024 * 1024
CURRENT_DATA_WINDOW = (timedelta(hours=48), timedelta(days=8))
USER_AGENT = "JCTV-GLOBOEPG/2.0 (+XMLTV source validator)"

OUTPUT_XML = Path("GLOBOEPG.xml")
OUTPUT_GZIP = Path("GLOBOEPG.xml.gz")
OUTPUT_IDS = Path("tvg-ids.txt")

# Termos usados apenas quando uma fonte alternativa não se identifica como o
# arquivo globo.xml. O ID que passa pelo filtro é sempre o ID original da fonte;
# nenhum ID é criado ou renomeado.
GLOBO_FAMILY_TERMS = (
    "globo",
    "globoplay",
    "sportv",
    "premiere",
    "gnt",
    "gloob",
    "multishow",
    "telecine",
    "canal-brasil",
    "canal-off",
    "combate",
    "ge-tv",
    "futura",
    "bis",
    "dpa-fast",
    "malhacao",
    "megapix",
    "modo-viagem",
    "receitas-fast",
    "studio-universal",
    "universal",
    "usa",
)

_XMLTV_TIMESTAMP_RE = re.compile(
    r"^(?P<base>\d{14})(?:\s*(?P<sign>[+-])(?P<hours>\d{2})(?P<minutes>\d{2}))?$"
)
_URL_TVG_RE = re.compile(
    r"(?:url-tvg|x-tvg-url)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE
)


class EPGError(RuntimeError):
    """Erro esperado ao obter ou validar a fonte XMLTV."""


@dataclass(frozen=True)
class ValidSource:
    url: str
    root: ET.Element
    channels: tuple[ET.Element, ...]
    programmes: tuple[ET.Element, ...]
    selected_channels: tuple[ET.Element, ...]
    selected_programmes: tuple[ET.Element, ...]
    earliest: datetime
    latest: datetime


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        value = value.strip()
        if value and value not in seen:
            result.append(value)
            seen.add(value)
    return result


def _is_globo_source(url: str) -> bool:
    parsed = urlparse(url)
    path = parsed.path.casefold()
    host = parsed.netloc.casefold()
    return "braziltvepg" in host + path and "globo" in path


def _source_urls_from_playlist(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        LOG.debug("Não foi possível ler %s: %s", path, exc)
        return []

    urls: list[str] = []
    for value in _URL_TVG_RE.findall(text):
        # Uma lista M3U pode colocar mais de uma URL no mesmo atributo.
        urls.extend(part.strip() for part in value.split(","))
    return [url for url in _unique(urls) if _is_globo_source(url)]


def source_urls() -> list[str]:
    """Retorna fontes configuradas, priorizando a playlist real do projeto.

    GLOBOEPG_URLS é uma opção de operação/teste separada por vírgula ou quebra
    de linha. Quando fornecida, ela substitui a descoberta local; isso evita
    que um teste controlado caia silenciosamente em outra fonte.
    """

    configured = os.environ.get("GLOBOEPG_URLS", "").strip()
    if configured:
        return _unique(re.split(r"[\s,]+", configured))

    script_dir = Path(__file__).resolve().parent
    paths: list[Path] = []
    for directory in (Path.cwd(), script_dir):
        for filename in SOURCE_DISCOVERY_PLAYLISTS:
            candidate = directory / filename
            if candidate not in paths:
                paths.append(candidate)

    discovered: list[str] = []
    for path in paths:
        discovered.extend(_source_urls_from_playlist(path))

    return _unique(discovered + [DEFAULT_SOURCE_URL])


def _download(url: str) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise EPGError(f"URL de fonte não suportada: {url!r}")

    try:
        response = requests.get(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/xml, text/xml, application/gzip, */*",
            },
            timeout=REQUEST_TIMEOUT,
            stream=True,
        )
        response.raise_for_status()
        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) > MAX_SOURCE_BYTES:
            raise EPGError(
                f"fonte maior que o limite de {MAX_SOURCE_BYTES} bytes "
                f"({content_length} bytes)"
            )

        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_SOURCE_BYTES:
                raise EPGError(
                    f"fonte excedeu o limite de {MAX_SOURCE_BYTES} bytes durante o download"
                )
            chunks.append(chunk)
        raw = b"".join(chunks)
    except EPGError:
        raise
    except requests.RequestException as exc:
        raise EPGError(f"download falhou: {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise EPGError(f"resposta HTTP inválida: {exc}") from exc
    finally:
        try:
            response.close()  # type: ignore[union-attr]
        except (UnboundLocalError, AttributeError):
            pass

    if not raw:
        raise EPGError("resposta vazia")

    # requests remove Content-Encoding HTTP, mas não descompacta um arquivo
    # XMLTV .gz baixado como payload. O teste por magic bytes cobre ambos.
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise EPGError(f"gzip inválido: {exc}") from exc

    if not raw.strip():
        raise EPGError("XML vazio após descompressão")
    return raw


def _parse_xmltv_timestamp(value: str, field: str) -> datetime:
    value = (value or "").strip()
    match = _XMLTV_TIMESTAMP_RE.fullmatch(value)
    if not match:
        raise EPGError(f"timestamp XMLTV inválido em {field}: {value!r}")

    base = datetime.strptime(match.group("base"), "%Y%m%d%H%M%S")
    sign = match.group("sign")
    if sign:
        offset = int(match.group("hours")) * 60 + int(match.group("minutes"))
        if offset > 23 * 60 + 59:
            raise EPGError(f"offset XMLTV inválido em {field}: {value!r}")
        if sign == "-":
            offset = -offset
        tz = timezone(timedelta(minutes=offset))
    else:
        # XMLTV sem offset é hora local da fonte. UTC é uma interpretação
        # conservadora apenas para a checagem de atualidade; o texto original
        # nunca é reescrito no XML de saída.
        tz = timezone.utc
    return base.replace(tzinfo=tz)


def _text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())


def _channel_text(channel: ET.Element) -> str:
    values = [channel.get("id", "")]
    values.extend(_text(node) for node in channel.findall("display-name"))
    return " ".join(values).casefold()


def _is_relevant_channel(channel: ET.Element, source_url: str) -> bool:
    # globo.xml é uma fonte temática: o próprio arquivo define o conjunto de
    # canais do Globoplay. Mantemos todos os canais que ela publica, inclusive
    # futuros FAST/regionais que ainda não tenham um termo conhecido.
    if _is_globo_source(source_url):
        return True
    haystack = _channel_text(channel)
    return any(term in haystack for term in GLOBO_FAMILY_TERMS)


def _validate_source(raw: bytes, url: str) -> ValidSource:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise EPGError(f"XMLTV malformado: {exc}") from exc

    if root.tag != "tv":
        raise EPGError(f"raiz XMLTV inesperada: {root.tag!r}")

    channels = tuple(root.findall("channel"))
    programmes = tuple(root.findall("programme"))
    if not channels:
        raise EPGError("XMLTV sem canais")
    if not programmes:
        raise EPGError("XMLTV sem programas")

    channel_by_id: dict[str, ET.Element] = {}
    for channel in channels:
        channel_id = (channel.get("id") or "").strip()
        if not channel_id:
            raise EPGError("canal sem id")
        if channel_id in channel_by_id:
            raise EPGError(f"ID de canal duplicado: {channel_id!r}")
        if not any(_text(node) for node in channel.findall("display-name")):
            raise EPGError(f"canal sem display-name: {channel_id!r}")
        channel_by_id[channel_id] = channel

    programme_times: dict[int, tuple[datetime, datetime]] = {}
    for index, programme in enumerate(programmes):
        channel_id = (programme.get("channel") or "").strip()
        if channel_id not in channel_by_id:
            raise EPGError(
                f"programa referencia canal inexistente: {channel_id!r}"
            )
        start = _parse_xmltv_timestamp(programme.get("start", ""), "start")
        stop = _parse_xmltv_timestamp(programme.get("stop", ""), "stop")
        if stop <= start:
            raise EPGError(
                f"programa com stop não posterior a start: {channel_id!r}"
            )
        if not _text(programme.find("title")):
            raise EPGError(f"programa sem título: canal {channel_id!r}")
        programme_times[index] = (start, stop)

    selected_channels = tuple(
        channel
        for channel in channels
        if _is_relevant_channel(channel, url)
        and any(
            programme.get("channel") == channel.get("id")
            for programme in programmes
        )
    )
    selected_ids = {channel.get("id") for channel in selected_channels}
    selected_programmes = tuple(
        programme
        for programme in programmes
        if programme.get("channel") in selected_ids
    )
    if not selected_channels or not selected_programmes:
        raise EPGError("nenhum canal/programa Globo relevante na fonte")

    selected_indexes = {
        index
        for index, programme in enumerate(programmes)
        if programme in selected_programmes
    }
    selected_times = [programme_times[index] for index in selected_indexes]
    earliest = min(start for start, _ in selected_times)
    latest = max(stop for _, stop in selected_times)

    now = datetime.now(timezone.utc)
    window_start = now - CURRENT_DATA_WINDOW[0]
    window_end = now + CURRENT_DATA_WINDOW[1]
    if not any(
        start <= window_end and stop >= window_start
        for start, stop in selected_times
    ):
        raise EPGError(
            "programação relevante fora da janela atual "
            f"({earliest.isoformat()} até {latest.isoformat()})"
        )

    return ValidSource(
        url=url,
        root=root,
        channels=channels,
        programmes=programmes,
        selected_channels=selected_channels,
        selected_programmes=selected_programmes,
        earliest=earliest,
        latest=latest,
    )


def _build_output(source: ValidSource) -> ET.Element:
    selected_ids = {channel.get("id") for channel in source.selected_channels}
    output = ET.Element("tv", dict(source.root.attrib))

    # Mantém os elementos XMLTV originais e sua ordem relativa. Apenas canais
    # não relevantes e seus programas são omitidos; nenhum conteúdo é criado.
    for child in source.root:
        if child.tag == "channel" and child.get("id") in selected_ids:
            output.append(deepcopy(child))
        elif child.tag == "programme" and child.get("channel") in selected_ids:
            output.append(deepcopy(child))

    # Validação pós-filtro: impede publicar uma saída que perdeu referências.
    output_channels = tuple(output.findall("channel"))
    output_programmes = tuple(output.findall("programme"))
    output_ids = {channel.get("id") for channel in output_channels}
    if not output_channels or not output_programmes:
        raise EPGError("saída filtrada vazia")
    if any(programme.get("channel") not in output_ids for programme in output_programmes):
        raise EPGError("saída filtrada contém programa órfão")
    if len(output_ids) != len(output_channels):
        raise EPGError("saída filtrada contém IDs duplicados")
    if any(not _text(programme.find("title")) for programme in output_programmes):
        raise EPGError("saída filtrada contém programa sem título")
    return output


def _render_xml(root: ET.Element) -> bytes:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _render_ids(channels: Sequence[ET.Element]) -> bytes:
    buffer = io.StringIO(newline="")
    buffer.write("# TVG IDs - IDs preservados da fonte XMLTV Globo\n")
    writer = csv.writer(buffer, lineterminator="\n")
    for channel in channels:
        channel_id = channel.get("id", "")
        display_name = next(
            (_text(node) for node in channel.findall("display-name") if _text(node)),
            channel_id,
        )
        icon = next(
            (
                (node.get("src") or "").strip()
                for node in channel.findall("icon")
                if (node.get("src") or "").strip()
            ),
            "",
        )
        # O quarto campo mantém o formato histórico; não é usado para gerar
        # IDs nem altera qualquer valor do XMLTV.
        writer.writerow((channel_id, display_name, icon, "Globo"))
    return buffer.getvalue().encode("utf-8")


def _validate_output(xml_bytes: bytes) -> tuple[int, int]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise EPGError(f"XMLTV gerado malformado: {exc}") from exc
    if root.tag != "tv":
        raise EPGError("XMLTV gerado sem raiz tv")
    channels = root.findall("channel")
    programmes = root.findall("programme")
    ids = {channel.get("id") for channel in channels}
    if not channels or not programmes:
        raise EPGError("XMLTV gerado vazio")
    if len(ids) != len(channels) or None in ids:
        raise EPGError("XMLTV gerado com IDs de canal inválidos")
    if any(programme.get("channel") not in ids for programme in programmes):
        raise EPGError("XMLTV gerado com referência órfã")
    for programme in programmes:
        _parse_xmltv_timestamp(programme.get("start", ""), "start gerado")
        _parse_xmltv_timestamp(programme.get("stop", ""), "stop gerado")
        if not _text(programme.find("title")):
            raise EPGError("XMLTV gerado com título vazio")
    return len(channels), len(programmes)


def _write_temp(path: Path, content: bytes) -> Path:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise
    return temporary


def _publish(xml_bytes: bytes, ids_bytes: bytes) -> None:
    gzip_bytes = gzip.compress(xml_bytes, mtime=0)
    # Todos os conteúdos são validados antes de qualquer os.replace.
    _validate_output(xml_bytes)
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(gzip_bytes), mode="rb") as handle:
            decompressed = handle.read()
    except OSError as exc:
        raise EPGError(f"gzip gerado inválido: {exc}") from exc
    if decompressed != xml_bytes:
        raise EPGError("GLOBOEPG.xml.gz não corresponde ao XML validado")

    staged: list[tuple[Path, Path]] = []
    try:
        for destination, content in (
            (OUTPUT_XML, xml_bytes),
            (OUTPUT_GZIP, gzip_bytes),
            (OUTPUT_IDS, ids_bytes),
        ):
            staged.append((destination, _write_temp(destination, content)))
        for destination, temporary in staged:
            os.replace(temporary, destination)
    finally:
        for _, temporary in staged:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def run() -> int:
    urls = source_urls()
    if not urls:
        LOG.error("Nenhuma fonte XMLTV Globo configurada")
        return 1

    LOG.info("Fontes XMLTV candidatas: %s", ", ".join(urls))
    source: ValidSource | None = None
    failures: list[str] = []
    for url in urls:
        try:
            raw = _download(url)
            candidate = _validate_source(raw, url)
            source = candidate
            LOG.info(
                "Fonte válida: %s (%d canais, %d programas; %s até %s)",
                url,
                len(candidate.selected_channels),
                len(candidate.selected_programmes),
                candidate.earliest.isoformat(),
                candidate.latest.isoformat(),
            )
            break
        except EPGError as exc:
            failures.append(f"{url}: {exc}")
            LOG.warning("Fonte rejeitada: %s — %s", url, exc)

    if source is None:
        LOG.error("Nenhuma fonte XMLTV Globo válida; nenhuma saída foi alterada")
        for failure in failures:
            LOG.error("%s", failure)
        return 1

    try:
        output_root = _build_output(source)
        xml_bytes = _render_xml(output_root)
        ids_bytes = _render_ids(source.selected_channels)
        channel_count, programme_count = _validate_output(xml_bytes)
        if not ids_bytes.strip():
            raise EPGError("tvg-ids.txt vazio")
        _publish(xml_bytes, ids_bytes)
    except (EPGError, OSError) as exc:
        LOG.error("Falha antes da publicação: %s", exc)
        return 1

    LOG.info(
        "Concluído atomicamente: %s canais, %s programas; saídas em %s",
        channel_count,
        programme_count,
        Path.cwd(),
    )
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    raise SystemExit(run())


if __name__ == "__main__":
    main()
