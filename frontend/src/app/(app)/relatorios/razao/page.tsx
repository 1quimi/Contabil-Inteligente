"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter, ExportButtons, PrintButton, ReportTitle, yearStart } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Card, Empty, Field, Loading, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, dc, today, toNumber } from "@/lib/format";

export default function Page() {
  return <Suspense><CompanyPage perm="relatorios.ver">{(cid) => <Razao cid={cid} />}</CompanyPage></Suspense>;
}

function Razao({ cid }: { cid: number }) {
  const { company } = useApp();
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const sp = useSearchParams();
  const [acc, setAcc] = useState(sp.get("conta") || "");
  const [p, setP] = useState({ start: sp.get("start") || yearStart(), end: sp.get("end") || today() });
  const [hide, setHide] = useState(true);
  const { data, error, loading } = useData<any>(() => (acc ? api(`/companies/${cid}/reports/ledger/${acc}`, { query: { ...p, ocultar_estornados: hide } }) : null), [cid, acc, p, hide]);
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
        <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={hide} onChange={(e) => setHide(e.target.checked)} />
          Ocultar os lançamentos excluídos (estornados no período) e os seus estornos. O saldo não muda: cada par soma zero.</label>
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
                <tr key={i} className={m.estorno || m.status === "ESTORNADO" ? "text-slate-500" : ""}><td className={td}>{date(m.data)}</td><td className={td + " num"}>{m.lancamento}</td>
                  <td className={td}>{m.historico}{m.status === "ESTORNADO" && <span className="ml-1 rounded bg-red-50 px-1 text-xs text-red-700">estornado</span>}</td><td className={td + " text-xs"}>{m.conta}</td>
                  <td className={td + " num text-right"}>{toNumber(m.debito) ? amount(m.debito) : ""}</td><td className={td + " num text-right"}>{toNumber(m.credito) ? amount(m.credito) : ""}</td>
                  <td className={td + " num text-right"}>{dc(m.saldo)}</td></tr>))}
              {data.omitidos > 0 && <tr><td className={td + " text-xs text-slate-500"} colSpan={7}>{data.omitidos} linha(s) de lançamentos excluídos e de seus estornos ocultada(s).</td></tr>}
              <tr className="font-semibold"><td className={td} colSpan={6}>Saldo final</td><td className={td + " num text-right"}>{dc(data.saldo_final)}</td></tr>
            </tbody>
          </Table>
        </Card>
      )}
    </div>
  );
}
