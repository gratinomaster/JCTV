# ================================
# 1. Instalar OpenCode V2
# ================================
!curl -fsSL https://opencode.ai/v2/install | bash

# ================================
# 2. Definir executável
# ================================
opencode = "/root/.opencode/bin/opencode"

# ================================
# 3. Verificar instalação
# ================================
!{opencode} --version

# ================================
# 4. Fazer pergunta
# ================================
pergunta = """
oi


"""

print("Pergunta:", pergunta)
print("\nResposta do OpenCode:\n")

# Executar com o modelo deepseek-v4.1-flash-free do OpenCode
!{opencode} run -m opencode/deepseek-v4.1-flash-free "{pergunta}"
