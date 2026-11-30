"use client";
import { useEffect, useState } from "react";
import { Alert, Button, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ configurado: boolean }>("/auth/status").then((s) => { if (!s.configurado) window.location.href = "/setup"; }).catch(() => {});
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api<{ must_change_password: boolean }>("/auth/login", { body: { email, password } });
      window.location.href = r.must_change_password ? "/conta?trocar=1" : "/painel";
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="hidden flex-col justify-between bg-navy-900 p-10 text-white lg:flex">
        <div className="text-lg font-semibold">Contábil Inteligente</div>
        <div>
          <h1 className="text-3xl font-semibold leading-tight">Escrituração, bancos e demonstrações em um só lugar.</h1>
          <p className="mt-3 max-w-md text-navy-100/80">Partidas dobradas garantidas pelo banco de dados, importação OFX, classificação com aprendizado e conciliação bancária.</p>
        </div>
        <div className="text-xs text-navy-100/60">Acesso restrito a usuários autorizados. Todas as operações são registradas.</div>
      </div>
      <div className="flex items-center justify-center p-6">
        <form onSubmit={submit} className="w-full max-w-sm space-y-4">
          <div>
            <h2 className="text-xl font-semibold text-navy-900">Entrar</h2>
            <p className="text-sm text-slate-500">Use seu e-mail e senha do escritório.</p>
          </div>
          {error && <Alert>{error}</Alert>}
          <Field label="E-mail"><Input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <Field label="Senha"><Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
          <Button type="submit" loading={busy} className="w-full">Entrar</Button>
          <p className="text-xs text-slate-500">Esqueceu a senha? Peça ao administrador do escritório para redefini-la em Usuários e permissões.</p>
        </form>
      </div>
    </div>
  );
}
