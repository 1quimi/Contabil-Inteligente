# NFS-e: requisitos de ativação

O sistema usa os serviços oficiais da NFS-e Nacional. Nada é simulado: uma nota aparece como "autorizada" somente
quando a SEFIN Nacional devolve a chave de acesso, e o XML guardado é o que ela devolveu.

## 1. Município
- A emissão pelo emissor nacional só vale para municípios **conveniados** à NFS-e Nacional que aceitam emissão por
  sistemas próprios (API). Confira a situação do seu município no portal www.gov.br/nfse antes de ativar.
- Municípios que mantêm emissor próprio não recebem a nota pela SEFIN Nacional: nesse caso continue emitindo no portal
  da prefeitura; a importação (seção 4) e o Fator R continuam funcionando com os XMLs.

## 2. Certificado digital
- e-CNPJ A1 da **própria empresa** (mesma raiz de CNPJ). Procuração de escritório não serve para emitir.
- Pode ser o arquivo .pfx/.p12 enviado à central de certificados ou o certificado instalado no Windows. Sem escolha na
  configuração da emissão, o sistema usa o certificado da importação de NFS-e e, na falta dele, o do eSocial.

## 3. Configuração (Fiscal › Emitir NFS-e › Configuração)
- Cadastro da empresa com o **código IBGE do município** e a inscrição municipal, se houver.
- Situação no Simples Nacional (vem do regime tributário da empresa) e, para ME/EPP, o regime de apuração; regime
  especial de tributação, se houver.
- **Código de tributação nacional** (cTribNac, 6 dígitos da lista nacional de serviços) e, quando o município exigir,
  o código municipal e o NBS. Descrição e alíquota de ISS padrão são opcionais (podem ser informadas em cada nota).
- **Preencher a partir de uma nota já emitida**: na própria configuração, envie o XML de uma NFS-e que a empresa emitiu
  (baixado do Emissor Nacional ou do portal) ou use a última nota emitida já importada. O sistema copia a situação no
  Simples, o regime de apuração e o especial, os códigos do serviço (cTribNac, municipal e NBS), a alíquota, a
  descrição, a série e sugere o número seguinte (o maior da série entre as notas importadas + 1). Nada é gravado até
  você conferir e salvar.
- Série (padrão 1) e próximo número da DPS. Se a empresa já emitia por outro sistema, informe o número seguinte ao último
  usado naquela série: o sistema não deixa reutilizar um número já emitido por ele.
- Ambiente: **produção restrita** (testes oficiais, sem valor fiscal) é o padrão. Faça ao menos uma emissão e um
  cancelamento de teste antes de mudar para produção, que pede confirmação.

## 4. Importação (Fiscal › NFS-e)
- **Buscar no Ambiente Nacional**: lê do ADN as notas em que a empresa é prestadora ou tomadora, a partir do último NSU
  lido, com os eventos de cancelamento e substituição. Respeita o limite de consultas do ADN e continua de onde parou.
- **Enviar XML**: notas exportadas do portal ou de outro sistema (um ou vários arquivos, ou .zip).
- As notas emitidas pelo sistema já entram na lista como autorizadas.

## 5. Lançamentos contábeis das notas
Toda nota importada (Ambiente Nacional, XML ou emitida pelo sistema) em que a empresa é prestadora ou tomadora gera, na
competência da nota, o lançamento (origem "Notas fiscais") e o título no financeiro pelo valor líquido:

| Nota prestada (receita) | Nota tomada (despesa) |
|---|---|
| D Clientes: valor líquido | D Serviços de terceiros: valor do serviço |
| D Tributos a recuperar: IRRF, PIS, COFINS, CSLL e INSS retidos | C Fornecedores: valor líquido |
| D (-) ISS sobre serviços: ISS retido pelo tomador | C Outros tributos a recolher: federais retidos |
| D Descontos concedidos | C ISS a recolher: ISS retido |
| C Receita de prestação de serviços: valor do serviço | C Descontos obtidos |

- ISS próprio (não retido) só é lançado para não optantes do Simples ou optantes com o ISS fora do DAS
  (D (-) ISS sobre serviços, C ISS a recolher). No Simples, o imposto é apurado no DAS.
- As contas vêm do plano padrão e podem ser trocadas em **Fiscal › NFS-e › Contas da contabilização**, junto com o
  prazo de vencimento dos títulos (30 dias após a emissão, por padrão). A conta padrão do cliente/fornecedor, se
  houver no cadastro, substitui a de receita/despesa. Clientes e fornecedores novos são cadastrados pelo CNPJ/CPF da nota.
- Nota cancelada ou substituída: o título é cancelado e o lançamento estornado. Se o título já teve baixa, a nota fica
  "cancelada com baixa" para você estornar a baixa e cancelar o título.
- Se uma conta faltar ou o período estiver encerrado, a nota é guardada mesmo assim e fica "não lançada", com o motivo;
  depois de corrigir, use **Reimportar pendentes do período**.
- **Notas importadas antes desta função** ficam pendentes: se a receita delas já foi lançada pelo extrato bancário,
  marque "Não lançar"; as demais, use **Reimportar** na linha da nota ou **Reimportar pendentes do período**. Reimportar
  relê o XML guardado (atualiza número, datas, valores, partes e descrição) e faz o lançamento e o título como numa
  importação nova. Também vale para nota marcada "Não lançar" (desfaz a escolha) e para nota válida cujo lançamento foi
  estornado; nota já lançada não pode ser reimportada (estorne antes, em Lançamentos).
