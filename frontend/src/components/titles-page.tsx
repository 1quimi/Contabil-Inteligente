"use client";
import { Landmark, Plus } from "lucide-react";
import React, { useState } from "react";
import { api } from "@/lib/api";
import { date, money, toNumber } from "@/lib/format";
import { AccountSelect } from "./account-select";
import { useApp, useData } from "./app-context";
import { SettleModal, TitleBadge } from "./finance";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, td, th } from "./ui";

type Kind = "PAGAR" | "RECEBER";

export function TitlesPage({ cid, kind }: { cid: number; kind: Kind }) {
  const { can } = useApp();
  const [f, setF] = useState({ status: "EM_ABERTO", party_id: "", due_from: "", due_to: "", q: "" });
  const list = useData<any>(() => api(`/companies/${cid}/titles`, { query: { kind, ...f } }), [cid, kind, f]);
  const parties = useData<any[]>(() => api(`/companies/${cid}/parties`, { query: { kind: kind === "PAGAR" ? "FORNECEDOR" : "CLIENTE" } }), [cid, kind]);
  const [creating, setCreating] = useState(false);
  const [settle, setSettle] = useState<any | null>(null);
  const [detail, setDetail] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const canPost = can("financeiro.lancar");
  const label = kind === "PAGAR" ? "Contas a pagar" : "Contas a receber";
  const items: any[] = list.data?.itens || [];
  const done = (m: string) => { setMsg(m); setSettle(null); setCreating(false); list.refresh(); };
  const [auto, setAuto] = useState(false);
  const cnt = list.data?.contagem;
  const TABS: [string, string][] = [["EM_ABERTO", "Em aberto"], ["VENCIDO", "Vencidos"], ["QUITADO", kind === "PAGAR" ? "Pagos" : "Recebidos"],
    ["CANCELADO", "Cancelados"], ["", "Todos"]];

  return (
    <div>
      <PageHeader title={label} subtitle={kind === "PAGAR" ? "Fornecedores, despesas e obrigações a vencer." : "Clientes, vendas e serviços a receber."}
        actions={canPost && <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => setAuto(true)}><Landmark size={16} /> Baixar pelo extrato</Button>
          <Button onClick={() => setCreating(true)}><Plus size={16} /> Novo título</Button></div>} />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      {list.data && (
        <div className="mb-4 grid gap-3 sm:grid-cols-3">
          <Kpi label="Em aberto" value={list.data.totais.em_aberto} />
          <Kpi label="Vencido" value={list.data.totais.vencido} tone="neg" />
          <Kpi label="Vence nos próximos 7 dias" value={list.data.totais.vence_7_dias} />
        </div>
      )}
      <Card>
        <div className="mb-3 flex flex-wrap gap-1 border-b border-slate-200" role="tablist">
          {TABS.map(([v, l]) => (
            <button key={v || "TODOS"} role="tab" aria-selected={f.status === v} onClick={() => setF({ ...f, status: v })}
              className={"-mb-px border-b-2 px-3 py-2 text-sm font-medium " + (f.status === v ? "border-navy-900 text-navy-900" : "border-transparent text-slate-500 hover:text-navy-900")}>
              {l}{cnt && <span className={"ml-1.5 rounded-full px-1.5 py-0.5 text-xs " + (v === "VENCIDO" && cnt[v] ? "bg-red-100 text-red-700" : "bg-slate-100 text-slate-600")}>
                {cnt[v || "TODOS"]}</span>}</button>))}
        </div>
        <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <Select value={f.party_id} onChange={set("party_id")}><option value="">{kind === "PAGAR" ? "Todos os fornecedores" : "Todos os clientes"}</option>
            {parties.data?.map((p) => <option key={p.id} value={p.id}>{p.nome}</option>)}</Select>
          <Input type="date" aria-label="Vencimento de" value={f.due_from} onChange={set("due_from")} />
          <Input type="date" aria-label="Vencimento até" value={f.due_to} onChange={set("due_to")} />
          <Input placeholder="Descrição ou documento" value={f.q} onChange={set("q")} />
        </div>
        {list.error && <Alert>{list.error}</Alert>}
        {list.loading && !list.data ? <Loading /> : !items.length ? <Empty>Nenhum título para os filtros escolhidos.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Vencimento</th><th className={th}>{kind === "PAGAR" ? "Fornecedor" : "Cliente"}</th><th className={th}>Descrição</th>
              <th className={th + " text-right"}>Valor</th><th className={th + " text-right"}>Em aberto</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{items.map((t) => (
              <tr key={t.id}>
                <td className={td + " whitespace-nowrap"}>{date(t.vencimento)}</td>
                <td className={td}>{t.pessoa.nome}</td>
                <td className={td}><div className="max-w-sm">{t.descricao}</div>
                  <div className="text-xs text-slate-500">{t.conta.codigo} {t.conta.nome}{t.documento && ` · doc. ${t.documento}`}</div></td>
                <td className={td + " text-right"}><Money value={t.valor} /></td>
                <td className={td + " text-right"}><Money value={t.em_aberto} /></td>
                <td className={td}><TitleBadge t={t} />
                  {t.ultima_baixa && <div className="mt-1 whitespace-nowrap text-xs text-slate-500">
                    {t.status === "QUITADO" ? (kind === "PAGAR" ? "Pago" : "Recebido") : "Última baixa"} em {date(t.ultima_baixa.data)}
                    {t.ultima_baixa.pelo_extrato && <div>pelo extrato bancário</div>}</div>}</td>
                <td className={td + " whitespace-nowrap text-right"}>
                  <div className="flex flex-col items-end gap-1">
                    {canPost && (t.status === "ABERTO" || t.status === "PARCIAL") && <button className="text-pos hover:underline" onClick={() => setSettle(t)}>{kind === "PAGAR" ? "Pagar" : "Receber"}</button>}
                    <button className="text-navy-700 hover:underline" onClick={() => setDetail(t.id)}>Detalhes</button>
                  </div>
                </td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {auto && <AutoSettle cid={cid} onClose={() => setAuto(false)} onDone={(m) => { setAuto(false); done(m); }} />}
      {creating && <NewTitle cid={cid} kind={kind} parties={parties.data || []} onClose={() => setCreating(false)} onDone={done} />}
      {settle && <SettleModal cid={cid} title={settle} onClose={() => setSettle(null)} onDone={done} />}
      {detail && <TitleDetail cid={cid} id={detail} onClose={() => setDetail(null)} onChanged={(m) => { setMsg(m); list.refresh(); }} />}
    </div>
  );
}

function AutoSettle({ cid, onClose, onDone }: { cid: number; onClose: () => void; onDone: (m: string) => void }) {
  const [incl, setIncl] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function run() {
    setBusy(true); setErr(null);
    try {
      const r = await api(`/companies/${cid}/titles/auto-settle`, { body: { incluir_classificadas: incl } });
      onDone(r.baixados ? `${r.baixados} título(s) baixado(s) pelo extrato (${r.recebimentos} recebimento(s), ${r.pagamentos} pagamento(s))`
        + `${r.substituidos ? `; ${r.substituidos} lançamento(s) do extrato estornado(s) para não ficar em dobro` : ""}.`
        : "Nenhuma movimentação do extrato correspondeu a um título em aberto.");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title="Baixar títulos pelo extrato">
      <div className="space-y-3 p-4 text-sm">
        {err && <Alert>{err}</Alert>}
        <p>O sistema procura, nos extratos importados, entradas e saídas com o mesmo valor do saldo em aberto de cada título (vencimento até 60 dias
          antes ou depois) e dá a baixa com a data e a conta do extrato, já conciliada. Quando há mais de um título com o mesmo valor, decide pelo
          nome ou CNPJ na descrição do extrato e pelo vencimento mais próximo; se ainda houver dúvida, a movimentação fica para você escolher em Classificação.</p>
        <p className="text-slate-500">Isso também acontece sozinho ao importar um extrato e ao lançar títulos ou notas novas.</p>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={incl} onChange={(e) => setIncl(e.target.checked)} />
          <span>Incluir movimentações que já foram classificadas como receita ou despesa. O lançamento do extrato é estornado e trocado pela baixa
            do título, para a receita ou a despesa não ficar em dobro.</span></label>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button loading={busy} onClick={run}>Baixar pelo extrato</Button></div>
      </div>
    </Modal>
  );
}

function Kpi({ label, value, tone }: { label: string; value: string; tone?: "neg" }) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</div>
      <div className={"mt-1 text-lg font-semibold " + (tone === "neg" && toNumber(value) > 0 ? "text-neg" : "text-navy-900")}>{money(value)}</div>
    </div>
  );
}

function NewTitle({ cid, kind, parties, onClose, onDone }: { cid: number; kind: Kind; parties: any[]; onClose: () => void; onDone: (m: string) => void }) {
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const ccs = useData<any[]>(() => api(`/companies/${cid}/cost-centers`), [cid]);
  const today = new Date().toISOString().slice(0, 10);
  const [f, setF] = useState<any>({ party_id: "", description: "", document_number: "", amount: "", issue_date: today, competence_date: today, due_date: today,
    account_id: null, cost_center_id: "", mode: "UNICO", n: "2", late_fee_pct: "0", monthly_interest_pct: "0", accrue: true });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const activeParties = parties.filter((p) => p.ativo);
  const acc = accounts.data || [];
  // Sugere contas de resultado coerentes com o tipo, mas permite qualquer analítica (ex.: compra de imobilizado).
  const sorted = [...acc].sort((a, b) => {
    const pref = kind === "PAGAR" ? "DESPESA" : "RECEITA";
    return (a.tipo === pref ? 0 : 1) - (b.tipo === pref ? 0 : 1) || a.codigo.localeCompare(b.codigo);
  });

  async function save() {
    setErr(null); setBusy(true);
    try {
      const n = Number(f.n) || 1;
      const r = await api<any[]>(`/companies/${cid}/titles`, { body: {
        kind, party_id: Number(f.party_id), description: f.description, document_number: f.document_number || null, amount: f.amount,
        issue_date: f.issue_date, competence_date: f.competence_date || null, due_date: f.due_date, account_id: f.account_id,
        cost_center_id: f.cost_center_id ? Number(f.cost_center_id) : null,
        installments: f.mode === "PARCELADO" ? n : 1, recurrence: f.mode === "RECORRENTE" ? n : 1,
        late_fee_pct: f.late_fee_pct || "0", monthly_interest_pct: f.monthly_interest_pct || "0", accrue: f.accrue } });
      onDone(`${r.length} título(s) criado(s).`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open onClose={onClose} title={kind === "PAGAR" ? "Nova conta a pagar" : "Nova conta a receber"} wide>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        {!activeParties.length && <Alert tone="amber">Cadastre antes {kind === "PAGAR" ? "o fornecedor" : "o cliente"} em Clientes e fornecedores.</Alert>}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={kind === "PAGAR" ? "Fornecedor" : "Cliente"}><Select value={f.party_id} onChange={(e) => {
            const p = activeParties.find((x) => String(x.id) === e.target.value);
            setF({ ...f, party_id: e.target.value, account_id: f.account_id || p?.conta_padrao_id || null });
          }}><option value="">Selecione</option>
            {activeParties.map((p) => <option key={p.id} value={p.id}>{p.nome}</option>)}</Select></Field>
          <Field label="Descrição"><Input value={f.description} onChange={set("description")} /></Field>
          <Field label="Valor total (R$)"><Input inputMode="decimal" placeholder="0.00" value={f.amount} onChange={set("amount")} /></Field>
          <Field label="Nº do documento (opcional)"><Input value={f.document_number} onChange={set("document_number")} /></Field>
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Emissão"><Input type="date" value={f.issue_date} onChange={set("issue_date")} /></Field>
          <Field label="Competência"><Input type="date" value={f.competence_date} onChange={set("competence_date")} /></Field>
          <Field label="Vencimento (1ª parcela)"><Input type="date" value={f.due_date} onChange={set("due_date")} /></Field>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={kind === "PAGAR" ? "Conta da despesa/aquisição" : "Conta da receita"}><AccountSelect accounts={sorted} value={f.account_id} onChange={(v) => setF({ ...f, account_id: v })} /></Field>
          <Field label="Centro de custo"><Select value={f.cost_center_id} onChange={set("cost_center_id")}><option value="">Nenhum</option>
            {ccs.data?.filter((c) => c.ativo).map((c) => <option key={c.id} value={c.id}>{c.codigo} - {c.nome}</option>)}</Select></Field>
        </div>
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="Forma"><Select value={f.mode} onChange={set("mode")}><option value="UNICO">Parcela única</option><option value="PARCELADO">Parcelado (divide o valor)</option><option value="RECORRENTE">Recorrente mensal (repete o valor)</option></Select></Field>
          {f.mode !== "UNICO" && <Field label={f.mode === "PARCELADO" ? "Nº de parcelas" : "Nº de meses"}><Input type="number" min={2} max={f.mode === "PARCELADO" ? 120 : 60} value={f.n} onChange={set("n")} /></Field>}
          <Field label="Multa por atraso (%)"><Input inputMode="decimal" value={f.late_fee_pct} onChange={set("late_fee_pct")} /></Field>
          <Field label="Juros ao mês (%)"><Input inputMode="decimal" value={f.monthly_interest_pct} onChange={set("monthly_interest_pct")} /></Field>
        </div>
        <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={f.accrue} onChange={(e) => setF({ ...f, accrue: e.target.checked })} />
          <span>Contabilizar pela competência agora ({kind === "PAGAR" ? "D conta escolhida / C Fornecedores" : "D Clientes / C conta escolhida"}). Desmarcado: o lançamento é feito só na baixa (regime de caixa).</span></label>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button onClick={save} loading={busy} disabled={!f.party_id || !f.description || !f.amount || !f.account_id}>Salvar</Button></div>
      </div>
    </Modal>
  );
}

function TitleDetail({ cid, id, onClose, onChanged }: { cid: number; id: number; onClose: () => void; onChanged: (m: string) => void }) {
  const { can } = useApp();
  const d = useData<any>(() => api(`/companies/${cid}/titles/${id}`), [cid, id]);
  const [action, setAction] = useState<{ type: "cancel" | "reverse"; id?: number } | null>(null);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const t = d.data;
  const canRev = can("financeiro.estornar");

  async function confirm() {
    setErr(null);
    try {
      if (action?.type === "cancel") await api(`/companies/${cid}/titles/${id}/cancel`, { body: { reason } });
      else await api(`/companies/${cid}/settlements/${action?.id}/reverse`, { body: { reason } });
      onChanged(action?.type === "cancel" ? "Título cancelado." : "Baixa estornada.");
      setAction(null); setReason(""); d.refresh();
    } catch (e: any) { setErr(e.message); }
  }

  return (
    <Modal open onClose={onClose} title="Detalhes do título" wide>
      {!t ? <Loading /> : (
        <div className="space-y-3 text-sm">
          {err && <Alert>{err}</Alert>}
          <div className="grid gap-2 sm:grid-cols-3">
            <Info k={t.tipo === "PAGAR" ? "Fornecedor" : "Cliente"} v={t.pessoa.nome} />
            <Info k="Descrição" v={t.descricao} />
            <Info k="Situação" v={<TitleBadge t={t} />} />
            <Info k="Emissão / competência" v={`${date(t.emissao)} / ${date(t.competencia)}`} />
            <Info k="Vencimento" v={date(t.vencimento)} />
            <Info k="Conta" v={`${t.conta.codigo} ${t.conta.nome}`} />
            <Info k="Valor" v={<Money value={t.valor} />} />
            <Info k="Em aberto" v={<Money value={t.em_aberto} />} />
            <Info k="Multa / juros a.m." v={`${toNumber(t.multa_pct)}% / ${toNumber(t.juros_mes_pct)}%`} />
            <Info k="Lançamento de competência" v={t.lancamento_competencia ? `nº ${t.lancamento_competencia}` : "Regime de caixa"} />
            {t.motivo_cancelamento && <Info k="Motivo do cancelamento" v={t.motivo_cancelamento} />}
          </div>
          <div>
            <div className="mb-1 font-medium">Baixas</div>
            {!t.baixas.length ? <div className="text-slate-500">Nenhuma baixa.</div> : (
              <Table>
                <thead><tr><th className={th}>Data</th><th className={th}>Conta</th><th className={th + " text-right"}>Principal</th><th className={th + " text-right"}>Juros + multa</th>
                  <th className={th + " text-right"}>Desconto</th><th className={th + " text-right"}>Total</th><th className={th}>Lanç.</th><th className={th}></th></tr></thead>
                <tbody>{t.baixas.map((b: any) => (
                  <tr key={b.id} className={b.status === "ESTORNADA" ? "text-slate-400 line-through" : ""}>
                    <td className={td}>{date(b.data)}</td><td className={td}>{b.conta}</td>
                    <td className={td + " text-right"}><Money value={b.principal} /></td>
                    <td className={td + " text-right"}><Money value={toNumber(b.juros) + toNumber(b.multa)} /></td>
                    <td className={td + " text-right"}><Money value={b.desconto} /></td>
                    <td className={td + " text-right"}><Money value={b.total} /></td>
                    <td className={td}>{b.lancamento}</td>
                    <td className={td + " text-right no-underline"}>{b.status === "ATIVA" ? (canRev && <button className="text-neg hover:underline" onClick={() => setAction({ type: "reverse", id: b.id })}>Estornar</button>) : <Badge>Estornada</Badge>}</td>
                  </tr>))}</tbody>
              </Table>
            )}
          </div>
          {action ? (
            <div className="space-y-2 rounded-lg border border-red-200 bg-red-50 p-3">
              <div className="font-medium text-red-800">{action.type === "cancel" ? "Cancelar título" : "Estornar baixa"}</div>
              <p className="text-red-800">{action.type === "cancel" ? "O lançamento de competência, se houver, será estornado. Nada é apagado." : "Será gerado um lançamento de estorno e o título volta a ficar em aberto."}</p>
              <Field label="Motivo"><Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
              <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setAction(null)}>Voltar</Button><Button variant="danger" disabled={reason.trim().length < 5} onClick={confirm}>Confirmar</Button></div>
            </div>
          ) : canRev && t.status !== "CANCELADO" && !t.baixas.some((b: any) => b.status === "ATIVA") && (
            <div className="flex justify-end"><Button variant="secondary" onClick={() => setAction({ type: "cancel" })}>Cancelar título</Button></div>
          )}
        </div>
      )}
    </Modal>
  );
}

function Info({ k, v }: { k: string; v: React.ReactNode }) {
  return <div><div className="text-xs text-slate-500">{k}</div><div className="font-medium">{v}</div></div>;
}
