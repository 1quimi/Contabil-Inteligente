"use client";
import { useMemo, useState } from "react";
import { Pencil } from "lucide-react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Field, Input, Loading, Modal, PageHeader, Select, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";

const TYPES: Record<string, string> = { ATIVO: "Ativo", PASSIVO: "Passivo", PATRIMONIO_LIQUIDO: "Patrimônio líquido", RECEITA: "Receita", DESPESA: "Custo/Despesa" };
const DFC_GROUPS: Record<string, string> = { OPERACIONAL: "Operacional", INVESTIMENTO: "Investimento", FINANCIAMENTO: "Financiamento" };
const DRE_GROUPS: Record<string, string> = {
  RECEITA_BRUTA: "Receita bruta", DEDUCOES: "Deduções da receita", CUSTOS: "Custos", DESPESAS_OPERACIONAIS: "Despesas operacionais",
  OUTRAS_RECEITAS: "Outras receitas operacionais", OUTRAS_DESPESAS: "Outras despesas operacionais", RECEITAS_FINANCEIRAS: "Receitas financeiras",
  DESPESAS_FINANCEIRAS: "Despesas financeiras", IRPJ_CSLL: "IRPJ e CSLL",
};

export default function Page() {
  return <CompanyPage perm="contabil.ver">{(cid) => <PlanoContas cid={cid} />}</CompanyPage>;
}

function PlanoContas({ cid }: { cid: number }) {
  const { can } = useApp();
  const [tab, setTab] = useState<"contas" | "centros" | "historicos">("contas");
  return (
    <div>
      <PageHeader title="Plano de contas" subtitle="Contas sintéticas agrupam; somente contas analíticas recebem lançamentos. Clique no nome de uma conta para renomeá-la." />
      <div className="mb-4 flex gap-1 border-b border-slate-200">
        {([["contas", "Contas"], ["centros", "Centros de custo, departamentos e projetos"], ["historicos", "Históricos padronizados"]] as const).map(([k, l]) => (
          <button key={k} onClick={() => setTab(k)} className={cx("-mb-px border-b-2 px-3 py-2 text-sm", tab === k ? "border-navy-900 font-medium text-navy-900" : "border-transparent text-slate-500")}>{l}</button>
        ))}
      </div>
      {tab === "contas" && <Contas cid={cid} canEdit={can("contabil.plano")} />}
      {tab === "centros" && <Centros cid={cid} canEdit={can("contabil.plano")} />}
      {tab === "historicos" && <Historicos cid={cid} canEdit={can("contabil.plano")} />}
    </div>
  );
}

function Contas({ cid, canEdit }: { cid: number; canEdit: boolean }) {
  const { data, error, loading, refresh } = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [q, setQ] = useState("");
  const [edit, setEdit] = useState<any | null>(null);
  const [creating, setCreating] = useState(false);
  const rows = useMemo(() => (data || []).filter((a) => !q || `${a.codigo} ${a.nome} ${a.funcao || ""}`.toLowerCase().includes(q.toLowerCase())), [data, q]);
  if (loading) return <Loading />;
  if (error) return <Alert>{error}</Alert>;
  return (
    <Card title={`${data!.length} contas`} actions={<>
      <Input placeholder="Pesquisar código, nome ou função" value={q} onChange={(e) => setQ(e.target.value)} className="w-64" />
      {canEdit && <Button onClick={() => setCreating(true)}>Nova conta</Button>}
    </>}>
      <Table>
        <thead><tr><th className={th}>Código</th><th className={th}>Nome</th><th className={th}>Tipo</th><th className={th}>Nat.</th><th className={th}>Grupo DRE</th><th className={th}>Referencial RFB</th><th className={th}>Função no sistema</th><th className={th}></th></tr></thead>
        <tbody>{rows.map((a) => (
          <tr key={a.id} className={cx(!a.ativa && "opacity-50")}>
            <td className={td + " num"}>{a.codigo}</td>
            <td className={td} style={{ paddingLeft: 12 + (a.nivel - 1) * 14 }}>
              {canEdit
                ? <button className={cx("group inline-flex items-center gap-1.5 text-left hover:text-navy-700", !a.analitica && "font-semibold")} title="Editar nome e dados da conta" onClick={() => setEdit(a)}>
                    {a.nome}<Pencil size={13} className="shrink-0 text-slate-400 group-hover:text-navy-700" /></button>
                : <span className={a.analitica ? "" : "font-semibold"}>{a.nome}</span>} {!a.ativa && <Badge>inativa</Badge>}</td>
            <td className={td}>{TYPES[a.tipo]}</td>
            <td className={td}>{a.natureza}</td>
            <td className={td + " text-xs"}>{a.grupo_dre ? DRE_GROUPS[a.grupo_dre] : ""}</td>
            <td className={td + " text-xs"}>{a.referencial || <span className="text-slate-400">—</span>}</td>
            <td className={td + " text-xs text-slate-500"}>{a.funcao}</td>
            <td className={td + " text-right"}>{canEdit && <button className="inline-flex items-center gap-1 text-navy-700 hover:underline" onClick={() => setEdit(a)}><Pencil size={14} /> Editar</button>}</td>
          </tr>))}</tbody>
      </Table>
      {creating && <NovaConta cid={cid} contas={data!} onClose={() => setCreating(false)} onSaved={() => { setCreating(false); refresh(); }} />}
      {edit && <EditarConta cid={cid} conta={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); refresh(); }} />}
    </Card>
  );
}

