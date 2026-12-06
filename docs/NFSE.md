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
- Série (padrão 1) e próximo número da DPS. Se a empresa já emitia por outro sistema, informe o número seguinte ao último
  usado naquela série: o sistema não deixa reutilizar um número já emitido por ele.
- Ambiente: **produção restrita** (testes oficiais, sem valor fiscal) é o padrão. Faça ao menos uma emissão e um
  cancelamento de teste antes de mudar para produção, que pede confirmação.

## 4. Importação (Fiscal › NFS-e)
- **Buscar no Ambiente Nacional**: lê do ADN as notas em que a empresa é prestadora ou tomadora, a partir do último NSU
  lido, com os eventos de cancelamento e substituição. Respeita o limite de consultas do ADN e continua de onde parou.
- **Enviar XML**: notas exportadas do portal ou de outro sistema (um ou vários arquivos, ou .zip).
- As notas emitidas pelo sistema já entram na lista como autorizadas.

## 5. Emissão, consulta e cancelamento
- Antes de consumir o número, a DPS é validada nos XSDs oficiais (v1.01). Depois é assinada e enviada.
- Rejeição: a mensagem da SEFIN aparece na nota; corrija e emita de novo (o número rejeitado não é reaproveitado).
- Falha de conexão: a nota fica "erro de comunicação". **Consultar** verifica se a DPS chegou a virar NFS-e e, se não
  chegou, reenvia a mesma DPS, sem risco de nota em duplicidade.
- Cancelamento: motivo (erro na emissão, serviço não prestado ou outros) e justificativa de 15 a 255 caracteres. O prazo
  para cancelar sem análise fiscal é definido pelo município; fora dele, a SEFIN recusa e o pedido é feito no portal.

## 6. Conexão (TLS)
Se o Windows/Python não reconhecer a cadeia de certificados do gov.br, informe um arquivo PEM com as cadeias da
ICP-Brasil em `CI_NFSE_CA_BUNDLE` (ou use o mesmo de `CI_ESOCIAL_CA_BUNDLE`). A verificação TLS nunca é desligada.

## Limitações atuais
- Operação tributável no município com tomador no Brasil (CPF/CNPJ). Exportação de serviços, imunidade, isenção,
  exigibilidade suspensa, deduções/reduções da base e retenções federais (PIS, COFINS, CSLL, IRRF, CP) devem ser emitidas
  no emissor nacional enquanto isso.
- Substituição de NFS-e e pedido de análise fiscal para cancelamento fora do prazo: pelo portal da NFS-e.
- O total aproximado de tributos (Lei 12.741/2012) só é informado para optantes do Simples com o percentual na
  configuração; nos demais casos vai como "não informado".
