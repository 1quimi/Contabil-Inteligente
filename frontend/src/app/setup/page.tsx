"use client";
import { useEffect, useState } from "react";
import { Alert, Button, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function Setup() {
  const [f, setF] = useState({ office_name: "", office_cnpj: "", name: "", email: "", password: "", confirm: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ configurado: boolean }>("/auth/status").then((s) => { if (s.configurado) window.location.href = "/login"; }).catch(() => {});
  }, []);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (f.password !== f.confirm) { setError("As senhas não conferem."); return; }
    setBusy(true); setError(null);
    try {
      await api("/auth/setup", { body: { office_name: f.office_name, office_cnpj: f.office_cnpj || null, name: f.name, email: f.email, password: f.password } });
      window.location.href = "/empresas/nova";
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  return (
    <div className="flex min-h-screen items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-md space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <h1 className="text-xl font-semibold text-navy-900">Configuração inicial</h1>
          <p className="text-sm text-slate-500">Cadastre o escritório contábil e o administrador geral. Esta tela só aparece uma vez.</p>
        </div>
        {error && <Alert>{error}</Alert>}
        <Field label="Nome do escritório"><Input required value={f.office_name} onChange={set("office_name")} /></Field>
        <Field label="CNPJ do escritório (opcional)"><Input value={f.office_cnpj} onChange={set("office_cnpj")} /></Field>
        <Field label="Seu nome"><Input required value={f.name} onChange={set("name")} /></Field>
        <Field label="E-mail"><Input type="email" required value={f.email} onChange={set("email")} /></Field>
        <Field label="Senha" hint="Mínimo de 10 caracteres, com letras e números."><Input type="password" required value={f.password} onChange={set("password")} /></Field>
        <Field label="Confirme a senha"><Input type="password" required value={f.confirm} onChange={set("confirm")} /></Field>
        <Button type="submit" loading={busy} className="w-full">Criar escritório</Button>
      </form>
    </div>
  );
}
