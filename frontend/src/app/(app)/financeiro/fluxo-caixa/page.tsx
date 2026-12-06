"use client";
import { useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Card, Empty, Field, Input, Loading, Money, PageHeader, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { money, MONTHS, toNumber } from "@/lib/format";

const C = { entrada: "#15803d", saida: "#c62828", entradaPrev: "#86efac", saidaPrev: "#fca5a5", navy: "#1a4178" };
const tick = { fontSize: 11, fill: "#64748b" };
const fmtK = (v: number) => (Math.abs(v) >= 1000 ? `${(v / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil` : String(v));
const label = (m: string) => { const [y, mm] = m.split("-"); return `${MONTHS[Number(mm) - 1].slice(0, 3)}/${y.slice(2)}`; };

function defaultRange() {
  const n = new Date();
  const s = new Date(n.getFullYear(), n.getMonth() - 5, 1);
  const e = new Date(n.getFullYear(), n.getMonth() + 7, 0);
  const f = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  return { start: f(s), end: f(e) };
}

export default function Page() {
  return <CompanyPage perm="financeiro.ver">{(cid) => <Fluxo cid={cid} />}</CompanyPage>;
}

function Fluxo({ cid }: { cid: number }) {
  const [p, setP] = useState(defaultRange());
  const cf = useData<any>(() => api(`/companies/${cid}/cash-flow`, { query: p }), [cid, p]);
  const ar = useData<any>(() => api(`/companies/${cid}/aging`, { query: { kind: "RECEBER" } }), [cid]);
  const ap = useData<any>(() => api(`/companies/${cid}/aging`, { query: { kind: "PAGAR" } }), [cid]);
  const rows = (cf.data?.meses || []).map((m: any) => ({
    mes: label(m.mes), Entradas: toNumber(m.entradas), Saídas: -toNumber(m.saidas),
    "Entradas previstas": toNumber(m.entradas_previstas), "Saídas previstas": -toNumber(m.saidas_previstas), Saldo: toNumber(m.saldo_final),
  }));
  return (
    <div className="space-y-4">
      <PageHeader title="Fluxo de caixa e inadimplência" subtitle="Realizado: movimentos contabilizados nas contas de disponibilidade. Previsto: títulos em aberto pelo vencimento (vencidos entram no mês atual)." />
      <Card>
        <div className="grid grid-cols-2 gap-2 sm:w-96">
          <Field label="De"><Input type="date" value={p.start} onChange={(e) => setP({ ...p, start: e.target.value })} /></Field>
          <Field label="Até"><Input type="date" value={p.end} onChange={(e) => setP({ ...p, end: e.target.value })} /></Field>
        </div>
      </Card>
      {cf.error && <Alert>{cf.error}</Alert>}
      {cf.loading && !cf.data ? <Loading /> : cf.data && (
        <>
          {(toNumber(cf.data.vencidos.receber) > 0 || toNumber(cf.data.vencidos.pagar) > 0) && (
            <Alert tone="amber">Títulos vencidos incluídos na previsão do mês atual: a receber {money(cf.data.vencidos.receber)}, a pagar {money(cf.data.vencidos.pagar)}.</Alert>
          )}
          <Card title="Entradas, saídas e saldo projetado">
            <div className="h-72">
              <ResponsiveContainer>
                <ComposedChart data={rows} stackOffset="sign" margin={{ left: 8, right: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="mes" tick={tick} />
                  <YAxis tick={tick} tickFormatter={fmtK} width={60} />
                  <Tooltip formatter={(v: number) => money(Math.abs(v))} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="Entradas" stackId="in" fill={C.entrada} />
                  <Bar dataKey="Entradas previstas" stackId="in" fill={C.entradaPrev} />
                  <Bar dataKey="Saídas" stackId="out" fill={C.saida} />
                  <Bar dataKey="Saídas previstas" stackId="out" fill={C.saidaPrev} />
                  <Line type="monotone" dataKey="Saldo" stroke={C.navy} strokeWidth={2} dot={{ r: 2 }} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </Card>
          <Card title={`Saldo inicial: ${money(cf.data.saldo_inicial)}`}>
            <Table>
              <thead><tr><th className={th}>Mês</th><th className={th + " text-right"}>Entradas</th><th className={th + " text-right"}>Saídas</th>
                <th className={th + " text-right"}>Entradas previstas</th><th className={th + " text-right"}>Saídas previstas</th><th className={th + " text-right"}>Saldo final</th></tr></thead>
              <tbody>{cf.data.meses.map((m: any) => (
                <tr key={m.mes}><td className={td}>{label(m.mes)}</td>
                  <td className={td + " text-right"}><Money value={m.entradas} /></td><td className={td + " text-right"}><Money value={m.saidas} /></td>
                  <td className={td + " text-right text-slate-500"}><Money value={m.entradas_previstas} /></td><td className={td + " text-right text-slate-500"}><Money value={m.saidas_previstas} /></td>
                  <td className={td + " text-right font-medium"}><Money value={m.saldo_final} signed /></td></tr>))}</tbody>
            </Table>
          </Card>
        </>
      )}
      <div className="grid gap-4 xl:grid-cols-2">
        <Aging title="Contas a receber por vencimento" d={ar.data} debtors />
        <Aging title="Contas a pagar por vencimento" d={ap.data} />
      </div>
    </div>
  );
}

function Aging({ title, d, debtors }: { title: string; d: any; debtors?: boolean }) {
  if (!d) return <Card title={title}><Loading /></Card>;
  return (
    <Card title={title}>
      {toNumber(d.total_aberto) === 0 ? <Empty>Nenhum título em aberto.</Empty> : (
        <>
          <Table>
            <thead><tr><th className={th}>Faixa</th><th className={th + " text-right"}>Títulos</th><th className={th + " text-right"}>Valor</th></tr></thead>
            <tbody>{d.faixas.map((f: any) => (
              <tr key={f.chave}><td className={td}>{f.faixa}</td><td className={td + " text-right"}>{f.titulos}</td>
                <td className={td + " text-right " + (f.chave !== "a_vencer" && toNumber(f.valor) > 0 ? "text-neg" : "")}><Money value={f.valor} /></td></tr>))}</tbody>
          </Table>
          <p className="mt-2 text-sm">Total vencido: <b>{money(d.total_vencido)}</b>{d.indice_inadimplencia !== null && <> · {debtors ? "inadimplência" : "atraso"}: <b>{toNumber(d.indice_inadimplencia).toLocaleString("pt-BR")}%</b></>}</p>
          {debtors && d.maiores_devedores.length > 0 && (
            <div className="mt-3">
              <div className="mb-1 text-xs font-semibold uppercase text-slate-500">Maiores devedores</div>
              <ul className="text-sm">{d.maiores_devedores.map((x: any) => <li key={x.party_id} className="flex justify-between border-b border-slate-100 py-1"><span>{x.nome}</span><Money value={x.vencido} /></li>)}</ul>
            </div>
          )}
        </>
      )}
    </Card>
  );
}
