
// Cálculos do simulador tributário 2026 (portados do simulador do usuário). Estimativa mensal; não substitui a apuração.
import type { SimulationInput, TaxResult, Cnae, ObligationDetail } from "./types";
import { TaxRegime } from "./types.ts";

const MEI_REVENUE_LIMIT_ANNUAL = 81000;
const MEI_DAS_FIXED_MONTHLY = 85; 
const INSS_CEILING = 8580.00; 

const IRPF_2026_TIERS = [
  { limit: 2428.80, rate: 0, deduction: 0 },
  { limit: 2826.65, rate: 0.075, deduction: 182.16 },
  { limit: 3751.05, rate: 0.15, deduction: 394.16 },
  { limit: 4664.68, rate: 0.225, deduction: 675.49 },
  { limit: Infinity, rate: 0.275, deduction: 908.73 },
];

const SIMPLES_TABLES = {
  I: [
    { limit: 180000, rate: 0.04, deduction: 0 },
    { limit: 360000, rate: 0.073, deduction: 5940 },
    { limit: 720000, rate: 0.095, deduction: 13860 },
    { limit: 1800000, rate: 0.107, deduction: 22500 },
    { limit: 3600000, rate: 0.143, deduction: 87300 },
    { limit: 4800000, rate: 0.19, deduction: 378000 },
  ],
  II: [
    { limit: 180000, rate: 0.045, deduction: 0 },
    { limit: 360000, rate: 0.078, deduction: 5940 },
    { limit: 720000, rate: 0.10, deduction: 13860 },
    { limit: 1800000, rate: 0.11, deduction: 22500 },
    { limit: 3600000, rate: 0.147, deduction: 87300 },
    { limit: 4800000, rate: 0.30, deduction: 720000 },
  ],
  III: [
    { limit: 180000, rate: 0.06, deduction: 0 },
    { limit: 360000, rate: 0.112, deduction: 9360 },
    { limit: 720000, rate: 0.135, deduction: 17640 },
    { limit: 1800000, rate: 0.16, deduction: 35640 },
    { limit: 3600000, rate: 0.21, deduction: 125640 },
    { limit: 4800000, rate: 0.33, deduction: 648000 },
  ],
  IV: [
    { limit: 180000, rate: 0.045, deduction: 0 },
    { limit: 360000, rate: 0.09, deduction: 8100 },
    { limit: 720000, rate: 0.102, deduction: 12420 },
    { limit: 1800000, rate: 0.14, deduction: 39780 },
    { limit: 3600000, rate: 0.22, deduction: 183780 },
    { limit: 4800000, rate: 0.33, deduction: 828000 },
  ],
  V: [
    { limit: 180000, rate: 0.155, deduction: 0 },
    { limit: 360000, rate: 0.18, deduction: 4500 },
    { limit: 720000, rate: 0.195, deduction: 9900 },
    { limit: 1800000, rate: 0.205, deduction: 17100 },
    { limit: 3600000, rate: 0.23, deduction: 62100 },
    { limit: 4800000, rate: 0.305, deduction: 540000 },
  ],
};

const formatCurrency = (value: number) => value.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });

function calculateIrpf2026(base: number): { tax: number; rateLabel: string; rules: string } {
    if (base <= 0) return { tax: 0, rateLabel: '0%', rules: 'Isenção total' };
    
    // 1. Cálculo Tabela Progressiva Padrão
    const tier = IRPF_2026_TIERS.find(t => base <= t.limit) || IRPF_2026_TIERS[IRPF_2026_TIERS.length - 1];
    let initialTax = (base * tier.rate) - tier.deduction;
    initialTax = Math.max(0, initialTax);
    
    // 2. Redução Especial 2026 (Abatimento fornecido)
    let reduction = 0;
    let ruleText = '';
    
    if (base <= 5000) {
        reduction = 312.89; // Abatimento que garante isenção até 5k
        ruleText = 'Isenção efetiva ampliada para R$ 5.000,00 via abatimento de R$ 312,89.';
    } else if (base <= 7350) {
        reduction = 978.62 - (0.133145 * base); // Fórmula redutora gradual
        ruleText = 'Redução gradual aplicada (Fórmula 2026 para rendas até R$ 7.350,00).';
    } else {
        ruleText = 'Cálculo padrão pela Tabela Progressiva 2026 (sem abatimento adicional).';
    }

    const finalTax = Math.max(0, initialTax - Math.max(0, reduction));
    const effectiveRate = base > 0 ? (finalTax / base) * 100 : 0;
    
    return { 
        tax: finalTax, 
        rateLabel: effectiveRate > 0 ? `${effectiveRate.toFixed(1)}%`.replace('.', ',') : '0%',
        rules: ruleText
    };
}

