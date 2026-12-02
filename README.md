# 📉 Caiu o Preço

Robô que publica ofertas e cupons no canal do Telegram **[Caiu o Preço](https://t.me/caiuoprecohoje)**.

Cinco vezes por dia (10h, 13h, 16h, 19h e 21h30, horário de Brasília) um robô no GitHub Actions:

1. publica a próxima oferta da fila manual ([`ofertas.yml`](ofertas.yml));
2. publica um jogo da Steam que chegou ao **menor preço já registrado**, usando o histórico do projeto
   [garimpo-steam](https://github.com/littlerogger/garimpo-steam);
3. registra tudo em [`postados.json`](postados.json) para não repetir.

## Como adicionar uma oferta

Abra o [`ofertas.yml`](ofertas.yml), clique no lápis para editar e adicione um item seguindo o modelo do topo do
arquivo. Salve (*Commit changes*) e ela entra no próximo horário de postagem.

Para publicar na hora, vá em **Actions → Postar ofertas → Run workflow**.

## Configuração

O robô precisa do token do bot do Telegram, guardado como segredo do repositório:
**Settings → Secrets and variables → Actions → New repository secret**, com o nome `TELEGRAM_TOKEN`.

Sem o token, o robô roda em modo teste: mostra no log o que publicaria, mas não envia nada.

## Regras das ofertas da Steam

- Pelo menos 40% de desconto.
- Preço igual ou menor que o menor já registrado pelo garimpo-steam.
- O mesmo jogo não é repetido em 14 dias, a não ser que o preço caia ainda mais.

> Alguns links publicados no canal são de afiliado: quem compra por eles não paga nada a mais, e o canal recebe uma
> pequena comissão.
