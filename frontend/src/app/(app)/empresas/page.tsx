"use client";
import Link from "next/link";
import { useApp, useData } from "@/components/app-context";
import { REGIMES } from "@/components/company-form";
import { Alert, Badge, Card, Empty, Loading, PageHeader, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { cnpj } from "@/lib/format";

export default function Empresas() {
  const { me } = useApp();
  const { data, error, loading } = useData<any[]>(() => api("/companies"), []);
  const canCreate = ["ADMIN", "SOCIO", "CONTADOR"].includes(me.papel);
  return (
    <div>
      <PageHeader title="Empresas" subtitle="Cada empresa tem plano de contas, lançamentos, bancos e relatórios próprios."
        actions={canCreate && <Link href="/empresas/nova" className="rounded-lg bg-navy-900 px-3.5 py-2 text-sm font-medium text-white hover:bg-navy-800">Nova empresa</Link>} />
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : !data?.length ? <Empty>Nenhuma empresa cadastrada.</Empty> : (
        <Card>
          <Table>
            <thead><tr><th className={th}>Razão social</th><th className={th}>CNPJ</th><th className={th}>Regime</th><th className={th}>Município/UF</th><th className={th}>Seu perfil</th><th className={th}></th></tr></thead>
            <tbody>{data.map((c) => (
              <tr key={c.id}>
                <td className={td}><div className="font-medium">{c.razao_social}</div>{c.nome_fantasia && <div className="text-xs text-slate-500">{c.nome_fantasia}</div>}</td>
                <td className={td + " num"}>{cnpj(c.cnpj)}</td>
                <td className={td}>{REGIMES[c.regime_tributario]}</td>
                <td className={td}>{[c.municipio, c.uf].filter(Boolean).join("/")}</td>
                <td className={td}><Badge tone="blue">{c.papel}</Badge></td>
                <td className={td + " text-right"}><Link className="text-navy-700 hover:underline" href={`/empresas/${c.id}`}>Abrir</Link></td>
              </tr>))}</tbody>
          </Table>
        </Card>
      )}
    </div>
  );
}
