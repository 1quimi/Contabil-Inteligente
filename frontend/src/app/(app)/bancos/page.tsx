"use client";
import { Trash2 } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { date, dateTime } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="banco.ver">{(cid) => <Bancos cid={cid} />}</CompanyPage>;
}

function Bancos({ cid }: { cid: number }) {
  const { can } = useApp();
  const accounts = useData<any[]>(() => api(`/companies/${cid}/bank-accounts`), [cid]);
  const imports = useData<any[]>(() => api(`/companies/${cid}/ofx-imports`), [cid]);
  const [form, setForm] = useState({ bank_code: "", agency: "", account_number: "", description: "" });
  const [msg, setMsg] = useState<{ tone: "red" | "green" | "amber"; text: React.ReactNode } | null>(null);
  const [pending, setPending] = useState<{ file: File; extra: any } | null>(null);
  const [chosen, setChosen] = useState("");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [purge, setPurge] = useState(false);

  async function createAccount(body = form) {
    setMsg(null);
    try {
      const b = await api(`/companies/${cid}/bank-accounts`, { body });
      setForm({ bank_code: "", agency: "", account_number: "", description: "" });
      accounts.refresh();
      setMsg({ tone: "green", text: `Conta cadastrada e vinculada à conta contábil ${b.conta_contabil.codigo}.` });
      return b;
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); return null; }
  }

  async function upload(file: File, bankAccountId?: number) {
    setBusy(true); setMsg(null);
    const fd = new FormData();
    fd.append("file", file);
    if (bankAccountId) fd.append("bank_account_id", String(bankAccountId));
    try {
      const r = await api(`/companies/${cid}/ofx-imports`, { form: fd });
      setPending(null);
      const t = r.extratos.map((x: any) => `${x.importadas} nova(s), ${x.duplicadas} duplicada(s) ignorada(s), ${x.titulos_baixados} título(s) baixado(s) pelo valor, ${x.contabilizadas_automaticamente} contabilizada(s) automaticamente`).join("; ");
      setMsg({ tone: "green", text: <>Extrato importado ({r.instituicao || "instituição não informada"}): {t}. <Link className="underline" href="/bancos/movimentacoes">Revisar classificação</Link></> });
      imports.refresh();
    } catch (e: any) {
      if (e instanceof ApiError && e.code === "conta_nao_identificada") setPending({ file, extra: e.extra });
      else setMsg({ tone: "red", text: e.message });
    } finally { setBusy(false); if (fileRef.current) fileRef.current.value = ""; }
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Contas bancárias e importação OFX" subtitle="Cada conta bancária tem uma conta contábil própria em Disponibilidades."
        actions={can("banco.classificar") && <Button variant="danger" onClick={() => setPurge(true)}><Trash2 size={16} /> Excluir todas as movimentações</Button>} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}

      {can("banco.importar") && (
        <Card title="Importar extrato OFX">
          <div className="flex flex-wrap items-center gap-3">
            <input ref={fileRef} type="file" accept=".ofx,.OFX" disabled={busy} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])}
              className="text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-navy-900 file:px-3 file:py-2 file:text-white" />
            {busy && <span className="text-sm text-slate-500">Importando…</span>}
          </div>
          <p className="mt-2 text-xs text-slate-500">A conta é identificada pelo banco e número do arquivo. Lançamentos já importados (mesmo identificador, data e valor) são ignorados automaticamente.</p>
          {pending && (
            <div className="mt-4 space-y-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm">
              <p>O arquivo é do banco <b>{pending.extra.nome_banco || pending.extra.banco}</b>, agência <b>{pending.extra.agencia || "—"}</b>, conta <b>{pending.extra.conta}</b>, que não está cadastrada.</p>
              <div className="flex flex-wrap items-end gap-2">
                {!!accounts.data?.length && (
                  <>
                    <Select value={chosen} onChange={(e) => setChosen(e.target.value)} className="max-w-xs">
                      <option value="">Importar em uma conta existente…</option>
                      {accounts.data.map((a) => <option key={a.id} value={a.id}>{a.nome_banco} {a.agencia}/{a.conta}</option>)}
                    </Select>
                    <Button variant="secondary" disabled={!chosen} onClick={() => upload(pending.file, Number(chosen))}>Importar nesta conta</Button>
                  </>
                )}
                {can("contabil.plano") && (
                  <Button onClick={async () => {
                    const b = await createAccount({ bank_code: String(pending.extra.banco || ""), agency: pending.extra.agencia || "0", account_number: pending.extra.conta, description: "" });
                    if (b) upload(pending.file, b.id);
                  }}>Cadastrar esta conta e importar</Button>
                )}
                <Button variant="ghost" onClick={() => setPending(null)}>Cancelar</Button>
              </div>
            </div>
          )}
        </Card>
      )}

      <Card title="Contas bancárias">
        {accounts.loading ? <Loading /> : !accounts.data?.length ? <Empty>Nenhuma conta bancária cadastrada.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Banco</th><th className={th}>Agência</th><th className={th}>Conta</th><th className={th}>Conta contábil</th><th className={th}></th></tr></thead>
            <tbody>{accounts.data.map((a) => (
              <tr key={a.id}><td className={td}>{a.banco} - {a.nome_banco}</td><td className={td}>{a.agencia}</td><td className={td}>{a.conta}</td>
                <td className={td}>{a.conta_contabil.codigo} - {a.conta_contabil.nome}</td>
                <td className={td + " text-right"}><Link className="text-navy-700 hover:underline" href={`/conciliacao?conta=${a.id}`}>Conciliar</Link></td></tr>))}</tbody>
          </Table>
        )}
        {can("contabil.plano") && (
          <div className="mt-4 grid gap-2 border-t border-slate-100 pt-4 sm:grid-cols-2 lg:grid-cols-[140px_140px_1fr_1fr_auto]">
            <Field label="Código do banco"><Input placeholder="341" value={form.bank_code} onChange={(e) => setForm({ ...form, bank_code: e.target.value })} /></Field>
            <Field label="Agência"><Input value={form.agency} onChange={(e) => setForm({ ...form, agency: e.target.value })} /></Field>
            <Field label="Conta com dígito"><Input value={form.account_number} onChange={(e) => setForm({ ...form, account_number: e.target.value })} /></Field>
            <Field label="Descrição (opcional)"><Input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
            <div className="flex items-end"><Button onClick={() => createAccount()} disabled={!form.bank_code || !form.agency || !form.account_number}>Cadastrar conta</Button></div>
          </div>
        )}
      </Card>

      {purge && <Excluir cid={cid} accounts={accounts.data || []} onClose={() => setPurge(false)} onDone={(text) => {
        setPurge(false); setMsg({ tone: "green", text }); imports.refresh(); window.scrollTo(0, 0);
      }} />}

      <Card title="Histórico de arquivos importados">
        {imports.loading ? <Loading /> : !imports.data?.length ? <Empty>Nenhum extrato importado.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Importado em</th><th className={th}>Arquivo</th><th className={th}>Instituição</th><th className={th}>Período</th><th className={th + " text-right"}>Novas</th><th className={th + " text-right"}>Duplicadas</th><th className={th + " text-right"}>Saldo informado</th><th className={th}></th></tr></thead>
            <tbody>{imports.data.map((i) => (
              <tr key={i.id}><td className={td + " text-xs"}>{dateTime(i.importado_em)}</td><td className={td}>{i.arquivo}</td><td className={td}>{i.instituicao || i.banco_arquivo}</td>
                <td className={td}>{date(i.inicio)} a {date(i.fim)}</td><td className={td + " text-right num"}>{i.importadas}</td><td className={td + " text-right num"}>{i.duplicadas}</td>
                <td className={td + " text-right"}>{i.saldo !== null ? <><Money value={i.saldo} /> <span className="text-xs text-slate-500">{date(i.data_saldo)}</span></> : "—"}</td>
                <td className={td + " text-right"}><Link className="text-navy-700 hover:underline" href={`/bancos/movimentacoes?import=${i.id}`}>Ver lançamentos</Link></td></tr>))}</tbody>
          </Table>
        )}
      </Card>
    </div>
  );
}

