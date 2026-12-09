# Audiência autorizada de agências

A coleta pública continua ativa. A integração adicional só funciona quando a agência concede leitura e autorização para divulgar os totais agregados por matéria. Nenhum dado pessoal é coletado. Nenhuma visita é gerada artificialmente.

## Relatório fornecido pelo veículo

Configure o secret de Actions `AGENCY_AUDIENCE_REPORTS_JSON` com uma lista de registros contendo `source` (prefixo do importador), `url` original exata, `views` (inteiro não negativo, informado pelo veículo), `asOf` (ISO 8601 com fuso), `scope` igual a `lifetime_article_pageviews`, `publishAuthorized` igual a true. Não envie relatórios mensais, alcance, sessões, usuários ou cliques. Só configure após verificar autorização e autenticidade do relatório. O sistema cruza URL, crédito original e hash do slug. Registros conflitantes são recusados.

## API Google Analytics Data (GA4)

1. A agência precisa conceder acesso Viewer à conta de serviço e autorizar publicação dos totais por matéria. Habilitar Analytics Data API no projeto da conta de serviço.
2. Guardar a credencial JSON exclusivamente no secret `AGENCY_GA4_SERVICE_ACCOUNT_JSON`. Não inserir chaves no código ou em arquivos públicos.
3. No secret `AGENCY_GA4_CONFIG_JSON` configurar um objeto por prefixo de agência, com `propertyId` (string numérica), `coverageStart` (YYYY-MM-DD, início da cobertura completa confirmada), `publishAuthorized` (true) e `articles` (mapa URL original -> data original de publicação YYYY-MM-DD confirmada pelo veículo). Sem cobertura desde a publicação, não se usa o relatório como contagem acumulada.
4. A API consulta somente eventos page_view na URL exata (variante com/sem barra) desde publicação até ontem; recusa amostragem, limiar de privacidade, perda de linhas ou resposta vazia. Não consulta visitantes nem identificadores de usuários.

Docs: https://developers.google.com/analytics/devguides/reporting/data/v1/quickstart
https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport

O relatório autorizado tem prioridade sobre a coleta pública para o mesmo artigo; nunca se somam dois contadores da mesma origem. A soma pública permanece Wix atual + histórico verificado + uma observação externa por artigo. Dados sem autorização não devem permanecer no snapshot; retirar a configuração e executar a rotina para remover a contribuição da fonte. O agendamento permanece a cada 30 minutos, com rotação dos artigos. Nenhuma credencial ou relatório bruto é publicado; apenas o número agregado, URL original, data de observação e método.
