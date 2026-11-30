"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Money, PageHeader, Select, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, money, monthRange, toNumber } from "@/lib/format";

export default function Page() {
  return <Suspense><CompanyPage perm="banco.ver">{(cid) => <Conciliacao cid={cid} />}</CompanyPage></Suspense>;
}

function Conciliacao({ cid }: { cid: number }) {
  const { can } = useApp();
  const sp = useSearchParams();
  const banks = useData<any[]>(() => api(`/companies/${cid}/bank-accounts`), [cid]);
  const now = new Date();
  const r0 = monthRange(now.getFullYear(), now.getMonth() + 1);
  const [ba, setBa] = useState<string>(sp.get("conta") || "");
  const [start, setStart] = useState(r0.start);
  const [end, setEnd] = useState(r0.end);
  useEffect(() => { if (!ba && banks.data?.length) setBa(String(banks.data[0].id)); }, [banks.data, ba]);
  const summary = useData<any>(() => (ba ? api(`/companies/${cid}/bank-accounts/${ba}/reconciliation`, { query: { start, end } }) : null), [cid, ba, start, end]);
  const pending = useData<any>(() => (ba ? api(`/companies/${cid}/bank-transactions`, { query: { bank_account_id: ba, status: "PENDENTE", start, end } }) : null), [cid, ba, start, end]);
  const done = useData<any>(() => (ba ? api(`/companies/${cid}/bank-transactions`, { query: { bank_account_id: ba, status: "CONCILIADO", start, end } }) : null), [cid, ba, start, end]);
  const [tx, setTx] = useState<any | null>(null);
  const [line, setLine] = useState<any | null>(null);
  const [batch, setBatch] = useState<{ tx: any; line: any }[]>([]);
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const canRec = can("banco.conciliar");
  const refreshAll = () => { summary.refresh(); pending.refresh(); done.refresh(); setTx(null); setLine(null); };

  async function run(fn: () => Promise<string>) {
    setMsg(null);
    try { setMsg({ tone: "green", text: await fn() }); refreshAll(); } catch (e: any) { setMsg({ tone: "red", text: e.message }); }
  }
  const inBatch = (t: any, l: any) => batch.some((b) => b.tx.id === t?.id || b.line.line_id === l?.line_id);

  if (banks.loading) return <Loading />;
  if (!banks.data?.length) return <Empty>Cadastre uma conta bancária e importe um extrato para conciliar.</Empty>;
  const s = summary.data;
  const dupIds = new Set(s?.possiveis_duplicados || []);
  const unknownIds = new Set(s?.nao_identificados || []);

  return (
    <div className="space-y-4">
      <PageHeader title="Conciliação bancária" subtitle="Extrato importado x lançamentos contábeis da conta do banco." actions={canRec && ba && (
        <Button onClick={() => run(async () => `${(await api(`/companies/${cid}/bank-accounts/${ba}/reconciliation/auto`, { method: "POST" })).conciliadas} movimentação(ões) conciliada(s) automaticamente.`)}>
          Conciliar automaticamente (correspondências seguras)
        </Button>)} />
      <Card>
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="Conta bancária"><Select value={ba} onChange={(e) => setBa(e.target.value)}>{banks.data.map((b) => <option key={b.id} value={b.id}>{b.nome_banco} {b.agencia}/{b.conta}</option>)}</Select></Field>
          <Field label="De"><Input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="Até"><Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
        </div>
        <p className="mt-2 text-xs text-slate-500">Correspondência segura: mesmo valor, data em até 3 dias e um único candidato dos dois lados. Casos ambíguos ficam para conciliação manual.</p>
      </Card>
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {s && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Stat label="Conciliadas / contabilizadas" value={s.conciliados} />
          <Stat label="Pendentes no extrato" value={s.pendentes} bad={s.pendentes > 0} />
          <Stat label="Lançamentos sem extrato" value={s.lancamentos_sem_extrato.length} bad={s.lancamentos_sem_extrato.length > 0} />
          <Stat label="Possíveis duplicidades" value={s.possiveis_duplicados.length} bad={s.possiveis_duplicados.length > 0} />
          <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
            <div className="text-xs text-slate-500">Diferença de saldo</div>
            {s.saldo ? <>
              <div className={cx("num text-lg font-semibold", toNumber(s.saldo.diferenca) === 0 ? "text-pos" : "text-neg")}>{money(s.saldo.diferenca)}</div>
              <div className="text-xs text-slate-500">Banco {money(s.saldo.saldo_banco)} x contábil {money(s.saldo.saldo_contabil)} em {date(s.saldo.data)}</div>
            </> : <div className="text-sm text-slate-400">Extrato sem saldo informado</div>}
          </div>
        </div>
      )}
      {s?.divergencias.length > 0 && (
        <Card title="Divergências de valor (mesma data aproximada, valores diferentes)">
          <Table>
            <thead><tr><th className={th}>Movimentação</th><th className={th}>Lançamento</th><th className={th + " text-right"}>Extrato</th><th className={th + " text-right"}>Contábil</th><th className={th + " text-right"}>Diferença</th></tr></thead>
            <tbody>{s.divergencias.map((d: any, i: number) => (
              <tr key={i}><td className={td}>#{d.transaction_id}</td><td className={td}>nº {d.entry_number}</td><td className={td + " text-right"}><Money value={d.extrato} /></td>
                <td className={td + " text-right"}><Money value={d.contabil} /></td><td className={td + " text-right text-neg"}><Money value={d.diferenca} /></td></tr>))}</tbody>
          </Table>
          <p className="mt-2 text-xs text-slate-500">Corrija o lançamento por estorno e novo lançamento com o valor do extrato, e então concilie.</p>
        </Card>
      )}

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Extrato: movimentações pendentes">
          {pending.loading ? <Loading /> : !pending.data?.itens.length ? <Empty>Nada pendente no período.</Empty> : (
            <Table>
              <thead><tr><th className={th}></th><th className={th}>Data</th><th className={th}>Descrição</th><th className={th + " text-right"}>Valor</th></tr></thead>
              <tbody>{pending.data.itens.map((t: any) => (
                <tr key={t.id} className={cx("cursor-pointer", tx?.id === t.id ? "bg-navy-50" : "hover:bg-slate-50", inBatch(t, null) && "opacity-40")} onClick={() => canRec && !inBatch(t, null) && setTx(t)}>
                  <td className={td}><input type="radio" readOnly checked={tx?.id === t.id} disabled={!canRec} aria-label="Selecionar movimentação" /></td>
                  <td className={td}>{date(t.data)}</td>
                  <td className={td}>{t.descricao} {dupIds.has(t.id) && <Badge tone="red">possível duplicidade</Badge>} {unknownIds.has(t.id) && <Badge tone="amber">não identificada</Badge>}</td>
                  <td className={td + " text-right"}><Money value={t.valor} signed /></td>
                </tr>))}</tbody>
            </Table>
          )}
        </Card>
        <Card title="Contabilidade: lançamentos sem extrato">
          {!s ? <Loading /> : !s.lancamentos_sem_extrato.length ? <Empty>Todos os lançamentos do período estão conciliados.</Empty> : (
            <Table>
              <thead><tr><th className={th}></th><th className={th}>Data</th><th className={th}>Lançamento</th><th className={th + " text-right"}>Valor</th></tr></thead>
              <tbody>{s.lancamentos_sem_extrato.map((l: any) => (
                <tr key={l.line_id} className={cx("cursor-pointer", line?.line_id === l.line_id ? "bg-navy-50" : "hover:bg-slate-50", inBatch(null, l) && "opacity-40")} onClick={() => canRec && !inBatch(null, l) && setLine(l)}>
                  <td className={td}><input type="radio" readOnly checked={line?.line_id === l.line_id} disabled={!canRec} aria-label="Selecionar lançamento" /></td>
                  <td className={td}>{date(l.data)}</td><td className={td}>nº {l.entry_number} · {l.historico}</td>
                  <td className={td + " text-right"}><Money value={l.valor} signed /></td>
                </tr>))}</tbody>
            </Table>
          )}
        </Card>
      </div>

      {canRec && (tx || line || batch.length > 0) && (
        <Card title="Conciliação manual">
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <span>Extrato: <b>{tx ? `${date(tx.data)} ${money(tx.valor)}` : "selecione"}</b></span>
            <span>Contábil: <b>{line ? `nº ${line.entry_number} ${money(line.valor)}` : "selecione"}</b></span>
            {tx && line && toNumber(tx.valor) !== toNumber(line.valor) && <Badge tone="red">Valores diferentes</Badge>}
            <Button disabled={!tx || !line} onClick={() => run(async () => { await api(`/companies/${cid}/reconciliations`, { body: { transaction_id: tx.id, line_id: line.line_id } }); return "Conciliado."; })}>Conciliar par</Button>
            <Button variant="secondary" disabled={!tx || !line} onClick={() => { setBatch([...batch, { tx, line }]); setTx(null); setLine(null); }}>Adicionar ao lote</Button>
          </div>
          {batch.length > 0 && (
            <div className="mt-3 rounded-lg bg-slate-50 p-3 text-sm">
              <div className="mb-2 font-medium">Lote ({batch.length})</div>
              {batch.map((b, i) => <div key={i}>{date(b.tx.data)} {money(b.tx.valor)} ↔ nº {b.line.entry_number}</div>)}
              <div className="mt-2 flex gap-2">
                <Button onClick={() => run(async () => { await api(`/companies/${cid}/reconciliations/batch`, { body: { pares: batch.map((b) => ({ transaction_id: b.tx.id, line_id: b.line.line_id })) } }); setBatch([]); return `${batch.length} par(es) conciliado(s).`; })}>Conciliar lote</Button>
                <Button variant="ghost" onClick={() => setBatch([])}>Limpar lote</Button>
              </div>
            </div>
          )}
        </Card>
      )}

      <Card title="Conciliadas manualmente ou automaticamente no período">
        {done.loading ? <Loading /> : !done.data?.itens.length ? <Empty>Nenhuma.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Data</th><th className={th}>Descrição</th><th className={th + " text-right"}>Valor</th><th className={th}></th></tr></thead>
            <tbody>{done.data.itens.map((t: any) => (
              <tr key={t.id}><td className={td}>{date(t.data)}</td><td className={td}>{t.descricao}</td><td className={td + " text-right"}><Money value={t.valor} signed /></td>
                <td className={td + " text-right"}>{canRec && <button className="text-neg hover:underline" onClick={() => run(async () => { await api(`/companies/${cid}/reconciliations/by-transaction/${t.id}`, { method: "DELETE" }); return "Conciliação desfeita."; })}>Desfazer</button>}</td></tr>))}</tbody>
          </Table>
        )}
      </Card>
    </div>
  );
}

function Stat({ label, value, bad }: { label: string; value: number; bad?: boolean }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={cx("num text-lg font-semibold", bad ? "text-neg" : "text-navy-900")}>{value}</div>
    </div>
  );
}
