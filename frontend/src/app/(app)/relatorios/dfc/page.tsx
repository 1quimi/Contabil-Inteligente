"use client";
import { Fragment, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { ExportButtons, PeriodFilter, PrintButton, ReportTitle, yearStart, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Card, Loading, PageHeader, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, today, toNumber } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Dfc cid={cid} />}</CompanyPage>;
}

function Dfc({ cid }: { cid: number }) {
  const { company } = useApp();
  const [p, setP] = useState({ start: yearStart(), end: today() });
  const { data, error, loading } = useData<any>(() => api(`/companies/${cid}/reports/cash-flow-statement`, { query: p }), [cid, p]);
  const neg = (v: string) => toNumber(v) < 0 && "text-neg";
  return (
    <div>
      <PageHeader title="Demonstração dos Fluxos de Caixa" subtitle="Método direto, a partir das contrapartidas dos lançamentos nas contas de disponibilidade."
        actions={<><ExportButtons cid={cid} name="cash-flow-statement" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden"><PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} /></Card>
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : data && (
        <Card>
          <ReportTitle company={company!.razao_social} title="Demonstração dos Fluxos de Caixa (método direto)" period={`${date(data.inicio)} a ${date(data.fim)}`} />
          {!data.confere && <div className="mb-3"><Alert>Saldo inicial + variação não confere com o saldo final das disponibilidades. Verifique lançamentos entre contas de caixa e equivalentes.</Alert></div>}
          <Table>
            <thead><tr><th className={th}>Descrição</th><th className={th + " text-right"}>Entradas</th><th className={th + " text-right"}>Saídas</th><th className={th + " text-right"}>Líquido</th></tr></thead>
            <tbody>
              {data.atividades.map((a: any) => (
                <Fragment key={a.atividade}>
                  <tr className="bg-slate-50 font-semibold"><td className={td} colSpan={4}>{a.descricao}</td></tr>
                  {!a.linhas.length && <tr><td className={td + " pl-6 text-slate-500"} colSpan={4}>Sem movimentação</td></tr>}
                  {a.linhas.map((l: any) => (
                    <tr key={l.codigo}><td className={td + " pl-6"}>{l.codigo} {l.descricao}</td><td className={td + " num text-right"}>{amount(l.entradas)}</td>
                      <td className={td + " num text-right"}>{amount(l.saidas)}</td><td className={cx(td, "num text-right", neg(l.valor))}>{amount(l.valor)}</td></tr>))}
                  <tr className="font-medium"><td className={td}>Caixa líquido da atividade</td><td className={td}></td><td className={td}></td><td className={cx(td, "num text-right", neg(a.total))}>{amount(a.total)}</td></tr>
                </Fragment>
              ))}
              <tr className="bg-slate-50 font-semibold"><td className={td}>Variação líquida de caixa e equivalentes</td><td className={td}></td><td className={td}></td><td className={cx(td, "num text-right", neg(data.variacao_liquida))}>{amount(data.variacao_liquida)}</td></tr>
              <tr><td className={td}>Caixa e equivalentes no início do período</td><td className={td}></td><td className={td}></td><td className={td + " num text-right"}>{amount(data.saldo_inicial)}</td></tr>
              <tr className="font-semibold"><td className={td}>Caixa e equivalentes no fim do período</td><td className={td}></td><td className={td}></td><td className={td + " num text-right"}>{amount(data.saldo_final)}</td></tr>
            </tbody>
          </Table>
          <p className="mt-2 text-xs text-slate-500">A atividade de cada linha vem do grupo DFC da conta de contrapartida (configurável no plano de contas). Transferências entre disponibilidades não são fluxo.</p>
          <Signatures cid={cid} />
        </Card>
      )}
    </div>
  );
}