function Excluir({ cid, accounts, onClose, onDone }: { cid: number; accounts: any[]; onClose: () => void; onDone: (text: string) => void }) {
  const [conta, setConta] = useState("");
  const [motivo, setMotivo] = useState("");
  const [conf, setConf] = useState("");
  const [baixas, setBaixas] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const prev = useData<any>(() => api(`/companies/${cid}/bank-transactions/purge-preview${conta ? `?bank_account_id=${conta}` : ""}`), [cid, conta]);
  const p = prev.data;

  async function send() {
    setBusy(true); setErr(null);
    try {
      const r = await api(`/companies/${cid}/bank-transactions/purge`, {
        body: { bank_account_id: conta ? Number(conta) : null, motivo, confirmacao: conf, estornar_baixas: baixas } });
      onDone(`${r.movimentacoes} movimentação(ões) e ${r.importacoes} importação(ões) excluídas. ${r.lancamentos_estornados} lançamento(s) estornado(s)`
        + `${r.baixas_mantidas ? `, ${r.baixas_mantidas} baixa(s) mantida(s)` : ""}${r.conciliacoes_desfeitas ? `, ${r.conciliacoes_desfeitas} conciliação(ões) desfeita(s)` : ""}.`
        + " Agora você pode importar os extratos de novo.");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open onClose={onClose} title="Excluir movimentações do extrato">
      <div className="space-y-3 p-4 text-sm">
        {err && <Alert>{err}</Alert>}
        <Field label="Conta bancária"><Select value={conta} onChange={(e) => setConta(e.target.value)}>
          <option value="">Todas as contas</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.nome_banco} {a.agencia}/{a.conta}</option>)}
        </Select></Field>
        {prev.loading && !p ? <Loading /> : p && (
          <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-900">
            <p className="font-medium">Serão excluídas {p.movimentacoes} movimentação(ões) e {p.importacoes} importação(ões) de arquivo OFX.</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              <li>{p.lancamentos_do_extrato} lançamento(s) gerado(s) pela classificação do extrato serão <b>estornados</b> (ficam no histórico com o motivo).</li>
              <li>{p.baixas_e_pagamentos} baixa(s) de título ou pagamento(s) da folha feitos pelo extrato {baixas ? <b>também serão estornados</b> : "continuam valendo"}.</li>
              {p.conciliadas > 0 && <li>{p.conciliadas} conciliação(ões) com lançamentos já existentes serão desfeitas (os lançamentos ficam).</li>}
              {p.possiveis_duplicadas > 0 && <li>{p.possiveis_duplicadas} movimentação(ões) estavam marcadas como possível duplicidade.</li>}
              <li>As regras de classificação e o aprendizado continuam.</li>
            </ul>
          </div>
        )}
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={baixas} onChange={(e) => setBaixas(e.target.checked)} />
          <span>Estornar também as baixas de títulos e os pagamentos da folha feitos a partir do extrato (os títulos voltam a ficar em aberto).</span></label>
        <Field label="Motivo"><Input value={motivo} onChange={(e) => setMotivo(e.target.value)} placeholder="Ex.: lançamentos em duplicidade" /></Field>
        <Field label={`Para confirmar, digite ${p?.confirmacao || "EXCLUIR"}`}><Input value={conf} onChange={(e) => setConf(e.target.value)} /></Field>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button variant="danger" loading={busy} disabled={!p?.movimentacoes || motivo.trim().length < 5 || conf.trim().toUpperCase() !== "EXCLUIR"}
            onClick={send}>Excluir movimentações</Button>
        </div>
      </div>
    </Modal>
  );
}
