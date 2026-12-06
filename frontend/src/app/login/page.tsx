"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Alert, Button, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

type LoginOut = { ok: boolean; must_change_password?: boolean; mfa_required?: boolean; challenge?: string };

export default function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ configurado: boolean }>("/auth/status").then((s) => { if (!s.configurado) window.location.href = "/setup"; }).catch(() => {});
  }, []);

  function done(r: LoginOut) {
    window.location.href = r.must_change_password ? "/conta?trocar=1" : "/painel";
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api<LoginOut>("/auth/login", { body: { email, password } });
      if (r.mfa_required && r.challenge) { setChallenge(r.challenge); setPassword(""); }
      else done(r);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function submitCode(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      done(await api<LoginOut>("/auth/login/mfa", { body: { challenge, code } }));
    } catch (err: any) {
      setError(err.message);
      if (/novamente/.test(err.message)) { setChallenge(null); setCode(""); }
    } finally { setBusy(false); }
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
        {!challenge ? (
          <form onSubmit={submit} className="w-full max-w-sm space-y-4">
            <div>
              <h2 className="text-xl font-semibold text-navy-900">Entrar</h2>
              <p className="text-sm text-slate-500">Use seu e-mail e senha do escritório.</p>
            </div>
            {error && <Alert>{error}</Alert>}
            <Field label="E-mail"><Input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
            <Field label="Senha"><Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
            <Button type="submit" loading={busy} className="w-full">Entrar</Button>
            <p className="text-sm"><Link className="text-navy-700 hover:underline" href="/esqueci-senha">Esqueci minha senha</Link></p>
          </form>
        ) : (
          <form onSubmit={submitCode} className="w-full max-w-sm space-y-4">
            <div>
              <h2 className="text-xl font-semibold text-navy-900">Verificação em duas etapas</h2>
              <p className="text-sm text-slate-500">{recovery
                ? "Digite um dos códigos de recuperação que você guardou ao ativar a verificação. Cada código vale uma vez."
                : "Abra o aplicativo autenticador no celular e digite o código de 6 dígitos do Contábil Inteligente."}</p>
            </div>
            {error && <Alert>{error}</Alert>}
            <Field label={recovery ? "Código de recuperação" : "Código"}>
              <Input autoFocus required value={code} autoComplete="one-time-code" inputMode={recovery ? "text" : "numeric"}
                placeholder={recovery ? "XXXXX-XXXXX" : "000000"} maxLength={recovery ? 11 : 6} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <Button type="submit" loading={busy} className="w-full">Confirmar</Button>
            <div className="flex justify-between text-sm">
              <button type="button" className="text-navy-700 hover:underline" onClick={() => { setRecovery(!recovery); setCode(""); setError(null); }}>
                {recovery ? "Usar o aplicativo autenticador" : "Perdi o celular: usar código de recuperação"}</button>
              <button type="button" className="text-slate-500 hover:underline" onClick={() => { setChallenge(null); setCode(""); setError(null); }}>Voltar</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
