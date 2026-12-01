# Roteiro de desenvolvimento

## Fase 1: fundação (entregue)
- Login, sessões, perfis e permissões por empresa, trilha de auditoria
- Escritório com múltiplas empresas; cadastro completo de pessoa jurídica
- Plano de contas configurável (modelo padrão editável, sintéticas/analíticas, grupo da DRE, código referencial RFB),
  centros de custo/departamentos/projetos, históricos padronizados
- Lançamentos manuais e automáticos em partidas dobradas, rateio por centro de custo, estorno
- Controle de períodos (encerramento em ordem, reabertura com justificativa), apuração do resultado anual
- Contas bancárias, importação OFX, detecção de duplicidades, histórico de importações
- Classificação automática: regras aprovadas (alta confiança), aprendizado com aprovações (média), conhecimento de mercado (média/baixa),
  tratamento específico para transferências próprias, empréstimos, aportes, aplicações e estornos
- Conciliação bancária automática (só correspondências seguras), manual, em lote, divergências e diferença de saldo
- Balancete, Balanço Patrimonial (com validação e comparativo), DRE (com comparativo), Livro Diário e Livro Razão
- Painel com indicadores e gráficos a partir da escrituração

## Fase 2: financeiro, demonstrações e exportações (entregue)
- Clientes e fornecedores; contas a pagar/receber com parcelamento, recorrência mensal e contabilização por competência
- Baixas parciais ou totais com juros, multa e desconto (sugeridos pelas condições do título), pelo caixa, por conta bancária
  ou diretamente a partir da movimentação do extrato (conciliada automaticamente); estorno de baixas e cancelamento de títulos
- Transferências entre contas próprias; fluxo de caixa realizado e projetado; inadimplência por faixa de atraso
- DFC (método direto, atividade configurável por conta), DMPL, DLPA e notas explicativas redigidas pelo contador
- Exportação PDF, Excel e CSV de todos os relatórios
- Instalação local com Docker Compose (um comando), scripts de início, parada e backup

Pendente para fase posterior: arquivos contábeis padronizados (SPED ECD), que exigem validação no PVA da Receita.

## Fase 3: folha de pagamento
- Funcionários, dependentes, histórico salarial/contratual, admissões, férias, 13º, rescisões, pró-labore
- Cálculo de INSS, FGTS e IRRF com tabelas versionadas por competência; recibos

## Fase 4: certificados A1 e eSocial
- Central de certificados (upload .pfx/.p12, criptografia no servidor, validade, alertas de 30/15/7 dias, registro de uso)
- Eventos S-1000 a S-2299, S-1200/1210/1298/1299 e SST: XML nos leiautes oficiais, validação por XSD, assinatura XMLDSig,
  transmissão em lote, consulta de protocolo e recibos, fila assíncrona
- Ambientes de produção restrita e produção; a ativação exige certificado A1 válido do empregador ou procurador
  e cadastro da empresa no eSocial (documentado na entrega)

## Fase 5: assistente de IA e endurecimento
- Assistente que consulta somente dados autorizados e nunca altera registros sem confirmação expressa
- Autenticação multifator, recuperação de senha por e-mail, backups automáticos, alertas de atividade suspeita
