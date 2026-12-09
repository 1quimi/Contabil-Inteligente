# eSocial: requisitos de ativação

O sistema gera, valida, assina e transmite os eventos de verdade. Não há simulação: o que aparece como "aceito" veio
do recibo devolvido pelo eSocial. Para começar a transmitir são necessários:

## 1. Certificado digital A1
- e-CNPJ da empresa **ou** e-CNPJ/e-CPF do escritório com **procuração eletrônica** da empresa no e-CAC, com poderes
  para o eSocial.
- Duas formas de usar (tela **eSocial › Certificados digitais**):
  - **Instalado no Windows**: o certificado que já está no Chrome/Edge (repositório Pessoal do usuário). Funciona quando
    o sistema roda no Windows pelo atalho "Abrir Contabil", no mesmo usuário do Windows em que o certificado está
    instalado. A chave privada fica no Windows; o sistema só guarda a impressão digital.
  - **Arquivo .pfx/.p12**: enviado uma vez com a senha; arquivo e senha ficam criptografados no banco local
    (chave em `CI_ENCRYPTION_KEY`). Nunca voltam ao navegador nem aparecem em logs.
- Alertas de vencimento aparecem com 30, 15 e 7 dias. Cada assinatura, transmissão e consulta fica registrada.

## 2. Configuração da empresa (eSocial › Configuração)
- Classificação tributária (Tabela 08), FPAS e código de terceiros (Tabela 04), mês de início das informações,
  desoneração e opção pelo registro eletrônico.
- CNPJ do sindicato da categoria e data-base são opcionais na configuração: só a admissão (S-2200) e a alteração
  contratual (S-2206) exigem o sindicato, que pode ser informado no funcionário. Se a empresa já envia o eSocial, a
  importação (seção 6) preenche os dois a partir das admissões já enviadas.
- No cadastro da empresa: CNAE principal. Na configuração da folha: RAT e FAP.
- Em cada empregado: **Funcionários › Dados do eSocial** (sexo, raça/cor, instrução, endereço com código IBGE do
  município, jornada) e data de nascimento; dependentes com data de nascimento.
- Afastamentos precisam do motivo da Tabela 18 para gerar o S-2230.
- Sócios e diretores (sem vínculo): em **Funcionários › Dados do eSocial** escolha a categoria (721 contribuinte
  individual diretor com FGTS, 722 diretor sem FGTS, 723 empresário/sócio). O S-2300 é obrigatório para essas
  categorias; o pró-labore entra no S-1200 depois dele.
- SST (aba **SST** da tela do eSocial): CAT (S-2210), ASO (S-2220) e condições ambientais/agentes de risco (S-2240),
  com os dados do médico e do responsável técnico que constam nos documentos de SST da empresa.

## 3. Ordem de envio
1. **Produção restrita** primeiro (padrão do sistema): ambiente oficial de testes, sem efeito jurídico.
2. Tabelas (S-1000, S-1005, S-1010, S-1020) → aguardar o processamento.
3. Eventos do trabalhador (S-2200, S-2205, S-2206, S-2230, S-2299, S-2300, S-2399 e os de SST S-2210, S-2220,
   S-2240) → aguardar.
4. Periódicos: S-1200 (cálculos fechados da competência), S-1210 (pagamentos do mês), S-1280 quando houver
   informação complementar (desoneração, atividades concomitantes) e, depois de aceitos, S-1299.

A aba **Gerar** lista o que está pendente: S-2205 quando muda um dado pessoal (nome, endereço, dependentes etc.) de quem
já teve a admissão enviada, S-2300 para sócios sem o evento de início, S-2399 para quem foi encerrado e registros de
SST ainda não enviados.

**DCTFWeb**: o S-1299 sai, por padrão, com o pedido de transmissão imediata da DCTFWeb (campo `transDCTFWeb`, o mesmo
botão do portal do eSocial; obrigatório para MEI). A Receita transmite a declaração do período; o DARF é emitido na
DCTFWeb, no e-CAC. Desmarque "Transmitir a DCTFWeb no fechamento" para transmiti-la manualmente. Se a empresa também tiver
EFD-Reinf no mês, confira a declaração no e-CAC.

O sistema envia sempre o menor grupo pendente e bloqueia o grupo seguinte enquanto o anterior não foi processado.
Os lotes são consultados automaticamente a cada 2 minutos (`CI_ESOCIAL_POLL_SECONDS`, 0 desliga) e também pelo botão
"Consultar agora".

Para passar à **produção**, mude o ambiente na configuração (pede confirmação). Eventos de um ambiente não valem no outro:
gere-os de novo após a troca.

## 4. Conexão (TLS)
Os servidores do eSocial usam certificados da cadeia ICP-Brasil/gov.br. Se o Windows/Python não reconhecer a cadeia e
aparecer erro de certificado na transmissão com arquivo .pfx, baixe as cadeias da ICP-Brasil (site do ITI) em um arquivo
PEM e informe o caminho em `CI_ESOCIAL_CA_BUNDLE` no `.env`. A verificação TLS nunca é desligada. Com o certificado do
Windows a conexão usa as autoridades confiáveis do próprio Windows.

