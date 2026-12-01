"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter, ExportButtons, PrintButton, ReportTitle } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Card, Empty, Loading, PageHeader } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, monthRange, toNumber } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Diario cid={cid} />}</CompanyPage>;
}

function Diario({ cid }: { cid: number }) {
  const { company } = useApp();
  const n = new Date();
  const [p, setP] = useState(monthRange(n.getFullYear(), n.getMonth() + 1));
  const { data, error, loading } = useData<any[]>(() => api(`/companies/${cid}/reports/journal`, { query: p }), [cid, p]);
  return (
    <div>
      <PageHeader title="Livro Diário" actions={<><ExportButtons cid={cid} name="journal" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden"><PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} /></Card>
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : !data?.length ? <Empty>Nenhum lançamento no período.</Empty> : (
        <Card>
          <ReportTitle company={company!.razao_social} title="Livro Diário" period={`${date(p.start)} a ${date(p.end)}`} />
          <div className="divide-y divide-slate-100">
            {data.map((e) => (
              <div key={e.id} className="py-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div><b>{date(e.data)}</b> · Lançamento nº {e.numero} {e.status === "ESTORNADO" && <Badge tone="red">estornado</Badge>}</div>
                  <div className="num font-medium">{amount(e.total)}</div>
                </div>
                <div className="text-slate-600">{e.historico}</div>
                <table className="mt-1 w-full text-xs">
                  <tbody>{e.partidas.map((p: any, i: number) => (
                    <tr key={i}><td className="w-12">{toNumber(p.debito) ? "D" : "C"}</td><td>{p.codigo} {p.conta}</td>
                      <td className="num w-32 text-right">{toNumber(p.debito) ? amount(p.debito) : ""}</td><td className="num w-32 text-right">{toNumber(p.credito) ? amount(p.credito) : ""}</td></tr>))}</tbody>
                </table>
              </div>))}
          </div>
        </Card>
      )}
    </div>
  );
}
