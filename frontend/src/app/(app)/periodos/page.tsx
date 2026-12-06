"use client";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Field, Loading, Modal, PageHeader, Select, Table, Textarea, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime, money, MONTHS } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="contabil.ver">{(cid) => <Periodos cid={cid} />}</CompanyPage>;
}

function Periodos({ cid }: { cid: number }) {
  const { can } = useApp();
  const now = new Date().getFullYear();
  const [year, setYear] = useState(now);
  const { data, error, loading, refresh } = useData<any>(() => api(`/companies/${cid}/periods`, { query: { year } }), [cid, year]);
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const [reopen, setReopen] = useState<number | null>(null);
  const [confirmYear, setConfirmYear] = useState(false);

  async function close(m: number) {
    setMsg(null);
    try { await api(`/companies/${cid}/periods/${year}/${m}/close`, { method: "POST" }); setMsg({ tone: "green", text: `${MONTHS[m - 1]}/${year} encerrado.` }); refresh(); }
    catch (e: any) { setMsg({ tone: "red", text: e.message }); }
  }
  async function apurar() {
    setMsg(null);
    try {
      const r = await api(`/companies/${cid}/fiscal-years/${year}/close`, { method: "POST" });
      setMsg({ tone: "green", text: `Resultado de ${year} apurado: ${r.lancamentos.map((l: any) => `nº ${l.numero} (${money(l.total)})`).join(", ")}.` });
      refresh();
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setConfirmYear(false); }
  }

  return (
    <div>
      <PageHeader title="Períodos contábeis e encerramento" subtitle="Períodos encerrados não aceitam lançamentos. Encerre em ordem cronológica; reabertura exige justificativa e fica auditada."
        actions={<Select value={year} onChange={(e) => setYear(Number(e.target.value))}>{Array.from({ length: 8 }, (_, i) => now + 1 - i).map((y) => <option key={y}>{y}</option>)}</Select>} />
      {msg && <div className="mb-4"><Alert tone={msg.tone}>{msg.text}</Alert></div>}
      {error && <Alert>{error}</Alert>}
      {loading ? <Loading /> : data && (
        <div className="grid gap-4 lg:grid-cols-[1fr_340px]">
          <Card title={`Competências de ${year}`}>
            <Table>
              <thead><tr><th className={th}>Mês</th><th className={th + " text-right"}>Lançamentos</th><th className={th}>Situação</th><th className={th}>Encerrado em</th><th className={th}></th></tr></thead>
              <tbody>{data.periodos.map((p: any) => (
                <tr key={p.mes}>
                  <td className={td}>{MONTHS[p.mes - 1]}</td><td className={td + " text-right num"}>{p.lancamentos}</td>
                  <td className={td}>{p.status === "ENCERRADO" ? <Badge tone="red">Encerrado</Badge> : <Badge tone="green">Aberto</Badge>}</td>
                  <td className={td + " text-xs"}>{dateTime(p.encerrado_em)}</td>
                  <td className={td + " text-right"}>
                    {p.status === "ABERTO" && can("contabil.encerrar") && <button className="text-navy-700 hover:underline" onClick={() => close(p.mes)}>Encerrar</button>}
                    {p.status === "ENCERRADO" && can("contabil.reabrir") && <button className="text-neg hover:underline" onClick={() => setReopen(p.mes)}>Reabrir</button>}
                  </td>
                </tr>))}</tbody>
            </Table>
          </Card>
          <Card title="Encerramento anual">
            <p className="text-sm text-slate-600">A apuração do resultado zera as contas de receitas, custos e despesas contra a conta de apuração e transfere o lucro ou prejuízo para Lucros ou Prejuízos Acumulados, com data de 31/12/{year}.</p>
            <div className="mt-3">{data.resultado_apurado ? <Badge tone="green">Resultado de {year} já apurado</Badge> : <Badge tone="amber">Resultado de {year} ainda não apurado</Badge>}</div>
            {can("contabil.encerrar") && !data.resultado_apurado && <Button className="mt-4 w-full" onClick={() => setConfirmYear(true)}>Apurar resultado de {year}</Button>}
            <p className="mt-3 text-xs text-slate-500">Depois de apurar, encerre dezembro para bloquear o exercício. Para refazer, estorne os lançamentos de encerramento.</p>
          </Card>
        </div>
      )}
      {reopen && <Reabrir cid={cid} year={year} month={reopen} onClose={() => setReopen(null)} onDone={(t) => { setReopen(null); setMsg({ tone: "green", text: t }); refresh(); }} />}
      <Modal open={confirmYear} onClose={() => setConfirmYear(false)} title={`Apurar resultado de ${year}`}>
        <p className="text-sm text-slate-600">Serão gerados os lançamentos de encerramento em 31/12/{year}. Confirma?</p>
        <div className="mt-4 flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirmYear(false)}>Cancelar</Button><Button onClick={apurar}>Apurar resultado</Button></div>
      </Modal>
    </div>
  );
}

function Reabrir({ cid, year, month, onClose, onDone }: { cid: number; year: number; month: number; onClose: () => void; onDone: (t: string) => void }) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function save() {
    try { await api(`/companies/${cid}/periods/${year}/${month}/reopen`, { body: { reason } }); onDone(`${MONTHS[month - 1]}/${year} reaberto.`); }
    catch (e: any) { setErr(e.message); }
  }
  return (
    <Modal open onClose={onClose} title={`Reabrir ${MONTHS[month - 1]}/${year}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Justificativa" hint="Mínimo de 10 caracteres. Fica registrada na auditoria."><Textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button variant="danger" onClick={save} disabled={reason.trim().length < 10}>Reabrir período</Button></div>
      </div>
    </Modal>
  );
}
