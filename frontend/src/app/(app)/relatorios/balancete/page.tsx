"use client";
import Link from "next/link";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter, ExportButtons, PrintButton, ReportTitle, yearStart, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Card, Loading, PageHeader, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, dc, today } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Balancete cid={cid} />}</CompanyPage>;
}

function Balancete({ cid }: { cid: number }) {
  const { company } = useApp();
  const [p, setP] = useState({ start: yearStart(), end: today(), todas: false });
  const { data, error, loading } = useData<any>(() => api(`/companies/${cid}/reports/trial-balance`, { query: p }), [cid, p]);
  return (
    <div>
      <PageHeader title="Balancete de verificação" actions={<><ExportButtons cid={cid} name="trial-balance" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden">
        <div className="flex flex-wrap items-end gap-4">
          <PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ ...p, start, end })} />
          <label className="flex items-center gap-2 pb-2 text-sm"><input type="checkbox" checked={p.todas} onChange={(e) => setP({ ...p, todas: e.target.checked })} /> Mostrar contas sem movimento</label>
        </div>
      </Card>
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : data && (
        <Card>
          <ReportTitle company={company!.razao_social} title="Balancete de verificação" period={`${date(data.inicio)} a ${date(data.fim)}`} />
          <div className="mb-2 text-right">{data.fechado ? <Badge tone="green">Débitos = créditos</Badge> : <Badge tone="red">Balancete não fecha</Badge>}</div>
          <Table>
            <thead><tr><th className={th}>Código</th><th className={th}>Conta</th><th className={th + " text-right"}>Saldo anterior</th><th className={th + " text-right"}>Débitos</th><th className={th + " text-right"}>Créditos</th><th className={th + " text-right"}>Saldo atual</th></tr></thead>
            <tbody>{data.linhas.map((l: any) => (
              <tr key={l.account_id} className={cx(!l.analitica && "font-semibold")}>
                <td className={td + " num"}>{l.codigo}</td><td className={td} style={{ paddingLeft: 12 + (l.nivel - 1) * 12 }}>
                  <Link className="hover:text-navy-700 hover:underline print:no-underline" title="Abrir o razão desta conta"
                    href={`/relatorios/razao?conta=${l.account_id}&start=${data.inicio}&end=${data.fim}`}>{l.nome}</Link></td>
                <td className={td + " num text-right"}>{dc(l.saldo_anterior)}</td><td className={td + " num text-right"}>{amount(l.debitos)}</td>
                <td className={td + " num text-right"}>{amount(l.creditos)}</td><td className={td + " num text-right"}>{dc(l.saldo_atual)}</td>
              </tr>))}</tbody>
            <tfoot><tr className="font-semibold"><td className={td} colSpan={3}>Totais do período</td><td className={td + " num text-right"}>{amount(data.total_debitos)}</td><td className={td + " num text-right"}>{amount(data.total_creditos)}</td><td className={td}></td></tr></tfoot>
          </Table>
          <Signatures cid={cid} />
        </Card>
      )}
    </div>
  );
}
