"""Garimpo automático de ofertas na Shopee, pela Shopee Affiliate Open API (Brasil).

Precisa dos segredos SHOPEE_APP_ID e SHOPEE_SECRET (painel de afiliado → Open API).
A cada busca, o robô escolhe uma palavra-chave da lista, filtra pelas regras de config.json
(desconto, avaliação, vendas), descarta o que já foi postado e devolve a melhor oferta
com o link de afiliado pronto.
"""

import hashlib
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ENDPOINT = "https://open-api.affiliate.shopee.com.br/graphql"
APP_ID = os.environ.get("SHOPEE_APP_ID", "").strip()
SECRET = os.environ.get("SHOPEE_SECRET", "").strip()
ARQ_HISTORICO = Path(__file__).parent / "data" / "shopee_precos.json"

CAMPOS = [
    "itemId", "productName", "priceMin", "priceMax", "priceDiscountRate", "sales", "ratingStar",
    "imageUrl", "shopName", "productLink", "offerLink", "commissionRate",
]


def ativa() -> bool:
    return bool(APP_ID and SECRET)


def _chamar(consulta: str, variaveis: dict) -> dict:
    corpo = json.dumps({"query": consulta, "variables": variaveis}, separators=(",", ":"))
    ts = str(int(time.time()))
    assinatura = hashlib.sha256((APP_ID + ts + corpo + SECRET).encode()).hexdigest()
    req = urllib.request.Request(
        ENDPOINT,
        data=corpo.encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"SHA256 Credential={APP_ID}, Timestamp={ts}, Signature={assinatura}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.load(r)
    except urllib.error.HTTPError as erro:
        raise RuntimeError(f"Shopee recusou ({erro.code}): {erro.read().decode(errors='replace')[:300]}") from None


def buscar_ofertas(palavra: str | None, limite: int = 50) -> list[dict]:
    """Busca ofertas ordenadas por vendas. Se a Shopee rejeitar algum campo, tira e tenta de novo."""
    campos = list(CAMPOS)
    args = "sortType: 2, page: 1, limit: $limit" + (", keyword: $keyword" if palavra else "")
    decl = "$limit: Int" + (", $keyword: String" if palavra else "")
    variaveis = {"limit": limite, **({"keyword": palavra} if palavra else {})}
    for _ in range(len(CAMPOS)):
        consulta = f"query Busca({decl}) {{ productOfferV2({args}) {{ nodes {{ {' '.join(campos)} }} }} }}"
        resp = _chamar(consulta, variaveis)
        erros = resp.get("errors") or []
        rejeitado = next((re.search(r'Cannot query field "(\w+)"', e.get("message", "")) for e in erros), None)
        if rejeitado and rejeitado.group(1) in campos:
            print(f"Shopee não aceitou o campo {rejeitado.group(1)}; tentando sem ele.")
            campos.remove(rejeitado.group(1))
            continue
        if erros:
            raise RuntimeError(f"Shopee devolveu erro: {erros[0].get('message', erros[0])}")
        return ((resp.get("data") or {}).get("productOfferV2") or {}).get("nodes") or []
    return []


def link_curto(link_produto: str) -> str | None:
    consulta = "mutation Link($url: String!) { generateShortLink(input: {originUrl: $url, subIds: [\"canal\"]}) { shortLink } }"
    try:
        resp = _chamar(consulta, {"url": link_produto})
        return ((resp.get("data") or {}).get("generateShortLink") or {}).get("shortLink")
    except RuntimeError as erro:
        print(f"Não consegui encurtar o link: {erro}")
        return None


def _num(valor, padrao=0.0) -> float:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return padrao


def _normalizar(n: dict) -> dict | None:
    preco = _num(n.get("priceMin"))
    if preco <= 0 or not n.get("itemId"):
        return None
    desconto = _num(n.get("priceDiscountRate"))
    if 0 < desconto <= 1:  # às vezes vem como fração
        desconto *= 100
    antigo = round(preco / (1 - desconto / 100), 2) if 0 < desconto < 95 else None
    return {
        "item_id": str(n["itemId"]),
        "produto": (n.get("productName") or "").strip(),
        "preco": preco,
        "preco_antigo": antigo,
        "desconto": round(desconto),
        "vendas": int(_num(n.get("sales"))),
        "nota": _num(n.get("ratingStar")),
        "imagem": n.get("imageUrl"),
        "loja_vendedor": n.get("shopName"),
        "link_produto": n.get("productLink"),
        "link_afiliado": n.get("offerLink"),
    }


def _ler_historico() -> dict:
    if ARQ_HISTORICO.exists():
        return json.loads(ARQ_HISTORICO.read_text(encoding="utf-8"))
    return {}


def _salvar_historico(hist: dict) -> None:
    ARQ_HISTORICO.parent.mkdir(exist_ok=True)
    ARQ_HISTORICO.write_text(json.dumps(hist, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def garimpar(regras: dict, postados: list[dict], hoje: str, palavra: str | None) -> dict | None:
    """Devolve a melhor oferta nova da Shopee, ou None."""
    ofertas = [o for o in (_normalizar(n) for n in buscar_ofertas(palavra)) if o]
    print(f"Shopee: {len(ofertas)} ofertas para '{palavra or 'mais vendidos'}'.")

    # histórico de preços: guarda o menor preço visto por dia de cada item
    hist = _ler_historico()
    for o in ofertas:
        dias = hist.setdefault(o["item_id"], {})
        dias[hoje] = min(o["preco"], dias.get(hoje, o["preco"]))
    corte = (datetime.fromisoformat(hoje) - timedelta(days=120)).date().isoformat()
    hist = {item: {d: p for d, p in dias.items() if d >= corte} for item, dias in hist.items()}
    hist = {item: dias for item, dias in hist.items() if dias}  # esquece itens sem dados recentes
    _salvar_historico(hist)

    limite = (datetime.fromisoformat(hoje) - timedelta(days=regras["dias_sem_repetir"])).isoformat()
    recentes = {p["chave"].split(":", 1)[1] for p in postados
                if p["chave"].startswith("shopee:") and p["quando"] >= limite}

    candidatos = []
    for o in ofertas:
        if o["item_id"] in recentes or not o["produto"]:
            continue
        if o["desconto"] < regras["desconto_minimo"] or o["vendas"] < regras["vendas_minimas"]:
            continue
        if o["nota"] and o["nota"] < regras["nota_minima"]:
            continue
        precos = hist[o["item_id"]].values()
        o["menor_preco"] = len(precos) > 1 and o["preco"] <= min(precos)
        # pontuação: desconto pesa mais, vendas ajudam, menor preço registrado ganha bônus
        o["pontos"] = o["desconto"] * math.log10(o["vendas"] + 10) + (15 if o["menor_preco"] else 0)
        candidatos.append(o)
    if not candidatos:
        return None
    melhor = max(candidatos, key=lambda o: o["pontos"])
    if melhor.get("link_produto"):
        melhor["link_afiliado"] = link_curto(melhor["link_produto"]) or melhor["link_afiliado"]
    if not melhor.get("link_afiliado"):
        return None
    return melhor
