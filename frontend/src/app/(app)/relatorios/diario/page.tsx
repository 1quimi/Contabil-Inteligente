"use client";
import Link from "next/link";
import { useMemo, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter, ExportButtons, PrintButton, ReportTitle, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, PageHeader, Select } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, money, toNumber } from "@/lib/format";

const TONE: Record<string, "gray" | "green" | "amber" | "blue" | "red"> = {
  MANUAL: "gray", BANCO: "blue", ESTORNO: "red", ENCERRAMENTO: "amber", RATEIO: "gray", FINANCEIRO: "green", FOLHA: "green", FISCAL: "green",
};

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Diario cid={cid} />}</CompanyPage>;
}

function Diario({ cid }: { cid: number }) {
  const { company, can } = useApp();
  const y = new Date().getFullYear();
  const [p, setP] = useState({ start: `${y}-01-01`, end: `${y}-12-31` });
  const [origin, setOrigin] = useState("");
  const { data, error, loading, refresh } = useData<any[]>(() => api(`/companies/${cid}/reports/journal`, { query: p }), [cid, p]);
  const [hide, setHide] = useState(true);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [del, setDel] = useState(false);
  const [msg, setMsg] = useState<{ tone: "green" | "amber"; text: string; list?: string[] } | null>(null);
  const canDel = can("contabil.estornar");
  const pending = useData<{ pendentes: number; valor: string }>(() => api(`/companies/${cid}/reports/journal/pending-bank`, { query: p }), [cid, p]);

  const counts = useMemo(() => {
    const c: Record<string, { label: string; n: number }> = {};
    let bank = 0, recon = 0;
    (data || []).forEach((e) => {
      c[e.origem] = { label: e.origem_descricao, n: (c[e.origem]?.n || 0) + 1 };
      if (e.bancario) bank += 1;
      if (e.conciliado) recon += 1;
    });
    return { byOrigin: c, bank, recon };
  }, [data]);
  const rows = (data || []).filter((e) => !origin || (origin === "_BANCARIO" ? e.bancario : origin === "_CONCILIADO" ? e.conciliado : e.origem === origin))
    .filter((e) => !hide || (e.status !== "ESTORNADO" && !e.estorno_de));
  const selectable = rows.filter((e) => e.status === "CONTABILIZADO" && e.origem !== "ESTORNO");
  const allSel = !!selectable.length && selectable.every((e) => sel.has(e.id));
  const toggle = (id: number) => { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  const hidden = (data || []).filter((e) => e.status === "ESTORNADO" || e.estorno_de).length;

  return (
    <div>
      <PageHeader title="Livro Diário" subtitle="Todos os lançamentos do período, em ordem cronológica: manuais, gerados pelo extrato (OFX), conciliados, financeiro, folha, estornos e encerramento."
        actions={<><ExportButtons cid={cid} name="journal" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden">
        <div className="flex flex-wrap items-end gap-3">
          <PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} />
          <div className="w-64">
            <Select value={origin} onChange={(e) => setOrigin(e.target.value)} aria-label="Origem">
              <option value="">Todas as origens ({data?.length ?? 0})</option>
              <option value="_BANCARIO">Do extrato bancário: gerados ou conciliados ({counts.bank})</option>
              <option value="_CONCILIADO">Conciliados com o extrato ({counts.recon})</option>
              {Object.entries(counts.byOrigin).map(([k, v]) => <option key={k} value={k}>{v.label} ({v.n})</option>)}
            </Select>
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={hide} onChange={(e) => setHide(e.target.checked)} />
            Ocultar os excluídos (estornados) e os seus estornos{hidden ? ` (${hidden})` : ""}</label>
        </div>
        {canDel && !!selectable.length && (
          <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" checked={allSel}
              onChange={() => setSel(allSel ? new Set() : new Set(selectable.map((e) => e.id)))} /> Selecionar todos ({selectable.length})</label>
            {sel.size > 0 && <span className="text-slate-500">{sel.size} selecionado(s)</span>}
            <Button variant="danger" disabled={!sel.size} onClick={() => setDel(true)}>Excluir selecionados</Button>
          </div>
        )}
        {!!pending.data?.pendentes && (
          <div className="mt-3">
            <Alert tone="amber">
              {pending.data.pendentes} movimentação(ões) importada(s) do extrato neste período ({money(pending.data.valor)}) ainda não foram classificadas, por isso não estão no Diário.{" "}
              {can("banco.ver") && <Link className="font-medium underline" href="/bancos/movimentacoes?status=PENDENTE">Classificar agora</Link>}
            </Alert>
          </div>
        )}
      </Card>
      {msg && <div className="mb-4 print:hidden"><Alert tone={msg.tone}>{msg.text}
        {msg.list?.length ? <ul className="mt-1 list-disc pl-5">{msg.list.map((m, i) => <li key={i}>{m}</li>)}</ul> : null}</Alert></div>}
      {del && <Excluir cid={cid} ids={[...sel]} onClose={() => setDel(false)} onDone={(r) => {
        setDel(false); setSel(new Set()); refresh();
        setMsg({ tone: r.nao_estornados ? "amber" : "green", text: `${r.estornados} lançamento(s) excluído(s) (estornados).`
          + (r.nao_estornados ? ` ${r.nao_estornados} não puderam ser excluídos:` : ""), list: r.mensagens });
      }} />}
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : !rows.length ? <Empty>Nenhum lançamento no período.</Empty> : (
        <Card>
          <ReportTitle company={company!.razao_social} title="Livro Diário" period={`${date(p.start)} a ${date(p.end)}`} />
          <div className="divide-y divide-slate-100">
            {rows.map((e) => (
              <div key={e.id} className="break-inside-avoid py-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {canDel && <input type="checkbox" className="print:hidden" aria-label={`Selecionar lançamento ${e.numero}`}
                      disabled={e.status !== "CONTABILIZADO" || e.origem === "ESTORNO"} checked={sel.has(e.id)} onChange={() => toggle(e.id)} />}
                    <b>{date(e.data)}</b> · Lançamento nº {e.numero}
                    <Badge tone={TONE[e.origem] || "gray"}>{e.origem_descricao}</Badge>
                    {e.conciliado && <Badge tone="blue">conciliado com o extrato</Badge>}
                    {e.status === "ESTORNADO" && <Badge tone="red">estornado</Badge>}
                  </div>
                  <div className="num font-medium">{amount(e.total)}</div>
                </div>
                <div className="text-slate-600">{e.historico}{e.documento ? ` · Doc. ${e.documento}` : ""}</div>
                <table className="mt-1 w-full text-xs">
                  <tbody>{e.partidas.map((l: any, i: number) => (
                    <tr key={i}><td className="w-12">{toNumber(l.debito) ? "D" : "C"}</td><td>{l.codigo} {l.conta}</td>
                      <td className="num w-32 text-right">{toNumber(l.debito) ? amount(l.debito) : ""}</td><td className="num w-32 text-right">{toNumber(l.credito) ? amount(l.credito) : ""}</td></tr>))}</tbody>
                </table>
              </div>))}
          </div>
          <Signatures cid={cid} />
        </Card>
      )}
    </div>
  );
}