function getObligations(regime: TaxRegime, cnae: Cnae): ObligationDetail[] {
    const list: ObligationDetail[] = [];
    const isHealth = cnae.code.startsWith('86');

    if (regime === TaxRegime.AUTONOMO) {
        list.push({ name: 'Carnê-Leão', deadline: 'Último dia útil do mês seguinte', description: 'Recolhimento mensal obrigatório do IR para rendimentos recebidos de PF ou exterior.' });
        list.push({ name: 'DIRPF 2027', deadline: '30 de abril de 2027', description: 'Declaração anual consolidando todos os rendimentos do ano-calendário 2026.' });
    }

    if (regime === TaxRegime.MEI) {
        list.push({ name: 'DAS-MEI', deadline: 'Dia 20 de cada mês', description: 'Pagamento mensal unificado (INSS + ISS/ICMS).' });
        list.push({ name: 'DASN-SIMEI', deadline: '31 de maio', description: 'Declaração anual de faturamento do MEI.' });
    }

    if (regime === TaxRegime.SIMPLES_NACIONAL) {
        list.push({ name: 'PGDAS-D', deadline: 'Dia 20 de cada mês', description: 'Geração da guia unificada do Simples Nacional.' });
        list.push({ name: 'DEFIS', deadline: '31 de março', description: 'Informações socioeconômicas e fiscais da ME/EPP.' });
        list.push({ name: 'eSocial', deadline: 'Dia 15 do mês seguinte', description: 'Escrituração de obrigações previdenciárias e trabalhistas.' });
        list.push({ name: 'DCTFWeb', deadline: 'Dia 15 do mês seguinte', description: 'Confissão de débitos previdenciários.' });
    }

    if (regime === TaxRegime.LUCRO_PRESUMIDO || regime === TaxRegime.LUCRO_REAL) {
        list.push({ name: 'EFD-Reinf', deadline: 'Dia 15 de cada mês', description: 'Escrituração de retenções e informações fiscais.' });
        list.push({ name: 'EFD-Contribuições', deadline: 'Mensal', description: 'Escrituração de PIS e COFINS.' });
        list.push({ name: 'DCTF', deadline: 'Mensal', description: 'Declaração de débitos federais.' });
        list.push({ name: 'ECF', deadline: 'Anual (Julho)', description: 'Escrituração Contábil Fiscal.' });
    }

    if (isHealth) {
        list.push({ name: 'DMED', deadline: 'Último dia útil de fevereiro', description: 'Declaração de Serviços Médicos e de Saúde (Obrigatória para área de Saúde).' });
    }

    return list;
}

function calculateAutonomo(monthlyRevenue: number, deductibleExpenses: number, cnae: Cnae): TaxResult {
  const inssRate = 0.11; // Alíquota simplificada (pode ser 20% dependendo do plano, aqui simulamos a mínima comum para comparação)
  const inss = Math.min(monthlyRevenue, INSS_CEILING) * inssRate;
  const baseIRPF = Math.max(0, monthlyRevenue - inss - deductibleExpenses);
  const { tax: irpf, rateLabel: irpfRate, rules: irpfRules } = calculateIrpf2026(baseIRPF);
  const iss = monthlyRevenue * 0.05; 
  
  const totalTax = inss + irpf + iss;
  const inssLimitNote = monthlyRevenue > INSS_CEILING ? ` (Limitado ao teto de ${formatCurrency(INSS_CEILING)})` : '';
  
  return {
    regime: TaxRegime.AUTONOMO,
    totalTax,
    effectiveRate: totalTax / monthlyRevenue,
    netIncome: monthlyRevenue - totalTax - deductibleExpenses,
    obligations: getObligations(TaxRegime.AUTONOMO, cnae),
    isApplicable: true,
    notes: `Regras 2026: INSS Autônomo de ${(inssRate * 100)}%${inssLimitNote}. IRPF: ${irpfRules}`,
    taxBreakdown: [
      { name: `INSS Autônomo (${(inssRate * 100)}%)`, value: inss },
      { name: `IRPF 2026 (Alíquota Efetiva: ${irpfRate})`, value: irpf },
      { name: 'ISS Estimado (5%)', value: iss },
    ],
  };
}

