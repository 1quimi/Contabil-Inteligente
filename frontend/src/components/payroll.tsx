"use client";
import { Badge } from "./ui";

export const SITUACAO: Record<string, [string, "green" | "amber" | "gray"]> = {
  ATIVO: ["Ativo", "green"], AFASTADO: ["Afastado", "amber"], DESLIGADO: ["Desligado", "gray"],
};
export const CONTRATO: Record<string, string> = {
  INDETERMINADO: "Prazo indeterminado", DETERMINADO: "Prazo determinado", EXPERIENCIA: "Experiência", APRENDIZ: "Aprendiz",
  NAO_SE_APLICA: "Não se aplica (sócio)",
};
export const PARENTESCO: Record<string, string> = {
  FILHO: "Filho(a)", CONJUGE: "Cônjuge", COMPANHEIRO: "Companheiro(a)", ENTEADO: "Enteado(a)", PAI_MAE: "Pai ou mãe", OUTRO: "Outro",
};
export const RUN_KINDS: Record<string, string> = {
  MENSAL: "Folha mensal", FERIAS: "Férias", DECIMO_PRIMEIRA: "13º salário - 1ª parcela", DECIMO_SEGUNDA: "13º salário - 2ª parcela",
  RESCISAO: "Rescisão",
};
export const RESCISAO: Record<string, string> = {
  SEM_JUSTA_CAUSA: "Dispensa sem justa causa", PEDIDO_DEMISSAO: "Pedido de demissão", JUSTA_CAUSA: "Dispensa por justa causa",
  TERMINO_CONTRATO: "Término de contrato por prazo determinado", ACORDO: "Acordo entre as partes (art. 484-A da CLT)",
};

export function StatusBadge({ s }: { s: string }) {
  const [label, tone] = SITUACAO[s] || [s, "gray"];
  return <Badge tone={tone}>{label}</Badge>;
}

export function RunBadge({ s }: { s: string }) {
  return s === "FECHADA" ? <Badge tone="green">Fechada</Badge> : <Badge tone="amber">Rascunho</Badge>;
}

export const competence = (v: string) => (v ? `${v.slice(5, 7)}/${v.slice(0, 4)}` : "");
