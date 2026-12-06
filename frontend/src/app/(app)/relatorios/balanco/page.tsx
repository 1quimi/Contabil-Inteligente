"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { ExportButtons, PrintButton, ReportTitle, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Card, Field, Input, Loading, PageHeader, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, today } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Balanco cid={cid} />}</CompanyPage>;
}

function Balanco({ cid }: { cid: number }) {
  const { company } = useApp();
  const y = new Date().getFullYear();
  const [p, setP] = useState({ at: today(), compare_at: `${y - 1}-12-31`, start: `${y}-01-01` });
  const { data, error, loading } = useData<any>(() => api(`/companies/${cid}/reports/balance-sheet`, { query: p }), [cid, p]);
  const hasCmp = !!p.compare_at;

  const Section = ({ title, rows, extra }: { title: string; rows: any[]; extra?: React.ReactNode }) => (
    <Table>
      <thead><tr><th className={th}>{title}</th><th className={th + " text-right"}>Saldo anterior</th><th className={th + " text-right"}>Débitos</th><th className={th + " text-right"}>Créditos</th><th className={th + " text-right"}>Saldo atual</th>{hasCmp && <th className={th + " text-right"}>{date(data.data_comparativo)}</th>}</tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.account_id} className={cx(!r.analitica && "font-semibold", r.nivel === 1 && "bg-slate-50")}>
            <td className={td} style={{ paddingLeft: 12 + (r.nivel - 1) * 12 }}>{r.codigo} {r.nome}</td>
            <td className={td + " num text-right"}>{amount(r.saldo_anterior)}</td><td className={td + " num text-right"}>{amount(r.debitos)}</td>
            <td className={td + " num text-right"}>{amount(r.creditos)}</td><td className={td + " num text-right"}>{amount(r.saldo_atual)}</td>
            {hasCmp && <td className={td + " num text-right"}>{amount(r.comparativo)}</td>}
          </tr>))}
        {extra}
      </tbody>
    </Table>
  );

  return (
    <div>
      <PageHeader title="Balanço patrimonial" actions={<><ExportButtons cid={cid} name="balance-sheet" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden">
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="Data do balanço"><Input type="date" value={p.at} onChange={(e) => setP({ ...p, at: e.target.value })} /></Field>
          <Field label="Início do movimento" hint="Para as colunas de débitos e créditos"><Input type="date" value={p.start} onChange={(e) => setP({ ...p, start: e.target.value })} /></Field>
          <Field label="Comparar com"><Input type="date" value={p.compare_at} onChange={(e) => setP({ ...p, compare_at: e.target.value })} /></Field>
        </div>
      </Card>
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : data && (
        <Card>
          <ReportTitle company={company!.razao_social} title="Balanço patrimonial" period={`Em ${date(data.data)}`} />
          <div className="mb-3">
            {data.fechado ? <Alert tone="green">Validação: ativo ({amount(data.totais.ativo)}) = passivo + patrimônio líquido ({amount(data.totais.passivo_mais_pl)}).</Alert>
              : <Alert>Validação falhou: ativo {amount(data.totais.ativo)} x passivo + PL {amount(data.totais.passivo_mais_pl)} (diferença {amount(data.diferenca)}).</Alert>}
          </div>
          <div className="space-y-6">
            <Section title="Ativo" rows={data.ativo} />
            <Section title="Passivo e patrimônio líquido" rows={data.passivo} extra={
              <tr className="italic">
                <td className={td} style={{ paddingLeft: 36 }}>Resultado do exercício (ainda não apurado)</td>
                <td className={td + " num text-right"}>{amount(data.resultado_exercicio.saldo_anterior)}</td><td className={td}></td><td className={td}></td>
                <td className={td + " num text-right"}>{amount(data.resultado_exercicio.saldo_atual)}</td>
                {hasCmp && <td className={td + " num text-right"}>{amount(data.resultado_exercicio.comparativo)}</td>}
              </tr>} />
          </div>
          <div className="mt-4 grid gap-2 text-sm sm:grid-cols-4">
            <div><span className="text-slate-500">Total do ativo</span><div className="num font-semibold">{amount(data.totais.ativo)}</div></div>
            <div><span className="text-slate-500">Passivo exigível</span><div className="num font-semibold">{amount(data.totais.passivo_exigivel)}</div></div>
            <div><span className="text-slate-500">Patrimônio líquido</span><div className="num font-semibold">{amount(data.totais.patrimonio_liquido)}</div></div>
            <div><span className="text-slate-500">Comparativo</span><div>{hasCmp && (data.fechado_comparativo ? <Badge tone="green">fecha</Badge> : <Badge tone="red">não fecha</Badge>)}</div></div>
          </div>
          <Signatures cid={cid} />
        </Card>
      )}
    </div>
  );
}