const pctBr = (v: number) => `${(v * 100).toFixed(2).replace('.', ',')}%`;

function simplesDas(annex: keyof typeof SIMPLES_TABLES, rbt12: number, monthlyRevenue: number) {
    const table = SIMPLES_TABLES[annex];
    const tier = table.find(t => rbt12 <= t.limit) || table[table.length - 1];
    const rate = rbt12 > 0 ? ((rbt12 * tier.rate) - tier.deduction) / rbt12 : table[0].rate;
    return { rate, das: monthlyRevenue * rate };
}

function calculateSimplesNacional(monthlyRevenue: number, cnae: Cnae, proLabore: number, deductibleExpenses: number,
                                  history?: SimulationInput['history']): TaxResult {
    // RBT12 (faixa): com histórico, a receita dos 12 meses anteriores ao PA; no início de atividade, a média dos meses
    // desde a abertura × 12 (Res. CGSN 140, art. 22). Sem histórico, a receita mensal informada × 12.
    const useHistory = !!history && history.meses > 0 && history.receita > 0;
    const rbt12 = useHistory ? (history!.meses >= 12 ? history!.receita : history!.receita / history!.meses * 12) : monthlyRevenue * 12;
    if (!cnae.simplesAnnex || rbt12 > 4800000) {
      return { regime: TaxRegime.SIMPLES_NACIONAL, totalTax: 'Não aplicável', effectiveRate: 'Não aplicável', netIncome: 'Não aplicável', obligations: [], isApplicable: false };
    }
    
    const isSubjectToFactorR = cnae.simplesAnnex === 'V';
    // Fator R = folha ÷ receita dos mesmos meses (razão das somas = razão das médias no início de atividade).
    const currentFactorR = useHistory ? history!.folha / history!.receita : (rbt12 > 0 ? (proLabore * 12) / rbt12 : 0);
    const currentAnnex = (isSubjectToFactorR && currentFactorR >= 0.28) ? 'III' : cnae.simplesAnnex;
    
    const { rate: dasRate, das } = simplesDas(currentAnnex, rbt12, monthlyRevenue);
    const inss = Math.min(proLabore, INSS_CEILING) * 0.11;
    const irpf = calculateIrpf2026(proLabore - inss).tax;
    // Anexo IV: a CPP (20% sobre o pró-labore) não está no DAS e é recolhida à parte (LC 123/2006, art. 18, § 5º-C).
    const cppAnexoIV = currentAnnex === 'IV' ? proLabore * 0.20 : 0;
    
    let totalTax = das + inss + irpf + cppAnexoIV;
    const taxBreakdown = [
        { name: `DAS (Anexo ${currentAnnex}, alíquota efetiva ${pctBr(dasRate)})`, value: das },
        { name: 'INSS Pró-labore (11%, retido do sócio)', value: inss },
        { name: 'IRPF Pró-labore', value: irpf },
        { name: 'CPP fora do DAS (Anexo IV, 20%)', value: cppAnexoIV }
    ].filter(t => t.value > 0);

    const notes: string[] = [];
    if (isSubjectToFactorR) {
        notes.push(useHistory
            ? `Fator R ${pctBr(currentFactorR)} = folha ${formatCurrency(history!.folha)} ÷ receita ${formatCurrency(history!.receita)} `
              + `(${history!.meses} ${history!.meses === 1 ? 'mês' : 'meses'} antes do PA): Anexo ${currentAnnex}. RBT12 ${formatCurrency(rbt12)}.`
            : `Fator R ${pctBr(currentFactorR)} estimado pelo pró-labore informado, como se fosse igual nos 12 meses: Anexo ${currentAnnex}.`);
    }
    if (isSubjectToFactorR && currentAnnex === 'V') {
        const target = simplesDas('III', rbt12, monthlyRevenue);
        if (useHistory) {
            const falta = 0.28 * history!.receita - history!.folha;
            notes.push(`Para o Anexo III faltam ${formatCurrency(falta)} de folha nesses meses; no Anexo III o DAS seria ${formatCurrency(target.das)}.`);
        } else {
            const targetPL = monthlyRevenue * 0.28;
            const targetInss = Math.min(targetPL, INSS_CEILING) * 0.11;
            const targetIrpf = calculateIrpf2026(targetPL - targetInss).tax;
            const savings = totalTax - (target.das + targetInss + targetIrpf);
            if (savings > 0) notes.push(`Economia de ${formatCurrency(savings)}/mês se utilizar Pró-labore de ${formatCurrency(targetPL)} (Fator R).`);
        }
    }

    return {
        regime: TaxRegime.SIMPLES_NACIONAL, totalTax, effectiveRate: totalTax / monthlyRevenue, netIncome: monthlyRevenue - totalTax - deductibleExpenses,
        obligations: getObligations(TaxRegime.SIMPLES_NACIONAL, cnae), isApplicable: true, notes: notes.join('\n'), taxBreakdown
    };
}

