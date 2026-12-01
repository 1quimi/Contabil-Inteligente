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

## 3. Ordem de envio
1. **Produção restrita** primeiro (padrão do sistema): ambiente oficial de testes, sem efeito jurídico.
2. Tabelas (S-1000, S-1005, S-1010, S-1020) → aguardar o processamento.
3. Eventos do trabalhador (S-2200, S-2206, S-2230, S-2299) → aguardar.
4. Periódicos: S-1200 (cálculos fechados da competência), S-1210 (pagamentos do mês) e, depois de aceitos, S-1299.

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
- Evento já aceito: retificação e exclusão (S-3000) ainda não estão no sistema; faça pelo portal do eSocial (o sistema
  bloqueia a geração de outro evento para a mesma referência).
- XML transmitido nunca é alterado nem apagado (bloqueio no banco); fica disponível para download.

## 6. Importar o que já está no eSocial (eSocial › Importar do eSocial)
Para empresas que já enviavam o eSocial por outro sistema:
- **Buscar no eSocial**: com o certificado escolhido na configuração, usa os serviços oficiais de consulta de
  identificadores e de download de eventos (somente leitura; nada é alterado no eSocial). Busca as tabelas, as folhas
  enviadas (S-1200/S-1210 por mês) e os eventos de cada trabalhador (CPFs já cadastrados, os que aparecem nas folhas
  baixadas e os digitados). Roda em segundo plano e mostra o andamento.
- **Enviar arquivos XML**: XMLs exportados pelo sistema anterior (um ou vários eventos por arquivo, ou .zip).
- **Importar para o sistema**: cria ou completa configuração (classificação, FPAS, lotação), rubricas, funcionários
  (dados do eSocial, dependentes, histórico de alterações, afastamentos e desligamentos) e guarda as folhas enviadas
  como histórico somente leitura. Cada evento com recibo fica marcado como já transmitido, então o sistema não o gera de
  novo para o mesmo ambiente. O que já está cadastrado não é sobrescrito; eventos de outro empregador são ignorados.

Limites do eSocial: a consulta por empregador devolve até 50 eventos por período (os demais vêm pela consulta por
trabalhador); o download é feito de 10 em 10 eventos; há limite diário de solicitações. Se o limite for atingido, o que
já foi baixado fica guardado e a busca pode ser repetida depois sem duplicar nada.

## Limitações atuais
Veja a lista em [ROADMAP.md](ROADMAP.md#fase-4-certificados-a1-e-esocial-entregue).
