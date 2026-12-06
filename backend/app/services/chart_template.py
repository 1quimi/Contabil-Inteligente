"""Plano de contas padrão (modelo inicial, totalmente editável pela empresa).

Formato: (código, nome, analítica, natureza opcional, chave do sistema opcional, grupo DRE opcional).
Tipo e grupo DRE são herdados do pai quando não informados.
O código referencial da RFB não é pré-preenchido: deve ser informado pelo contador conforme
a tabela referencial vigente para a forma de tributação da empresa.
"""
from sqlalchemy.orm import Session

from app.models import Account, AccountType, DfcGroup, DreGroup, Nature

S, A = False, True

TEMPLATE: list[tuple] = [
    ("1", "ATIVO", S),
    ("1.1", "ATIVO CIRCULANTE", S),
    ("1.1.1", "DISPONIBILIDADES", S),
    ("1.1.1.01", "Caixa geral", A, None, "caixa"),
    ("1.1.1.02", "Bancos conta movimento", S, None, "bancos"),
    ("1.1.1.03", "Aplicações financeiras de liquidez imediata", A, None, "aplicacoes"),
    ("1.1.1.09", "Numerário em trânsito", A, None, "numerario_transito"),
    ("1.1.2", "CLIENTES", S),
    ("1.1.2.01", "Clientes", A, None, "clientes"),
    ("1.1.2.02", "(-) Perdas estimadas com créditos de liquidação duvidosa", A, "C"),
    ("1.1.3", "ESTOQUES", S),
    ("1.1.3.01", "Mercadorias para revenda", A, None, "estoque_mercadorias"),
    ("1.1.4", "OUTROS CRÉDITOS", S),
    ("1.1.4.01", "Adiantamentos a fornecedores", A, None, "adiantamento_fornecedores"),
    ("1.1.4.02", "Adiantamentos a empregados", A, None, "adiantamento_empregados"),
    ("1.1.4.03", "Tributos a recuperar", A, None, "tributos_recuperar"),
    ("1.1.4.04", "Despesas antecipadas", A),
    ("1.2", "ATIVO NÃO CIRCULANTE", S, None, None, None, "INVESTIMENTO"),
    ("1.2.1", "REALIZÁVEL A LONGO PRAZO", S),
    ("1.2.1.01", "Depósitos judiciais", A),
    ("1.2.1.02", "Créditos com partes relacionadas", A),
    ("1.2.2", "INVESTIMENTOS", S),
    ("1.2.2.01", "Participações societárias", A),
    ("1.2.3", "IMOBILIZADO", S),
    ("1.2.3.01", "Móveis e utensílios", A),
    ("1.2.3.02", "Máquinas e equipamentos", A),
    ("1.2.3.03", "Equipamentos de informática", A),
    ("1.2.3.04", "Veículos", A),
    ("1.2.3.09", "(-) Depreciação acumulada", A, "C"),
    ("1.2.4", "INTANGÍVEL", S),
    ("1.2.4.01", "Softwares", A),
    ("1.2.4.09", "(-) Amortização acumulada", A, "C"),
    ("2", "PASSIVO", S),
    ("2.1", "PASSIVO CIRCULANTE", S),
    ("2.1.1", "FORNECEDORES", S),
    ("2.1.1.01", "Fornecedores nacionais", A, None, "fornecedores"),
    ("2.1.2", "OBRIGAÇÕES TRABALHISTAS", S),
    ("2.1.2.01", "Salários a pagar", A, None, "salarios_pagar"),
    ("2.1.2.02", "Pró-labore a pagar", A, None, "pro_labore_pagar"),
    ("2.1.2.03", "INSS a recolher", A, None, "inss_recolher"),
    ("2.1.2.04", "FGTS a recolher", A, None, "fgts_recolher"),
    ("2.1.2.05", "IRRF sobre salários a recolher", A, None, "irrf_recolher"),
    ("2.1.2.06", "Férias a pagar", A, None, "ferias_pagar"),
    ("2.1.2.07", "13º salário a pagar", A, None, "decimo_terceiro_pagar"),
    ("2.1.3", "OBRIGAÇÕES TRIBUTÁRIAS", S),
    ("2.1.3.01", "Simples Nacional a recolher", A, None, "simples_recolher"),
    ("2.1.3.02", "ICMS a recolher", A, None, "icms_recolher"),
    ("2.1.3.03", "ISS a recolher", A, None, "iss_recolher"),
    ("2.1.3.04", "PIS a recolher", A, None, "pis_recolher"),
    ("2.1.3.05", "COFINS a recolher", A, None, "cofins_recolher"),
    ("2.1.3.06", "IRPJ a recolher", A, None, "irpj_recolher"),
    ("2.1.3.07", "CSLL a recolher", A, None, "csll_recolher"),
    ("2.1.3.99", "Outros tributos a recolher", A, None, "tributos_recolher"),
    ("2.1.4", "EMPRÉSTIMOS E FINANCIAMENTOS", S, None, None, None, "FINANCIAMENTO"),
    ("2.1.4.01", "Empréstimos e financiamentos bancários", A, None, "emprestimos_cp"),
    ("2.1.5", "OUTRAS OBRIGAÇÕES", S),
    ("2.1.5.01", "Aluguéis a pagar", A, None, "alugueis_pagar"),
    ("2.1.5.02", "Contas a pagar diversas", A, None, "contas_pagar"),
    ("2.1.5.03", "Lucros a distribuir", A, None, "lucros_distribuir", None, "FINANCIAMENTO"),
    ("2.2", "PASSIVO NÃO CIRCULANTE", S, None, None, None, "FINANCIAMENTO"),
    ("2.2.1", "EMPRÉSTIMOS E FINANCIAMENTOS DE LONGO PRAZO", S),
    ("2.2.1.01", "Empréstimos e financiamentos bancários LP", A, None, "emprestimos_lp"),
    ("2.2.2", "DÉBITOS COM PARTES RELACIONADAS", S),
    ("2.2.2.01", "Mútuo com sócios", A, None, "mutuo_socios"),
    ("2.3", "PATRIMÔNIO LÍQUIDO", S, None, None, None, "FINANCIAMENTO"),
    ("2.3.1", "CAPITAL SOCIAL", S),
    ("2.3.1.01", "Capital subscrito", A, None, "capital_social"),
    ("2.3.1.02", "(-) Capital a integralizar", A, "D"),
    ("2.3.2", "RESERVAS", S),
    ("2.3.2.01", "Reserva legal", A),
    ("2.3.2.02", "Reservas de lucros", A),
    ("2.3.3", "LUCROS OU PREJUÍZOS ACUMULADOS", S),
    ("2.3.3.01", "Lucros acumulados", A, None, "lucros_acumulados"),
    ("2.3.3.02", "(-) Prejuízos acumulados", A, "D", "prejuizos_acumulados"),
    ("2.3.4", "ADIANTAMENTO PARA FUTURO AUMENTO DE CAPITAL", S),
    ("2.3.4.01", "AFAC - sócios", A, None, "afac"),
    ("2.3.9", "APURAÇÃO DO RESULTADO", S),
    ("2.3.9.01", "Resultado do exercício (apuração)", A, None, "apuracao_resultado"),
    ("3", "RECEITAS", S),
    ("3.1", "RECEITA BRUTA", S, None, None, "RECEITA_BRUTA"),
    ("3.1.01", "Receita de venda de mercadorias", A, None, "receita_vendas"),
    ("3.1.02", "Receita de prestação de serviços", A, None, "receita_servicos"),
    ("3.2", "DEDUÇÕES DA RECEITA BRUTA", S, "D", None, "DEDUCOES"),
    ("3.2.01", "(-) Simples Nacional sobre faturamento", A, "D", "deducao_simples"),
    ("3.2.02", "(-) ICMS sobre vendas", A, "D"),
    ("3.2.03", "(-) ISS sobre serviços", A, "D"),
    ("3.2.04", "(-) PIS sobre faturamento", A, "D"),
    ("3.2.05", "(-) COFINS sobre faturamento", A, "D"),
    ("3.2.06", "(-) Devoluções e cancelamentos", A, "D"),
    ("3.3", "RECEITAS FINANCEIRAS", S, None, None, "RECEITAS_FINANCEIRAS"),
    ("3.3.01", "Rendimentos de aplicações financeiras", A, None, "rendimentos_aplicacoes"),
    ("3.3.02", "Juros recebidos", A, None, "juros_recebidos"),
    ("3.3.03", "Descontos obtidos", A, None, "descontos_obtidos"),
    ("3.4", "OUTRAS RECEITAS OPERACIONAIS", S, None, None, "OUTRAS_RECEITAS"),
    ("3.4.01", "Outras receitas", A, None, "outras_receitas"),
    ("4", "CUSTOS E DESPESAS", S),
    ("4.1", "CUSTOS", S, None, None, "CUSTOS"),
    ("4.1.01", "Custo das mercadorias vendidas", A, None, "cmv"),
    ("4.1.02", "Custo dos serviços prestados", A, None, "csp"),
    ("4.2", "DESPESAS OPERACIONAIS", S, None, None, "DESPESAS_OPERACIONAIS"),
    ("4.2.1", "DESPESAS COM PESSOAL", S),
    ("4.2.1.01", "Salários e ordenados", A, None, "despesa_salarios"),
    ("4.2.1.02", "Pró-labore", A, None, "despesa_pro_labore"),
    ("4.2.1.03", "INSS patronal", A, None, "despesa_inss"),
    ("4.2.1.04", "FGTS", A, None, "despesa_fgts"),
    ("4.2.1.05", "Férias", A, None, "despesa_ferias"),
    ("4.2.1.06", "13º salário", A, None, "despesa_decimo_terceiro"),
    ("4.2.1.07", "Vale-transporte", A, None, "despesa_vale_transporte"),
    ("4.2.1.08", "Vale-refeição e alimentação", A, None, "despesa_vale_refeicao"),
    ("4.2.2", "DESPESAS ADMINISTRATIVAS", S),
    ("4.2.2.01", "Aluguéis e ocupação", A, None, "despesa_aluguel"),
    ("4.2.2.02", "Energia elétrica", A, None, "despesa_energia"),
    ("4.2.2.03", "Água e esgoto", A, None, "despesa_agua"),
    ("4.2.2.04", "Telefone e internet", A, None, "despesa_telecom"),
    ("4.2.2.05", "Material de escritório", A, None, "despesa_material"),
    ("4.2.2.06", "Honorários contábeis", A, None, "despesa_honorarios_contabeis"),
    ("4.2.2.07", "Serviços de terceiros", A, None, "despesa_servicos_terceiros"),
    ("4.2.2.08", "Softwares e assinaturas", A, None, "despesa_software"),
    ("4.2.2.09", "Combustíveis", A, None, "despesa_combustivel"),
    ("4.2.2.10", "Manutenção e reparos", A, None, "despesa_manutencao"),
    ("4.2.2.11", "Condomínio", A, None, "despesa_condominio"),
    ("4.2.2.12", "Seguros", A, None, "despesa_seguros"),
    ("4.2.2.13", "Depreciação e amortização", A, None, "despesa_depreciacao"),
    ("4.2.2.99", "Despesas diversas", A, None, "despesa_diversas"),
    ("4.2.3", "DESPESAS COM VENDAS", S),
    ("4.2.3.01", "Comissões sobre vendas", A),
    ("4.2.3.02", "Propaganda e publicidade", A, None, "despesa_publicidade"),
    ("4.2.4", "DESPESAS TRIBUTÁRIAS", S),
    ("4.2.4.01", "IPTU", A, None, "despesa_iptu"),
    ("4.2.4.02", "Taxas e contribuições", A, None, "despesa_taxas"),
    ("4.2.4.03", "Multas fiscais", A),
    ("4.3", "DESPESAS FINANCEIRAS", S, None, None, "DESPESAS_FINANCEIRAS"),
    ("4.3.01", "Tarifas bancárias", A, None, "despesa_tarifas"),
    ("4.3.02", "Juros passivos", A, None, "despesa_juros"),
    ("4.3.03", "IOF", A, None, "despesa_iof"),
    ("4.3.04", "Multas por atraso", A, None, "despesa_multas"),
    ("4.3.05", "Descontos concedidos", A, None, "descontos_concedidos"),
    ("4.4", "OUTRAS DESPESAS OPERACIONAIS", S, None, None, "OUTRAS_DESPESAS"),
    ("4.4.01", "Outras despesas", A),
    ("4.9", "PROVISÃO PARA IRPJ E CSLL", S, None, None, "IRPJ_CSLL"),
    ("4.9.01", "IRPJ", A, None, "despesa_irpj"),
    ("4.9.02", "CSLL", A, None, "despesa_csll"),
]

