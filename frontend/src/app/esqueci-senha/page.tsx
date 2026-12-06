"use client";
import Link from "next/link";
import { useState } from "react";
import { Alert, Button, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function Esqueci() {
  const [email, setEmail] = useState("");
  const [msg, setMsg] = useState<{ tone: "red" | "green" | "amber"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setMsg(null);
    try {
      const r = await api<{ mensagem: string }>("/auth/forgot-password", { body: { email } });
      setMsg({ tone: "green", text: r.mensagem });
    } catch (err: any) {
      setMsg({ tone: err.code === "smtp_nao_configurado" ? "amber" : "red", text: err.message });
    } finally { setBusy(false); }
  }
  return (
    <div className="flex min-h-screen items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <h1 className="text-xl font-semibold text-navy-900">Esqueci minha senha</h1>
          <p className="text-sm text-slate-500">Informe o e-mail da sua conta. Enviaremos um link para criar uma nova senha.</p>
        </div>
        {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
        <Field label="E-mail"><Input type="email" required autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Button type="submit" loading={busy} className="w-full">Enviar link</Button>
        <p className="text-sm"><Link className="text-navy-700 hover:underline" href="/login">Voltar para o login</Link></p>
      </form>
    </div>
  );
}
