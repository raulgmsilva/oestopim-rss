# Executor permanente da ALEPE

O coletor `alepe_sync.py` consulta diretamente os serviços oficiais e não publica no Wix. Em 10/12/2026, a rede de desenvolvimento Wix respondeu às seis consultas, enquanto o executor Linux hospedado no GitHub não completou a conexão TCP 443.

## Segurança
Este repositório é público. Não registrar um executor pessoal ou de produção nele. O GitHub recomenda executores próprios somente em repositórios privados:
https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners
https://docs.github.com/en/actions/reference/security/secure-use

Usar uma máquina ou VM dedicada, em rede autorizada pela fonte, com usuário sem privilégios administrativos, sem credenciais do Wix, sem acesso à rede privada da redação ou arquivos pessoais e sem portas de entrada expostas. Não utilizar proxies de terceiros ou tentar contornar bloqueios explícitos da fonte.

## Antes de registrar
1. Testar na máquina escolhida:
   ```sh
   curl --fail --connect-timeout 12 --max-time 30 'https://dadosabertos.alepe.pe.gov.br/api/v1/parlamentares/?formato=json' -o /tmp/alepe-probe.json
   python3 -c 'import json; d=json.load(open("/tmp/alepe-probe.json")); assert isinstance(d,list) and d and all("nomeParlamentar" in r for r in d); print(len(d))'
   rm -f /tmp/alepe-probe.json
   ```
2. Criar um repositório privado separado, com acesso restrito a responsáveis pela infraestrutura. Copiar apenas o coletor revisado `alepe_sync.py` e o workflow `.github/workflows/alepe-sync.yml`, não os segredos nem os outros workflows.
3. Na configuração do novo repositório privado, Settings > Actions > Runners > New self-hosted runner, seguir os comandos oficiais para o sistema e arquitetura da máquina. Adicionar a etiqueta `alepe-pe`. Não enviar o token de registro a terceiros ou ao chat.
4. Substituir apenas `runs-on: ubuntu-latest` no workflow privado por `runs-on: [self-hosted, alepe-pe]`. Registrar como serviço conforme a documentação oficial do sistema. Não habilitar gatilhos de pull requests nem execução de código de colaboradores não confiáveis.
5. Rodar manualmente e verificar logs: seis bases consultadas, contagem, identidade das proposições e divergências XSD explicitadas. Uma resposta em cache não comprova conectividade. Verificar a geração do relatório.
6. Só após o teste confirmado, deixar o agendamento a cada 30 minutos ativo. Manter um único coletor direto em produção e desabilitar o agendamento concorrente do coletor público após a migração confirmada. Manter os demais importadores e o layout Wix inalterados.

A transferência de relatórios ao radar editorial precisa de autorização de leitura ao repositório privado, sem divulgar dados pessoais, credenciais ou relatórios brutos. Não considerar a publicação no Wix ativa sem verificar uma matéria real.

## Alternativa sem máquina própria
O workflow `alepe-network-test.yml` executa uma consulta mínima em executores oficiais ARM Linux, macOS e Windows. Somente se um executor completar a consulta e a interpretação dos dados deve ser considerado para substituir o Linux atual. O teste não altera o agendamento existente.
