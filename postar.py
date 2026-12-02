"""Caiu o Preço: publica ofertas no canal do Telegram.

A cada execução o robô publica:
  1. a próxima oferta da fila manual (ofertas.yml), se houver;
  2. um jogo da Steam que chegou ao menor preço registrado pelo projeto garimpo-steam.

Tudo o que já foi publicado fica em postados.json, para não repetir.
Sem a variável TELEGRAM_TOKEN, o robô só mostra no log o que publicaria (modo teste).
"""

import csv
import hashlib
import html
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

RAIZ = Path(__file__).parent
ARQ_FILA = RAIZ / "ofertas.yml"
ARQ_POSTADOS = RAIZ / "postados.json"

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CANAL = os.environ.get("TELEGRAM_CANAL", "@caiuoprecohoje").strip()
URL_PRECOS_STEAM = "https://raw.githubusercontent.com/littlerogger/garimpo-steam/main/data/precos.csv"

DESCONTO_MINIMO_STEAM = 40  # só posta jogo com pelo menos esse desconto
DIAS_SEM_REPETIR = 14  # não repete o mesmo jogo nesse intervalo, a não ser que caia mais
FUSO = ZoneInfo("America/Sao_Paulo")


def agora() -> datetime:
    return datetime.now(FUSO)


def brl(valor: float) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def ler_postados() -> list[dict]:
    if ARQ_POSTADOS.exists():
        return json.loads(ARQ_POSTADOS.read_text(encoding="utf-8"))
    return []


def salvar_postados(postados: list[dict]) -> None:
    ARQ_POSTADOS.write_text(json.dumps(postados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def chave_manual(oferta: dict) -> str:
    base = f"{oferta.get('link', '')}|{oferta.get('preco', '')}"
    return "manual:" + hashlib.sha1(base.encode()).hexdigest()[:12]


# ---------- montagem dos posts ----------

def texto_oferta_manual(o: dict) -> str:
    linhas = ["📉 <b>CAIU O PREÇO!</b>", "", f"🛒 <b>{html.escape(str(o['produto']))}</b>"]
    preco = float(o["preco"])
    antigo = o.get("preco_antigo")
    if antigo and float(antigo) > preco:
        antigo = float(antigo)
        desconto = round((1 - preco / antigo) * 100)
        linhas.append(f"De <s>{brl(antigo)}</s> por <b>{brl(preco)}</b> (-{desconto}%)")
    else:
        linhas.append(f"Por <b>{brl(preco)}</b>")
    if o.get("cupom"):
        linhas.append(f"🎟️ Cupom: <code>{html.escape(str(o['cupom']))}</code>")
    if o.get("obs"):
        linhas.append(f"✨ {html.escape(str(o['obs']))}")
    linhas += [
        f"🏪 {html.escape(str(o['loja']))}",
        "",
        f'👉 <a href="{html.escape(str(o["link"]), quote=True)}">Ver oferta</a>',
        "",
        "<i>Link de afiliado: você não paga nada a mais e ajuda o canal.</i>",
    ]
    return "\n".join(linhas)


def texto_oferta_steam(j: dict) -> str:
    link = f"https://store.steampowered.com/app/{j['appid']}"
    return "\n".join(
        [
            "📉 <b>CAIU O PREÇO!</b>",
            "",
            f"🎮 <b>{html.escape(j['jogo'])}</b>",
            f"De <s>{brl(j['preco_original'])}</s> por <b>{brl(j['preco'])}</b> (-{j['desconto']}%)",
            "🔥 Menor preço que já registramos",
            "🏪 Steam",
            "",
            f'👉 <a href="{link}">Ver na Steam</a>',
            "",
            "#steam #jogos #promoção",
        ]
    )


# ---------- fontes de ofertas ----------

def proxima_manual(postados: list[dict]) -> dict | None:
    if not ARQ_FILA.exists():
        return None
    dados = yaml.safe_load(ARQ_FILA.read_text(encoding="utf-8")) or {}
    ja = {p["chave"] for p in postados}
    for o in dados.get("ofertas") or []:
        faltando = [c for c in ("produto", "loja", "preco", "link") if not o.get(c)]
        if faltando:
            print(f"Oferta ignorada, falta {', '.join(faltando)}: {o}")
            continue
        if chave_manual(o) not in ja:
            return o
    return None


def baixar(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "caiu-o-preco"})
    for tentativa in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as erro:
            if tentativa == 2:
                raise
            print(f"Falha ao baixar {url} ({erro}), tentando de novo...")
            time.sleep(5)
    raise RuntimeError("inalcançável")


def melhor_jogo_steam(postados: list[dict]) -> dict | None:
    try:
        texto = baixar(URL_PRECOS_STEAM).decode("utf-8")
    except Exception as erro:
        print(f"Não consegui ler os preços da Steam: {erro}")
        return None
    linhas = list(csv.DictReader(io.StringIO(texto)))
    if not linhas:
        return None
    ultimo_dia = max(l["data"] for l in linhas)

    menor: dict[str, float] = {}
    for l in linhas:
        p = float(l["preco"])
        menor[l["appid"]] = min(p, menor.get(l["appid"], p))

    limite = (agora() - timedelta(days=DIAS_SEM_REPETIR)).isoformat()
    recentes: dict[str, float] = {}
    for p in postados:
        if p["chave"].startswith("steam:") and p["quando"] >= limite:
            appid = p["chave"].split(":", 1)[1]
            recentes[appid] = min(p["preco"], recentes.get(appid, p["preco"]))

    candidatos = []
    for l in linhas:
        if l["data"] != ultimo_dia:
            continue
        j = {
            "appid": l["appid"],
            "jogo": l["jogo"],
            "preco": float(l["preco"]),
            "preco_original": float(l["preco_original"]),
            "desconto": int(l["desconto"]),
        }
        if j["desconto"] < DESCONTO_MINIMO_STEAM or j["preco"] > menor[j["appid"]]:
            continue
        if j["appid"] in recentes and j["preco"] >= recentes[j["appid"]]:
            continue  # já postado recentemente por esse preço ou menos
        candidatos.append(j)
    candidatos.sort(key=lambda j: (-j["desconto"], j["preco"]))
    return candidatos[0] if candidatos else None


# ---------- Telegram ----------

def telegram(metodo: str, campos: dict) -> dict:
    url = f"https://api.telegram.org/bot{TOKEN}/{metodo}"
    corpo = urllib.parse.urlencode(campos).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=corpo), timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as erro:
        detalhe = erro.read().decode(errors="replace")
        raise RuntimeError(f"Telegram recusou ({erro.code}): {detalhe}") from None


