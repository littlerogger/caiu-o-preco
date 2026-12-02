"""Caiu o Preço: robô que publica ofertas no canal do Telegram.

A cada execução (de 15 em 15 minutos) o robô:
  1. lê as mensagens que o dono mandou no privado do bot e publica cada oferta na hora;
  2. publica a próxima oferta da fila manual (ofertas.yml), respeitando um intervalo entre posts;
  3. (opcional, desligado) publica jogos da Steam no menor preço, usando o projeto garimpo-steam.

Tudo o que já foi publicado fica em postados.json; o estado do bot fica em estado.json.
Sem a variável TELEGRAM_TOKEN, o robô só mostra no log o que faria (modo teste).
"""

import csv
import hashlib
import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

import mercadolivre
import shopee
import shopee_feed

RAIZ = Path(__file__).parent
ARQ_FILA = RAIZ / "ofertas.yml"
ARQ_POSTADOS = RAIZ / "postados.json"
ARQ_ESTADO = RAIZ / "estado.json"
ARQ_CONFIG = RAIZ / "config.json"

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
FUSO = ZoneInfo("America/Sao_Paulo")
CONFIG_PADRAO = {
    "canal": "@caiuoprecohoje",
    "dono": None,  # ID do Telegram de quem pode mandar ofertas pro bot (preenchido no primeiro /start)
    "fila_intervalo_horas": 2.5,  # tempo mínimo entre posts da fila ofertas.yml
    "fila_horario": [9, 22],  # a fila só publica entre essas horas
    "shopee": {
        "ativo": True,
        "afiliado_id": "18360530066",  # ID de afiliado (aparece como an_<ID> nos links da Shopee)
        "intervalo_horas": 2,  # tempo mínimo entre posts automáticos da Shopee
        "horario": [9, 22],
        "desconto_minimo": 30,
        "desconto_maximo": 75,  # acima disso costuma ser "de/por" inflado
        "preco_min": 15,
        "preco_max": 3000,
        "nota_minima": 4.6,
        "nota_loja_minima": 4.6,
        "curtidas_minimas": 50,  # feed: curtidas servem de termômetro de popularidade
        "vendas_minimas": 100,  # Open API
        "dias_sem_repetir": 14,
        "categorias_excluidas": ["Spare Parts and Accessories for Vehicles"],
        "palavras": [
            None, "fone bluetooth", "air fryer", "smartwatch", "carregador turbo", "garrafa térmica",
            "organizador", "caixa de som bluetooth", "mouse gamer", "luminária led", "mochila",
            "kit skincare", "panela", "tênis masculino", "tênis feminino", "power bank",
        ],
    },
    "steam_ativo": False,
    "steam_desconto_minimo": 40,
    "steam_dias_sem_repetir": 14,
}
URL_PRECOS_STEAM = "https://raw.githubusercontent.com/littlerogger/garimpo-steam/main/data/precos.csv"

AJUDA = (
    "Mande a oferta assim (uma informação por linha, em qualquer ordem):\n\n"
    "Fone JBL Tune 520BT\n"
    "199,90 de 349,90\n"
    "cupom CAIU10\n"
    "frete grátis\n"
    "https://seu-link-de-afiliado\n\n"
    "Do Mercado Livre basta o link meli.la: nome, preço e foto são lidos da página. "
    "Nas outras lojas, nome, preço e link são obrigatórios; a loja é descoberta pelo link. "
    "Do Mercado Livre, pode colar o texto do botão \"Copiar informação\" e acrescentar o nome e o preço. "
    "Se mandar uma foto com esse texto na legenda, ela vai junto no post."
)


# ---------- utilidades ----------

def agora() -> datetime:
    return datetime.now(FUSO)


def brl(valor: float) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def ler_json(arq: Path, padrao):
    if arq.exists():
        return json.loads(arq.read_text(encoding="utf-8"))
    return padrao