ROOT_TYPES = {
    "1": (AccountType.ATIVO, Nature.DEVEDORA),
    "2": (AccountType.PASSIVO, Nature.CREDORA),
    "3": (AccountType.RECEITA, Nature.CREDORA),
    "4": (AccountType.DESPESA, Nature.DEVEDORA),
}


def type_for_code(code: str) -> AccountType:
    if code == "2.3" or code.startswith("2.3."):
        return AccountType.PATRIMONIO_LIQUIDO
    return ROOT_TYPES[code.split(".")[0]][0]


def install_default_chart(db: Session, company_id: int) -> int:
    by_code: dict[str, Account] = {}
    for row in TEMPLATE:
        code, name, analytic = row[0], row[1], row[2]
        nat = row[3] if len(row) > 3 else None
        key = row[4] if len(row) > 4 else None
        dre = row[5] if len(row) > 5 else None
        dfc = row[6] if len(row) > 6 else None
        parent_code = code.rsplit(".", 1)[0] if "." in code else None
        parent = by_code.get(parent_code) if parent_code else None
        acc_type = type_for_code(code)
        nature = Nature(nat) if nat else (parent.nature if parent else ROOT_TYPES[code][1])
        dre_group = DreGroup(dre) if dre else (parent.dre_group if parent else None)
        acc = Account(
            company_id=company_id,
            parent_id=parent.id if parent else None,
            code=code,
            name=name,
            type=acc_type,
            nature=nature,
            is_analytic=analytic,
            level=code.count(".") + 1,
            dre_group=dre_group,
            system_key=key,
            dfc_group=DfcGroup(dfc) if dfc else None,
            is_active=True,
        )
        db.add(acc)
        db.flush()
        by_code[code] = acc
    return len(by_code)
