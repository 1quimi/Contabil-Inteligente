"use client";
import { FileDown, Printer } from "lucide-react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useApp, useData } from "./app-context";
import { Button, Field, Input } from "./ui";

export function PeriodFilter({ start, end, onChange }: { start: string; end: string; onChange: (s: string, e: string) => void }) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:w-96">
      <Field label="De"><Input type="date" value={start} onChange={(e) => onChange(e.target.value, end)} /></Field>
      <Field label="Até"><Input type="date" value={end} onChange={(e) => onChange(start, e.target.value)} /></Field>
    </div>
  );
}

export function PrintButton() {
  return <Button variant="secondary" onClick={() => window.print()} className="print:hidden"><Printer size={16} /> Imprimir</Button>;
}

export function ReportTitle({ company, title, period }: { company: string; title: string; period: string }) {
  return (
    <div className="mb-3 text-center">
      <div className="text-sm font-semibold">{company}</div>
      <div className="text-base font-semibold text-navy-900">{title}</div>
      <div className="text-xs text-slate-500">{period}</div>
    </div>
  );
}

export function yearStart() { return `${new Date().getFullYear()}-01-01`; }

/** Download do relatório no formato escolhido (gerado no servidor com os mesmos dados da tela). */
export function ExportButtons({ cid, name, query, disabled }: { cid: number; name: string; query: Record<string, string | number | boolean | null | undefined>; disabled?: boolean }) {
  const qs = new URLSearchParams();
  Object.entries(query).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") qs.set(k, String(v)); });
  const href = (fmt: string) => `/api/companies/${cid}/reports/export/${name}?${qs.toString()}&format=${fmt}`;
  const cls = "inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-navy-900 hover:bg-slate-50";
  if (disabled) return null;
  return (
    <div className="flex flex-wrap gap-2 print:hidden">
      <a className={cls} href={href("pdf")} download><FileDown size={16} /> PDF</a>
      <a className={cls} href={href("xlsx")} download><FileDown size={16} /> Excel</a>
      <a className={cls} href={href("csv")} download><FileDown size={16} /> CSV</a>
    </div>
  );
}

/** Assinaturas do representante legal e do contador (com CRC), conforme o cadastro da empresa. */
export function Signatures({ cid }: { cid: number }) {
  const { can } = useApp();
  const { data } = useData<{ nome: string | null; cargo: string; faltando: boolean }[]>(() => api(`/companies/${cid}/reports/signatures`), [cid]);
  if (!data) return null;
  return (
    <div className="mt-12 break-inside-avoid">
      <div className="grid grid-cols-2 gap-8">
        {data.map((s, i) => (
          <div key={i} className="text-center text-sm">
            <div className="mx-auto mb-1 w-full max-w-64 border-t border-slate-700" />
            <div className="min-h-5 font-semibold">{s.nome || "\u00a0"}</div>
            <div className="text-slate-600">{s.cargo}</div>
          </div>
        ))}
      </div>
      {data.some((s) => s.faltando) && (
        <p className="mt-3 text-center text-xs text-amber-700 print:hidden">
          Para sair impresso, cadastre o representante legal, o contador e o CRC
          {can("empresa.editar") ? <> em <Link className="underline" href={`/empresas/${cid}`}>dados da empresa</Link>.</> : " nos dados da empresa."}
        </p>
      )}
    </div>
  );
}
