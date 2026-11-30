"use client";
import { Fragment, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Button, Card, Empty, Input, Loading, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime } from "@/lib/format";

export default function Auditoria() {
  const { me, canOffice } = useApp();
  const [f, setF] = useState({ company_id: "", action: "" });
  const [page, setPage] = useState(0);
  const { data, error, loading } = useData<any[]>(() => (canOffice("auditoria.ver") ? api("/audit", { query: { ...f, limit: 100, offset: page * 100 } }) : null), [f, page]);
  const [open, setOpen] = useState<number | null>(null);
  if (!canOffice("auditoria.ver")) return <Alert tone="amber">Seu perfil não permite ver a auditoria.</Alert>;
  const companyName = (id: number | null) => me.empresas.find((e) => e.id === id)?.razao_social || "";
  return (
    <div>
      <PageHeader title="Trilha de auditoria" subtitle="Registro permanente (não pode ser alterado nem excluído) das operações realizadas." />
      <Card>
        <div className="mb-3 grid gap-2 sm:grid-cols-2">
          <Select value={f.company_id} onChange={(e) => { setPage(0); setF({ ...f, company_id: e.target.value }); }}><option value="">Todas as empresas</option>{me.empresas.map((e) => <option key={e.id} value={e.id}>{e.razao_social}</option>)}</Select>
          <Input placeholder="Filtrar ação (ex.: lancamento, login, periodo)" value={f.action} onChange={(e) => { setPage(0); setF({ ...f, action: e.target.value }); }} />
        </div>
        {error && <Alert>{error}</Alert>}
        {loading ? <Loading /> : !data?.length ? <Empty>Nenhum registro.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Data e hora</th><th className={th}>Usuário</th><th className={th}>Ação</th><th className={th}>Registro</th><th className={th}>Empresa</th><th className={th}>IP</th></tr></thead>
            <tbody>{data.map((a) => (
              <Fragment key={a.id}>
                <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === a.id ? null : a.id)}>
                  <td className={td + " whitespace-nowrap text-xs"}>{dateTime(a.data)}</td><td className={td}>{a.usuario || "—"}</td><td className={td}><code className="text-xs">{a.acao}</code></td>
                  <td className={td + " text-xs"}>{a.entidade} {a.entidade_id}</td><td className={td + " text-xs"}>{companyName(a.empresa_id)}</td><td className={td + " text-xs"}>{a.ip}</td>
                </tr>
                {open === a.id && (a.antes || a.depois) && (
                  <tr><td colSpan={6} className="bg-slate-50 p-3">
                    <div className="grid gap-3 md:grid-cols-2 text-xs">
                      {a.antes && <div><div className="mb-1 font-semibold">Antes</div><pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(a.antes, null, 2)}</pre></div>}
                      {a.depois && <div><div className="mb-1 font-semibold">Depois</div><pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(a.depois, null, 2)}</pre></div>}
                    </div>
                  </td></tr>
                )}
              </Fragment>))}</tbody>
          </Table>
        )}
        <div className="mt-3 flex justify-end gap-2">
          <Button variant="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Anterior</Button>
          <Button variant="secondary" disabled={(data?.length || 0) < 100} onClick={() => setPage(page + 1)}>Próxima</Button>
        </div>
      </Card>
    </div>
  );
}
