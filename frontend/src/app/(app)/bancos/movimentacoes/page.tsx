"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AccountSelect } from "@/components/account-select";
import { useApp, useData } from "@/components/app-context";
import { SettleFromTxModal } from "@/components/finance";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { date } from "@/lib/format";

const NATURES: Record<string, string> = {
  RECEITA: "Receita", DESPESA: "Despesa", TRANSFERENCIA_INTERNA: "Transferência entre contas próprias", EMPRESTIMO: "Empréstimo/financiamento",
  APORTE: "Aporte de sócio", ESTORNO: "Estorno/devolução", APLICACAO: "Aplicação financeira", TRIBUTO: "Tributo", PATRIMONIAL: "Patrimonial",
};
const STATUS: Record<string, [string, "gray" | "green" | "amber" | "blue" | "red"]> = {
  PENDENTE: ["Pendente", "amber"], CONTABILIZADO: ["Contabilizado", "green"], CONCILIADO: ["Conciliado", "blue"], IGNORADO: ["Desconsiderado", "gray"],
};
const LEVEL: Record<string, "green" | "amber" | "red"> = { ALTA: "green", MEDIA: "amber", BAIXA: "red" };

export default function Page() {
  return <Suspense><CompanyPage perm="banco.ver">{(cid) => <Movimentacoes cid={cid} />}</CompanyPage></Suspense>;
}

