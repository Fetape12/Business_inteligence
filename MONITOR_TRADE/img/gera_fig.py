from PIL import Image, ImageDraw, ImageFont
import matplotlib.pyplot as plt
import os

# Criar a pasta se ela não existir
os.makedirs("img", exist_ok=True)

# Criar uma imagem com fundo gradiente
largura, altura = 1600, 1000
img = Image.new("RGB", (largura, altura), color=(255, 255, 255))
draw = ImageDraw.Draw(img)

# Gradiente suave azul
for y in range(altura):
    cor = (int(220 - y * 0.08), int(230 - y * 0.08), 255)
    draw.line([(0, y), (largura, y)], fill=cor)

# Título da página
try:
    fonte = ImageFont.truetype("arial.ttf", 48)
except:
    fonte = ImageFont.load_default()

texto = "Análise de Trade no Mercado de Energia"
tamanho_texto = draw.textlength(texto, font=fonte)
x_texto = (largura - tamanho_texto) // 2
y_texto = 60
draw.text((x_texto, y_texto), texto, font=fonte, fill=(0, 51, 102))

# Icone 1: Raio amarelo dentro de um bloco
draw.rectangle([(200, 300), (300, 400)], outline="black", width=3, fill=(255, 255, 204))
draw.polygon([(250, 310), (270, 350), (230, 350), (250, 390)], fill=(255, 204, 0))

# Icone 2: Gerador com linha e arco
draw.rectangle([(1300, 300), (1400, 400)], outline="black", width=3, fill=(255, 255, 204))
draw.line([(1350, 310), (1350, 390)], fill=(255, 204, 0), width=6)
draw.arc([(1330, 350), (1370, 390)], start=0, end=180, fill=(255, 204, 0), width=4)

# Exibir e salvar imagem
plt.figure(figsize=(16, 10))
plt.imshow(img)
plt.axis('off')
plt.tight_layout()
plt.savefig("img/background.png", dpi=100, bbox_inches='tight')
plt.show()
