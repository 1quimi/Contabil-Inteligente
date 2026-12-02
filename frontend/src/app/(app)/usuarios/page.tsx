"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Field, Input, Loading, Modal, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime } from "@/lib/format";

export default function Usuarios() {
  const { me, canOffice } = useApp();
  const users = useData<any[]>(() => (canOffice("usuarios.gerenciar") ? api("/users") : null), []);
  const roles = useData<any[]>(() => api("/roles"), []);
  const companies = useData<any[]>(() => api("/companies"), []);
  const [modal, setModal] = useState<{ kind: "new" | "access" | "reset" | "edit" | "mfa"; user?: any } | null>(null);
  if (!canOffice("usuarios.gerenciar")) return <Alert tone="amber">Seu perfil não permite gerenciar usuários.</Alert>;
  const roleName = (v: string) => roles.data?.find((r) => r.valor === v)?.nome || v;
  const close = () => { setModal(null); users.refresh(); };
  return (
    <div>
      <PageHeader title="Usuários e permissões" subtitle="Administrador e sócio veem todas as empresas. Os demais perfis acessam só as empresas liberadas, com perfil por empresa."
        actions={<Button onClick={() => setModal({ kind: "new" })}>Novo usuário</Button>} />
      <Card>
        {users.loading ? <Loading /> : (
          <Table>
            <thead><tr><th className={th}>Nome</th><th className={th}>E-mail</th><th className={th}>Perfil</th><th className={th}>Empresas</th><th className={th}>Último acesso</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{users.data?.map((u) => (
              <tr key={u.id}>
                <td className={td}>{u.nome}</td><td className={td}>{u.email}</td><td className={td}>{u.papel_nome}</td>
                <td className={td + " text-xs"}>{["ADMIN", "SOCIO"].includes(u.papel) ? "Todas" : u.acessos.length ? u.acessos.map((a: any) => <div key={a.company_id}>{a.empresa} · {roleName(a.papel)}</div>) : <span className="text-slate-400">Nenhuma</span>}</td>
                <td className={td + " text-xs"}>{dateTime(u.ultimo_login)}</td>
                <td className={td}>{u.ativo ? <Badge tone="green">Ativo</Badge> : <Badge>Inativo</Badge>} {u.bloqueado_ate && new Date(u.bloqueado_ate) > new Date() && <Badge tone="red">Bloqueado</Badge>} {u.mfa_ativo && <Badge tone="blue">2 etapas</Badge>}</td>
                <td className={td + " whitespace-nowrap text-right"}>
                  {u.id !== me.id && <>
                    <button className="mr-3 text-navy-700 hover:underline" onClick={() => setModal({ kind: "edit", user: u })}>Editar</button>
                    {!["ADMIN", "SOCIO"].includes(u.papel) && <button className="mr-3 text-navy-700 hover:underline" onClick={() => setModal({ kind: "access", user: u })}>Empresas</button>}
                    <button className="text-navy-700 hover:underline" onClick={() => setModal({ kind: "reset", user: u })}>Redefinir senha</button>
                    {u.mfa_ativo && <button className="ml-3 text-navy-700 hover:underline" onClick={() => setModal({ kind: "mfa", user: u })}>Redefinir 2 etapas</button>}
                  </>}
                </td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {modal?.kind === "new" && <NewUser roles={roles.data || []} onClose={close} />}
      {modal?.kind === "edit" && <EditUser user={modal.user} roles={roles.data || []} onClose={close} />}
      {modal?.kind === "reset" && <Reset user={modal.user} onClose={close} />}
      {modal?.kind === "mfa" && <ResetMfa user={modal.user} onClose={close} />}
      {modal?.kind === "access" && <Access user={modal.user} roles={(roles.data || []).filter((r) => !["ADMIN", "SOCIO"].includes(r.valor))} companies={companies.data || []} onClose={close} />}
    </div>
  );
}

function NewUser({ roles, onClose }: any) {
  const [f, setF] = useState({ name: "", email: "", role: "AUXILIAR", temporary_password: "" });
  const [err, setErr] = useState<string | null>(null);
  async function save() { try { await api("/users", { body: f }); onClose(); } catch (e: any) { setErr(e.message); } }
  return (
    <Modal open onClose={onClose} title="Novo usuário">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Nome"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="E-mail"><Input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
        <Field label="Perfil padrão"><Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{roles.map((r: any) => <option key={r.valor} value={r.valor}>{r.nome}</option>)}</Select></Field>
        <Field label="Senha temporária" hint="O usuário deverá trocá-la no primeiro acesso. Mínimo de 10 caracteres com letras e números."><Input type="password" value={f.temporary_password} onChange={(e) => setF({ ...f, temporary_password: e.target.value })} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save}>Criar usuário</Button></div>
      </div>
    </Modal>
  );
}

function EditUser({ user, roles, onClose }: any) {
  const [f, setF] = useState({ name: user.nome, role: user.papel, is_active: user.ativo });
  const [err, setErr] = useState<string | null>(null);
  async function save() { try { await api(`/users/${user.id}`, { method: "PATCH", body: f }); onClose(); } catch (e: any) { setErr(e.message); } }
  return (
    <Modal open onClose={onClose} title={`Editar ${user.nome}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Nome"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Perfil padrão"><Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{roles.map((r: any) => <option key={r.valor} value={r.valor}>{r.nome}</option>)}</Select></Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Usuário ativo (desativar encerra as sessões abertas)</label>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save}>Salvar</Button></div>
      </div>
    </Modal>
  );
}

function Reset({ user, onClose }: any) {
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function save() { try { await api(`/users/${user.id}/reset-password`, { body: { temporary_password: pw } }); onClose(); } catch (e: any) { setErr(e.message); } }
  return (
    <Modal open onClose={onClose} title={`Redefinir senha de ${user.nome}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Nova senha temporária" hint="Encerra as sessões do usuário e exige troca no próximo acesso."><Input type="password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save}>Redefinir</Button></div>
      </div>
    </Modal>
  );
}

function Access({ user, roles, companies, onClose }: any) {
  const [map, setMap] = useState<Record<number, string>>(() => Object.fromEntries(user.acessos.map((a: any) => [a.company_id, a.papel])));
  const [err, setErr] = useState<string | null>(null);
  async function save() {
    try { await api(`/users/${user.id}/access`, { method: "PUT", body: Object.entries(map).filter(([, r]) => r).map(([c, r]) => ({ company_id: Number(c), role: r })) }); onClose(); }
    catch (e: any) { setErr(e.message); }
  }
  return (
    <Modal open onClose={onClose} title={`Empresas de ${user.nome}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        {companies.map((c: any) => (
          <div key={c.id} className="flex items-center justify-between gap-3 text-sm">
            <span className="truncate">{c.razao_social}</span>
            <Select className="w-56" value={map[c.id] || ""} onChange={(e) => setMap({ ...map, [c.id]: e.target.value })}>
              <option value="">Sem acesso</option>{roles.map((r: any) => <option key={r.valor} value={r.valor}>{r.nome}</option>)}
            </Select>
          </div>))}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save}>Salvar acessos</Button></div>
      </div>
    </Modal>
  );
}

function ResetMfa({ user, onClose }: any) {
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true);
    try { await api(`/users/${user.id}/reset-mfa`, { method: "POST" }); onClose(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`Redefinir verificação em duas etapas de ${user.nome}`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p>Use quando a pessoa perdeu o celular e os códigos de recuperação. A verificação é desligada, as sessões dela são encerradas e
          ela recebe um alerta. No próximo acesso ela cadastra o aplicativo de novo (obrigatório se o escritório exigir).</p>
        <p className="text-slate-500">Confirme a identidade da pessoa por outro meio antes de continuar.</p>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button variant="danger" loading={busy} onClick={go}>Redefinir</Button></div>
      </div>
    </Modal>
  );
}