function NovaConta({ cid, contas, onClose, onSaved }: any) {
  const [f, setF] = useState<any>({ parent_id: "", code: "", name: "", is_analytic: true, type: "ATIVO", dre_group: "", referencial_code: "" });
  const [err, setErr] = useState<string | null>(null);
  const parent = contas.find((c: any) => c.id === Number(f.parent_id));
  async function save() {
    setErr(null);
    try {
      await api(`/companies/${cid}/accounts`, { body: {
        parent_id: f.parent_id ? Number(f.parent_id) : null, code: f.code, name: f.name, is_analytic: f.is_analytic,
        type: f.parent_id ? null : f.type, dre_group: f.dre_group || null, referencial_code: f.referencial_code || null } });
      onSaved();
    } catch (e: any) { setErr(e.message); }
  }
  return (
    <Modal open onClose={onClose} title="Nova conta">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Conta superior">
          <Select value={f.parent_id} onChange={(e) => { const p = contas.find((c: any) => c.id === Number(e.target.value)); setF({ ...f, parent_id: e.target.value, code: p ? p.codigo + "." : "" }); }}>
            <option value="">(nenhuma — conta de 1º nível)</option>
            {contas.filter((c: any) => !c.analitica || true).map((c: any) => <option key={c.id} value={c.id}>{c.codigo} - {c.nome}{c.analitica ? " (analítica)" : ""}</option>)}
          </Select>
        </Field>
        {!f.parent_id && <Field label="Tipo"><Select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>{Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>}
        <div className="grid grid-cols-3 gap-3">
          <Field label="Código"><Input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>
          <Field label="Nome" className="col-span-2"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        </div>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.is_analytic} onChange={(e) => setF({ ...f, is_analytic: e.target.checked })} /> Analítica (recebe lançamentos)</label>
        {parent?.analitica && <Alert tone="amber">A conta superior é analítica e passará a ser sintética. Isso só é permitido se ela ainda não tiver lançamentos.</Alert>}
        {(parent ? ["RECEITA", "DESPESA"].includes(parent.tipo) : ["RECEITA", "DESPESA"].includes(f.type)) && (
          <Field label="Grupo da DRE" hint={parent?.grupo_dre ? `Em branco herda: ${DRE_GROUPS[parent.grupo_dre]}` : undefined}>
            <Select value={f.dre_group} onChange={(e) => setF({ ...f, dre_group: e.target.value })}><option value="">—</option>{Object.entries(DRE_GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
          </Field>
        )}
        <Field label="Código no plano referencial da RFB (opcional)"><Input value={f.referencial_code} onChange={(e) => setF({ ...f, referencial_code: e.target.value })} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save}>Criar conta</Button></div>
      </div>
    </Modal>
  );
}

function EditarConta({ cid, conta, onClose, onSaved }: any) {
  const [f, setF] = useState<any>({ name: conta.nome, referencial_code: conta.referencial || "", dre_group: conta.grupo_dre || "", dfc_group: conta.grupo_dfc || "", system_key: conta.funcao || "", is_active: conta.ativa });
  const [err, setErr] = useState<string | null>(null);
  async function save() {
    setErr(null);
    try {
      await api(`/companies/${cid}/accounts/${conta.id}`, { method: "PATCH", body: { ...f, dre_group: f.dre_group || null, dfc_group: f.dfc_group || null, referencial_code: f.referencial_code || null } });
      onSaved();
    } catch (e: any) { setErr(e.message); }
  }
  return (
    <Modal open onClose={onClose} title={`Editar ${conta.codigo}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Nome da conta"><Input autoFocus value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Código referencial RFB"><Input value={f.referencial_code} onChange={(e) => setF({ ...f, referencial_code: e.target.value })} /></Field>
        {["RECEITA", "DESPESA"].includes(conta.tipo) && (
          <Field label="Grupo da DRE"><Select value={f.dre_group} onChange={(e) => setF({ ...f, dre_group: e.target.value })}><option value="">—</option>{Object.entries(DRE_GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        )}
        <Field label="Atividade na DFC" hint="Em branco: herda da conta superior (padrão: operacional)."><Select value={f.dfc_group} onChange={(e) => setF({ ...f, dfc_group: e.target.value })}><option value="">—</option>{Object.entries(DFC_GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        <Field label="Função no sistema" hint="Identificador usado pela classificação automática e pelo encerramento (ex.: despesa_energia). Deixe em branco se não se aplica.">
          <Input value={f.system_key} onChange={(e) => setF({ ...f, system_key: e.target.value })} />
        </Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Conta ativa</label>
        <p className="text-xs text-slate-500">Código, tipo e conta superior não são alteráveis para preservar a rastreabilidade dos lançamentos.</p>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save} disabled={f.name.trim().length < 2}>Salvar</Button></div>
      </div>
    </Modal>
  );
}

const KINDS: Record<string, string> = { CENTRO_CUSTO: "Centro de custo", DEPARTAMENTO: "Departamento", PROJETO: "Projeto" };

function Centros({ cid, canEdit }: { cid: number; canEdit: boolean }) {
  const { data, error, loading, refresh } = useData<any[]>(() => api(`/companies/${cid}/cost-centers`), [cid]);
  const [f, setF] = useState({ code: "", name: "", kind: "CENTRO_CUSTO" });
  const [err, setErr] = useState<string | null>(null);
  async function add() {
    setErr(null);
    try { await api(`/companies/${cid}/cost-centers`, { body: f }); setF({ code: "", name: "", kind: f.kind }); refresh(); } catch (e: any) { setErr(e.message); }
  }
  async function toggle(c: any) {
    try { await api(`/companies/${cid}/cost-centers/${c.id}`, { method: "PUT", body: { code: c.codigo, name: c.nome, kind: c.tipo, is_active: !c.ativo } }); refresh(); } catch (e: any) { setErr(e.message); }
  }
  if (loading) return <Loading />;
  return (
    <Card>
      {(error || err) && <div className="mb-3"><Alert>{error || err}</Alert></div>}
      {canEdit && (
        <div className="mb-4 grid gap-2 sm:grid-cols-[120px_1fr_200px_auto]">
          <Input placeholder="Código" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} />
          <Input placeholder="Nome" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
          <Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
          <Button onClick={add} disabled={!f.code || !f.name}>Adicionar</Button>
        </div>
      )}
      <Table>
        <thead><tr><th className={th}>Código</th><th className={th}>Nome</th><th className={th}>Tipo</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
        <tbody>{data!.map((c) => (
          <tr key={c.id}><td className={td}>{c.codigo}</td><td className={td}>{c.nome}</td><td className={td}>{KINDS[c.tipo]}</td>
            <td className={td}>{c.ativo ? <Badge tone="green">Ativo</Badge> : <Badge>Inativo</Badge>}</td>
            <td className={td + " text-right"}>{canEdit && <button className="text-navy-700 hover:underline" onClick={() => toggle(c)}>{c.ativo ? "Inativar" : "Reativar"}</button>}</td></tr>))}</tbody>
      </Table>
    </Card>
  );
}

function Historicos({ cid, canEdit }: { cid: number; canEdit: boolean }) {
  const { data, error, loading, refresh } = useData<any[]>(() => api(`/companies/${cid}/histories`), [cid]);
  const [f, setF] = useState({ code: "", text: "" });
  const [err, setErr] = useState<string | null>(null);
  async function add() {
    setErr(null);
    try { await api(`/companies/${cid}/histories`, { body: f }); setF({ code: "", text: "" }); refresh(); } catch (e: any) { setErr(e.message); }
  }
  if (loading) return <Loading />;
  return (
    <Card>
      {(error || err) && <div className="mb-3"><Alert>{error || err}</Alert></div>}
      {canEdit && (
        <div className="mb-4 grid gap-2 sm:grid-cols-[120px_1fr_auto]">
          <Input placeholder="Código" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} />
          <Input placeholder="Texto do histórico" value={f.text} onChange={(e) => setF({ ...f, text: e.target.value })} />
          <Button onClick={add} disabled={!f.code || !f.text}>Adicionar</Button>
        </div>
      )}
      <Table>
        <thead><tr><th className={th}>Código</th><th className={th}>Histórico</th></tr></thead>
        <tbody>{data!.map((h) => <tr key={h.id}><td className={td}>{h.codigo}</td><td className={td}>{h.texto}</td></tr>)}</tbody>
      </Table>
    </Card>
  );
}