def salvar_json(arq: Path, dados) -> None:
    arq.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ler_config() -> dict:
    arquivo = ler_json(ARQ_CONFIG, {})
    config = {**CONFIG_PADRAO, **arquivo}
    # junta as regras da Shopee campo a campo, para opções novas valerem mesmo com config.json antigo
    config["shopee"] = {**CONFIG_PADRAO["shopee"], **arquivo.get("shopee", {})}
    return config


def chave_oferta(oferta: dict) -> str:
    base = f"{oferta.get('link', '')}|{oferta.get('preco', '')}"
    return "oferta:" + hashlib.sha1(base.encode()).hexdigest()[:12]


def loja_pelo_link(link: str) -> str | None:
    host = urllib.parse.urlparse(link).netloc.lower()
    if any(d in host for d in ("mercadolivre", "mercadolibre", "meli.la", "mlb.")):
        return "Mercado Livre"
    if any(d in host for d in ("shopee", "shope.ee")):
        return "Shopee"
    if any(d in host for d in ("amazon", "amzn.")):
        return "Amazon"
    return None


# ---------- leitura das mensagens do dono ----------

PRECO = re.compile(r"(?<![\d%])(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2}|\d+\.\d{2}|\d+)(?![\d%])")


def valor(texto: str) -> float:
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    return float(texto)


def interpretar_oferta(texto: str) -> tuple[dict | None, str]:
    """Transforma a mensagem do dono numa oferta. Devolve (oferta, erro)."""
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    oferta: dict = {}
    sobras = []
    for linha in linhas:
        url = re.search(r"https?://\S+", linha)
        baixa = linha.lower()
        # texto do botão "Copiar informação" do Mercado Livre
        if "cole este texto" in baixa:
            codigo = re.search(r":\s*([A-Z0-9]{4,}-[A-Z0-9]{3,})", linha)
            if codigo:
                oferta["codigo_ml"] = codigo.group(1)
            continue
        if "ou acesse o link" in baixa:
            continue
        if url:
            oferta.setdefault("link", url.group(0).rstrip(").,"))
            continue
        if baixa.startswith("cupom"):
            oferta["cupom"] = linha.split(maxsplit=1)[1].strip(" :") if " " in linha else ""
            continue
        if "preco" not in oferta and re.search(r"\d", linha) and (
            "r$" in baixa or re.fullmatch(r"[\sR$\d.,dDeEpoOrPOR:/-]+", linha)
        ):
            numeros = [valor(n) for n in PRECO.findall(linha.replace("R$", " "))]
            numeros = [n for n in numeros if n > 0]
            if numeros:
                oferta["preco"] = min(numeros)
                if len(numeros) > 1 and max(numeros) > min(numeros):
                    oferta["preco_antigo"] = max(numeros)
                continue
        sobras.append(linha)

    if sobras:
        oferta["produto"] = sobras[0]
        if len(sobras) > 1:
            oferta["obs"] = " · ".join(sobras[1:])
    if oferta.get("link"):
        oferta["loja"] = loja_pelo_link(oferta["link"]) or "Loja"
        if oferta["loja"] == "Mercado Livre" and not (oferta.get("produto") and oferta.get("preco")):
            try:
                da_pagina = mercadolivre.completar(oferta["link"])
            except Exception as erro:
                print(f"Mercado Livre: não consegui ler o link ({type(erro).__name__}).")
                da_pagina = {}
            for campo in ("produto", "preco", "preco_antigo"):
                if not oferta.get(campo) and da_pagina.get(campo):
                    oferta[campo] = da_pagina[campo]

    faltando = [nome for campo, nome in (("produto", "nome do produto"), ("preco", "preço"), ("link", "link"))
                if not oferta.get(campo)]
    if faltando:
        return None, "Não entendi a oferta: faltou " + ", ".join(faltando) + ".\n\n" + AJUDA
    return oferta, ""


# ---------- montagem dos posts ----------

