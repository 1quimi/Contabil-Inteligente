// Simulador tributário 2026: tipos (portado do "Simulador Tributário 2026 - Brasil" do usuário).
export interface SimulationInput {
  revenueSources: number[];
  deductibleExpenses: number;
  cnaeCode: string;
  proLabore: number;
  /** Histórico real para o Simples: folha (com encargos) e receita somadas nos meses anteriores ao período de apuração
   *  (12, ou os meses desde a abertura no início de atividade). Sem ele, o Fator R é estimado pelo pró-labore. */
  history?: { folha: number; receita: number; meses: number };
}

export const TaxRegime = {
  AUTONOMO: "Autônomo (IRPF)",
  MEI: "MEI",
  SIMPLES_NACIONAL: "Simples Nacional",
  LUCRO_PRESUMIDO: "Lucro Presumido",
  LUCRO_REAL: "Lucro Real",
} as const;
export type TaxRegime = (typeof TaxRegime)[keyof typeof TaxRegime];

export interface ObligationDetail {
  name: string;
  deadline: string;
  description: string;
}

export interface TaxResult {
  regime: TaxRegime;
  totalTax: number | "Não aplicável";
  effectiveRate: number | "Não aplicável";
  netIncome: number | "Não aplicável";
  obligations: ObligationDetail[];
  isApplicable: boolean;
  notes?: string;
  calculationDetails?: string[];
  taxBreakdown?: { name: string; value: number }[];
}

export type SimplesAnnex = "I" | "II" | "III" | "IV" | "V";

export interface Cnae {
  code: string;
  description: string;
  isMeiAllowed: boolean;
  simplesAnnex: SimplesAnnex | null;
  presumedProfitRate: { irpj: number; csll: number };
  type: "classe" | "subclasse";
  isSelectable: boolean;
  activityType: "service" | "commerce" | "industry";
}
