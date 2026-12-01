"use client";
import { Fragment, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { ExportButtons, PrintButton, ReportTitle, yearStart, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Card, Field, Input, Loading, PageHeader, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, today, toNumber } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Dre cid={cid} />}</CompanyPage>;
}

function Dre({ cid }: { cid: number }) {
  const { company } = useApp();
  const y = new Date().getFullYear();
  const [p, setP] = useState({ start: yearStart(), end: today(), compare_start: `${y - 1}-01-01`, compare_end: `${y - 1}-12-31` });
  const [detail, setDetail] = useState(true);
  const { data, error, loading } = useData<any>(() => api(`/companies/${cid}/reports/income-statement`, { query: p }), [cid, p]);
  const cmp = !!(p.compare_start && p.compare_end);
  return (
    <div>
      <PageHeader title="Demonstração do Resultado do Exercício" actions={<><ExportButtons cid={cid} name="income-statement" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden">
        <div className="grid gap-2 sm:grid-cols-4">
          <Field label="De"><Input type="date" value={p.start} onChange={(e) => setP({ ...p, start: e.target.value })} /></Field>
          <Field label="Até"><Input type="date" value={p.end} onChange={(e) => setP({ ...p, end: e.target.value })} /></Field>
          <Field label="Comparar de"><Input type="date" value={p.compare_start} onChange={(e) => setP({ ...p, compare_start: e.target.value })} /></Field>
          <Field label="Comparar até"><Input type="date" value={p.compare_end} onChange={(e) => setP({ ...p, compare_end: e.target.value })} /></Field>
        </div>
        <label className="mt-2 flex items-center gap-2 text-sm"><input type="checkbox" checked={detail} onChange={(e) => setDetail(e.target.checked)} /> Detalhar contas</label>
      </Card>
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : data && (
        <Card>
          <ReportTitle company={company!.razao_social} title="Demonstração do Resultado do Exercício" period={`${date(data.inicio)} a ${date(data.fim)}`} />
          <Table>
            <thead><tr><th className={th}>Descrição</th><th className={th + " text-right"}>{date(data.inicio)} a {date(data.fim)}</th>{cmp && <th className={th + " text-right"}>{date(data.comparativo_inicio)} a {date(data.comparativo_fim)}</th>}</tr></thead>
            <tbody>{data.linhas.map((l: any) => (
              <Fragment key={l.chave}>
                <tr className={cx(l.subtotal ? "bg-slate-50 font-semibold" : "font-medium")}>
                  <td className={td}>{l.descricao}</td>
                  <td className={cx(td, "num text-right", l.subtotal && toNumber(l.valor) < 0 && "text-neg")}>{amount(l.valor)}</td>
                  {cmp && <td className={td + " num text-right"}>{amount(l.comparativo)}</td>}
                </tr>
                {detail && l.contas.map((c: any) => (
                  <tr key={c.account_id} className="text-slate-600">
                    <td className={td + " text-xs"} style={{ paddingLeft: 12 + c.nivel * 10 }}>{c.codigo} {c.nome}</td>
                    <td className={td + " num text-right text-xs"}>{amount(c.valor)}</td>{cmp && <td className={td + " num text-right text-xs"}>{amount(c.comparativo)}</td>}
                  </tr>))}
              </Fragment>))}</tbody>
          </Table>
          {data.margem_liquida !== null && <p className="mt-3 text-sm text-slate-600">Margem líquida: <b>{amount(data.margem_liquida)}%</b></p>}
          <p className="mt-1 text-xs text-slate-500">Lançamentos de encerramento (apuração do resultado) não entram na DRE.</p>
          <Signatures cid={cid} />
        </Card>
      )}
    </div>
  );
}
