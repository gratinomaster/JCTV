#!/usr/bin/env python3
"""Run OpenCode in CI without prompts, implicit paid models or false success."""
import json
import os
from pathlib import Path
import subprocess
import sys

MODEL = "opencode/deepseek-v4.1-flash-free"


def main():
    args = sys.argv[1:]
    clean = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-m", "--model", "--format"):
            index += 2
            continue
        if arg in ("--standalone", "--auto"):
            index += 1
            continue
        clean.append(arg)
        index += 1
    if not clean:
        raise SystemExit("Prompt ausente")
    targets = os.environ.get("CI_TARGETS", "").strip()
    boundary = (
        "\n\nRegras deste job CI: trabalhe somente no checkout atual. "
        "Nunca altere YT.m3u8. Preserve todas as fontes EPG que já existem nos cabeçalhos. "
        "Não invente programas, links, nomes ou tvg-ids. Não execute git commit, git push, "
        "git pull ou git rebase: a publicação será feita pelo workflow depois da validação. "
        "Não escreva scripts, prompts ou relatórios auxiliares dentro do checkout; use /tmp. "
        "Se uma fonte exigir login ou não funcionar, informe o problema, não finja ter testado. "
        "A ferramenta websearch está desativada em CI porque requer seleção interativa de provedor. "
        "Pesquise e leia fontes reais via webfetch, requests/curl ou navegador headless, sem pedir entrada humana. "
        "Uma página HTML de canal, login ou vídeo não é um link de transmissão e nunca deve entrar no M3U. "
        "Não instale nem selecione modelos pagos."
    )
    if targets:
        boundary += " Somente estes arquivos são saídas autorizadas: " + targets.replace("\n", ", ") + "."
    clean[-1] += boundary
    log_dir = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "jctv-diagnostics"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / "opencode.jsonl"
    command = ["opencode", "run", "--standalone", "--auto", "-m", MODEL, "--format", "json", *clean]
    errors = []
    finished = False
    with log.open("a", encoding="utf-8") as handle:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=None, text=True, bufsize=1)
        try:
            for line in process.stdout:
                handle.write(line)
                handle.flush()
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    print(line.rstrip(), flush=True)
                    continue
                kind = event.get("type", "")
                part = event.get("part", {})
                if kind == "error":
                    errors.append(event)
                    print("::error::" + json.dumps(event, ensure_ascii=False), flush=True)
                elif kind == "text":
                    print(part.get("text", ""), flush=True)
                elif kind == "tool_use":
                    tool = part.get("tool", "tool")
                    state = part.get("state", {})
                    print(f"OpenCode: {tool} — {state.get('status', 'executando')}", flush=True)
                    if state.get("status") == "error":
                        print(str(state.get("error", ""))[:2000], flush=True)
                elif kind == "step_finish":
                    finished = True
                    print(f"OpenCode: etapa concluída ({part.get('reason')}); custo {part.get('cost')}", flush=True)
            code = process.wait()
        except BaseException:
            process.terminate()
            process.wait()
            raise
    if code:
        raise SystemExit(code)
    if errors or not finished:
        raise SystemExit("OpenCode não concluiu uma resposta válida; consulte opencode.jsonl")


if __name__ == "__main__":
    main()
