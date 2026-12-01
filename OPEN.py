
import os
import subprocess
import shutil

# ================================
# 1. Instalar OpenCode V2
# ================================
print("Instalando OpenCode V2...", flush=True)

subprocess.run(
    "curl -fsSL https://opencode.ai/v2/install | bash",
    shell=True,
    check=True
)

# ================================
# 2. Definir executável
# ================================
candidatos = [
    os.path.expanduser("~/.opencode/bin/opencode"),
    os.path.expanduser("~/.local/bin/opencode"),
]

opencode = next(
    (caminho for caminho in candidatos if os.path.isfile(caminho)),
    shutil.which("opencode")
)

if not opencode:
    raise FileNotFoundError("Executável OpenCode não encontrado.")

print("Executável:", opencode)

# ================================
# 3. Verificar instalação
# ================================
subprocess.run(
    [opencode, "--version"],
    check=True
)

# ================================
# 4. Fazer pergunta
# ================================
pergunta = """
oi
"""

print("Pergunta:", pergunta)
print("\nResposta do OpenCode:\n", flush=True)

# ================================
# 5. Executar OpenCode
# ================================
subprocess.run(
    [
        opencode,
        "run",
        "-m",
        "opencode/deepseek-v4.1-flash-free",
        pergunta
    ],
    check=True
)

print("\nOpenCode finalizado com sucesso!")