- Daqui em diante, dê baixa nos títulos a partir do extrato em vez de classificar o crédito do banco direto em receita,
  para não lançar a mesma receita duas vezes.

## 6. Emissão, consulta e cancelamento
A tela **Nova NFS-e** segue os blocos do formulário das prefeituras:
- **Identificação**: ambiente, série/número da DPS, última NFS-e emitida e **Carregar dados da nota fiscal nº**, que
  copia tomador, serviço, códigos e tributação de uma nota já emitida e importada (competência, valor, descontos e
  retenções ficam em branco para a nova nota).
- **Prestador**: dados do cadastro da empresa e regimes da configuração (somente leitura).
- **Tomador**: identificado (CPF/CNPJ, IM, nome, e-mail, telefone e endereço) ou não identificado. Preenchimento
  automático: **Escolher tomador** lista, enquanto se digita parte do nome ou do CPF/CNPJ, os tomadores das notas
  emitidas e os clientes cadastrados. Ao completar o CPF/CNPJ, os dados vêm da última nota emitida para ele, do cadastro
  de clientes ou, para CNPJ novo, da consulta pública da Receita (BrasilAPI, gratuita). Ao completar o CEP, o endereço
  e o código IBGE vêm do ViaCEP. As duas consultas externas precisam de internet; sem ela, preencha à mão. CPF não tem
  consulta pública.
- **Serviço**: "Escolher serviço já emitido" preenche códigos e descrição das notas anteriores; códigos nacional, municipal e NBS, local da prestação (município do prestador, do tomador ou outro),
  descrição, valor, descontos incondicionado e condicionado e informações complementares.
- **ISSQN**: operação tributável, imunidade (com o tipo) ou não incidência; retenção pelo tomador ou intermediário; alíquota.
- **Tributação federal**: CST do PIS/COFINS, base, alíquotas e valores (calculados ao digitar, editáveis), tipo de
  retenção, IRRF, CSLL e contribuição previdenciária retidos.
- **Valor aproximado dos tributos**: percentuais, valores, percentual do Simples Nacional ou não informar.
- **IBS/CBS**: opcional; indicador da operação (cIndOp), CST, classificação tributária (cClassTrib), destinatário e
  consumidor final. Só os códigos vão na DPS; os valores são calculados pela SEFIN. Não há tabela oficial embutida:
  use a do portal da NFS-e ou carregue de uma nota anterior.
- **Totalizadores**: valor, descontos, retenções federais, ISS retido estimado e líquido.
- **Visualizar** monta e valida a DPS no XSD sem assinar, sem transmitir e sem usar o número. **Emitir e enviar por
  e-mail** envia ao tomador, depois da autorização, o XML da NFS-e pelo SMTP do escritório (Administração › Segurança).

- Antes de consumir o número, a DPS é validada nos XSDs oficiais (v1.01). O leiaute é escolhido pelo ambiente e pela data: o de 24/11/2026 na produção restrita e, a partir de 07/12/2026, na produção; antes disso a produção usa o de 09/02/2026. Depois é assinada e enviada com a declaração `<?xml version="1.0" encoding="UTF-8"?>`.
- Rejeição: a mensagem da SEFIN aparece na nota; corrija e emita de novo (o número rejeitado não é reaproveitado).
- Falha de conexão: a nota fica "erro de comunicação". **Consultar** verifica se a DPS chegou a virar NFS-e e, se não
  chegou, reenvia a mesma DPS, sem risco de nota em duplicidade.
- Cancelamento: motivo (erro na emissão, serviço não prestado ou outros) e justificativa de 15 a 255 caracteres. O prazo
  para cancelar sem análise fiscal é definido pelo município; fora dele, a SEFIN recusa e o pedido é feito no portal.

## 7. Conexão (TLS)
Se o Windows/Python não reconhecer a cadeia de certificados do gov.br, informe um arquivo PEM com as cadeias da
ICP-Brasil em `CI_NFSE_CA_BUNDLE` (ou use o mesmo de `CI_ESOCIAL_CA_BUNDLE`). A verificação TLS nunca é desligada.

## Limitações atuais
- Tomador no Brasil (CPF/CNPJ) ou não identificado. Exportação de serviços (tomador no exterior), exigibilidade
  suspensa, deduções/reduções da base, obra, evento e intermediário devem ser emitidos no emissor nacional.
- O e-mail leva o XML e a chave para consulta pública. O DANFSe (PDF oficial) é baixado pelo botão **PDF** nas listas de
  NFS-e, do Ambiente Nacional (`GET {ADN}/danfse/{chave}`) com o certificado da empresa; precisa de internet.
  Se o serviço do Ambiente Nacional falhar (fora do ar, nota ainda não disponível lá ou sem certificado), o sistema gera
  o DANFSe a partir do XML autorizado guardado (mesmos dados, chave de acesso e QR Code da consulta pública), com uma
  observação no rodapé; a resposta traz o cabeçalho `X-DANFSe-Origem: OFICIAL|SISTEMA` e a geração local fica na auditoria.
- Substituição de NFS-e e pedido de análise fiscal para cancelamento fora do prazo: pelo portal da NFS-e.
