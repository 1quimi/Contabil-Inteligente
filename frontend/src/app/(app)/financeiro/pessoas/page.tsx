"use client";
import { Plus } from "lucide-react";
import { useState } from "react";
import { AccountSelect } from "@/components/account-select";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, PageHeader, Select, Table, Textarea, td, th } from "@/components/ui";
import { api } from "@/lib/api";

const KINDS: Record<string, string> = { CLIENTE: "Cliente", FORNECEDOR: "Fornecedor", AMBOS: "Cliente e fornecedor" };

function doc(v: string | null) {
  const d = (v || "").replace(/\D/g, "");
  if (d.length === 14) return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
  if (d.length === 11) return `${d.slice(0, 3)}.${d.slice(3, 6)}.${d.slice(6, 9)}-${d.slice(9)}`;
  return v || "";
}

export default function Page() {
  return <CompanyPage perm="financeiro.ver">{(cid) => <Pessoas cid={cid} />}</CompanyPage>;
}

function Pessoas({ cid }: { cid: number }) {
  const { can } = useApp();
  const [f, setF] = useState({ kind: "", q: "" });
  const list = useData<any[]>(() => api(`/companies/${cid}/parties`, { query: f }), [cid, f]);
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [edit, setEdit] = useState<any | null>(null);
  const canEdit = can("financeiro.lancar");
  return (
    <div>
      <PageHeader title="Clientes e fornecedores" actions={canEdit && <Button onClick={() => setEdit({})}><Plus size={16} /> Novo cadastro</Button>} />
      <Card>
        <div className="mb-3 grid gap-2 sm:grid-cols-3">
          <Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="">Todos</option><option value="CLIENTE">Clientes</option><option value="FORNECEDOR">Fornecedores</option></Select>
          <Input className="sm:col-span-2" placeholder="Nome ou CPF/CNPJ" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        </div>
        {list.error && <Alert>{list.error}</Alert>}
        {list.loading && !list.data ? <Loading /> : !list.data?.length ? <Empty>Nenhum cadastro.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Nome</th><th className={th}>Tipo</th><th className={th}>CPF/CNPJ</th><th className={th}>Contato</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{list.data.map((p) => (
              <tr key={p.id}>
                <td className={td + " font-medium"}>{p.nome}</td><td className={td}>{KINDS[p.tipo]}</td><td className={td + " whitespace-nowrap"}>{doc(p.documento)}</td>
                <td className={td}><div>{p.email}</div><div className="text-xs text-slate-500">{p.telefone}</div></td>
                <td className={td}>{p.ativo ? <Badge tone="green">Ativo</Badge> : <Badge>Inativo</Badge>}</td>
                <td className={td + " text-right"}>{canEdit && <button className="text-navy-700 hover:underline" onClick={() => setEdit(p)}>Editar</button>}</td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {edit && <PartyForm cid={cid} p={edit} accounts={accounts.data || []} onClose={() => setEdit(null)} onDone={() => { setEdit(null); list.refresh(); }} />}
    </div>
  );
}

function PartyForm({ cid, p, accounts, onClose, onDone }: any) {
  const [f, setF] = useState({ kind: p.tipo || "CLIENTE", name: p.nome || "", document: doc(p.documento), email: p.email || "", phone: p.telefone || "",
    default_account_id: p.conta_padrao_id || null, notes: p.observacoes || "", is_active: p.ativo ?? true });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  async function save() {
    setErr(null); setBusy(true);
    try {
      await api(`/companies/${cid}/parties${p.id ? `/${p.id}` : ""}`, { method: p.id ? "PUT" : "POST", body: { ...f, document: f.document || null, email: f.email || null, phone: f.phone || null, notes: f.notes || null } });
      onDone();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={p.id ? "Editar cadastro" : "Novo cliente ou fornecedor"}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Tipo"><Select value={f.kind} onChange={set("kind")}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
          <Field label="CPF ou CNPJ (opcional)"><Input value={f.document} onChange={set("document")} /></Field>
        </div>
        <Field label="Nome / razão social"><Input value={f.name} onChange={set("name")} /></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="E-mail"><Input type="email" value={f.email} onChange={set("email")} /></Field>
          <Field label="Telefone"><Input value={f.phone} onChange={set("phone")} /></Field>
        </div>
        <Field label="Conta contábil padrão (opcional)" hint="Usada como sugestão ao lançar títulos."><AccountSelect accounts={accounts} value={f.default_account_id} onChange={(v) => setF({ ...f, default_account_id: v })} placeholder="Nenhuma" /></Field>
        <Field label="Observações"><Textarea rows={2} value={f.notes} onChange={set("notes")} /></Field>
        {p.id && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Ativo</label>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save} loading={busy} disabled={f.name.trim().length < 2}>Salvar</Button></div>
      </div>
    </Modal>
  );
}
