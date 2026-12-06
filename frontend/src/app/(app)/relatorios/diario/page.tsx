"use client";
import Link from "next/link";
import { useMemo, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter, ExportButtons, PrintButton, ReportTitle, Signatures } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Card, Empty, Loading, PageHeader, Select } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, money, toNumber } from "@/lib/format";

const TONE: Record<string, "gray" | "green" | "amber" | "blue" | "red"> = {
  MANUAL: "gray", BANCO: "blue", ESTORNO: "red", ENCERRAMENTO: "amber", RATEIO: "gray", FINANCEIRO: "green", FOLHA: "green", FISCAL: "green",
};

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Diario cid={cid} />}</CompanyPage>;
}

function Diario({ cid }: { cid: number }) {
  const { company, can } = useApp();
  const y = new Date().getFullYear();
  const [p, setP] = useState({ start: `${y}-01-01`, end: `${y}-12-31` });
  const [origin, setOrigin] = useState("");
  const { data, error, loading } = useData<any[]>(() => api(`/companies/${cid}/reports/journal`, { query: p }), [cid, p]);
  const pending = useData<{ pendentes: number; valor: string }>(() => api(`/companies/${cid}/reports/journal/pending-bank`, { query: p }), [cid, p]);

  const counts = useMemo(() => {
    const c: Record<string, { label: string; n: number }> = {};
    let bank = 0, recon = 0;
    (data || []).forEach((e) => {
      c[e.origem] = { label: e.origem_descricao, n: (c[e.origem]?.n || 0) + 1 };
      if (e.bancario) bank += 1;
      if (e.conciliado) recon += 1;
    });
    return { byOrigin: c, bank, recon };
  }, [data]);
  const rows = (data || []).filter((e) => !origin || (origin === "_BANCARIO" ? e.bancario : origin === "_CONCILIADO" ? e.conciliado : e.origem === origin));

  return (
    <div>
      <PageHeader title="Livro Diário" subtitle="Todos os lançamentos do período, em ordem cronológica: manuais, gerados pelo extrato (OFX), conciliados, financeiro, folha, estornos e encerramento."
        actions={<><ExportButtons cid={cid} name="journal" query={p} /><PrintButton /></>} />
      <Card className="mb-4 print:hidden">
        <div className="flex flex-wrap items-end gap-3">
          <PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} />
          <div className="w-64">
            <Select value={origin} onChange={(e) => setOrigin(e.target.value)} aria-label="Origem">
              <option value="">Todas as origens ({data?.length ?? 0})</option>
              <option value="_BANCARIO">Do extrato bancário: gerados ou conciliados ({counts.bank})</option>
              <option value="_CONCILIADO">Conciliados com o extrato ({counts.recon})</option>
              {Object.entries(counts.byOrigin).map(([k, v]) => <option key={k} value={k}>{v.label} ({v.n})</option>)}
            </Select>
          </div>
        </div>
        {!!pending.data?.pendentes && (
          <div className="mt-3">
            <Alert tone="amber">
              {pending.data.pendentes} movimentação(ões) importada(s) do extrato neste período ({money(pending.data.valor)}) ainda não foram classificadas, por isso não estão no Diário.{" "}
              {can("banco.ver") && <Link className="font-medium underline" href="/bancos/movimentacoes?status=PENDENTE">Classificar agora</Link>}
            </Alert>
          </div>
        )}
      </Card>
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : !rows.length ? <Empty>Nenhum lançamento no período.</Empty> : (
        <Card>
          <ReportTitle company={company!.razao_social} title="Livro Diário" period={`${date(p.start)} a ${date(p.end)}`} />
          <div className="divide-y divide-slate-100">
            {rows.map((e) => (
              <div key={e.id} className="break-inside-avoid py-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <b>{date(e.data)}</b> · Lançamento nº {e.numero}
                    <Badge tone={TONE[e.origem] || "gray"}>{e.origem_descricao}</Badge>
                    {e.conciliado && <Badge tone="blue">conciliado com o extrato</Badge>}
                    {e.status === "ESTORNADO" && <Badge tone="red">estornado</Badge>}
                  </div>
                  <div className="num font-medium">{amount(e.total)}</div>
                </div>
                <div className="text-slate-600">{e.historico}{e.documento ? ` · Doc. ${e.documento}` : ""}</div>
                <table className="mt-1 w-full text-xs">
                  <tbody>{e.partidas.map((l: any, i: number) => (
                    <tr key={i}><td className="w-12">{toNumber(l.debito) ? "D" : "C"}</td><td>{l.codigo} {l.conta}</td>
                      <td className="num w-32 text-right">{toNumber(l.debito) ? amount(l.debito) : ""}</td><td className="num w-32 text-right">{toNumber(l.credito) ? amount(l.credito) : ""}</td></tr>))}</tbody>
                </table>
              </div>))}
          </div>
          <Signatures cid={cid} />
        </Card>
      )}
    </div>
  );
}
