"use client";
import { Eraser, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { Fragment, useState } from "react";
import { AccountSelect } from "@/components/account-select";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, money, today, toNumber } from "@/lib/format";

const ORIGINS: Record<string, string> = { MANUAL: "Manual", BANCO: "Extrato bancário", ESTORNO: "Estorno", ENCERRAMENTO: "Encerramento", RATEIO: "Rateio", FINANCEIRO: "Financeiro", FOLHA: "Folha", FISCAL: "Notas fiscais" };

export default function Page() {
  return <CompanyPage perm="contabil.ver">{(cid) => <Lancamentos cid={cid} />}</CompanyPage>;
}

function Lancamentos({ cid }: { cid: number }) {
  const { can } = useApp();
  const [filters, setFilters] = useState({ start: "", end: "", q: "", origin: "", status: "ATIVOS" });
  const [delAll, setDelAll] = useState(false);
  const [purge, setPurge] = useState(false);
  const [msg, setMsg] = useState<{ tone: "green" | "amber"; text: string; list?: string[] } | null>(null);
  const [page, setPage] = useState(0);
  const list = useData<any>(() => api(`/companies/${cid}/entries`, { query: { ...filters, limit: 50, offset: page * 50 } }), [cid, filters, page]);
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [open, setOpen] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [reversing, setReversing] = useState<any | null>(null);
  const set = (k: string) => (e: any) => { setPage(0); setFilters({ ...filters, [k]: e.target.value }); };

  return (
    <div>
      <PageHeader title="Lançamentos contábeis" subtitle="Lançamentos contabilizados não são alterados; correções são feitas por estorno. Pares já estornados podem ser apagados em Apagar estornos."
        actions={<>
          {can("contabil.reabrir") && <Button variant="secondary" onClick={() => setPurge(true)}><Eraser size={16} /> Apagar estornos</Button>}
          {can("contabil.estornar") && <Button variant="danger" onClick={() => setDelAll(true)}><Trash2 size={16} /> Excluir todos os lançamentos</Button>}
          {can("contabil.lancar") && <Button onClick={() => setCreating(true)}><Plus size={16} /> Novo lançamento</Button>}</>} />
      {msg && <div className="mb-3"><Alert tone={msg.tone}>{msg.text}
        {msg.list?.length ? <ul className="mt-1 list-disc pl-5">{msg.list.map((m, i) => <li key={i}>{m}</li>)}</ul> : null}</Alert></div>}
      {delAll && <ExcluirTodos cid={cid} filters={filters} onClose={() => setDelAll(false)} onDone={(r) => {
        setDelAll(false); setPage(0); list.refresh();
        setMsg({ tone: r.nao_estornados ? "amber" : "green", text: `${r.estornados} lançamento(s) excluído(s) por estorno. Os saldos do balancete e dos demais relatórios já estão atualizados.`
          + (r.nao_estornados ? ` ${r.nao_estornados} não puderam ser excluídos:` : ""), list: r.mensagens });
      }} />}
      {purge && <ApagarEstornos cid={cid} filters={filters} onClose={() => setPurge(false)} onDone={(r) => {
        setPurge(false); setPage(0); list.refresh();
        setMsg({ tone: r.bloqueados ? "amber" : "green", text: `${r.lancamentos} lançamento(s) apagado(s) (${r.pares} par(es) de lançamento + estorno). Os saldos continuam os mesmos.`
          + (r.bloqueados ? ` ${r.bloqueados} par(es) ficaram: ${Object.entries(r.motivos_bloqueio).map(([k, v]) => `${v} por ${k}`).join(", ")}.` : "") });
      }} />}
      <Card>
        <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
          <Input type="date" value={filters.start} onChange={set("start")} aria-label="De" />
          <Input type="date" value={filters.end} onChange={set("end")} aria-label="Até" />
          <Input placeholder="Pesquisar histórico" value={filters.q} onChange={set("q")} />
          <Select value={filters.origin} onChange={set("origin")}><option value="">Todas as origens</option>{Object.entries(ORIGINS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
          <Select value={filters.status} onChange={set("status")}><option value="ATIVOS">Ativos (sem os excluídos/estornados)</option><option value="">Todos, inclusive estornos</option><option value="CONTABILIZADO">Contabilizado</option><option value="ESTORNADO">Estornado</option></Select>
        </div>
        {list.error && <Alert>{list.error}</Alert>}
        {list.loading && !list.data ? <Loading /> : !list.data?.itens.length ? <Empty>Nenhum lançamento encontrado.</Empty> : (
          <>
            <Table>
              <thead><tr><th className={th}>Nº</th><th className={th}>Data</th><th className={th}>Histórico</th><th className={th}>Origem</th><th className={th}>Status</th><th className={th + " text-right"}>Valor</th><th className={th}></th></tr></thead>
              <tbody>{list.data.itens.map((e: any) => (
                <Fragment key={e.id}>
                  <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === e.id ? null : e.id)}>
                    <td className={td + " num"}>{e.numero}</td><td className={td}>{date(e.data)}</td>
                    <td className={td}><div className="max-w-xl">{e.historico}</div></td>
                    <td className={td}><Badge tone="blue">{ORIGINS[e.origem]}</Badge></td>
                    <td className={td}>{e.status === "ESTORNADO" ? <Badge tone="red">Estornado</Badge> : <Badge tone="green">Contabilizado</Badge>}</td>
                    <td className={td + " text-right"}><Money value={e.total} /></td>
                    <td className={td + " text-right"} onClick={(ev) => ev.stopPropagation()}>
                      <div className="flex flex-col items-end gap-1">
                        {e.origem === "BANCO" && e.status === "CONTABILIZADO" && can("banco.classificar") && <Link className="text-navy-700 hover:underline" href="/bancos/movimentacoes?status=CONTABILIZADO" title="Trocar conta, centro de custo ou histórico desta movimentação do extrato">Editar no extrato</Link>}
                        {can("contabil.estornar") && e.status === "CONTABILIZADO" && e.origem !== "ESTORNO" && <button className="text-neg hover:underline" onClick={() => setReversing(e)}>Estornar</button>}
                      </div>
                    </td>
                  </tr>
                  {open === e.id && (
                    <tr><td colSpan={7} className="bg-slate-50 px-3 py-3">
                      <table className="w-full text-xs">
                        <thead><tr className="text-slate-500"><th className="text-left">Conta</th><th className="text-left">Histórico da partida</th><th className="text-right">Débito</th><th className="text-right">Crédito</th></tr></thead>
                        <tbody>{e.partidas.map((p: any) => (
                          <tr key={p.id}><td className="py-1">{p.codigo} - {p.conta}</td><td>{p.historico}</td>
                            <td className="num text-right">{toNumber(p.debito) ? money(p.debito) : ""}</td><td className="num text-right">{toNumber(p.credito) ? money(p.credito) : ""}</td></tr>))}</tbody>
                      </table>
                      {e.motivo_estorno && <p className="mt-2 text-xs text-slate-600">Motivo do estorno: {e.motivo_estorno}</p>}
                    </td></tr>
                  )}
                </Fragment>))}</tbody>
            </Table>
            <div className="mt-3 flex items-center justify-between text-sm text-slate-500">
              <span>{list.data.total} lançamento(s)</span>
              <div className="flex gap-2">
                <Button variant="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Anterior</Button>
                <Button variant="secondary" disabled={(page + 1) * 50 >= list.data.total} onClick={() => setPage(page + 1)}>Próxima</Button>
              </div>
            </div>
          </>
        )}
      </Card>
      {creating && accounts.data && <NovoLancamento cid={cid} accounts={accounts.data} onClose={() => setCreating(false)} onSaved={() => { setCreating(false); list.refresh(); }} />}
      {reversing && <Estorno cid={cid} entry={reversing} onClose={() => setReversing(null)} onSaved={() => { setReversing(null); list.refresh(); }} />}
    </div>
  );
}

