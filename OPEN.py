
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
          sobre NEWSWORLDNOVOS.m3u
          veja quais canais estão offline e veja se consegue novos links online
          coloque os canais na ordem do line-up do tdt
          adcione 2 canais do mesmo estilo dos que já estão na lista, canal de mais relevancia, tv aberta caso for necessario
          adcione tvg-logo em canais que estejam sem ou invalidos
          exclua os canais offline, teste com ffmpeg
          remova #extinf que não tenham links dos canais
          teste os links para não me deixar usar links com virus
          corrija caso o epg não funcione nos canais corretamente
          substitua logos quebrados, inválidos, desatualizados ou inacessíveis
          veja se todos os canais estão com tvg-id funcionando com o epg que está na lista
          tvg-id reais e não inventados e coloque o .xml ou .xml.gz e teste para ver se ele tem a programação de hoje
          não salve o .py que for gerado
          o link do epg deve começar com https
          abra um navegador e teste o link dos epgs, eles tem que funcionar em qualquer lugar não só aqui
          não use tvg-ids inventados, apenas reais
          se o arquivo .m3u não tiver nenhum epg de programação, coloque o que seja apropriado e tenha a programação do dia de hoje, caso haja mais de um divida com virgulas
          use leitor de imagens para ver se o tvg logo está correto
          não quero .svg
          o logo das emissoras tem que ser atual
          veja se não tem nenhum canal com nome errado, tipo telefe e o link transmite a america por exemplo, caso encontre corrija, assista ao primeiro frame para ver se é o canal certo, veja se cada canal está exibindo o logo dele para ver se está correto o nome do canal, mas antes pesquise se os links já tem algum titulo em algum site na internet, de forma a saber o titulo de cada canal, sabe?
          não gosto de i.imgur.com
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
