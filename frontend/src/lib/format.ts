const brl = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const num = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const toNumber = (v: string | number | null | undefined) => (v === null || v === undefined || v === "" ? 0 : Number(v));
export const money = (v: string | number | null | undefined) => brl.format(toNumber(v));
export const amount = (v: string | number | null | undefined) => num.format(toNumber(v));

export function date(v: string | null | undefined) {
  if (!v) return "";
  const [y, m, d] = v.slice(0, 10).split("-");
  return `${d}/${m}/${y}`;
}

export function dateTime(v: string | null | undefined) {
  if (!v) return "";
  return new Date(v).toLocaleString("pt-BR");
}

export function cnpj(v: string | null | undefined) {
  const d = (v || "").replace(/\D/g, "");
  if (d.length !== 14) return v || "";
  return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
}

export const dc = (s: { valor: string; dc: string }) => `${amount(s.valor)} ${s.dc}`.trim();

export const MONTHS = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"];

export function monthRange(year: number, month: number) {
  const last = new Date(year, month, 0).getDate();
  const mm = String(month).padStart(2, "0");
  return { start: `${year}-${mm}-01`, end: `${year}-${mm}-${String(last).padStart(2, "0")}` };
}

export function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