type Line = { account_id: number | null; debit: string; credit: string; cost_center_id: string; history: string };
const emptyLine = (): Line => ({ account_id: null, debit: "", credit: "", cost_center_id: "", history: "" });

function NovoLancamento({ cid, accounts, onClose, onSaved }: { cid: number; accounts: any[]; onClose: () => void; onSaved: () => void }) {
  const ccs = useData<any[]>(() => api(`/companies/${cid}/cost-centers`), [cid]);
  const hist = useData<any[]>(() => api(`/companies/${cid}/histories`), [cid]);
  const [d, setD] = useState(today());
  const [h, setH] = useState("");
  const [doc, setDoc] = useState("");
  const [lines, setLines] = useState<Line[]>([emptyLine(), emptyLine()]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const parse = (v: string) => toNumber(v.replace(/\./g, "").replace(",", "."));
  const td_ = lines.reduce((s, l) => s + parse(l.debit), 0);
  const tc_ = lines.reduce((s, l) => s + parse(l.credit), 0);
  const balanced = Math.round(td_ * 100) === Math.round(tc_ * 100) && td_ > 0;
  const upd = (i: number, patch: Partial<Line>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));

  async function save() {
    setErr(null); setBusy(true);
    try {
      await api(`/companies/${cid}/entries`, { body: {
        date: d, history: h, document: doc || null,
        lines: lines.filter((l) => l.account_id).map((l) => ({
          account_id: l.account_id, debit: parse(l.debit).toFixed(2), credit: parse(l.credit).toFixed(2),
          cost_center_id: l.cost_center_id ? Number(l.cost_center_id) : null, history: l.history || null })),
      } });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title="Novo lançamento">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="grid gap-3 sm:grid-cols-[160px_1fr_160px]">
          <Field label="Data"><Input type="date" value={d} onChange={(e) => setD(e.target.value)} /></Field>
          <Field label="Histórico">
            <Input list="hist-padrao" value={h} onChange={(e) => setH(e.target.value)} placeholder="Descreva o fato contábil" />
            <datalist id="hist-padrao">{hist.data?.map((x) => <option key={x.id} value={x.texto} />)}</datalist>
          </Field>
          <Field label="Documento"><Input value={doc} onChange={(e) => setDoc(e.target.value)} /></Field>
        </div>
        <div className="space-y-2">
          {lines.map((l, i) => (
            <div key={i} className="grid gap-2 rounded-lg border border-slate-200 p-2 lg:grid-cols-[1fr_130px_130px_180px_auto]">
              <AccountSelect accounts={accounts} value={l.account_id} onChange={(v) => upd(i, { account_id: v })} />
              <Input placeholder="Débito" inputMode="decimal" value={l.debit} onChange={(e) => upd(i, { debit: e.target.value, credit: e.target.value ? "" : l.credit })} className="num text-right" />
              <Input placeholder="Crédito" inputMode="decimal" value={l.credit} onChange={(e) => upd(i, { credit: e.target.value, debit: e.target.value ? "" : l.debit })} className="num text-right" />
              <Select value={l.cost_center_id} onChange={(e) => upd(i, { cost_center_id: e.target.value })}>
                <option value="">Sem centro de custo</option>{ccs.data?.filter((c) => c.ativo).map((c) => <option key={c.id} value={c.id}>{c.codigo} - {c.nome}</option>)}
              </Select>
              <button className="justify-self-end rounded p-2 text-slate-400 hover:bg-slate-100 hover:text-neg disabled:opacity-30" disabled={lines.length <= 2} onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remover partida"><Trash2 size={16} /></button>
            </div>
          ))}
          <Button variant="ghost" onClick={() => setLines([...lines, emptyLine()])}><Plus size={16} /> Adicionar partida</Button>
        </div>
        <div className={cx("flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm", balanced ? "bg-green-50 text-green-800" : "bg-amber-50 text-amber-900")}>
          <span>Débitos: <b className="num">{money(td_)}</b> · Créditos: <b className="num">{money(tc_)}</b></span>
          <span>{balanced ? "Partidas dobradas conferidas" : `Diferença: ${money(td_ - tc_)}`}</span>
        </div>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button onClick={save} loading={busy} disabled={!balanced || !h}>Contabilizar</Button></div>
      </div>
    </Modal>
  );
}

function Estorno({ cid, entry, onClose, onSaved }: any) {
  const [reason, setReason] = useState("");
  const [d, setD] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setErr(null); setBusy(true);
    try { await api(`/companies/${cid}/entries/${entry.id}/reverse`, { body: { reason, date: d || null } }); onSaved(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`Estornar lançamento nº ${entry.numero}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <p className="text-sm text-slate-600">Será gerado um lançamento inverso de {money(entry.total)}. O original fica registrado como estornado, com o vínculo entre os dois. Movimentações bancárias ligadas voltam a ficar pendentes.</p>
        <Field label="Motivo do estorno"><Textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <Field label="Data do estorno" hint="Em branco: mesma data do original se o período estiver aberto; senão, hoje."><Input type="date" value={d} onChange={(e) => setD(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button variant="danger" onClick={save} loading={busy} disabled={reason.trim().length < 5}>Estornar</Button></div>
      </div>
    </Modal>
  );
}

function ExcluirTodos({ cid, filters, onClose, onDone }: { cid: number; filters: any; onClose: () => void; onDone: (r: any) => void }) {
  const q = { start: filters.start, end: filters.end, origin: filters.origin, q: filters.q };
  const prev = useData<any>(() => api(`/companies/${cid}/entries/reverse-all/preview`, { query: q }), [cid, JSON.stringify(q)]);
  const [motivo, setMotivo] = useState("");
  const [conf, setConf] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const p = prev.data;
  const filtro = [filters.start && `de ${date(filters.start)}`, filters.end && `até ${date(filters.end)}`, filters.origin && `origem ${ORIGINS[filters.origin]}`,
    filters.q && `histórico com "${filters.q}"`].filter(Boolean).join(", ");
  async function send() {
    setBusy(true); setErr(null);
    try {
      onDone(await api(`/companies/${cid}/entries/reverse-all`, { body: { ...Object.fromEntries(Object.entries(q).filter(([, v]) => v)), reason: motivo, confirmacao: conf } }));
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title="Excluir todos os lançamentos">
      <div className="space-y-3 p-4 text-sm">
        {err && <Alert>{err}</Alert>}
        <p>Filtro: <b>{filtro || "todos os lançamentos da empresa"}</b>. Para excluir só uma parte, feche e ajuste as datas e a origem na lista.</p>
        {prev.loading && !p ? <Loading /> : p && (
          <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-900">
            <p className="font-medium">{p.lancamentos} lançamento(s) serão excluídos.</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              <li>Cada um recebe um estorno com o motivo (lançamento contabilizado não é apagado), e os saldos do balancete, do balanço, da DRE e dos livros
                ficam zerados para eles na hora.</li>
              <li>Baixas de títulos são estornadas e os títulos voltam a ficar em aberto; lançamentos de títulos cancelam o título; notas fiscais voltam a
                ficar sem lançamento; movimentações do extrato voltam para classificar.</li>
              <li>Lançamentos de encerramento do exercício não entram.</li>
              {p.em_periodo_encerrado > 0 && <li><b>{p.em_periodo_encerrado}</b> estão em período encerrado: o estorno deles sai com a data de hoje, então o balancete
                do período encerrado não muda. Para zerar aquele período, reabra-o antes em Períodos e encerramento.</li>}
            </ul>
          </div>
        )}
        <Field label="Motivo"><Input value={motivo} onChange={(e) => setMotivo(e.target.value)} placeholder="Ex.: refazer a contabilidade do período" /></Field>
        <Field label="Para confirmar, digite EXCLUIR"><Input value={conf} onChange={(e) => setConf(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button variant="danger" loading={busy} disabled={!p?.lancamentos || motivo.trim().length < 5 || conf.trim().toUpperCase() !== "EXCLUIR"}
            onClick={send}>Excluir {p?.lancamentos ?? ""} lançamento(s)</Button></div>
      </div>
    </Modal>
  );
}

function ApagarEstornos({ cid, filters, onClose, onDone }: { cid: number; filters: any; onClose: () => void; onDone: (r: any) => void }) {
  const q = { start: filters.start, end: filters.end };
  const prev = useData<any>(() => api(`/companies/${cid}/entries/purge-reversals/preview`, { query: q }), [cid, JSON.stringify(q)]);
  const [motivo, setMotivo] = useState("");
  const [conf, setConf] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const p = prev.data;
  const filtro = [filters.start && `de ${date(filters.start)}`, filters.end && `até ${date(filters.end)}`].filter(Boolean).join(" ");
  async function send() {
    setBusy(true); setErr(null);
    try {
      onDone(await api(`/companies/${cid}/entries/purge-reversals`, { body: { ...Object.fromEntries(Object.entries(q).filter(([, v]) => v)), reason: motivo, confirmacao: conf } }));
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title="Apagar estornos">
      <div className="space-y-3 p-4 text-sm">
        {err && <Alert>{err}</Alert>}
        <p>Apaga de vez cada lançamento que foi excluído (estornado) junto com o seu estorno. Os dois somam zero, então nenhum saldo muda: só some
          do Diário, do Razão e desta lista. Período: <b>{filtro || "todos"}</b> (use as datas da lista para limitar).</p>
        {prev.loading && !p ? <Loading /> : p && (
          <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-900">
            <p className="font-medium">{p.pares} par(es), {p.lancamentos} lançamento(s), serão apagados. Não dá para desfazer.</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              <li>O conteúdo de cada par (data, histórico, contas e valores) fica guardado na Auditoria.</li>
              <li>Os números apagados não voltam a ser usados, então o Diário fica com saltos na numeração.</li>
              <li>Notas fiscais, títulos e extrato continuam como estão; só perdem o vínculo com o lançamento apagado.</li>
              {p.bloqueados > 0 && <li><b>{p.bloqueados}</b> par(es) ficam: {Object.entries(p.motivos_bloqueio).map(([k, v]) => `${v} por ${k}`).join(", ")}.
                Período encerrado não é alterado; para limpar, reabra-o antes em Períodos e encerramento.</li>}
            </ul>
          </div>
        )}
        <Alert tone="amber">Se a contabilidade deste período já foi entregue (SPED/ECD, livro registrado), não apague: lá o estorno é a forma correta de corrigir.</Alert>
        <Field label="Motivo"><Input value={motivo} onChange={(e) => setMotivo(e.target.value)} placeholder="Ex.: limpar lançamentos duplicados já estornados" /></Field>
        <Field label="Para confirmar, digite APAGAR"><Input value={conf} onChange={(e) => setConf(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button variant="danger" loading={busy} disabled={!p?.pares || motivo.trim().length < 5 || conf.trim().toUpperCase() !== "APAGAR"}
            onClick={send}>Apagar {p?.lancamentos ?? ""} lançamento(s)</Button></div>
      </div>
    </Modal>
  );
}
