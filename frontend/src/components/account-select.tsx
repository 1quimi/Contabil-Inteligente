"use client";
import { Select } from "./ui";

export function AccountSelect({ accounts, value, onChange, placeholder = "Selecione a conta", className }:
  { accounts: any[]; value: number | string | null | undefined; onChange: (id: number | null) => void; placeholder?: string; className?: string }) {
  return (
    <Select value={value ?? ""} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)} className={className}>
      <option value="">{placeholder}</option>
      {accounts.filter((a) => a.analitica && a.ativa).map((a) => <option key={a.id} value={a.id}>{a.codigo} - {a.nome}</option>)}
    </Select>
  );
}
