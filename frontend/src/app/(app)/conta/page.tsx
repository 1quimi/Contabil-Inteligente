"use client";
import { useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Field, Input, Loading, Modal, PageHeader, Table, td, th } from "@/components/ui";
import { AlertBadge } from "@/components/security";
import { api } from "@/lib/api";
import { dateTime } from "@/lib/format";

export default function Conta() {
  const { me, reload } = useApp();
  const sessions = useData<any[]>(() => api("/auth/sessions"), []);
  const alerts = useData<any[]>(() => api("/auth/alerts"), []);
  const [f, setF] = useState({ current_password: "", new_password: "", confirm: "" });
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const [askMfa, setAskMfa] = useState(false);
  useEffect(() => { setAskMfa(new URLSearchParams(window.location.search).get("mfa") === "1"); }, []);
  async function change() {
    if (f.new_password !== f.confirm) { setMsg({ tone: "red", text: "As senhas não conferem." }); return; }
    try {
      await api("/auth/change-password", { body: { current_password: f.current_password, new_password: f.new_password } });
      setMsg({ tone: "green", text: "Senha alterada. As outras sessões foram encerradas." });
      setF({ current_password: "", new_password: "", confirm: "" });
      reload(); sessions.refresh(); alerts.refresh();
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); }
  }
  async function revoke(id: number) { await api(`/auth/sessions/${id}`, { method: "DELETE" }); sessions.refresh(); }
  async function markRead() { await api("/auth/alerts/read", { method: "POST" }); alerts.refresh(); reload(); }
  return (
    <div className="space-y-4">
      <PageHeader title="Minha conta" subtitle={`${me.nome} · ${me.email} · ${me.papel_nome}`} />
      {me.must_change_password && <Alert tone="amber">Defina uma nova senha para continuar usando o sistema com segurança.</Alert>}
      {(askMfa || me.mfa_obrigatorio) && !me.mfa_ativo && <Alert tone="amber">O escritório exige a verificação em duas etapas. Ative-a abaixo para continuar usando o sistema.</Alert>}
      <div className="grid gap-4 lg:grid-cols-2">
        <MfaCard />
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
        <Card title="Alertas de segurança da sua conta" actions={alerts.data?.some((a) => !a.lido_em) && <Button variant="secondary" onClick={markRead}>Marcar como lidos</Button>}>
          {alerts.loading ? <Loading /> : !alerts.data?.length ? <p className="text-sm text-slate-500">Nenhum alerta. Avisamos aqui (e por e-mail, se o SMTP estiver configurado) quando houver acesso de um navegador novo, bloqueio por tentativas, troca de senha ou mudança na verificação em duas etapas.</p> : (
            <ul className="divide-y divide-slate-100 text-sm">{alerts.data.map((a) => (
              <li key={a.id} className="py-2">
                <div className="flex items-center gap-2"><AlertBadge g={a.gravidade} /><span className="font-medium">{a.tipo_nome}</span>
                  {!a.lido_em && <Badge tone="blue">Novo</Badge>}<span className="ml-auto text-xs text-slate-500">{dateTime(a.criado_em)}</span></div>
                <div className="text-slate-600">{a.mensagem}</div>
                {a.ip && <div className="text-xs text-slate-500">IP {a.ip}</div>}
              </li>))}</ul>
          )}
        </Card>
      </div>
    </div>
  );
}

