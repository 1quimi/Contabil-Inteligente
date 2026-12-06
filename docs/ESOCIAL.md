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
- Classificação tributária (Tabela 08), FPAS e código de terceiros (Tabela 04), CNPJ do sindicato e data-base,
  mês de início das informações, desoneração e opção pelo registro eletrônico.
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

## Limitações atuais
Veja a lista em [ROADMAP.md](ROADMAP.md#fase-4-certificados-a1-e-esocial-entregue).
