"""Completa ofertas do Mercado Livre a partir do link de afiliado (meli.la).

O link de afiliado abre a página social do afiliado com o produto em destaque. Dela o robô tira o nome
(og:title), a foto (og:image) e o preço atual e anterior do card do produto.
"""

import html
import re
import urllib.request

AGENTE = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"


def _meta(pagina: str, nome: str) -> str | None:
    m = re.search(rf'property="{nome}" content="([^"]*)"', pagina) or re.search(
        rf'content="([^"]*)"[^>]*property="{nome}"', pagina)
    return html.unescape(m.group(1)).strip() if m else None


def _valor_brl(texto: str) -> float | None:
    m = re.search(r"R\$\s*([\d.]+(?:,\d{1,2})?)", texto)
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def completar(link: str) -> dict:
    """Devolve {produto, preco, preco_antigo, imagem} com o que conseguir ler da página."""
    req = urllib.request.Request(link, headers={"User-Agent": AGENTE, "Accept-Language": "pt-BR,pt;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        pagina = r.read().decode("utf-8", errors="ignore")

    titulo = _meta(pagina, "og:title") or ""
    nome = re.sub(r"\s*-\s*R\$\s*[\d.,]+\s*$", "", titulo).strip()
    dados: dict = {}
    if nome:
        dados["produto"] = nome
    if imagem := _meta(pagina, "og:image"):
        dados["imagem"] = imagem
    preco_titulo = _valor_brl(titulo)

    # o card do produto em destaque vem num JSON da página: nome, depois o bloco de preço
    if nome:
        for m in re.finditer(re.escape(nome[:40]), pagina):
            trecho = pagina[m.start(): m.start() + 4000]
            atual = re.search(r'"current_price":\{"value":([\d.]+)', trecho)
            if not atual:
                continue
            dados["preco"] = float(atual.group(1))
            anterior = re.search(r'"previous_price":\{"value":([\d.]+)', trecho[: atual.end()])
            if anterior and float(anterior.group(1)) > dados["preco"]:
                dados["preco_antigo"] = float(anterior.group(1))
            break
    if "preco" not in dados and preco_titulo:
        dados["preco"] = preco_titulo
    return dados