function Excluir({ cid, ids, onClose, onDone }: { cid: number; ids: number[]; onClose: () => void; onDone: (r: any) => void }) {
  const [motivo, setMotivo] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function send() {
    setBusy(true); setErr(null);
    try { onDone(await api(`/companies/${cid}/entries/reverse-batch`, { body: { ids, reason: motivo } })); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`Excluir ${ids.length} lançamento(s)`}>
      <div className="space-y-3 p-4 text-sm">
        {err && <Alert>{err}</Alert>}
        <p>Na contabilidade um lançamento não é apagado: cada um selecionado recebe um <b>estorno</b> (lançamento inverso, com o motivo), e o efeito
          nos saldos e relatórios é zerado. Eles somem desta lista (opção "Ocultar os excluídos") e continuam na Auditoria.</p>
        <p className="text-slate-500">Lançamento de baixa de título reabre o título; de nota fiscal, a nota volta a ficar sem lançamento; do extrato, a movimentação volta para
          classificar. Lançamento de período encerrado é estornado com a data de hoje.</p>
        <Field label="Motivo"><Input value={motivo} onChange={(e) => setMotivo(e.target.value)} placeholder="Ex.: lançamentos em duplicidade" /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button variant="danger" loading={busy} disabled={motivo.trim().length < 5} onClick={send}>Excluir {ids.length} lançamento(s)</Button></div>
      </div>
    </Modal>
  );
}
