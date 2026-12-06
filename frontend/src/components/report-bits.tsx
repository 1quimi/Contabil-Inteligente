"use client";
import { Printer } from "lucide-react";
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
