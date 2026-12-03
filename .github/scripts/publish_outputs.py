#!/usr/bin/env python3
"""Publish only validated outputs; dry runs deliberately do not commit/push."""
import base64
import json
import os
from pathlib import Path
import subprocess
import time


def run(*args, check=True):
    result = subprocess.run(["git", *args], text=True, capture_output=True)
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", flush=True)
    if check and result.returncode:
        raise SystemExit(f"git {args[0]} falhou (status {result.returncode}); publicação interrompida")
    return result


def main():
    state_dir = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "jctv-diagnostics"
    state = json.loads((state_dir / "inputs.json").read_text())
    validation = json.loads((state_dir / "validation.json").read_text())
    if not validation.get("valid"):
        raise SystemExit("Validação ausente/inválida")
    if os.environ.get("CI_DRY_RUN") == "true":
        print("TESTE OPERACIONAL: tarefa e saídas validadas; commit/push de conteúdo desativados.")
        return
    if os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
        print("Pull request: saídas validadas, sem publicar na ref temporária do PR.")
        return
    if not validation["changed_outputs"]:
        print("Nenhuma alteração nas saídas autorizadas para publicar.")
        return
    branch = os.environ["GITHUB_REF_NAME"]
    if os.environ.get("GITHUB_REF_TYPE") != "branch":
        raise SystemExit("Publicação permitida somente em uma branch")
    origin = run("remote", "get-url", "origin").stdout.strip().removesuffix(".git")
    expected = os.environ.get("GITHUB_SERVER_URL", "https://github.com") + "/" + os.environ["GITHUB_REPOSITORY"]
    if origin != expected:
        raise SystemExit("Origin não corresponde ao repositório deste job")
    run("config", "user.name", "github-actions[bot]")
    run("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    run("reset", "--mixed", "HEAD")
    run("add", "-A", "--", *state["targets"])
    staged = set(run("diff", "--cached", "--name-only").stdout.splitlines())
    if staged - set(state["targets"]):
        raise SystemExit("Stage contém arquivos fora do escopo")
    if not staged:
        return
    run("commit", "-m", "Atualização validada: " + os.environ.get("GITHUB_WORKFLOW", "JCTV"))
    if run("status", "--porcelain").stdout.strip():
        run("stash", "push", "--include-untracked", "-m", "CI: arquivos auxiliares não publicados")
    token = os.environ["GH_TOKEN"]
    encoded = base64.b64encode(("x-access-token:" + token).encode()).decode()
    print("::add-mask::" + encoded, flush=True)
    auth = "http.https://github.com/.extraheader=AUTHORIZATION: basic " + encoded
    for attempt in range(1, 6):
        print(f"Sincronização/push: tentativa {attempt}/5", flush=True)
        run("-c", auth, "fetch", "origin", branch)
        result = run("rebase", "origin/" + branch, check=False)
        if result.returncode:
            run("rebase", "--abort", check=False)
            raise SystemExit("Conflito real no rebase; nenhuma alteração será forçada")
        if run("-c", auth, "push", "origin", "HEAD:" + branch, check=False).returncode == 0:
            print("Saídas publicadas com sucesso.")
            return
        time.sleep(attempt * 3)
    raise SystemExit("Push falhou após 5 tentativas")


if __name__ == "__main__":
    main()