function calculateMei(monthlyRevenue: number, cnae: Cnae, deductibleExpenses: number): TaxResult {
  const annual = monthlyRevenue * 12;
  const isOk = cnae.isMeiAllowed && annual <= MEI_REVENUE_LIMIT_ANNUAL;
  return {
    regime: TaxRegime.MEI, totalTax: isOk ? MEI_DAS_FIXED_MONTHLY : 'Não aplicável', 
    effectiveRate: isOk ? MEI_DAS_FIXED_MONTHLY / monthlyRevenue : 'Não aplicável',
    netIncome: isOk ? monthlyRevenue - MEI_DAS_FIXED_MONTHLY - deductibleExpenses : 'Não aplicável',
    obligations: getObligations(TaxRegime.MEI, cnae), isApplicable: isOk, taxBreakdown: isOk ? [{ name: 'DAS MEI', value: MEI_DAS_FIXED_MONTHLY }] : []
  };
}

function calculateLucroPresumido(monthlyRevenue: number, cnae: Cnae, proLabore: number, deductibleExpenses: number): TaxResult {
    const baseIrpj = monthlyRevenue * cnae.presumedProfitRate.irpj;
    const irpj = baseIrpj * 0.15;
    const adicionalIrpj = Math.max(0, baseIrpj - 20000) * 0.10;
    const csll = (monthlyRevenue * cnae.presumedProfitRate.csll) * 0.09;
    
    // 2026: PIS, COFINS, ISS/ICMS mantidos
    const pisCofins = monthlyRevenue * 0.0365; // PIS 0.65% + COFINS 3%
    const issIcms = monthlyRevenue * (cnae.activityType === 'service' ? 0.05 : 0.18);
    const impostosAtuais = pisCofins + issIcms;

    // Reforma Tributária 2026 (Transição): CBS 0.9% + IBS 0.1% = 1%
    // Compensável com PIS/COFINS
    const ivaTeste = monthlyRevenue * 0.01;
    const pisCofinsEfetivo = Math.max(0, pisCofins - ivaTeste);

    const inssEmpresa = proLabore * 0.20;
    const inssSocio = proLabore > 0 ? Math.min(proLabore, INSS_CEILING) * 0.11 : 0;
    const irpfSocio = calculateIrpf2026(proLabore - inssSocio).tax;
    const folha = inssEmpresa + inssSocio + irpfSocio;

    const totalTax = irpj + adicionalIrpj + csll + pisCofinsEfetivo + issIcms + ivaTeste + folha;
    
    return {
        regime: TaxRegime.LUCRO_PRESUMIDO, totalTax, effectiveRate: totalTax / monthlyRevenue, netIncome: monthlyRevenue - totalTax - deductibleExpenses,
        obligations: getObligations(TaxRegime.LUCRO_PRESUMIDO, cnae), isApplicable: true,
        notes: `Simulação 2026 (Transição): CBS (0,9%) e IBS (0,1%) como teste, compensáveis com PIS/COFINS. O IVA integral inicia gradativamente a partir de 2027.`,
        taxBreakdown: [
            { name: 'IRPJ/CSLL (Base Presumida)', value: irpj + adicionalIrpj + csll }, 
            { name: 'PIS/COFINS/ISS/ICMS', value: pisCofinsEfetivo + issIcms }, 
            { name: 'IVA Teste (CBS/IBS - 1%)', value: ivaTeste }, 
            { name: 'Encargos Pró-labore', value: folha }
        ]
    };
}

