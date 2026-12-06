"use client";
import { useState } from "react";
import { AccountSelect } from "@/components/account-select";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { money } from "@/lib/format";

const MATCH: Record<string, string> = { CONTEM: "Contém", COMECA_COM: "Começa com", IGUAL: "Igual a", REGEX: "Expressão regular" };
const DIR: Record<string, string> = { ENTRADA: "Entradas", SAIDA: "Saídas", AMBOS: "Entradas e saídas" };

export default function Page() {
  return <CompanyPage perm="banco.ver">{(cid) => <Regras cid={cid} />}</CompanyPage>;
}

function Regras({ cid }: { cid: number }) {
  const { can } = useApp();
  const rules = useData<any[]>(() => api(`/companies/${cid}/rules`), [cid]);
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [edit, setEdit] = useState<any | null>(null);
  const canEdit = can("banco.regras");
  return (
    <div>
      <PageHeader title="Regras de classificação" subtitle="Regras automáticas geram classificação de alta confiança e contabilização sem revisão. As demais apenas sugerem."
        actions={canEdit && <Button onClick={() => setEdit({})}>Nova regra</Button>} />
      <Card>
        {rules.error && <Alert>{rules.error}</Alert>}
        {rules.loading ? <Loading /> : !rules.data?.length ? <Empty>Nenhuma regra. Crie regras aqui ou ao classificar uma movimentação.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Prioridade</th><th className={th}>Regra</th><th className={th}>Condição</th><th className={th}>Conta</th><th className={th}>Tipo</th><th className={th + " text-right"}>Aplicações</th><th className={th}></th></tr></thead>
            <tbody>{rules.data.map((r) => (
              <tr key={r.id} className={r.ativa ? "" : "opacity-50"}>
                <td className={td + " num"}>{r.prioridade}</td><td className={td}>{r.nome}</td>
                <td className={td + " text-xs"}>{DIR[r.direcao]} · {MATCH[r.tipo]} “{r.padrao}”{r.valor_min && ` · ≥ ${money(r.valor_min)}`}{r.valor_max && ` · ≤ ${money(r.valor_max)}`}</td>
                <td className={td + " text-xs"}>{r.conta}</td>
                <td className={td}>{r.automatica ? <Badge tone="green">Automática</Badge> : <Badge tone="amber">Sugestão</Badge>} {!r.ativa && <Badge>Inativa</Badge>}</td>
                <td className={td + " text-right num"}>{r.aplicacoes}</td>
                <td className={td + " text-right"}>{canEdit && <button className="text-navy-700 hover:underline" onClick={() => setEdit(r)}>Editar</button>}</td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {edit && accounts.data && <RegraForm cid={cid} rule={edit} accounts={accounts.data} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); rules.refresh(); }} />}
    </div>
  );
}

function RegraForm({ cid, rule, accounts, onClose, onSaved }: any) {
  const [f, setF] = useState<any>({
    name: rule.nome || "", match_type: rule.tipo || "CONTEM", pattern: rule.padrao || "", direction: rule.direcao || "SAIDA",
    min_amount: rule.valor_min || "", max_amount: rule.valor_max || "", account_id: rule.account_id || null,
    auto_approve: rule.automatica || false, priority: rule.prioridade || 100, is_active: rule.ativa ?? true,
  });
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  async function save() {
    setErr(null);
    const body = { ...f, min_amount: f.min_amount || null, max_amount: f.max_amount || null, priority: Number(f.priority) };
    try { await api(rule.id ? `/companies/${cid}/rules/${rule.id}` : `/companies/${cid}/rules`, { method: rule.id ? "PUT" : "POST", body }); onSaved(); }
    catch (e: any) { setErr(e.message); }
  }
  return (
    <Modal open onClose={onClose} title={rule.id ? "Editar regra" : "Nova regra"}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Nome"><Input value={f.name} onChange={set("name")} /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Movimentações"><Select value={f.direction} onChange={set("direction")}>{Object.entries(DIR).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
          <Field label="Descrição"><Select value={f.match_type} onChange={set("match_type")}>{Object.entries(MATCH).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        </div>
        <Field label="Texto" hint="Comparação sem acentos e sem diferenciar maiúsculas."><Input value={f.pattern} onChange={set("pattern")} /></Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Valor mínimo"><Input inputMode="decimal" value={f.min_amount} onChange={set("min_amount")} /></Field>
          <Field label="Valor máximo"><Input inputMode="decimal" value={f.max_amount} onChange={set("max_amount")} /></Field>
          <Field label="Prioridade"><Input type="number" value={f.priority} onChange={set("priority")} /></Field>
        </div>
        <Field label="Conta contábil"><AccountSelect accounts={accounts} value={f.account_id} onChange={(v) => setF({ ...f, account_id: v })} /></Field>
        <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={f.auto_approve} onChange={set("auto_approve")} /> <span>Regra automática (alta confiança, contabiliza sem revisão)</span></label>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.is_active} onChange={set("is_active")} /> Ativa</label>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save} disabled={!f.name || !f.pattern || !f.account_id}>Salvar</Button></div>
      </div>
    </Modal>
  );
}