def texto_oferta(o: dict) -> str:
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
    if o.get("codigo_ml"):
        linhas.append(f"🔎 No app, busque: <code>{html.escape(str(o['codigo_ml']))}</code>")
    if o.get("obs"):
        obs = html.escape(str(o["obs"]))
        linhas.append(obs if obs.startswith(("⭐", "🔥")) else f"✨ {obs}")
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
    return "\n".join([
        "📉 <b>CAIU O PREÇO!</b>", "",
        f"🎮 <b>{html.escape(j['jogo'])}</b>",
        f"De <s>{brl(j['preco_original'])}</s> por <b>{brl(j['preco'])}</b> (-{j['desconto']}%)",
        "🔥 Menor preço que já registramos", "🏪 Steam", "",
        f'👉 <a href="{link}">Ver na Steam</a>', "", "#steam #jogos #promoção",
    ])


# ---------- Telegram ----------

def telegram(metodo: str, campos: dict) -> dict:
    url = f"https://api.telegram.org/bot{TOKEN}/{metodo}"
    corpo = urllib.parse.urlencode(
        {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in campos.items()}
    ).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=corpo), timeout=40) as r:
            return json.load(r)
    except urllib.error.HTTPError as erro:
        detalhe = erro.read().decode(errors="replace")
        raise RuntimeError(f"Telegram recusou ({erro.code}): {detalhe}") from None


def publicar(canal: str, texto: str, foto: str | None = None, link: str | None = None) -> None:
    if not TOKEN:
        print("---- MODO TESTE: este post seria publicado ----")
        print(texto)
        print(f"[foto: {foto}]" if foto else "")
        return
    if foto:
        try:
            telegram("sendPhoto", {"chat_id": canal, "photo": foto, "caption": texto, "parse_mode": "HTML"})
            return
        except RuntimeError as erro:
            print(f"Falha ao enviar com foto, mandando só texto. {erro}")
    campos = {"chat_id": canal, "text": texto, "parse_mode": "HTML"}
    if link:  # a prévia do link mostra a foto do produto
        campos["link_preview_options"] = {"url": link, "prefer_large_media": True, "show_above_text": True}
    telegram("sendMessage", campos)


def responder(chat_id: int, texto: str) -> None:
    if TOKEN:
        telegram("sendMessage", {"chat_id": chat_id, "text": texto, "disable_web_page_preview": True})


# ---------- fontes de ofertas ----------

def processar_privado(config: dict, estado: dict, postados: list[dict]) -> tuple[int, bool]:
    """Lê o privado do bot. Devolve (posts publicados, se a config mudou)."""
    if not TOKEN:
        return 0, False
    resp = telegram("getUpdates", {"offset": estado.get("ultimo_update", 0) + 1, "timeout": 0,
                                   "allowed_updates": ["message"]})
    publicados, config_mudou = 0, False
    atualizacoes = resp.get("result", [])
    rascunho = estado.get("rascunho")
    if rascunho and not atualizacoes and config["dono"]:
        # tenta de novo uma oferta incompleta que ficou guardada (ex.: só o link)
        estado.pop("rascunho")
        atualizacoes = [{"update_id": estado.get("ultimo_update", 0), "message": {
            "chat": {"id": config["dono"], "type": "private"}, "text": rascunho["texto"],
            **({"photo": [{"file_id": rascunho["foto"]}]} if rascunho.get("foto") else {})}}]
    for upd in atualizacoes:
        estado["ultimo_update"] = upd["update_id"]
        msg = upd.get("message") or {}
        chat = msg.get("chat", {})
        tipo = next((k for k in upd if k != "update_id"), "?")
        print(f"Atualização recebida: {tipo}, chat {chat.get('type', '-')}")  # sem conteúdo, o log é público
        if chat.get("type") != "private":
            continue
        remetente = chat["id"]
        texto = (msg.get("text") or msg.get("caption") or "").strip()

        if config["dono"] is None and texto.startswith("/start"):
            config["dono"] = remetente
            config_mudou = True
            responder(remetente, "✅ Pronto! Agora só você pode mandar ofertas pra mim.\n\n" + AJUDA)
            continue
        if remetente != config["dono"]:
            responder(remetente, "Este bot publica as ofertas do canal t.me/" + config["canal"].lstrip("@") + " 📉")
            continue
        if texto.startswith("/"):
            responder(remetente, AJUDA)
            continue

        # junta com a mensagem anterior incompleta (ex.: link numa mensagem, nome e preço na outra)
        rascunho = estado.get("rascunho")
        if rascunho and time.time() - rascunho["quando"] < 30 * 60:
            texto = rascunho["texto"] + "\n" + texto
            foto_anterior = rascunho.get("foto")
        else:
            foto_anterior = None
        estado.pop("rascunho", None)

        foto = msg["photo"][-1]["file_id"] if msg.get("photo") else foto_anterior
        oferta, erro = interpretar_oferta(texto)
        if not oferta:
            estado["rascunho"] = {"texto": texto, "quando": time.time(), "foto": foto}
            responder(remetente, erro.split("\n\n")[0] + " Pode mandar o que falta numa nova mensagem que eu junto.")
            continue
        try:
            publicar(config["canal"], texto_oferta(oferta), foto, oferta["link"])
        except RuntimeError as falha:
            responder(remetente, f"❌ Não consegui publicar: {falha}")
            continue
        postados.append({"chave": chave_oferta(oferta), "titulo": oferta["produto"], "preco": oferta["preco"],
                         "origem": "privado", "quando": agora().isoformat(timespec="minutes")})
        responder(remetente, f"✅ Publicado no canal: {oferta['produto']} por {brl(oferta['preco'])}")
        publicados += 1
    return publicados, config_mudou


