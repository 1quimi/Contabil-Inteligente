"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { ExportButtons, PeriodFilter, PrintButton, ReportTitle, yearStart, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Card, Loading, PageHeader, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, today, toNumber } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Dmpl cid={cid} />}</CompanyPage>;
}

function Dmpl({ cid }: { cid: number }) {
  const { company } = useApp();
  const [p, setP] = useState({ start: yearStart(), end: today() });
  const d = useData<any>(() => api(`/companies/${cid}/reports/equity-statement`, { query: p }), [cid, p]);
  const l = useData<any>(() => api(`/companies/${cid}/reports/retained-earnings`, { query: p }), [cid, p]);
  const data = d.data;
  const v = (x: string) => <span className={cx("num", toNumber(x) < 0 && "text-neg")}>{amount(x)}</span>;
  return (
    <div className="space-y-4">
      <PageHeader title="DMPL e DLPA" actions={<><ExportButtons cid={cid} name="equity-statement" query={p} /><PrintButton /></>} />
      <Card className="print:hidden"><PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} /></Card>
      {d.error && <Alert>{d.error}</Alert>}
      {d.loading ? <Loading /> : data && (
        <Card>
          <ReportTitle company={company!.razao_social} title="Demonstração das Mutações do Patrimônio Líquido" period={`${date(data.inicio)} a ${date(data.fim)}`} />
          {!data.confere && <div className="mb-3"><Alert>As movimentações não reconciliam com os saldos finais do patrimônio líquido.</Alert></div>}
          <Table>
            <thead><tr><th className={th}>Descrição</th>{data.colunas.map((c: any) => <th key={c.id} className={th + " text-right"}>{c.nome}</th>)}<th className={th + " text-right"}>Total</th></tr></thead>
            <tbody>
              <tr className="bg-slate-50 font-semibold"><td className={td}>Saldo em {date(data.inicio)}</td>{data.colunas.map((c: any) => <td key={c.id} className={td + " text-right"}>{v(data.saldo_inicial.valores[c.id])}</td>)}<td className={td + " text-right"}>{v(data.saldo_inicial.total)}</td></tr>
              {data.movimentos.map((m: any) => (
                <tr key={m.descricao}><td className={td}>{m.descricao}</td>{data.colunas.map((c: any) => <td key={c.id} className={td + " text-right"}>{v(m.valores[c.id])}</td>)}<td className={td + " text-right"}>{v(m.total)}</td></tr>))}
              <tr className="bg-slate-50 font-semibold"><td className={td}>Saldo em {date(data.fim)}</td>{data.colunas.map((c: any) => <td key={c.id} className={td + " text-right"}>{v(data.saldo_final.valores[c.id])}</td>)}<td className={td + " text-right"}>{v(data.saldo_final.total)}</td></tr>
            </tbody>
          </Table>
        </Card>
      )}
      <Card title="Demonstração de Lucros ou Prejuízos Acumulados (DLPA)" actions={<ExportButtons cid={cid} name="retained-earnings" query={p} disabled={!l.data} />}>
        {l.error ? <Alert tone="amber">{l.error}</Alert> : !l.data ? <Loading /> : (
          <>
            <Table>
              <tbody>
                <tr className="font-semibold"><td className={td}>Saldo de {l.data.conta} no início do período</td><td className={td + " text-right"}>{v(l.data.saldo_inicial)}</td></tr>
                {l.data.movimentos.map((m: any) => <tr key={m.descricao}><td className={td + " pl-6"}>{m.descricao}</td><td className={td + " text-right"}>{v(m.valor)}</td></tr>)}
                <tr className="font-semibold"><td className={td}>Saldo no fim do período</td><td className={td + " text-right"}>{v(l.data.saldo_final)}</td></tr>
              </tbody>
            </Table>
            {toNumber(l.data.resultado_nao_apurado) !== 0 && <p className="mt-2 text-xs text-slate-500">Resultado do exercício ainda não apurado/transferido: {amount(l.data.resultado_nao_apurado)}. Faça o encerramento do exercício em Períodos.</p>}
          </>
        )}
      </Card>
      <Card className="mt-4"><Signatures cid={cid} /></Card>
    </div>
  );
}
