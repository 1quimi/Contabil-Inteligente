"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Alert, Button, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function Redefinir() {
  const [token, setToken] = useState("");
  const [f, setF] = useState({ password: "", confirm: "" });
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const [ok, setOk] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    // O token vem no link do e-mail; some da barra de endereço para não ficar no histórico.
    const t = new URLSearchParams(window.location.search).get("token") || "";
    setToken(t);
    if (t) window.history.replaceState(null, "", "/redefinir-senha");
  }, []);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (f.password !== f.confirm) { setMsg({ tone: "red", text: "As senhas não conferem." }); return; }
    setBusy(true); setMsg(null);
    try {
      await api("/auth/reset-password", { body: { token, new_password: f.password } });
      setOk(true);
      setMsg({ tone: "green", text: "Senha alterada. Entre com a nova senha." });
    } catch (err: any) { setMsg({ tone: "red", text: err.message }); } finally { setBusy(false); }
  }
  return (
    <div className="flex min-h-screen items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <h1 className="text-xl font-semibold text-navy-900">Criar nova senha</h1>
          <p className="text-sm text-slate-500">Ao trocar a senha, todas as sessões abertas da sua conta são encerradas.</p>
        </div>
        {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
        {!token && !ok && <Alert tone="amber">Abra esta página pelo link recebido por e-mail.</Alert>}
        {!ok && <>
          <Field label="Nova senha" hint="Mínimo de 10 caracteres, com letras e números."><Input type="password" autoComplete="new-password" required value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
          <Field label="Confirme a nova senha"><Input type="password" autoComplete="new-password" required value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} /></Field>
          <Button type="submit" loading={busy} disabled={!token} className="w-full">Salvar nova senha</Button>
        </>}
        <p className="text-sm"><Link className="text-navy-700 hover:underline" href="/login">Ir para o login</Link></p>
      </form>
    </div>
  );
}
