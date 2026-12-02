# 📉 Caiu o Preço

Robô que publica ofertas e cupons do **Mercado Livre, Shopee e Amazon** no canal do Telegram
**[Caiu o Preço](https://t.me/caiuoprecohoje)**.

## Como publicar uma oferta

**Pelo privado do bot (o jeito rápido):** mande para o [@CaiuOPrecoHojeBot](https://t.me/CaiuOPrecoHojeBot)
uma mensagem assim:

```
Fone JBL Tune 520BT
199,90 de 349,90
cupom CAIU10
frete grátis
https://seu-link-de-afiliado
```

Do Mercado Livre basta mandar o link `meli.la`: o robô lê nome, preço e foto da página. Nas outras lojas, nome,
preço e link são obrigatórios; a loja é descoberta pelo link. Também dá pra colar o
texto do botão **Copiar informação** e só acrescentar o nome e o preço. Se mandar uma foto com esse texto na
legenda, ela vai junto. Em até 15 minutos o robô monta o post, publica no canal e te confirma no privado.

**Automático, pela Shopee:** uma vez por dia o robô baixa o Feed de Produto do painel de afiliado (100 mil
produtos de lojas oficiais), filtra os melhores e publica um a cada 2 horas, com o link de afiliado da conta.
Se as chaves da Shopee Affiliate Open API forem configuradas, ele passa a buscar pela API, uma oferta a cada 2 horas (entre 9h e 22h), alternando palavras-chave. Só entra produto com pelo menos 30% de
desconto, 100 vendas e nota 4,5, que não tenha sido postado nos últimos 14 dias. O link de afiliado é gerado pela
própria API, e o histórico de preços fica em [`data/shopee_precos.json`](data) para marcar quando o preço é o
menor já registrado. Regras e palavras-chave ficam em [`config.json`](config.json).

**Pela fila:** adicione ofertas no [`ofertas.yml`](ofertas.yml). O robô publica uma a cada 2h30, entre 9h e 22h.

## Como funciona

- O workflow [`postar.yml`](.github/workflows/postar.yml) roda de 15 em 15 minutos no GitHub Actions.
- [`postar.py`](postar.py) lê o privado do bot, interpreta a oferta, monta o post e publica no canal.
- Só o dono do canal pode mandar ofertas: o primeiro `/start` enviado ao bot fica registrado em
  [`config.json`](config.json).
- Tudo o que foi publicado fica em [`postados.json`](postados.json), para nada sair repetido.

## Configuração

Segredos do repositório (**Settings → Secrets and variables → Actions**):

- `TELEGRAM_TOKEN`: token do bot. Sem ele, o robô roda em modo teste e não envia nada.
- `SHOPEE_FEED_URL`: link do CSV em **Criativo → Feed de produto** no painel de afiliado da Shopee.
- `SHOPEE_APP_ID` e `SHOPEE_SECRET` (opcional): chaves da Open API do Shopee Afiliados.

As demais opções estão em [`config.json`](config.json): canal, intervalo da fila e postagens da Steam
(desligadas por padrão).

> Os links publicados no canal são de afiliado: quem compra por eles não paga nada a mais, e o canal recebe uma
> pequena comissão.