## 5. Correções
- Evento inválido no leiaute ou rejeitado: corrija o cadastro/folha e gere de novo; a nova versão substitui a anterior.
- Evento já aceito (S-2200, S-2205, S-2206, S-2210, S-2220, S-2230, S-2240, S-2299, S-2300, S-2399, S-1200, S-1210 e
  S-1280): no detalhe do evento há **Retificar** (gera de novo com os dados atuais, indicando o recibo do original) e
  **Excluir (S-3000)**. O original continua "aceito" até o eSocial aceitar a retificação ou a exclusão; aí passa a
  "retificado" ou "excluído". Sem esses botões o sistema não gera outro evento para a mesma referência.
- Competência fechada (S-1299 aceito): para retificar ou excluir S-1200, S-1210 ou S-1280 é preciso reabrir com
  **Reabrir competência (S-1298)** e, depois das correções, fechar de novo com o S-1299.
- XML transmitido nunca é alterado nem apagado (bloqueio no banco); fica disponível para download.

## 6. Importar o que já está no eSocial (eSocial › Importar do eSocial)
Para empresas que já enviavam o eSocial por outro sistema:
- **Buscar no eSocial**: com o certificado escolhido na configuração, usa os serviços oficiais de consulta de
  identificadores e de download de eventos (somente leitura; nada é alterado no eSocial). Busca as tabelas e, para cada
  trabalhador, os eventos periódicos e não periódicos (admissão, alterações, afastamentos, desligamento, S-1200 e
  S-1210), como o manual define para a consulta por trabalhador. Os CPFs vêm do cadastro e dos digitados; sem nenhum, o
  sistema procura os trabalhadores pelas remunerações (S-1200) do último mês fechado do período.
- **Enviar arquivos XML**: XMLs exportados pelo sistema anterior (um ou vários eventos por arquivo, ou .zip).
- **Importar para o sistema**: cria ou completa configuração (classificação, FPAS, lotação), rubricas, funcionários
  (dados do eSocial, dependentes, histórico de alterações, afastamentos e desligamentos) e guarda as folhas enviadas
  como histórico somente leitura. Cada evento com recibo fica marcado como já transmitido, então o sistema não o gera de
  novo para o mesmo ambiente. O que já está cadastrado não é sobrescrito; eventos de outro empregador são ignorados.

Regras do serviço de download (Manual de Orientação do Desenvolvedor, seções 7.7.7 e 7.8.7), seguidas pelo sistema:
- não há consultas nem downloads do dia 1 ao dia 7 de cada mês;
- cada empregador tem no máximo 10 acessos por dia, somando consultas e downloads (configurável em
  `CI_ESOCIAL_DOWNLOAD_DAILY_LIMIT`);
- uma solicitação por vez; até 50 identificadores por consulta e 50 eventos por download;
- a data final da consulta fica pelo menos uma hora antes do momento atual;
- cada consulta cobre no máximo 31 dias (código 410).

O que a busca consulta (aprendido com respostas reais do eSocial em produção, dezembro de 2026):
- **Tabelas**: só o S-1000, e só se ainda não foi baixado. S-1005, S-1010 e S-1020 voltam com 402 ("Solicitação
  inválida") sem a chave de cada item (código da rubrica, da lotação...), que o sistema não conhece; esses vêm pelos
  arquivos XML do sistema anterior.
- **Sócios e funcionários**: o eSocial só lista eventos de trabalhador pelo CPF (a consulta do empregador recusa
  S-1200/S-1210 com 402). A busca usa os CPFs já cadastrados, os de eventos já baixados e os que o usuário marca entre
  as sugestões (CPFs que aparecem no extrato bancário, em clientes/fornecedores pessoa física e o do responsável pela
  empresa) ou digita. Sem nenhum CPF a busca não começa, para não gastar acessos. É uma consulta por CPF e por mês de
  recebimento, do mês mais recente para o mais antigo, e o que foi achado é baixado antes de os acessos do dia
  acabarem: os sócios e funcionários dos meses recentes já podem ser importados no primeiro dia.
- A admissão (S-2200) só vem se foi enviada dentro do período pesquisado. Sócios são cadastrados pela folha (S-1200);
  empregados admitidos antes do período precisam do XML da admissão ou de um período que alcance o mês da admissão.
- O S-1200 só traz o nome do trabalhador quando não há S-2200/S-2300 enviado. Sem o nome, o sistema procura o CPF nos
  dados do escritório (cadastro em outra empresa, responsável pela empresa, clientes e fornecedores, histórico do extrato
  "NOME - 000.000.000-00") e anota a origem no cadastro; se não achar, pede o nome na tela do histórico das folhas.
- Sem o S-1010 (rubricas) da empresa, os valores da folha aparecem "sem classificação" e o pró-labore do sócio é
  estimado pela maior rubrica, com aviso no cadastro. Importar o XML do S-1010 do sistema anterior classifica tudo.

A busca é feita em etapas: usa os acessos do dia, fica "Aguardando o próximo dia" e continua sozinha no próximo dia
permitido (com o sistema aberto; se ele foi fechado no meio, continua ao abrir). Pode ser cancelada; o que já foi
baixado fica guardado e nada é duplicado. Para trazer muitos funcionários de uma vez, os arquivos XML do sistema
anterior são o caminho mais rápido.

## Limitações atuais
Veja a lista em [ROADMAP.md](ROADMAP.md#fase-4-certificados-a1-e-esocial-entregue).