function Movimentacoes({ cid }: { cid: number }) {
  const { can } = useApp();
  const sp = useSearchParams();
  const [f, setF] = useState({ bank_account_id: "", status: sp.get("status") ?? "", level: "", q: "", import_id: sp.get("import") || "" });
  const list = useData<any>(() => api(`/companies/${cid}/bank-transactions`, { query: f }), [cid, f]);
  const banks = useData<any[]>(() => api(`/companies/${cid}/bank-accounts`), [cid]);
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [classify, setClassify] = useState<any | null>(null);
  const [ignore, setIgnore] = useState<any | null>(null);
  const [settleTx, setSettleTx] = useState<any | null>(null);
  const [editTx, setEditTx] = useState<any | null>(null);
  const [undoTx, setUndoTx] = useState<any | null>(null);
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const set = (k: string) => (e: any) => { setSel(new Set()); setF({ ...f, [k]: e.target.value }); };
  const canClassify = can("banco.classificar");

  async function run(fn: () => Promise<string>) {
    setMsg(null);
    try { setMsg({ tone: "green", text: await fn() }); setSel(new Set()); list.refresh(); } catch (e: any) { setMsg({ tone: "red", text: e.message }); }
  }
  const approveBatch = () => run(async () => {
    const r = await api(`/companies/${cid}/bank-transactions/approve-suggestions`, { body: { ids: Array.from(sel) } });
    return `${r.aprovadas.length} contabilizada(s). ${r.ignoradas.length ? `${r.ignoradas.length} não aprovada(s): sem sugestão de média/alta confiança.` : ""}`;
  });

  const items: any[] = list.data?.itens || [];
  return (
    <div>
      <PageHeader title="Classificação das movimentações" subtitle="Alta confiança: regras aprovadas (contabilização automática). Média: sugestão para aprovar. Baixa: revisão manual."
        actions={canClassify && <Button variant="secondary" onClick={() => run(async () => `${(await api(`/companies/${cid}/bank-transactions/reclassify`, { method: "POST" })).reclassificadas} movimentação(ões) reclassificada(s).`)}>Reclassificar pendentes</Button>} />
      {msg && <div className="mb-3"><Alert tone={msg.tone}>{msg.text}</Alert></div>}
      <Card>
        <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <Select value={f.bank_account_id} onChange={set("bank_account_id")}><option value="">Todas as contas</option>{banks.data?.map((b) => <option key={b.id} value={b.id}>{b.nome_banco} {b.agencia}/{b.conta}</option>)}</Select>
          <Select value={f.status} onChange={set("status")}><option value="">Todos os status</option>{Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v[0]}</option>)}</Select>
          <Select value={f.level} onChange={set("level")}><option value="">Todas as confianças</option><option value="ALTA">Alta</option><option value="MEDIA">Média</option><option value="BAIXA">Baixa</option></Select>
          <Input placeholder="Pesquisar descrição" value={f.q} onChange={set("q")} />
        </div>
        {f.import_id && <div className="mb-3 text-sm text-slate-600">Mostrando o arquivo importado nº {f.import_id}. <button className="text-navy-700 underline" onClick={() => setF({ ...f, import_id: "" })}>Mostrar todos</button></div>}
        {canClassify && sel.size > 0 && (
          <div className="mb-3 flex items-center gap-3 rounded-lg bg-navy-50 px-3 py-2 text-sm">
            <span>{sel.size} selecionada(s)</span><Button onClick={approveBatch}>Aprovar sugestões selecionadas</Button>
          </div>
        )}
        {list.error && <Alert>{list.error}</Alert>}
        {list.loading && !list.data ? <Loading /> : !items.length ? <Empty>Nenhuma movimentação para os filtros escolhidos.</Empty> : (
          <Table>
            <thead><tr>
              <th className={th}>{canClassify && <input type="checkbox" aria-label="Selecionar todas" checked={items.length > 0 && items.every((t) => sel.has(t.id))}
                onChange={(e) => setSel(new Set(e.target.checked ? items.filter((t) => t.status === "PENDENTE").map((t) => t.id) : []))} />}</th>
              <th className={th}>Data</th><th className={th}>Descrição</th><th className={th + " text-right"}>Valor</th><th className={th}>Sugestão</th><th className={th}>Status</th><th className={th}></th></tr></thead>
            <tbody>{items.map((t) => {
              const s = t.sugestao;
              return (
                <tr key={t.id}>
                  <td className={td}>{canClassify && t.status === "PENDENTE" && <input type="checkbox" checked={sel.has(t.id)} onChange={(e) => { const n = new Set(sel); e.target.checked ? n.add(t.id) : n.delete(t.id); setSel(n); }} />}</td>
                  <td className={td + " whitespace-nowrap"}>{date(t.data)}</td>
                  <td className={td}><div className="max-w-md">{t.descricao}</div>{t.possivel_duplicado_de && <Badge tone="red">Possível duplicidade</Badge>}</td>
                  <td className={td + " text-right"}><Money value={t.valor} signed /></td>
                  <td className={td}>
                    <div className="max-w-sm space-y-1">
                      {s.nivel && <Badge tone={LEVEL[s.nivel]}>Confiança {({ ALTA: "alta", MEDIA: "média", BAIXA: "baixa" } as Record<string, string>)[s.nivel]}{s.confianca ? ` · ${Math.round(Number(s.confianca) * 100)}%` : ""}</Badge>}
                      {s.natureza && <div className="text-xs font-medium text-slate-700">{NATURES[s.natureza]}</div>}
                      {s.codigo && <div className="text-xs">{s.codigo} - {s.conta}</div>}
                      {s.motivo && <div className="text-xs text-slate-500">{s.motivo}</div>}
                      {t.contabilizacao && (
                        <div className="rounded bg-green-50 px-2 py-1 text-xs text-green-900">
                          {t.status === "CONCILIADO" ? "Conciliado com" : "Lançado em"} lançamento nº {t.contabilizacao.numero}
                          {t.contabilizacao.codigo && <div className="font-medium">{t.contabilizacao.codigo} - {t.contabilizacao.conta}</div>}
                        </div>
                      )}
                    </div>
                  </td>
                  <td className={td}><Badge tone={STATUS[t.status][1]}>{STATUS[t.status][0]}</Badge>{t.motivo_ignorado && <div className="mt-1 text-xs text-slate-500">{t.motivo_ignorado}</div>}</td>
                  <td className={td + " whitespace-nowrap text-right"}>
                    {canClassify && t.status === "PENDENTE" && (
                      <div className="flex flex-col items-end gap-1">
                        {s.account_id && s.nivel !== "BAIXA" && <button className="text-pos hover:underline" onClick={() => run(async () => { const r = await api(`/companies/${cid}/bank-transactions/${t.id}/approve`, { body: { account_id: s.account_id, cost_center_id: s.centro_custo_id, nature: s.natureza } }); return `Lançamento nº ${r.lancamento_numero} criado.`; })}>Aprovar sugestão</button>}
                        <button className="text-navy-700 hover:underline" onClick={() => setClassify(t)}>Classificar</button>
                        {can("financeiro.lancar") && <button className="text-navy-700 hover:underline" onClick={() => setSettleTx(t)}>Baixar título</button>}
                        <button className="text-slate-500 hover:underline" onClick={() => setIgnore(t)}>Desconsiderar</button>
                      </div>
                    )}
                    {canClassify && t.status === "CONTABILIZADO" && (
                      <div className="flex flex-col items-end gap-1">
                        {t.contabilizacao?.editavel && <button className="text-navy-700 hover:underline" onClick={() => setEditTx(t)}>Editar</button>}
                        <button className="text-slate-500 hover:underline" onClick={() => setUndoTx(t)}>Desfazer</button>
                      </div>
                    )}
                    {t.status === "CONCILIADO" && can("banco.conciliar") && <button className="text-slate-500 hover:underline" onClick={() => run(async () => { await api(`/companies/${cid}/reconciliations/by-transaction/${t.id}`, { method: "DELETE" }); return "Conciliação desfeita. A movimentação voltou para pendente."; })}>Desfazer conciliação</button>}
                    {canClassify && t.status === "IGNORADO" && <button className="text-navy-700 hover:underline" onClick={() => run(async () => { await api(`/companies/${cid}/bank-transactions/${t.id}/restore`, { method: "POST" }); return "Movimentação restaurada."; })}>Restaurar</button>}
                  </td>
                </tr>);
            })}</tbody>
          </Table>
        )}
        {list.data && <div className="mt-2 text-xs text-slate-500">{list.data.total} movimentação(ões)</div>}
      </Card>
      {classify && accounts.data && <Classificar cid={cid} tx={classify} accounts={accounts.data} canRules={can("banco.regras")} onClose={() => setClassify(null)}
        onDone={(t: string) => { setClassify(null); setMsg({ tone: "green", text: t }); list.refresh(); }} />}
      {editTx && accounts.data && <Classificar cid={cid} tx={editTx} edit accounts={accounts.data} canRules={false} onClose={() => setEditTx(null)}
        onDone={(t: string) => { setEditTx(null); setMsg({ tone: "green", text: t }); list.refresh(); }} />}
      {undoTx && <Desfazer cid={cid} tx={undoTx} onClose={() => setUndoTx(null)}
        onDone={(t: string) => { setUndoTx(null); setMsg({ tone: "green", text: t }); list.refresh(); }} />}
      {settleTx && <SettleFromTxModal cid={cid} tx={settleTx} onClose={() => setSettleTx(null)}
        onDone={(t: string) => { setSettleTx(null); setMsg({ tone: "green", text: t }); list.refresh(); }} />}
      {ignore && <Ignorar cid={cid} tx={ignore} onClose={() => setIgnore(null)} onDone={() => { setIgnore(null); list.refresh(); }} />}
    </div>
  );
}