def publicar(texto: str, imagem: str | None) -> None:
    if not TOKEN:
        print("---- MODO TESTE (sem TELEGRAM_TOKEN): este post seria publicado ----")
        print(texto)
        if imagem:
            print(f"[imagem: {imagem}]")
        print("--------------------------------------------------------------------")
        return
    if imagem:
        try:
            telegram("sendPhoto", {"chat_id": CANAL, "photo": imagem, "caption": texto, "parse_mode": "HTML"})
            return
        except RuntimeError as erro:
            print(f"Falha ao enviar com imagem, mandando só texto. {erro}")
    telegram(
        "sendMessage",
        {"chat_id": CANAL, "text": texto, "parse_mode": "HTML", "disable_web_page_preview": "false"},
    )


def main() -> int:
    postados = ler_postados()
    publicou = 0

    oferta = proxima_manual(postados)
    if oferta:
        publicar(texto_oferta_manual(oferta), oferta.get("imagem") or None)
        postados.append(
            {"chave": chave_manual(oferta), "titulo": str(oferta["produto"]),
             "preco": float(oferta["preco"]), "quando": agora().isoformat(timespec="minutes")}
        )
        publicou += 1
    else:
        print("Fila manual vazia.")

    jogo = melhor_jogo_steam(postados)
    if jogo:
        imagem = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{jogo['appid']}/header.jpg"
        publicar(texto_oferta_steam(jogo), imagem)
        postados.append(
            {"chave": f"steam:{jogo['appid']}", "titulo": jogo["jogo"],
             "preco": jogo["preco"], "quando": agora().isoformat(timespec="minutes")}
        )
        publicou += 1
    else:
        print("Nenhum jogo da Steam novo no menor preço agora.")

    if TOKEN:
        salvar_postados(postados)
    print(f"{publicou} post(s) {'publicado(s)' if TOKEN else 'simulado(s)'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
