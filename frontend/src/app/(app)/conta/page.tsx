"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Field, Input, Loading, PageHeader, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime } from "@/lib/format";

export default function Conta() {
  const { me, reload } = useApp();
  const sessions = useData<any[]>(() => api("/auth/sessions"), []);
  const [f, setF] = useState({ current_password: "", new_password: "", confirm: "" });
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  async function change() {
    if (f.new_password !== f.confirm) { setMsg({ tone: "red", text: "As senhas não conferem." }); return; }
    try {
      await api("/auth/change-password", { body: { current_password: f.current_password, new_password: f.new_password } });
      setMsg({ tone: "green", text: "Senha alterada. As outras sessões foram encerradas." });
      setF({ current_password: "", new_password: "", confirm: "" });
      reload(); sessions.refresh();
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); }
  }
  async function revoke(id: number) { await api(`/auth/sessions/${id}`, { method: "DELETE" }); sessions.refresh(); }
  return (
    <div className="space-y-4">
      <PageHeader title="Minha conta" subtitle={`${me.nome} · ${me.email} · ${me.papel_nome}`} />
      {me.must_change_password && <Alert tone="amber">Defina uma nova senha para continuar usando o sistema com segurança.</Alert>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Alterar senha">
          <div className="space-y-3">
            {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
            <Field label="Senha atual"><Input type="password" autoComplete="current-password" value={f.current_password} onChange={(e) => setF({ ...f, current_password: e.target.value })} /></Field>
            <Field label="Nova senha" hint="Mínimo de 10 caracteres, com letras e números."><Input type="password" autoComplete="new-password" value={f.new_password} onChange={(e) => setF({ ...f, new_password: e.target.value })} /></Field>
            <Field label="Confirme a nova senha"><Input type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} /></Field>
            <Button onClick={change} disabled={!f.current_password || !f.new_password}>Alterar senha</Button>
          </div>
        </Card>
        <Card title="Sessões ativas">
          {sessions.loading ? <Loading /> : (
            <Table>
              <thead><tr><th className={th}>Último acesso</th><th className={th}>IP</th><th className={th}>Navegador</th><th className={th}></th></tr></thead>
              <tbody>{sessions.data?.map((s) => (
                <tr key={s.id}><td className={td + " text-xs"}>{dateTime(s.ultimo_acesso)}</td><td className={td + " text-xs"}>{s.ip}</td>
                  <td className={td + " max-w-[200px] truncate text-xs"} title={s.navegador}>{s.navegador}</td>
                  <td className={td + " text-right"}>{s.atual ? <Badge tone="blue">Esta sessão</Badge> : <button className="text-neg hover:underline" onClick={() => revoke(s.id)}>Encerrar</button>}</td></tr>))}</tbody>
            </Table>
          )}
        </Card>
      </div>
    </div>
  );
}