function MfaCard() {
  const { reload } = useApp();
  const st = useData<any>(() => api("/auth/mfa"), []);
  const [step, setStep] = useState<null | "senha" | "qr" | "codigos" | "desativar" | "novos">(null);
  const [pw, setPw] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<any>(null);
  const [codes, setCodes] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const close = () => { setStep(null); setPw(""); setCode(""); setErr(null); setSetup(null); };
  async function run(fn: () => Promise<void>) {
    setBusy(true); setErr(null);
    try { await fn(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  const s = st.data;
  return (
    <Card title="Verificação em duas etapas">
      {!s ? <Loading /> : (
        <div className="space-y-3 text-sm">
          <div className="flex items-center gap-2">{s.ativo ? <Badge tone="green">Ativa</Badge> : <Badge tone="amber">Desativada</Badge>}
            {s.obrigatorio && <Badge tone="blue">Exigida pelo escritório</Badge>}</div>
          <p className="text-slate-600">Além da senha, o login pede um código de 6 dígitos gerado no celular por um aplicativo autenticador
            (Google Authenticator, Microsoft Authenticator, Authy e outros). Mesmo que alguém descubra sua senha, não consegue entrar.</p>
          {s.ativo ? (<>
            <p className="text-slate-600">Ativada em {dateTime(s.ativado_em)}. Códigos de recuperação restantes: <b>{s.codigos_restantes}</b>.</p>
            {s.codigos_restantes <= 3 && <Alert tone="amber">Restam poucos códigos de recuperação. Gere novos e guarde-os em lugar seguro.</Alert>}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setStep("novos")}>Gerar novos códigos de recuperação</Button>
              {!s.obrigatorio && <Button variant="secondary" onClick={() => setStep("desativar")}>Desativar</Button>}
            </div>
          </>) : <Button onClick={() => setStep("senha")}>Ativar</Button>}
        </div>
      )}
      <Modal open={step !== null} onClose={() => { if (step !== "codigos") close(); }} title={step === "desativar" ? "Desativar verificação em duas etapas" : step === "novos" ? "Novos códigos de recuperação" : "Ativar verificação em duas etapas"}>
        <div className="space-y-3 text-sm">
          {err && <Alert>{err}</Alert>}
          {step === "senha" && (<>
            <Field label="Confirme sua senha"><Input type="password" autoFocus autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={close}>Cancelar</Button>
              <Button loading={busy} disabled={!pw} onClick={() => run(async () => { setSetup(await api("/auth/mfa/setup", { body: { password: pw } })); setPw(""); setStep("qr"); })}>Continuar</Button></div>
          </>)}
          {step === "qr" && setup && (<>
            <p>1. No aplicativo autenticador, adicione uma conta lendo o QR code abaixo.</p>
            <div className="flex justify-center"><div className="rounded-lg border border-slate-200 p-2" dangerouslySetInnerHTML={{ __html: setup.qr_svg }} /></div>
            <p className="text-xs text-slate-500">Sem câmera? Digite esta chave no aplicativo (tipo: baseada em tempo): <code className="break-all rounded bg-slate-100 px-1 font-mono">{setup.segredo}</code></p>
            <Field label="2. Digite o código de 6 dígitos que aparece no aplicativo"><Input autoFocus inputMode="numeric" maxLength={6} autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} /></Field>
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={close}>Cancelar</Button>
              <Button loading={busy} disabled={code.length < 6} onClick={() => run(async () => { const r = await api("/auth/mfa/enable", { body: { code } }); setCodes(r.codigos_recuperacao); setStep("codigos"); })}>Ativar</Button></div>
          </>)}
          {step === "codigos" && (<>
            <Alert tone="amber">Guarde estes códigos agora (imprima ou anote em lugar seguro). Cada um permite entrar uma vez se você perder o celular. Eles não serão mostrados de novo.</Alert>
            <div className="grid grid-cols-2 gap-1 rounded-lg bg-slate-50 p-3 font-mono text-sm">{codes.map((c) => <div key={c}>{c}</div>)}</div>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => navigator.clipboard?.writeText(codes.join("\n"))}>Copiar</Button>
              <Button onClick={() => { close(); st.refresh(); reload(); }}>Já guardei</Button></div>
          </>)}
          {(step === "desativar" || step === "novos") && (<>
            <Field label="Senha"><Input type="password" autoFocus autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
            <Field label={step === "desativar" ? "Código do aplicativo (ou de recuperação)" : "Código do aplicativo"}><Input value={code} onChange={(e) => setCode(e.target.value)} /></Field>
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={close}>Cancelar</Button>
              {step === "desativar"
                ? <Button variant="danger" loading={busy} disabled={!pw || !code} onClick={() => run(async () => { await api("/auth/mfa/disable", { body: { password: pw, code } }); close(); st.refresh(); reload(); })}>Desativar</Button>
                : <Button loading={busy} disabled={!pw || !code} onClick={() => run(async () => { const r = await api("/auth/mfa/recovery-codes", { body: { password: pw, code } }); setCodes(r.codigos_recuperacao); setPw(""); setCode(""); setStep("codigos"); })}>Gerar</Button>}
            </div>
          </>)}
        </div>
      </Modal>
    </Card>
  );
}
