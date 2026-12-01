"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter, ExportButtons, PrintButton, ReportTitle, yearStart } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Card, Empty, Field, Loading, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, dc, today, toNumber } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Razao cid={cid} />}</CompanyPage>;
}

function Razao({ cid }: { cid: number }) {
  const { company } = useApp();
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [acc, setAcc] = useState("");
  const [p, setP] = useState({ start: yearStart(), end: today() });
  const { data, error, loading } = useData<any>(() => (acc ? api(`/companies/${cid}/reports/ledger/${acc}`, { query: p }) : null), [cid, acc, p]);
  return (
    <div>
      <PageHeader title="Livro Razão" actions={<><ExportButtons cid={cid} name="ledger" query={{ ...p, account_id: acc }} disabled={!acc} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden">
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Conta" className="min-w-72 flex-1">
            <Select value={acc} onChange={(e) => setAcc(e.target.value)}>
              <option value="">Selecione</option>
              {accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.codigo} - {a.nome}{a.analitica ? "" : " (sintética)"}</option>)}
            </Select>
          </Field>
          <PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} />
        </div>
      </Card>
      {error && <Alert>{error}</Alert>}
      {!acc ? <Empty>Escolha uma conta.</Empty> : loading ? <Loading /> : data && (
        <Card>
          <ReportTitle company={company!.razao_social} title={`Razão: ${data.conta.codigo} - ${data.conta.nome}`} period={`${date(data.inicio)} a ${date(data.fim)}`} />
          <Table>
            <thead><tr><th className={th}>Data</th><th className={th}>Lanç.</th><th className={th}>Histórico</th><th className={th}>Conta</th><th className={th + " text-right"}>Débito</th><th className={th + " text-right"}>Crédito</th><th className={th + " text-right"}>Saldo</th></tr></thead>
            <tbody>
              <tr className="font-medium"><td className={td} colSpan={6}>Saldo anterior</td><td className={td + " num text-right"}>{dc(data.saldo_anterior)}</td></tr>
              {data.movimentos.map((m: any, i: number) => (
                <tr key={i}><td className={td}>{date(m.data)}</td><td className={td + " num"}>{m.lancamento}</td><td className={td}>{m.historico}</td><td className={td + " text-xs"}>{m.conta}</td>
                  <td className={td + " num text-right"}>{toNumber(m.debito) ? amount(m.debito) : ""}</td><td className={td + " num text-right"}>{toNumber(m.credito) ? amount(m.credito) : ""}</td>
                  <td className={td + " num text-right"}>{dc(m.saldo)}</td></tr>))}
              <tr className="font-semibold"><td className={td} colSpan={6}>Saldo final</td><td className={td + " num text-right"}>{dc(data.saldo_final)}</td></tr>
            </tbody>
          </Table>
        </Card>
      )}
    </div>
  );
}
