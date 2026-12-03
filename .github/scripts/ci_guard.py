#!/usr/bin/env python3
"""Snapshot inputs, validate real outputs and restrict CI to approved files."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

ROOT = Path.cwd().resolve()
STATE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "jctv-diagnostics" / "inputs.json"


def git(*args):
    return subprocess.check_output(["git", *args])


def digest(path):
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_path(value):
    p = Path(value)
    if not value or p.is_absolute() or ".." in p.parts or any(c in value for c in "\n\r\x00"):
        raise ValueError(f"Caminho de saída inseguro: {value!r}")
    path = (ROOT / p).resolve()
    if not path.is_relative_to(ROOT) or p.parts[0] in (".git", ".github") or p.name.lower() == "yt.m3u8":
        raise ValueError(f"Arquivo protegido/fora do checkout: {value}")
    return p.as_posix().removeprefix("./")


def backup_name(value):
    p = Path(value)
    return p.parts[0] not in (".git", ".github") and p.name.lower() != "yt.m3u8" and bool(
        re.search(r"(^|[._ -])backups?([._ -]|$)|\.(bak|backup)$|~$", p.name, re.I)
    )


def targets():
    if os.environ.get("CI_BACKUP_ONLY") == "true":
        return [p for p in git("ls-files", "-z").decode().split("\0") if p and backup_name(p)]
    return [safe_path(p) for p in os.environ.get("CI_TARGETS", "").splitlines() if p.strip()]


def epg_urls(path):
    if not path.is_file() or path.suffix.lower() not in (".m3u", ".m3u8"):
        return []
    with path.open(encoding="utf-8-sig") as handle:
        header = handle.readline()
    urls = []
    for value in re.findall(r'(?:url-tvg|x-tvg-url)\s*=\s*["\']([^"\']*)["\']', header, re.I):
        urls.extend(value.split(","))
    return [u.strip() for u in urls if u.strip()]


def validate_m3u(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines or not lines[0].strip().startswith("#EXTM3U"):
        raise ValueError(f"{path}: cabeçalho #EXTM3U ausente")
    pending = False
    count = 0
    for num, line in enumerate(lines[1:], 2):
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            if pending:
                raise ValueError(f"{path}:{num}: #EXTINF anterior sem link")
            pending = True
        elif line.startswith("#"):
            continue
        elif pending:
            if not re.match(r"^(https?|rtmp|rtsp)://", line):
                raise ValueError(f"{path}:{num}: link de transmissão inválido")
            parsed = urlsplit(line)
            if parsed.path.lower().endswith((".html", ".htm", ".ghtml")) or (
                parsed.hostname == "globoplay.globo.com" and not
                parsed.path.lower().endswith((".m3u8", ".mpd", ".mp4", ".ts", ".m4a", ".mp3"))
            ):
                raise ValueError(f"{path}:{num}: página HTML/player não é link de transmissão: {line}")
            pending = False
            count += 1
        else:
            raise ValueError(f"{path}:{num}: URL sem #EXTINF")
    if pending or not count:
        raise ValueError(f"{path}: playlist sem transmissões completas")
    print(f"Validado: {path} — {count} entradas")


def validate_xmltv(path):
    opener = gzip.open if path.name.lower().endswith(".gz") else open
    with opener(path, "rb") as handle:
        root = ET.parse(handle).getroot()
    if root.tag != "tv":
        raise ValueError(f"{path}: raiz XMLTV inválida")
    ids = {c.get("id") for c in root.findall("channel") if c.get("id")}
    programs = root.findall("programme")
    if not ids or not programs:
        raise ValueError(f"{path}: XMLTV sem canais/programação real")
    for program in programs:
        if program.get("channel") not in ids or not program.get("start") or not program.findtext("title"):
            raise ValueError(f"{path}: programa incompleto ou channel sem referência")
    print(f"Validado: {path} — {len(ids)} canais, {len(programs)} programas")


def snapshot():
    approved = targets()
    paths = [p for p in git("ls-files", "-z").decode().split("\0") if p]
    data = {
        "head": git("rev-parse", "HEAD").decode().strip(),
        "targets": approved,
        "hashes": {p: digest(ROOT / p) for p in paths},
        "epg": {p: epg_urls(ROOT / p) for p in approved},
    }
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Saídas permitidas:", ", ".join(approved) or "nenhum backup encontrado")


def validate():
    data = json.loads(STATE.read_text(encoding="utf-8"))
    approved = set(data["targets"])
    if git("rev-parse", "HEAD").decode().strip() != data["head"]:
        raise ValueError("O agente criou um commit; a publicação deve ocorrer somente no passo final")
    changed = [p for p, h in data["hashes"].items() if digest(ROOT / p) != h]
    unexpected = set(changed) - approved
    if unexpected:
        raise ValueError("Arquivos protegidos alterados: " + ", ".join(sorted(unexpected)))
    if os.environ.get("CI_BACKUP_ONLY") == "true":
        for p in changed:
            if (ROOT / p).exists():
                raise ValueError("A limpeza de backups não deve modificar arquivos: " + p)
    else:
        for p in sorted(approved):
            path = ROOT / p
            if not path.is_file() or not path.stat().st_size:
                raise ValueError("Saída ausente/vazia: " + p)
            if path.suffix.lower() in (".m3u", ".m3u8"):
                validate_m3u(path)
                missing = set(data["epg"].get(p, [])) - set(epg_urls(path))
                if missing:
                    raise ValueError(f"{p}: fontes EPG existentes removidas: {sorted(missing)}")
            elif path.name.lower().endswith((".xml", ".xml.gz")):
                validate_xmltv(path)
            elif path.suffix.lower() == ".json":
                parsed = json.loads(path.read_text(encoding="utf-8"))
                if not parsed:
                    raise ValueError("JSON de saída vazio: " + p)
    subprocess.run(["git", "diff", "--check"], check=True)
    untracked = [p for p in git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0") if p]
    changes = sorted(set(changed) | (set(untracked) & approved))
    summary = {"valid": True, "changed_outputs": changes, "dry_run": os.environ.get("CI_DRY_RUN") == "true"}
    (STATE.parent / "validation.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("Escopo e proteção YT/EPG validados. Alterações:", changes or "nenhuma")
    if set(untracked) - approved:
        print("Arquivos auxiliares não serão publicados:", sorted(set(untracked) - approved))


def cleanup():
    data = json.loads(STATE.read_text(encoding="utf-8"))
    print("GitHub Actions acessa somente o checkout do repositório, NÃO o computador pessoal.")
    for value in data["targets"]:
        if not backup_name(value):
            raise ValueError("Arquivo não é backup: " + value)
        path = ROOT / value
        if path.is_file() and not path.is_symlink():
            path.unlink()
            print("Backup removido do checkout:", value)
    if not data["targets"]:
        print("Nenhum backup versionado encontrado; limpeza concluída sem alterações.")


if __name__ == "__main__":
    try:
        {"snapshot": snapshot, "validate": validate, "cleanup": cleanup}[sys.argv[1]]()
    except (ValueError, OSError, ET.ParseError, KeyError) as exc:
        raise SystemExit(f"::error::{exc}")
