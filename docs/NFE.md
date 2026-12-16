# NF-e e NFC-e (entradas e saídas)

Menu **Fiscal › NF-e e NFC-e**. A tela tem duas abas:

- **Entradas**: compras e demais notas emitidas contra o CNPJ da empresa, mais as notas de entrada que a própria empresa emite (devolução de cliente, por exemplo).
- **Saídas**: vendas e demais notas emitidas pela empresa, inclusive as NFC-e (modelo 65).

Cada aba tem filtro por período, modelo (NF-e 55 / NFC-e 65) e busca por número, chave, CNPJ ou nome, com totais do período (valor, ICMS, ICMS ST, IPI) sem as canceladas. Clicando no número abre os itens, pagamentos, duplicatas, eventos e o XML.

## De onde vêm as notas

| Nota | Como entra |
|---|---|
| NF-e recebida (fornecedor emitiu para a empresa) | Automática, pela SEFAZ (botão **Buscar notas novas**), ou XML |
| NF-e emitida pela empresa (saída) | XML exportado do emissor |
| NFC-e emitida pela empresa | XML exportado do emissor/PDV |
| Cancelamentos | Automáticos para as notas recebidas; XML do evento (procEventoNFe) para as emitidas |

A SEFAZ **não devolve ao emitente as notas que ele emitiu** (rejeição 641) e **não distribui NFC-e**, por isso as saídas entram por arquivo. A importação aceita vários XML de uma vez, `.zip` ou uma pasta inteira (enviada em partes de até 40 MB), separa entradas e saídas pelo CNPJ da empresa, ignora repetidas e notas de outras empresas e aplica os cancelamentos (o evento pode vir antes ou depois da nota).

## Busca na SEFAZ (NFeDistribuicaoDFe, NT 2014.002)

- Web service nacional `https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx` (homologação: `hom1`), SOAP 1.2, com o certificado A1 da empresa (`.pfx` ou instalado no Windows). Precisa ser o e-CNPJ da empresa ou de outro estabelecimento com a mesma raiz de CNPJ: procuração não vale aqui.
- Devolve, por NSU, 50 documentos por consulta das notas dos **últimos 90 dias** em que a empresa é destinatária, transportadora ou autorizada no XML.
- Regras de uso (descumprir = rejeição **656** e bloqueio da empresa por 1 hora): o sistema segue sempre o `ultNSU` devolvido; quando a fila acaba (`cStat 137` ou `ultNSU = maxNSU`) a próxima busca só é liberada 1 hora depois (o botão mostra o horário); consulta de uma nota pela chave: no máximo 20 por hora.
- A NF-e chega primeiro como **resumo** (`resNFe`: emitente, valor, situação). O XML completo só vem depois da **manifestação do destinatário**.

## Manifestação do destinatário

Evento enviado ao Ambiente Nacional (`NFeRecepcaoEvento4`, `cOrgao` 91), assinado com RSA-SHA1 (exigência dos esquemas da NF-e), em lotes de até 20 notas:

- **Ciência da operação** (210210): só registra que a empresa sabe da nota e libera o XML completo na próxima busca. Botão **Dar ciência em todas** para as notas que só têm o resumo.
- **Confirmação da operação** (210200), **Desconhecimento** (210220) e **Operação não realizada** (210240, com justificativa): manifestações conclusivas, pela tela de detalhes da nota ou pela seleção na lista.

## Fora do escopo por enquanto

- Lançamentos contábeis e títulos no financeiro a partir das NF-e (como já é feito com as NFS-e).
- Receita das NF-e/NFC-e de venda no Fator R e no simulador.
- DANFE em PDF (o XML pode ser baixado).