def proxima_da_fila(config: dict, postados: list[dict]) -> dict | None:
    if not ARQ_FILA.exists():
        return None
    inicio, fim = config["fila_horario"]
    if not (inicio <= agora().hour < fim):
        return None
    da_fila = [p["quando"] for p in postados if p.get("origem") == "fila"]
    if da_fila:
        ultimo = datetime.fromisoformat(max(da_fila))
        if agora() - ultimo < timedelta(hours=config["fila_intervalo_horas"]):
            return None
    dados = yaml.safe_load(ARQ_FILA.read_text(encoding="utf-8")) or {}
    ja = {p["chave"] for p in postados}
    for o in dados.get("ofertas") or []:
        if not o.get("loja") and o.get("link"):
            o["loja"] = loja_pelo_link(str(o["link"])) or "Loja"
        faltando = [c for c in ("produto", "preco", "link") if not o.get(c)]
        if faltando:
            print(f"Oferta da fila ignorada, falta {', '.join(faltando)}.")
            continue
        if chave_oferta(o) not in ja:
            return o
    return None


def melhor_jogo_steam(config: dict, postados: list[dict]) -> dict | None:
    req = urllib.request.Request(URL_PRECOS_STEAM, headers={"User-Agent": "caiu-o-preco"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            linhas = list(csv.DictReader(io.StringIO(r.read().decode("utf-8"))))
    except Exception as erro:
        print(f"Não consegui ler os preços da Steam: {erro}")
        return None
    if not linhas:
        return None
    ultimo_dia = max(l["data"] for l in linhas)
    menor: dict[str, float] = {}
    for l in linhas:
        menor[l["appid"]] = min(float(l["preco"]), menor.get(l["appid"], float(l["preco"])))
    limite = (agora() - timedelta(days=config["steam_dias_sem_repetir"])).isoformat()
    recentes = {p["chave"].split(":", 1)[1]: p["preco"] for p in postados
                if p["chave"].startswith("steam:") and p["quando"] >= limite}
    candidatos = []
    for l in linhas:
        if l["data"] != ultimo_dia:
            continue
        j = {"appid": l["appid"], "jogo": l["jogo"], "preco": float(l["preco"]),
             "preco_original": float(l["preco_original"]), "desconto": int(l["desconto"])}
        if j["desconto"] < config["steam_desconto_minimo"] or j["preco"] > menor[j["appid"]]:
            continue
        if j["appid"] in recentes and j["preco"] >= recentes[j["appid"]]:
            continue
        candidatos.append(j)
    candidatos.sort(key=lambda j: (-j["desconto"], j["preco"]))
    return candidatos[0] if candidatos else None


def postar_shopee(config: dict, postados: list[dict], estado: dict) -> int:
    """Posta uma oferta automática da Shopee, pela Open API (se houver chaves) ou pelo feed de produtos."""
    regras = config["shopee"]
    if not regras.get("ativo"):
        return 0
    if not (shopee.ativa() or shopee_feed.ativo()):
        print("Shopee: aguardando SHOPEE_FEED_URL (ou as chaves da Open API).")
        return 0
    inicio, fim = regras["horario"]
    if not (inicio <= agora().hour < fim):
        return 0
    da_shopee = [p["quando"] for p in postados if p["chave"].startswith("shopee:")]
    if da_shopee and agora() - datetime.fromisoformat(max(da_shopee)) < timedelta(hours=regras["intervalo_horas"]):
        return 0

    hoje = agora().date().isoformat()
    try:
        if shopee.ativa():
            palavras = regras["palavras"] or [None]
            vez = estado.get("shopee_vez", 0)
            estado["shopee_vez"] = vez + 1  # cada busca usa a próxima palavra da lista
            o = shopee.garimpar(regras, postados, hoje, palavras[vez % len(palavras)])
            if o:
                o["id"] = o["item_id"]
        else:
            o = shopee_feed.escolher(regras, postados, hoje)
    except Exception as erro:  # falha da Shopee não pode derrubar o resto do robô
        print(f"Shopee: {erro}")
        return 0
    if not o:
        print("Shopee: nenhuma oferta nova passou nas regras agora.")
        return 0

    nome = o["produto"] if len(o["produto"]) <= 90 else o["produto"][:87].rstrip() + "…"
    extras = []
    if o.get("nota"):
        extras.append(f"⭐ {o['nota']:.1f}".replace(".", ","))
    if o.get("vendas"):
        extras.append(f"{o['vendas']:,} vendidos".replace(",", "."))
    if o.get("menor_preco"):
        extras.append("🔥 menor preço que já registramos")
    oferta = {"produto": nome, "preco": o["preco"], "preco_antigo": o.get("preco_antigo"), "loja": "Shopee",
              "link": o["link_afiliado"], "obs": " · ".join(extras)}
    publicar(config["canal"], texto_oferta(oferta), o.get("imagem"), o["link_afiliado"])
    postados.append({"chave": f"shopee:{o['id']}", "titulo": nome, "preco": o["preco"],
                     "categoria": o.get("categoria"), "origem": "shopee",
                     "quando": agora().isoformat(timespec="minutes")})
    return 1


def main() -> int:
    config = ler_config()
    estado = ler_json(ARQ_ESTADO, {"ultimo_update": 0})
    postados = ler_json(ARQ_POSTADOS, [])

    publicados, config_mudou = processar_privado(config, estado, postados)

    oferta = proxima_da_fila(config, postados)
    if oferta:
        publicar(config["canal"], texto_oferta(oferta), oferta.get("imagem") or None, str(oferta["link"]))
        postados.append({"chave": chave_oferta(oferta), "titulo": str(oferta["produto"]),
                         "preco": float(oferta["preco"]), "origem": "fila",
                         "quando": agora().isoformat(timespec="minutes")})
        publicados += 1

    publicados += postar_shopee(config, postados, estado)

    if config["steam_ativo"] and agora().hour in (10, 16, 20):
        jogo = melhor_jogo_steam(config, postados)
        if jogo:
            capa = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{jogo['appid']}/header.jpg"
            publicar(config["canal"], texto_oferta_steam(jogo), capa)
            postados.append({"chave": f"steam:{jogo['appid']}", "titulo": jogo["jogo"], "preco": jogo["preco"],
                             "origem": "steam", "quando": agora().isoformat(timespec="minutes")})
            publicados += 1

    if TOKEN:
        salvar_json(ARQ_POSTADOS, postados)
        salvar_json(ARQ_ESTADO, estado)
        if config_mudou:
            salvar_json(ARQ_CONFIG, config)
    print(f"{publicados} post(s) {'publicado(s)' if TOKEN else 'simulado(s)'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
