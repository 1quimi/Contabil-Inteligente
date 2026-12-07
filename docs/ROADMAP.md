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
- Baixa automática pelo extrato: movimentação com o mesmo valor do saldo em aberto de um título (mesmo sentido, vencimento
  a até 60 dias) é baixada e conciliada ao importar o OFX, ao lançar títulos/notas e pelo botão "Baixar pelo extrato"
  (opcionalmente trocando por baixa o lançamento de movimentação já classificada, que é estornado); empate decidido pelo
  nome/CNPJ na descrição e pelo vencimento mais próximo, senão fica para o usuário
- Abas Em aberto / Vencidos / Pagos-Recebidos / Cancelados com contagem; data da baixa e se veio do extrato
- "Excluir movimentações do extrato" (por conta ou todas): estorna os lançamentos gerados pela classificação, mantém (ou
  estorna, se pedido) as baixas feitas pelo extrato, desfaz conciliações e apaga as movimentações e importações OFX, com
  motivo, confirmação digitada e auditoria
- "Rotina do mês": em sequência, busca/importa as NFS-e, lança as pendentes, importa os OFX escolhidos e dá as baixas pelo extrato
- Livro Diário: selecionar lançamentos (um a um ou todos) e excluí-los por estorno em lote, com motivo; opção de ocultar os
  estornados e seus estornos
- Lançamentos: "Excluir todos os lançamentos" do filtro (período, origem, histórico) por estorno em lote, com motivo,
  confirmação digitada e auditoria (baixas antes dos títulos; encerramento fica de fora); lista mostra só os ativos por padrão
- Balancete com as contas clicáveis (abre o razão do período); razão com estornos identificados e opção de ocultar os pares
- "Apagar estornos" em Lançamentos: apaga de vez os pares lançamento + estorno de períodos abertos (saldos não mudam; conteúdo guardado na auditoria; numeração não reaproveitada; o PostgreSQL só aceita a exclusão dentro do expurgo — migração 0010)
  estornados no período; rotina com "lançar de novo as notas cujo lançamento foi excluído"
- Transferências entre contas próprias; fluxo de caixa realizado e projetado; inadimplência por faixa de atraso
- DFC (método direto, atividade configurável por conta), DMPL, DLPA e notas explicativas redigidas pelo contador
- Exportação PDF, Excel e CSV de todos os relatórios
- Instalação local com Docker Compose (um comando), scripts de início, parada e backup

Pendente para fase posterior: arquivos contábeis padronizados (SPED ECD), que exigem validação no PVA da Receita.

## Fase 3: folha de pagamento (entregue)
- Funcionários (CLT) e sócios (pró-labore): CPF criptografado e mascarado, PIS validado, contrato, cargo/CBO, jornada,
  centro de custo, dados bancários criptografados; dependentes para IRRF
- Histórico imutável (garantido no banco) de admissão, alterações salariais e de cargo, afastamentos, retornos e desligamento
- Tabelas de INSS e IRRF versionadas por início de vigência, com a fonte legal; vêm com as oficiais de 2025 e 2026
  (Portarias MPS/MF nº 6/2025 e nº 13/2026; IRRF a partir de 05/2025 e de 01/2026 com a redução da Lei 15.270/2025).
  O escritório cadastra novas vigências pela tela, partindo da tabela anterior
- Encargos patronais por empresa (INSS, RAT x FAP, terceiros, FGTS); Simples e MEI começam em 0% e pedem conferência
- Folha mensal: salário proporcional (admissão, desligamento, dias de férias), horas extras 50% e 100% com DSR, faltas,
  outros proventos com escolha das incidências, outros descontos, vale-transporte (até 6%), adiantamento; INSS progressivo
  da competência somando férias; IRRF com o mais vantajoso entre deduções legais e desconto simplificado
- Férias (com 1/3, abono pecuniário e média de variáveis), 13º em duas parcelas e rescisão (5 motivos, aviso prévio
  proporcional indenizado/trabalhado/descontado, férias vencidas simples ou em dobro, proporcionais, multa de 40% ou 20% do FGTS)
- Memória de cálculo em cada recibo; recibos em PDF; fechamento gera o lançamento contábil (despesas, encargos e obrigações);
  reabertura só por estorno, com motivo

