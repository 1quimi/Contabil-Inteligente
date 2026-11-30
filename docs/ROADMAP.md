# Roteiro de desenvolvimento

## Fase 1: fundação (esta entrega)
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

## Fase 2: financeiro, demonstrações e exportações
- Contas a pagar/receber, clientes, fornecedores, recorrências, baixas, juros/multas, inadimplência, fluxo de caixa
- Integração financeiro → contabilidade e conciliação com títulos
- DFC, DMPL, DLPA, notas explicativas
- Exportação PDF, Excel, CSV e arquivos contábeis padronizados (SPED ECD)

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
