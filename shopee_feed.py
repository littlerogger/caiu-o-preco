"""Garimpo automático da Shopee pelo Feed de Produto do painel de afiliado.

O painel de afiliado (Criativo → Feed de produto) oferece um CSV com 100 mil produtos de lojas oficiais,
atualizado todo dia. Uma vez por dia o robô baixa esse arquivo (segredo SHOPEE_FEED_URL), filtra os produtos
bons e guarda os melhores em data/shopee_candidatos.json. A cada post, escolhe o melhor que ainda não foi
publicado e monta o link de afiliado com o ID da conta (config.json → shopee.afiliado_id).
"""

import csv
import json
import math
import os
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

FEED_URL = os.environ.get("SHOPEE_FEED_URL", "").strip()
DADOS = Path(__file__).parent / "data"
ARQ_CANDIDATOS = DADOS / "shopee_candidatos.json"
ARQ_HISTORICO = DADOS / "shopee_precos.json"
GUARDAR = 600  # quantos candidatos manter por dia


def ativo() -> bool:
    return bool(FEED_URL)


def _num(v, padrao=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return padrao


def _ler(arq: Path, padrao):
    return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else padrao


def _salvar(arq: Path, dados) -> None:
    DADOS.mkdir(exist_ok=True)
    arq.write_text(json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def _baixar_feed() -> Path:
    destino = Path(tempfile.gettempdir()) / "shopee_feed.csv"
    req = urllib.request.Request(FEED_URL, headers={"User-Agent": "caiu-o-preco"})
    with urllib.request.urlopen(req, timeout=300) as r, destino.open("wb") as f:
        while bloco := r.read(1 << 20):
            f.write(bloco)
    return destino


def atualizar_candidatos(regras: dict, hoje: str) -> list[dict]:
    """Baixa o feed no máximo uma vez por dia e devolve a lista de candidatos do dia."""
    salvos = _ler(ARQ_CANDIDATOS, {})
    if salvos.get("data") == hoje:
        return salvos["itens"]

    print("Shopee: baixando o feed de produtos do dia...")
    arquivo = _baixar_feed()
    excluidas = set(regras.get("categorias_excluidas", []))
    itens = []
    with arquivo.open(encoding="utf-8-sig", newline="") as f:
        for linha in csv.DictReader(f):
            desconto = _num(linha.get("discount_percentage"))
            preco = _num(linha.get("sale_price"))
            curtidas = int(_num(linha.get("like")))
            nota = _num(linha.get("item_rating"))
            if not (regras["desconto_minimo"] <= desconto <= regras["desconto_maximo"]):
                continue
            if not (regras["preco_min"] <= preco <= regras["preco_max"]):
                continue
            if curtidas < regras["curtidas_minimas"] or nota < regras["nota_minima"]:
                continue
            if _num(linha.get("shop_rating")) < regras["nota_loja_minima"]:
                continue
            if linha.get("global_category1") in excluidas or not linha.get("product_link"):
                continue
            itens.append({
                "id": linha["itemid"],
                "produto": (linha.get("title") or "").strip(),
                "preco": preco,
                "preco_antigo": _num(linha.get("price")) or None,
                "desconto": round(desconto),
                "nota": nota,
                "curtidas": curtidas,
                "categoria": linha.get("global_category1") or "",
                "imagem": linha.get("image_link"),
                "link": linha["product_link"],
                "pontos": round(desconto * math.log10(curtidas + 10), 1),
            })
    arquivo.unlink(missing_ok=True)
    itens.sort(key=lambda i: -i["pontos"])
    itens = itens[:GUARDAR]

    # histórico de preço dos candidatos, para saber quando o preço é o menor já visto
    hist = _ler(ARQ_HISTORICO, {})
    for i in itens:
        hist.setdefault(i["id"], {})[hoje] = i["preco"]
    corte = (datetime.fromisoformat(hoje) - timedelta(days=120)).date().isoformat()
    hist = {k: {d: p for d, p in v.items() if d >= corte} for k, v in hist.items()}
    _salvar(ARQ_HISTORICO, {k: v for k, v in hist.items() if v})
    _salvar(ARQ_CANDIDATOS, {"data": hoje, "itens": itens})
    print(f"Shopee: {len(itens)} candidatos guardados para hoje.")
    return itens


def link_afiliado(link_produto: str, afiliado_id: str) -> str:
    return "https://shope.ee/an_redir?" + urllib.parse.urlencode(
        {"origin_link": link_produto, "affiliate_id": afiliado_id, "sub_id": "canal"}
    )


def escolher(regras: dict, postados: list[dict], hoje: str) -> dict | None:
    itens = atualizar_candidatos(regras, hoje)
    limite = (datetime.fromisoformat(hoje) - timedelta(days=regras["dias_sem_repetir"])).isoformat()
    recentes = {p["chave"].split(":", 1)[1] for p in postados
                if p["chave"].startswith("shopee:") and p["quando"] >= limite}
    # evita repetir a categoria dos últimos posts, para variar o canal
    ultimas = [p.get("categoria") for p in postados if p["chave"].startswith("shopee:")][-2:]
    hist = _ler(ARQ_HISTORICO, {})
    for evitar_categoria in (True, False):
        for i in itens:
            if i["id"] in recentes or (evitar_categoria and i["categoria"] in ultimas):
                continue
            dias = hist.get(i["id"], {})
            anteriores = [p for d, p in dias.items() if d < hoje]
            i["menor_preco"] = len(anteriores) >= 3 and i["preco"] < min(anteriores)
            i["link_afiliado"] = link_afiliado(i["link"], regras["afiliado_id"])
            return i
    return None
