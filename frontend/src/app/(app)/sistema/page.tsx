"use client";
import { useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Field, Input, Loading, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { AlertBadge } from "@/components/security";

type Msg = { tone: "red" | "green" | "amber"; text: string } | null;

export default function Sistema() {
  const { canOffice } = useApp();
  const st = useData<any>(() => (canOffice("sistema.configurar") ? api("/system/settings") : null), []);
  if (!canOffice("sistema.configurar")) return <Alert tone="amber">Seu perfil não permite alterar as configurações do sistema.</Alert>;
  return (
    <div className="space-y-4">
      <PageHeader title="Segurança e sistema" subtitle="E-mail para recuperação de senha e alertas, verificação em duas etapas, backups automáticos e assistente de IA." />
      {st.error && <Alert>{st.error}</Alert>}
      {!st.data ? <Loading /> : (
        <div className="grid gap-4 xl:grid-cols-2">
          <EmailCard data={st.data.email} onSaved={st.refresh} />
          <div className="space-y-4">
            <SecurityCard data={st.data.seguranca} onSaved={st.refresh} />
            <AiCard data={st.data.assistente} onSaved={st.refresh} />
          </div>
        </div>
      )}
      <BackupCard />
      <OfficeAlerts />
    </div>
  );
}

function EmailCard({ data, onSaved }: { data: any; onSaved: () => void }) {
  const [f, setF] = useState({ endereco_sistema: data.endereco_sistema || "", servidor: data.servidor || "", porta: data.porta ? String(data.porta) : "587",
    seguranca: data.seguranca || "STARTTLS", usuario: data.usuario || "", senha: "", remetente: data.remetente || "", remetente_nome: data.remetente_nome || "" });
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState<"" | "save" | "test">("");
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  async function save() {
    setBusy("save"); setMsg(null);
    try {
      await api("/system/settings/email", { method: "PUT", body: { ...f, porta: f.porta ? Number(f.porta) : null, senha: f.senha ? f.senha : null,
        servidor: f.servidor || null, usuario: f.usuario || null, remetente: f.remetente || null, remetente_nome: f.remetente_nome || null } });
      setF({ ...f, senha: "" }); setMsg({ tone: "green", text: "Configuração salva. Use “Enviar teste” para conferir." }); onSaved();
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(""); }
  }
  async function test() {
    setBusy("test"); setMsg(null);
    try { const r = await api("/system/settings/email/test", { method: "POST" }); setMsg({ tone: "green", text: `E-mail de teste enviado para ${r.enviado_para}.` }); onSaved(); }
    catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(""); }
  }
  return (
    <Card title="E-mail (SMTP)" actions={data.configurado ? (data.testado_em ? <Badge tone="green">Testado {dateTime(data.testado_em)}</Badge> : <Badge tone="amber">Não testado</Badge>) : <Badge>Não configurado</Badge>}>
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">Usado para o link de “Esqueci minha senha” e para os alertas de segurança. Use a conta de e-mail do escritório.
          No Gmail ou no Outlook/Microsoft 365, ative a verificação em duas etapas da conta e crie uma <b>senha de app</b> para colocar aqui.</p>
        {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
        <Field label="Endereço do sistema (usado nos links)" hint="Como os usuários abrem o sistema no navegador. Neste computador: http://localhost:3000."><Input value={f.endereco_sistema} onChange={set("endereco_sistema")} /></Field>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Servidor SMTP" className="sm:col-span-2"><Input placeholder="smtp.gmail.com" value={f.servidor} onChange={set("servidor")} /></Field>
          <Field label="Porta"><Input inputMode="numeric" value={f.porta} onChange={set("porta")} /></Field>
        </div>
        <Field label="Segurança"><Select value={f.seguranca} onChange={set("seguranca")}>{Object.entries(data.opcoes_seguranca).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</Select></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Usuário"><Input autoComplete="off" value={f.usuario} onChange={set("usuario")} /></Field>
          <Field label="Senha" hint={data.senha_configurada ? "Já existe uma senha salva. Deixe em branco para mantê-la." : undefined}>
            <Input type="password" autoComplete="new-password" value={f.senha} onChange={set("senha")} placeholder={data.senha_configurada ? "••••••••" : ""} /></Field>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="E-mail do remetente"><Input type="email" value={f.remetente} onChange={set("remetente")} /></Field>
          <Field label="Nome do remetente"><Input placeholder="Contábil Inteligente" value={f.remetente_nome} onChange={set("remetente_nome")} /></Field>
        </div>
        <div className="flex gap-2"><Button loading={busy === "save"} onClick={save}>Salvar</Button>
          <Button variant="secondary" loading={busy === "test"} disabled={!data.configurado} onClick={test}>Enviar teste para mim</Button></div>
      </div>
    </Card>
  );
}

function SecurityCard({ data, onSaved }: { data: any; onSaved: () => void }) {
  const { me } = useApp();
  const [msg, setMsg] = useState<Msg>(null);
  async function save(body: any) {
    setMsg(null);
    try { await api("/system/settings/security", { method: "PUT", body }); onSaved(); } catch (e: any) { setMsg({ tone: "red", text: e.message }); }
  }
  return (
    <Card title="Política de acesso">
      <div className="space-y-3 text-sm">
        {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={data.mfa_obrigatorio}
          onChange={(e) => save({ mfa_obrigatorio: e.target.checked, alertar_administradores: data.alertar_administradores })} />
          <span><b>Exigir verificação em duas etapas de todos os usuários.</b> Quem ainda não ativou só consegue abrir Minha conta até ativar.
            {!me.mfa_ativo && <span className="block text-amber-700">Ative primeiro na sua conta (Minha conta).</span>}</span></label>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={data.alertar_administradores}
          onChange={(e) => save({ mfa_obrigatorio: data.mfa_obrigatorio, alertar_administradores: e.target.checked })} />
          <span>Enviar aos administradores, por e-mail, os alertas críticos (conta bloqueada, muitas tentativas do mesmo endereço, backup com falha).</span></label>
      </div>
    </Card>
  );
}

function AiCard({ data, onSaved }: { data: any; onSaved: () => void }) {
  const [f, setF] = useState({ chave: "", modelo: data.modelo || "", aceite: !!data.aceito_em });
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  async function save(ativo: boolean) {
    setBusy(true); setMsg(null);
    try {
      await api("/system/settings/ai", { method: "PUT", body: { ativo, chave: f.chave ? f.chave : null, modelo: f.modelo || null, aceite: f.aceite } });
      setF({ ...f, chave: "" }); onSaved(); setMsg({ tone: "green", text: ativo ? "Assistente ativado." : "Assistente desativado." });
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setMsg(null);
    try { const r = await api("/system/settings/ai/test", { method: "POST" }); setMsg({ tone: "green", text: `A chave funciona (modelo ${r.modelo || f.modelo}).` }); }
    catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(false); }
  }
  return (
    <Card title="Assistente de IA" actions={data.disponivel ? <Badge tone="green">Ativo</Badge> : <Badge>Desativado</Badge>}>
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">O assistente usa o Claude, da Anthropic. Ele responde perguntas sobre a empresa selecionada consultando só o que o perfil do usuário
          pode ver, e nunca grava nada sozinho: lançamentos e contas a pagar/receber sugeridos aparecem como proposta e só são gravados quando o usuário confirma.</p>
        <p className="text-slate-600">Para ativar, crie uma chave em <b>console.anthropic.com</b> (API Keys), com faturamento configurado na conta da Anthropic, e cole abaixo. A chave fica criptografada e não volta para o navegador.</p>
        {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
        <Field label="Chave da API" hint={data.chave_configurada ? "Já existe uma chave salva. Deixe em branco para mantê-la." : undefined}>
          <Input type="password" autoComplete="off" placeholder={data.chave_configurada ? "••••••••" : "sk-ant-..."} value={f.chave} onChange={(e) => setF({ ...f, chave: e.target.value })} /></Field>
        <Field label="Modelo"><Input value={f.modelo} onChange={(e) => setF({ ...f, modelo: e.target.value })} /></Field>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={f.aceite} disabled={!!data.aceito_em} onChange={(e) => setF({ ...f, aceite: e.target.checked })} />
          <span>Estou ciente de que as perguntas e os dados consultados pelo assistente (saldos, lançamentos, títulos, totais de folha, sem CPFs) são enviados à Anthropic para gerar as respostas.
            {data.aceito_em && <span className="block text-xs text-slate-500">Aceito por {data.aceito_por} em {dateTime(data.aceito_em)}.</span>}</span></label>
        <div className="flex flex-wrap gap-2">
          {data.ativo ? <Button variant="secondary" loading={busy} onClick={() => save(false)}>Desativar</Button> : <Button loading={busy} onClick={() => save(true)}>Ativar</Button>}
          {data.ativo && <Button variant="secondary" loading={busy} onClick={() => save(true)}>Salvar alterações</Button>}
          <Button variant="secondary" loading={busy} disabled={!data.chave_configurada} onClick={test}>Testar chave</Button>
        </div>
      </div>
    </Card>
  );
}

function size(n: number | null) {
  if (!n) return "—";
  return n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`;
}

function BackupCard() {
  const b = useData<any>(() => api("/system/backups"), []);
  const [f, setF] = useState<any>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState<"" | "save" | "run">("");
  useEffect(() => { if (b.data && !f) setF({ ...b.data.config, hora: String(b.data.config.hora), manter: String(b.data.config.manter) }); }, [b.data, f]);
  async function save() {
    setBusy("save"); setMsg(null);
    try { await api("/system/backups/settings", { method: "PUT", body: { ...f, hora: Number(f.hora), manter: Number(f.manter) } }); b.refresh(); setMsg({ tone: "green", text: "Agenda de backups salva." }); }
    catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(""); }
  }
  async function run() {
    setBusy("run"); setMsg(null);
    try { const r = await api("/system/backups/run", { method: "POST" }); setMsg({ tone: "green", text: `Backup feito: ${r.arquivo} (${size(r.tamanho)}).` }); }
    catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(""); b.refresh(); }
  }
  const d = b.data;
  return (
    <Card title="Backups automáticos">
      {!d || !f ? <Loading /> : (
        <div className="space-y-3 text-sm">
          <p className="text-slate-600">Uma vez por dia, a partir do horário escolhido, o sistema copia o banco de dados inteiro para a pasta abaixo, confere se o arquivo pode ser lido
            e apaga os automáticos mais antigos que o limite (os manuais nunca são apagados). Se o computador estiver desligado no horário, o backup é feito assim que o sistema abrir.</p>
          <Alert tone="amber">Para se proteger de defeito no disco ou perda do computador, escolha uma pasta em <b>outro disco, pendrive ou pasta sincronizada</b> (OneDrive, Google Drive).
            Com a opção de copiar a chave ligada, quem tiver a pasta consegue ler os dados: proteja-a. Para restaurar, feche o sistema e use o atalho <b>Restaurar backup.bat</b> na pasta da instalação.</Alert>
          {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
          <div className="grid gap-3 md:grid-cols-4">
            <Field label="Situação"><Select value={f.ativo ? "1" : "0"} onChange={(e) => setF({ ...f, ativo: e.target.value === "1" })}><option value="1">Ligado</option><option value="0">Desligado</option></Select></Field>
            <Field label="A partir de (hora)"><Select value={f.hora} onChange={(e) => setF({ ...f, hora: e.target.value })}>{Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}</Select></Field>
            <Field label="Manter os últimos"><Input inputMode="numeric" value={f.manter} onChange={(e) => setF({ ...f, manter: e.target.value })} /></Field>
            <Field label="Copiar a chave junto"><Select value={f.copiar_chave ? "1" : "0"} onChange={(e) => setF({ ...f, copiar_chave: e.target.value === "1" })}><option value="1">Sim</option><option value="0">Não (guardo a chave à parte)</option></Select></Field>
          </div>
          <Field label="Pasta" hint={`Em branco: ${d.pasta_padrao}`}><Input placeholder={d.pasta_padrao} value={f.pasta} onChange={(e) => setF({ ...f, pasta: e.target.value })} /></Field>
          {!f.copiar_chave && d.arquivo_chave && <p className="text-xs text-slate-500">Guarde uma cópia da chave {d.arquivo_chave} em lugar seguro: sem ela o backup não pode ser lido.</p>}
          <div className="flex gap-2"><Button loading={busy === "save"} onClick={save}>Salvar agenda</Button><Button variant="secondary" loading={busy === "run"} onClick={run}>Fazer backup agora</Button></div>
          <Table>
            <thead><tr><th className={th}>Início</th><th className={th}>Tipo</th><th className={th}>Situação</th><th className={th}>Arquivo</th><th className={th + " text-right"}>Tamanho</th><th className={th}></th></tr></thead>
            <tbody>{d.execucoes.length === 0 ? <tr><td className={td + " text-slate-500"} colSpan={6}>Nenhum backup ainda.</td></tr> : d.execucoes.map((r: any) => (
              <tr key={r.id}>
                <td className={td + " whitespace-nowrap text-xs"}>{dateTime(r.inicio)}</td>
                <td className={td + " text-xs"}>{r.tipo === "AUTOMATICO" ? "Automático" : "Manual"}</td>
                <td className={td}>{r.situacao === "OK" ? (r.removido_em ? <Badge>Apagado pela retenção</Badge> : <Badge tone="green">OK</Badge>) : r.situacao === "ERRO" ? <Badge tone="red">Falhou</Badge> : <Badge tone="blue">Em andamento</Badge>}
                  {r.mensagem && <div className="mt-1 max-w-md text-xs text-red-700">{r.mensagem}</div>}</td>
                <td className={td + " text-xs"}>{r.arquivo && <div className="font-mono">{r.arquivo}</div>}{r.pasta && <div className="text-slate-500">{r.pasta}</div>}
                  {r.sha256 && <div className="text-slate-400" title={r.sha256}>SHA-256 {r.sha256.slice(0, 16)}…</div>}</td>
                <td className={td + " text-right text-xs"}>{size(r.tamanho)}</td>
                <td className={td + " text-right"}>{r.disponivel && <a className="text-navy-700 hover:underline" href={`/api/system/backups/${r.id}/download`}>Baixar</a>}</td>
              </tr>))}</tbody>
          </Table>
        </div>
      )}
    </Card>
  );
}

function OfficeAlerts() {
  const { canOffice } = useApp();
  const a = useData<any[]>(() => (canOffice("usuarios.gerenciar") ? api("/system/alerts") : null), []);
  if (!canOffice("usuarios.gerenciar")) return null;
  async function read(id: number) { await api(`/system/alerts/${id}/read`, { method: "POST" }); a.refresh(); }
  return (
    <Card title="Alertas de segurança do escritório">
      {a.loading ? <Loading /> : !a.data?.length ? <p className="text-sm text-slate-500">Nenhum alerta registrado.</p> : (
        <Table>
          <thead><tr><th className={th}>Quando</th><th className={th}>Gravidade</th><th className={th}>Alerta</th><th className={th}>Usuário</th><th className={th}>IP</th><th className={th}></th></tr></thead>
          <tbody>{a.data.map((x) => (
            <tr key={x.id} className={x.lido_em ? "" : "bg-amber-50/40"}>
              <td className={td + " whitespace-nowrap text-xs"}>{dateTime(x.criado_em)}</td>
              <td className={td}><AlertBadge g={x.gravidade} /></td>
              <td className={td}><div className="font-medium">{x.tipo_nome}</div><div className="text-xs text-slate-600">{x.mensagem}</div>
                {x.enviado_por_email && <div className="text-xs text-slate-400">Enviado por e-mail</div>}</td>
              <td className={td + " text-xs"}>{x.usuario?.nome || "—"}</td>
              <td className={td + " text-xs"}>{x.ip || "—"}</td>
              <td className={td + " text-right"}>{!x.lido_em && <button className="text-navy-700 hover:underline" onClick={() => read(x.id)}>Marcar como lido</button>}</td>
            </tr>))}</tbody>
        </Table>
      )}
    </Card>
  );
}