Simplificações conhecidas (documentadas na tela ou aqui):
- Alteração salarial no meio do mês: o cálculo usa o salário vigente na data do cálculo.
- Férias que atravessam dois meses são contabilizadas no mês de início.
- Afastados continuam na folha mensal; os dias sem salário são lançados como faltas (auxílio-doença e maternidade
  pagos pelo INSS não são calculados).
- Salário-família, insalubridade/periculosidade e adicional noturno ainda não têm rubrica própria; podem entrar como
  "outros proventos" escolhendo as incidências.
- "Outros descontos" reduzem a própria despesa de pessoal na contabilização.
- Guias (DARF, GPS/DCTFWeb, FGTS Digital) não são emitidas: dependem dos sistemas oficiais e virão com o eSocial.

## Fase 4: certificados A1 e eSocial (entregue)
- Central de certificados: upload .pfx/.p12 criptografado no banco (arquivo e senha), validade, alertas de 30/15/7 dias,
  registro imutável de cada uso, desativação que descarta arquivo e senha
- Certificado A1 já instalado no Windows (repositório "Pessoal", o mesmo do Chrome e do Edge), escolhido na tela; a
  assinatura e a transmissão são feitas pelo próprio Windows e a chave privada não sai de lá
- Eventos no leiaute S-1.3, validados pelos XSDs oficiais antes de ficarem prontos: S-1000, S-1005, S-1010 (rubricas da
  folha), S-1020, S-2200, S-2205, S-2206, S-2230, S-2299, S-2300 e S-2399 (sócios e diretores), S-2210, S-2220 e S-2240
  (SST), S-1200, S-1210, S-1280, S-1298 e S-1299
- Retificação e exclusão (S-3000) de eventos aceitos; reabertura de competência (S-1298)
- Assinatura XMLDSig (RSA-SHA256), lotes de até 50 eventos por grupo, envio SOAP com TLS mútuo, consulta do protocolo
  (automática a cada 2 minutos e manual), recibos e ocorrências por evento
- Produção restrita por padrão; produção exige confirmação expressa
- Importação do que já está no eSocial (download oficial ou XMLs do sistema anterior): configuração, rubricas,
  funcionários com histórico e folhas enviadas como histórico somente leitura
- Requisitos de ativação: [docs/ESOCIAL.md](ESOCIAL.md)

Fora do sistema:
- Guias (DCTFWeb, FGTS Digital): são geradas pelos sistemas oficiais a partir dos eventos aceitos
- Eventos de órgãos públicos, de processos trabalhistas (S-2500) e de benefícios de RPPS

## Módulo fiscal: NFS-e e Fator R (entregue)
- Importação das NFS-e do Ambiente Nacional (ADN) com o certificado da empresa ou por arquivos XML, com eventos de
  cancelamento e substituição
- Emissão de NFS-e pelo emissor nacional (SEFIN Nacional): DPS validada nos XSDs oficiais (v1.01), assinada com o e-CNPJ,
  autorização, consulta, reenvio seguro após falha de conexão e cancelamento (evento 101101)
- Lançamentos contábeis e títulos no financeiro gerados por toda nota importada (prestada ou tomada), com retenções,
  e estorno automático no cancelamento; configuração do emissor a partir do XML de uma nota já emitida
- Calculadora do Fator R com a folha (cálculos fechados ou importada do eSocial) e o faturamento (NFS-e ou contabilidade)
- Requisitos de ativação: [docs/NFSE.md](NFSE.md)

## Fase 5: assistente de IA e endurecimento (entregue)
- Assistente (Claude, da Anthropic) que consulta somente os dados que o perfil do usuário pode ver na empresa selecionada
  e só propõe alterações (lançamento contábil, conta a pagar/receber), gravadas quando o usuário confirma. Requisitos em
  [docs/ASSISTENTE.md](ASSISTENTE.md)
- Verificação em duas etapas (aplicativo autenticador + códigos de recuperação), opcionalmente obrigatória
- Recuperação de senha por e-mail com o SMTP do escritório
- Alertas de atividade suspeita no sistema e por e-mail
- Backups automáticos diários com conferência, retenção e restauração pelo atalho do Windows