function calculateLucroReal(monthlyRevenue: number, cnae: Cnae, deductibleExpenses: number, proLabore: number): TaxResult {
    // Encargos sobre a folha
    const inssEmpresa = proLabore * 0.20;
    const inssSocio = proLabore > 0 ? Math.min(proLabore, INSS_CEILING) * 0.11 : 0;
    const irpfSocio = calculateIrpf2026(proLabore - inssSocio).tax;
    const folha = inssEmpresa + inssSocio + irpfSocio;

    // 2026: PIS, COFINS, ISS/ICMS mantidos
    const basePisCofins = Math.max(0, monthlyRevenue - deductibleExpenses);
    const pisCofinsEf = basePisCofins * 0.0925; // PIS 1.65% + COFINS 7.6%
    const issIcms = monthlyRevenue * (cnae.activityType === 'service' ? 0.05 : 0.18);

    // Reforma Tributária 2026 (Transição): CBS 0.9% + IBS 0.1% = 1%
    // Compensável com PIS/COFINS
    const ivaTeste = basePisCofins * 0.01;
    const pisCofinsEfetivo = Math.max(0, pisCofinsEf - ivaTeste);

    // Lucro para base de IRPJ/CSLL
    const profit = monthlyRevenue - deductibleExpenses - proLabore - inssEmpresa - pisCofinsEfetivo - ivaTeste - issIcms;
    
    // IRPJ (15% + 10% adicional) + CSLL (9%)
    let irpjCsll = 0;
    if (profit > 0) {
        const irpj = (profit * 0.15) + (Math.max(0, profit - 20000) * 0.10);
        const csll = profit * 0.09;
        irpjCsll = irpj + csll;
    }

    const totalTax = irpjCsll + pisCofinsEfetivo + issIcms + ivaTeste + folha;
    
    const formatBr = (val: number) => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(val);
    const details = [
        `Receita Bruta: ${formatBr(monthlyRevenue)}`,
        `(-) Despesas Dedutíveis: ${formatBr(deductibleExpenses)}`,
        `(-) Pró-labore: ${formatBr(proLabore)}`,
        `(-) INSS Patronal: ${formatBr(inssEmpresa)}`,
        `(-) PIS/COFINS/ISS/ICMS: ${formatBr(pisCofinsEfetivo + issIcms)}`,
        `(-) IVA Teste (1% compensável): ${formatBr(ivaTeste)}`,
        `(=) Lucro (Base de Cálculo): ${formatBr(profit)}`
    ];

    if (profit <= 0) {
        details.push('');
        details.push('Como a base de cálculo é R$ 0,00 ou negativa, o valor do IRPJ e da CSLL é zerado.');
    } else {
        details.push('');
        details.push('Como houve lucro, aplica-se IRPJ (15% + 10% adicional) e CSLL (9%).');
    }

    return {
        regime: TaxRegime.LUCRO_REAL, totalTax, effectiveRate: totalTax / monthlyRevenue, netIncome: monthlyRevenue - totalTax - deductibleExpenses,
        obligations: getObligations(TaxRegime.LUCRO_REAL, cnae), isApplicable: true,
        notes: `Simulação 2026 (Transição): CBS (0,9%) e IBS (0,1%) como teste, compensáveis com PIS/COFINS. O IVA integral inicia gradativamente a partir de 2027.`,
        calculationDetails: details,
        taxBreakdown: [
            { name: 'IRPJ/CSLL (Lucro Real)', value: irpjCsll }, 
            { name: 'PIS/COFINS/ISS/ICMS', value: pisCofinsEfetivo + issIcms }, 
            { name: 'IVA Teste (CBS/IBS - 1%)', value: ivaTeste }, 
            { name: 'Encargos Pró-labore', value: folha }
        ]
    };
}

export const calculateTaxes = (input: SimulationInput, cnae: Cnae): { results: TaxResult[], summary: string } => {
  const { revenueSources, deductibleExpenses, proLabore, history } = input;
  const monthlyRevenue = revenueSources.reduce((s, c) => s + c, 0);
  const results: TaxResult[] = [
    calculateAutonomo(monthlyRevenue, deductibleExpenses, cnae),
    calculateMei(monthlyRevenue, cnae, deductibleExpenses),
    calculateSimplesNacional(monthlyRevenue, cnae, proLabore, deductibleExpenses, history),
    calculateLucroPresumido(monthlyRevenue, cnae, proLabore, deductibleExpenses),
    calculateLucroReal(monthlyRevenue, cnae, deductibleExpenses, proLabore),
  ];
  const best = results.filter(r => r.isApplicable).reduce((p, c) => (c.totalTax as number) < (p.totalTax as number) ? c : p);
  return { results, summary: `Simulação concluída para ${cnae.description}. O melhor regime é o ${best.regime}.` };
};
