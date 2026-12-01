"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Money, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, today } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="financeiro.ver">{(cid) => <Transferencias cid={cid} />}</CompanyPage>;
}

function Transferencias({ cid }: { cid: number }) {
  const { can } = useApp();
  const banks = useData<any[]>(() => api(`/companies/${cid}/bank-accounts`), [cid]);
  const list = useData<any[]>(() => api(`/companies/${cid}/transfers`), [cid]);
  const [f, setF] = useState({ from_bank_account_id: "", to_bank_account_id: "", date: today(), amount: "", description: "" });
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const active = (banks.data || []).filter((b) => b.ativa);

  async function save() {
    setMsg(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/transfers`, { body: { ...f, from_bank_account_id: Number(f.from_bank_account_id), to_bank_account_id: Number(f.to_bank_account_id), description: f.description || null } });
      setMsg({ tone: "green", text: `Transferência registrada (lançamento nº ${r.lancamento}).` });
      setF({ ...f, amount: "", description: "" });
      list.refresh();
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(false); }
  }

  return (
    <div>
      <PageHeader title="Transferências entre contas próprias" subtitle="Movimentam disponibilidades sem afetar receitas, despesas ou o fluxo de caixa." />
      {msg && <div className="mb-3"><Alert tone={msg.tone}>{msg.text}</Alert></div>}
      {can("financeiro.lancar") && (
        <Card title="Nova transferência" className="mb-4">
          {active.length < 2 ? <Alert tone="amber">Cadastre ao menos duas contas bancárias em Bancos para registrar transferências.</Alert> : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <Field label="Origem"><Select value={f.from_bank_account_id} onChange={set("from_bank_account_id")}><option value="">Selecione</option>{active.map((b) => <option key={b.id} value={b.id}>{b.nome_banco} {b.agencia}/{b.conta}</option>)}</Select></Field>
              <Field label="Destino"><Select value={f.to_bank_account_id} onChange={set("to_bank_account_id")}><option value="">Selecione</option>{active.map((b) => <option key={b.id} value={b.id}>{b.nome_banco} {b.agencia}/{b.conta}</option>)}</Select></Field>
              <Field label="Data"><Input type="date" value={f.date} onChange={set("date")} /></Field>
              <Field label="Valor (R$)"><Input inputMode="decimal" placeholder="0.00" value={f.amount} onChange={set("amount")} /></Field>
              <Field label="Histórico (opcional)"><Input value={f.description} onChange={set("description")} /></Field>
              <div className="sm:col-span-2 lg:col-span-5 flex justify-end"><Button onClick={save} loading={busy} disabled={!f.from_bank_account_id || !f.to_bank_account_id || !f.amount}>Registrar</Button></div>
            </div>
          )}
        </Card>
      )}
      <Card title="Transferências registradas">
        {list.loading && !list.data ? <Loading /> : !list.data?.length ? <Empty>Nenhuma transferência.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Data</th><th className={th}>Origem</th><th className={th}>Destino</th><th className={th + " text-right"}>Valor</th><th className={th}>Lanç.</th></tr></thead>
            <tbody>{list.data.map((t) => (
              <tr key={t.id}><td className={td}>{date(t.data)}</td><td className={td}>{t.origem}</td><td className={td}>{t.destino}</td>
                <td className={td + " text-right"}><Money value={t.valor} /></td><td className={td}>{t.lancamento} {t.estornado && <Badge>Estornado</Badge>}</td></tr>))}</tbody>
          </Table>
        )}
        <p className="mt-2 text-xs text-slate-500">Para desfazer, estorne o lançamento em Lançamentos.</p>
      </Card>
    </div>
  );
}
