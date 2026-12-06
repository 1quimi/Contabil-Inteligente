"use client";
import Link from "next/link";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Card, Loading, Money, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { cnpj, date, money, MONTHS, toNumber } from "@/lib/format";

const C = { receita: "#15803d", despesa: "#c62828", navy: "#1a4178", pl: "#0f766e" };
const tick = { fontSize: 11, fill: "#64748b" };
const fmtK = (v: number) => (Math.abs(v) >= 1000 ? `${(v / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil` : String(v));
const label = (m: string) => { const [y, mm] = m.split("-"); return `${MONTHS[Number(mm) - 1].slice(0, 3)}/${y.slice(2)}`; };

function Kpi({ title, value, tone, sub }: { title: string; value: React.ReactNode; tone?: "pos" | "neg"; sub?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs font-medium text-slate-500">{title}</div>
      <div className={`num mt-1 text-lg sm:text-xl font-semibold break-words ${tone === "pos" ? "text-pos" : tone === "neg" ? "text-neg" : "text-navy-900"}`}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

export default function Painel() {
  const { company, can } = useApp();
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const ov = useData(() => api("/overview"), []);
  const allowed = !!company && can("relatorios.ver");
  const finAllowed = !!company && can("financeiro.ver");
  const fin = useData<any>(() => (finAllowed ? api(`/companies/${company!.id}/finance-summary`) : null), [company?.id, finAllowed]);
  const d = useData<any>(() => (allowed ? api(`/companies/${company!.id}/dashboard`, { query: { year, month } }) : null), [company?.id, year, month, allowed]);

  const series = (d.data?.serie_mensal || []).map((s: any) => ({ mes: label(s.mes), Receitas: toNumber(s.receitas), Despesas: toNumber(s.despesas), Resultado: toNumber(s.resultado) }));
  const patr = (d.data?.evolucao_patrimonial || []).map((s: any) => ({ mes: label(s.mes), Ativo: toNumber(s.ativo), "Patrimônio líquido": toNumber(s.patrimonio_liquido) }));
  const years = Array.from({ length: 6 }, (_, i) => now.getFullYear() - i);

  return (
    <div className="space-y-5">
      <PageHeader title="Painel" subtitle="Indicadores calculados a partir da escrituração contábil registrada."
        actions={<>
          <Select value={month} onChange={(e) => setMonth(Number(e.target.value))} aria-label="Mês">{MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}</Select>
          <Select value={year} onChange={(e) => setYear(Number(e.target.value))} aria-label="Ano">{years.map((y) => <option key={y}>{y}</option>)}</Select>
        </>} />

      {ov.data && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
          <Kpi title="Empresas" value={ov.data.empresas} />
          <Kpi title="Lançamentos contábeis (todas as empresas)" value={ov.data.lancamentos.toLocaleString("pt-BR")} />
          <Kpi title="Empresas com pendências" value={ov.data.empresas_com_pendencias} tone={ov.data.empresas_com_pendencias ? "neg" : undefined} />
        </div>
      )}

      {!company && <Alert tone="blue">Cadastre a primeira empresa em <Link className="underline" href="/empresas/nova">Empresas</Link> para ver os indicadores.</Alert>}
      {d.error && <Alert>{d.error}</Alert>}
      {allowed && d.loading && !d.data && <Loading />}
      {d.data && (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Kpi title={`Receitas de ${MONTHS[month - 1].toLowerCase()}`} value={money(d.data.receitas_mes)} />
            <Kpi title={`Custos e despesas de ${MONTHS[month - 1].toLowerCase()}`} value={money(d.data.despesas_mes)} />
            <Kpi title="Resultado do mês" value={money(d.data.resultado_mes)} tone={toNumber(d.data.resultado_mes) >= 0 ? "pos" : "neg"} />
            <Kpi title={`Resultado acumulado ${year}`} value={money(d.data.resultado_acumulado_ano)} tone={toNumber(d.data.resultado_acumulado_ano) >= 0 ? "pos" : "neg"}
              sub={toNumber(d.data.resultado_acumulado_ano) >= 0 ? "Lucro" : "Prejuízo"} />
            <Kpi title="Saldo bancário consolidado (contábil)" value={money(d.data.saldo_bancario_consolidado)} />
            <Kpi title="Lançamentos no mês" value={d.data.lancamentos_mes} sub={`${d.data.lancamentos_total} no total`} />
            <Kpi title="Movimentações bancárias pendentes" value={d.data.movimentacoes_pendentes} tone={d.data.movimentacoes_pendentes ? "neg" : undefined}
              sub={d.data.movimentacoes_pendentes ? "Aguardando classificação ou conciliação" : "Tudo tratado"} />
          </div>

          {fin.data && (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Kpi title="A receber em aberto" value={<Link href="/financeiro/receber" className="hover:underline">{money(fin.data.receber.em_aberto)}</Link>}
                sub={`${money(fin.data.receber.vence_7_dias)} vence em 7 dias`} />
              <Kpi title="A receber vencido" value={money(fin.data.receber.vencido)} tone={toNumber(fin.data.receber.vencido) > 0 ? "neg" : undefined}
                sub={`${fin.data.receber.titulos_vencidos} título(s)`} />
              <Kpi title="A pagar em aberto" value={<Link href="/financeiro/pagar" className="hover:underline">{money(fin.data.pagar.em_aberto)}</Link>}
                sub={`${money(fin.data.pagar.vence_7_dias)} vence em 7 dias`} />
              <Kpi title="A pagar vencido" value={money(fin.data.pagar.vencido)} tone={toNumber(fin.data.pagar.vencido) > 0 ? "neg" : undefined}
                sub={`${fin.data.pagar.titulos_vencidos} título(s)`} />
            </div>
          )}
          <div className="grid gap-4 xl:grid-cols-2">
            <Card title="Receitas x custos e despesas (12 meses)">
              <div className="h-72">
                <ResponsiveContainer>
                  <BarChart data={series} margin={{ left: 8, right: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                    <XAxis dataKey="mes" tick={tick} /><YAxis tick={tick} tickFormatter={fmtK} width={60} />
                    <Tooltip formatter={(v: number) => money(v)} /><Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="Receitas" fill={C.receita} radius={[4, 4, 0, 0]} />
                    <Bar dataKey="Despesas" fill={C.despesa} radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </Card>
            <Card title="Resultado mensal (12 meses)">
              <div className="h-72">
                <ResponsiveContainer>
                  <LineChart data={series} margin={{ left: 8, right: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                    <XAxis dataKey="mes" tick={tick} /><YAxis tick={tick} tickFormatter={fmtK} width={60} />
                    <Tooltip formatter={(v: number) => money(v)} />
                    <Line type="monotone" dataKey="Resultado" stroke={C.navy} strokeWidth={2} dot={{ r: 3 }} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </Card>
            <Card title="Evolução patrimonial (6 meses)">
              <div className="h-72">
                <ResponsiveContainer>
                  <LineChart data={patr} margin={{ left: 8, right: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                    <XAxis dataKey="mes" tick={tick} /><YAxis tick={tick} tickFormatter={fmtK} width={60} />
                    <Tooltip formatter={(v: number) => money(v)} /><Legend wrapperStyle={{ fontSize: 12 }} />
                    <Line type="monotone" dataKey="Ativo" stroke={C.navy} strokeWidth={2} />
                    <Line type="monotone" dataKey="Patrimônio líquido" stroke={C.pl} strokeWidth={2} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </Card>
            <Card title="Contas bancárias">
              {d.data.contas_bancarias.length === 0 ? <p className="text-sm text-slate-500">Nenhuma conta bancária cadastrada. <Link href="/bancos" className="text-navy-700 underline">Cadastrar</Link></p> : (
                <Table>
                  <thead><tr><th className={th}>Conta</th><th className={th + " text-right"}>Saldo contábil</th><th className={th + " text-right"}>Saldo no último extrato</th></tr></thead>
                  <tbody>{d.data.contas_bancarias.map((b: any) => {
                    const diff = b.saldo_extrato !== null && toNumber(b.saldo_extrato) !== toNumber(b.saldo_contabil);
                    return (
                      <tr key={b.id}>
                        <td className={td}>{b.nome}</td>
                        <td className={td + " text-right"}><Money value={b.saldo_contabil} /></td>
                        <td className={td + " text-right"}>{b.saldo_extrato === null ? <span className="text-slate-400">sem extrato</span> : <><Money value={b.saldo_extrato} /> <span className="text-xs text-slate-500">em {date(b.data_extrato)}</span> {diff && <Badge tone="amber">difere</Badge>}</>}</td>
                      </tr>);
                  })}</tbody>
                </Table>
              )}
            </Card>
          </div>
        </>
      )}

      {ov.data && ov.data.itens.length > 1 && (
        <Card title="Resultado e pendências por empresa">
          <Table>
            <thead><tr><th className={th}>Empresa</th><th className={th}>CNPJ</th><th className={th + " text-right"}>Lançamentos</th><th className={th + " text-right"}>Mov. pendentes</th><th className={th}>Pendências</th></tr></thead>
            <tbody>{ov.data.itens.map((e: any) => (
              <tr key={e.id}><td className={td}>{e.razao_social}</td><td className={td}>{cnpj(e.cnpj)}</td><td className={td + " text-right num"}>{e.lancamentos}</td>
                <td className={td + " text-right num"}>{e.movimentacoes_pendentes}</td>
                <td className={td}>{e.pendencias.length ? e.pendencias.map((p: string) => <div key={p}><Badge tone="red">{p}</Badge></div>) : <Badge tone="green">Em dia</Badge>}</td></tr>
            ))}</tbody>
          </Table>
        </Card>
      )}
    </div>
  );
}