function Classificar({ cid, tx, accounts, canRules, edit, onClose, onDone }: any) {
  const ccs = useData<any[]>(() => api(`/companies/${cid}/cost-centers`), [cid]);
  const s = tx.sugestao;
  const cur = edit ? tx.contabilizacao : null;
  const [f, setF] = useState<any>(cur
    ? { account_id: cur.account_id, cost_center_id: cur.centro_custo_id || "", history: cur.historico || "", criar_regra: false, regra_automatica: false, padrao: "", reason: "" }
    : { account_id: s.account_id, cost_center_id: s.centro_custo_id || "", history: "", criar_regra: false, regra_automatica: false, padrao: "", reason: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setErr(null); setBusy(true);
    try {
      if (edit) {
        const r = await api(`/companies/${cid}/bank-transactions/${tx.id}/edit`, { body: {
          account_id: f.account_id, cost_center_id: f.cost_center_id ? Number(f.cost_center_id) : null, history: f.history || null, reason: f.reason || null } });
        onDone(`Lançamento nº ${cur.numero} estornado e substituído pelo lançamento nº ${r.lancamento_numero}.`);
        return;
      }
      const r = await api(`/companies/${cid}/bank-transactions/${tx.id}/approve`, { body: {
        account_id: f.account_id, cost_center_id: f.cost_center_id ? Number(f.cost_center_id) : null, history: f.history || null,
        nature: f.account_id === s.account_id ? s.natureza : null, criar_regra: f.criar_regra, regra_automatica: f.regra_automatica, padrao: f.padrao || null } });
      onDone(`Lançamento nº ${r.lancamento_numero} criado.${r.regra_id ? ` Regra criada; ${r.reclassificadas} movimentação(ões) pendente(s) reclassificada(s).` : ""}`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={edit ? "Editar movimentação contabilizada" : "Classificar movimentação"} wide>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="rounded-lg bg-slate-50 p-3 text-sm"><div className="font-medium">{tx.descricao}</div><div>{date(tx.data)} · <Money value={tx.valor} signed /></div></div>
        {edit && <Alert tone="amber">Data e valor vêm do extrato do banco e não mudam. Ao salvar, o lançamento nº {cur.numero} é estornado (fica registrado no Diário) e um novo lançamento é gerado com a conta, o centro de custo e o histórico abaixo.</Alert>}
        <Alert tone="blue">Transferências entre contas próprias, empréstimos, aportes, aplicações e estornos não são receita nem despesa: escolha a conta patrimonial correspondente (ex.: Numerário em trânsito, Empréstimos, Capital, Aplicações).</Alert>
        <Field label={Number(tx.valor) > 0 ? "Contrapartida (conta creditada)" : "Contrapartida (conta debitada)"}><AccountSelect accounts={accounts} value={f.account_id} onChange={(v) => setF({ ...f, account_id: v })} /></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Centro de custo"><Select value={f.cost_center_id} onChange={(e) => setF({ ...f, cost_center_id: e.target.value })}><option value="">Nenhum</option>{ccs.data?.filter((c) => c.ativo).map((c) => <option key={c.id} value={c.id}>{c.codigo} - {c.nome}</option>)}</Select></Field>
          <Field label="Histórico (opcional)"><Input value={f.history} onChange={(e) => setF({ ...f, history: e.target.value })} placeholder="Padrão: descrição do extrato" /></Field>
        </div>
        {edit && <Field label="Motivo da correção (opcional)" hint="Vai no histórico do estorno. Em branco: correção da classificação da movimentação bancária."><Input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>}
        {!edit && <div className="rounded-lg border border-slate-200 p-3">
          <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={f.criar_regra} onChange={(e) => setF({ ...f, criar_regra: e.target.checked })} /> Ensinar: criar regra para movimentações semelhantes</label>
          {f.criar_regra && (
            <div className="mt-2 space-y-2">
              <Field label="Texto que identifica a movimentação" hint="Em branco: descrição do extrato sem números (datas, valores, identificadores)."><Input value={f.padrao} onChange={(e) => setF({ ...f, padrao: e.target.value })} /></Field>
              {canRules && <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={f.regra_automatica} onChange={(e) => setF({ ...f, regra_automatica: e.target.checked })} /> <span>Aprovar como regra automática (alta confiança): as próximas movimentações que casarem serão contabilizadas sem revisão.</span></label>}
            </div>
          )}
          {!f.criar_regra && <p className="mt-1 text-xs text-slate-500">Mesmo sem regra, o sistema memoriza esta escolha e passa a sugerir a mesma conta (confiança média).</p>}
        </div>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save} loading={busy} disabled={!f.account_id}>{edit ? "Salvar correção" : "Contabilizar"}</Button></div>
      </div>
    </Modal>
  );
}

function Ignorar({ cid, tx, onClose, onDone }: any) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function save() {
    try { await api(`/companies/${cid}/bank-transactions/${tx.id}/ignore`, { body: { reason } }); onDone(); } catch (e: any) { setErr(e.message); }
  }
  return (
    <Modal open onClose={onClose} title="Desconsiderar movimentação">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <p className="text-sm text-slate-600">Use apenas para registros que não devem gerar lançamento (ex.: duplicidade enviada pelo banco). O motivo fica registrado e a ação pode ser desfeita.</p>
        <Field label="Motivo"><Textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save} disabled={reason.trim().length < 5}>Desconsiderar</Button></div>
      </div>
    </Modal>
  );
}

function Desfazer({ cid, tx, onClose, onDone }: any) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setErr(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/bank-transactions/${tx.id}/undo`, { body: { reason } });
      onDone(`Lançamento estornado (estorno nº ${r.estorno_numero}). A movimentação voltou para pendente.`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title="Desfazer contabilização">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="rounded-lg bg-slate-50 p-3 text-sm"><div className="font-medium">{tx.descricao}</div><div>{date(tx.data)} · <Money value={tx.valor} signed /></div></div>
        <p className="text-sm text-slate-600">O lançamento nº {tx.contabilizacao?.numero} será estornado (os dois ficam registrados no Diário) e a movimentação volta para pendente, para ser classificada de novo, conciliada ou desconsiderada.</p>
        <Field label="Motivo"><Textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button variant="danger" onClick={save} loading={busy} disabled={reason.trim().length < 5}>Desfazer</Button></div>
      </div>
    </Modal>
  );
}
