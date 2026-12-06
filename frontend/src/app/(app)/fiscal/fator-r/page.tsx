"use client";
import Link from "next/link";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { money } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="fiscal.ver">{(cid) => <FatorR cid={cid} />}</CompanyPage>;
}

const FOLHA: Record<string, string> = { SISTEMA: "Folha do sistema", ESOCIAL: "Folha importada do eSocial", MANUAL: "Informado" };
const RECEITA: Record<string, string> = { NFSE: "NFS-e emitidas", CONTABIL: "Contabilidade", MANUAL: "Informado" };

function ym(d: string) {
  return `${d.slice(5, 7)}/${d.slice(0, 4)}`;
}

function thisMonth() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function FatorR({ cid }: { cid: number }) {
  const { can } = useApp();
  const [pa, setPa] = useState(thisMonth());
  const [fonte, setFonte] = useState("");
  const d = useData<any>(() => api(`/companies/${cid}/fator-r`, { query: { pa, fonte: fonte || undefined } }), [cid, pa, fonte]);
  const [edit, setEdit] = useState<any | null>(null);
  const r = d.data;
  const pct = r?.fator_r != null ? Number(r.fator_r) : null;

  return (
    <div>
      <PageHeader title="Fator R" subtitle="Folha de salários dos 12 meses anteriores (com pró-labore, 13º, FGTS e CPP paga fora do DAS) dividida pela receita bruta dos mesmos 12 meses. A partir de 28%, as atividades sujeitas ao Fator R vão para o Anexo III; abaixo disso, Anexo V." />
      <Card className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-48"><Field label="Período de apuração"><Input type="month" value={pa} onChange={(e) => e.target.value && setPa(e.target.value)} /></Field></div>
          <div className="w-72"><Field label="Receita bruta"><Select value={fonte || r?.fonte_receita || ""} onChange={(e) => setFonte(e.target.value)}>
            <option value="NFSE">NFS-e emitidas (Ambiente Nacional ou XML)</option>
            <option value="CONTABIL">Contas de receita bruta da contabilidade</option>
          </Select></Field></div>
        </div>
        <p className="mt-2 text-xs text-slate-500">A folha vem dos cálculos fechados no sistema e, nos meses sem cálculo, das folhas importadas do eSocial. Use as NFS-e quando a empresa só presta serviços;
          se também vende mercadorias ou tem receitas sem NFS-e, use a contabilidade. Qualquer mês pode ser informado manualmente (por exemplo, folha de um sistema anterior).</p>
      </Card>
      {d.error && <Alert>{d.error}</Alert>}
      {!r ? (d.loading && <Loading />) : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-4">
            <Card><div className="text-xs uppercase text-slate-500">Fator R</div>
              <div className="text-2xl font-semibold">{pct != null ? `${r.fator_r.replace(".", ",")}%` : "—"}</div>
              {r.anexo && <Badge tone={r.anexo === "III" ? "green" : "amber"}>Anexo {r.anexo}</Badge>}</Card>
            <Card><div className="text-xs uppercase text-slate-500">Folha dos 12 meses</div><div className="text-xl font-semibold"><Money value={r.folha_12} /></div></Card>
            <Card><div className="text-xs uppercase text-slate-500">Receita bruta (RBT12)</div><div className="text-xl font-semibold"><Money value={r.receita_12} /></div></Card>
            <Card><div className="text-xs uppercase text-slate-500">Folha mínima para 28%</div><div className="text-xl font-semibold"><Money value={r.folha_minima} /></div>
              {r.folha_faltante != null && Number(r.folha_faltante) > 0
                ? <div className="text-xs text-amber-700">Faltam {money(r.folha_faltante)} de folha no período para chegar ao Anexo III.</div>
                : r.anexo === "III" && <div className="text-xs text-green-700">Acima do mínimo.</div>}</Card>
          </div>
          <p className="text-xs text-slate-500">{r.regra} Receita: {r.fonte_receita_nome}.</p>
          {r.avisos.length > 0 && <Alert tone="amber"><ul className="list-disc pl-4">{r.avisos.map((a: string) => <li key={a}>{a}</li>)}</ul></Alert>}
          <Card title="Meses considerados">
            <Table>
              <thead><tr><th className={th}>Competência</th><th className={th + " text-right"}>Folha + encargos</th><th className={th}>Origem da folha</th>
                <th className={th + " text-right"}>Receita bruta</th><th className={th}>Origem da receita</th><th className={th}></th></tr></thead>
              <tbody>{r.meses.map((m: any) => (
                <tr key={m.competencia}>
                  <td className={td}>{ym(m.competencia)}{m.observacao && <div className="text-xs text-slate-500">{m.observacao}</div>}</td>
                  <td className={td + " text-right"}><Money value={m.folha} />
                    {m.detalhe_folha && <div className="text-xs text-slate-500">remuneração {money(m.detalhe_folha.remuneracao)} · FGTS {money(m.detalhe_folha.fgts)}
                      {Number(m.detalhe_folha.cpp) > 0 && ` · CPP ${money(m.detalhe_folha.cpp)}`}</div>}</td>
                  <td className={td}>{m.fonte_folha ? FOLHA[m.fonte_folha] : <span className="text-amber-700">Sem folha</span>}</td>
                  <td className={td + " text-right"}><Money value={m.receita} /></td>
                  <td className={td}>{m.fonte_receita ? RECEITA[m.fonte_receita] : <span className="text-amber-700">Sem receita</span>}</td>
                  <td className={td + " text-right"}>{can("fiscal.editar") && <button className="text-navy-700 hover:underline" onClick={() => setEdit(m)}>Informar</button>}</td>
                </tr>))}</tbody>
            </Table>
            <p className="mt-2 text-xs text-slate-500">Para trazer a folha de meses anteriores ao sistema, importe as folhas enviadas ao eSocial em <Link className="underline" href="/esocial">eSocial</Link>;
              para o faturamento, busque as notas em <Link className="underline" href="/fiscal/nfse">NFS-e</Link>.</p>
          </Card>
          <Card title="Evolução nos últimos 12 meses">
            <Table>
              <thead><tr><th className={th}>Período de apuração</th><th className={th + " text-right"}>Folha 12 meses</th><th className={th + " text-right"}>RBT12</th>
                <th className={th + " text-right"}>Fator R</th><th className={th}>Anexo</th></tr></thead>
              <tbody>{r.historico.map((h: any) => (
                <tr key={h.periodo_apuracao} className={h.periodo_apuracao.slice(0, 7) === pa ? "bg-slate-50 font-medium" : ""}>
                  <td className={td}>{ym(h.periodo_apuracao)}</td><td className={td + " text-right"}><Money value={h.folha_12} /></td>
                  <td className={td + " text-right"}><Money value={h.receita_12} /></td>
                  <td className={td + " text-right"}>{h.fator_r != null ? `${h.fator_r.replace(".", ",")}%` : "—"}</td>
                  <td className={td}>{h.anexo ? <Badge tone={h.anexo === "III" ? "green" : "amber"}>{h.anexo}</Badge> : "—"}</td>
                </tr>))}</tbody>
            </Table>
          </Card>
        </div>
      )}
      {edit && <EditMonth cid={cid} m={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); d.refresh(); }} />}
    </div>
  );
}

function EditMonth({ cid, m, onClose, onSaved }: { cid: number; m: any; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({ folha: m.fonte_folha === "MANUAL" ? m.folha : "", receita: m.fonte_receita === "MANUAL" ? m.receita : "", observacao: m.observacao || "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save(clear = false) {
    setErr(null); setBusy(true);
    const val = (v: string) => (v === "" || v == null ? null : v.includes(",") ? v.replace(/\./g, "").replace(",", ".") : v);
    const body = clear ? { folha: null, receita: null, observacao: null } : { folha: val(String(f.folha)), receita: val(String(f.receita)), observacao: f.observacao || null };
    try { await api(`/companies/${cid}/fator-r/months/${m.competencia.slice(0, 7)}`, { method: "PUT", body }); onSaved(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  const manual = m.fonte_folha === "MANUAL" || m.fonte_receita === "MANUAL";
  return (
    <Modal open onClose={onClose} title={`Informar valores de ${ym(m.competencia)}`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p className="text-slate-600">O valor informado substitui o apurado pelo sistema nesta competência. Deixe em branco para usar o apurado.</p>
        <Field label="Folha + encargos (R$)" hint="Salários, pró-labore, 13º, FGTS e CPP paga fora do DAS. Sem lucros distribuídos, aluguéis ou verbas indenizatórias.">
          <Input inputMode="decimal" value={f.folha} placeholder={m.fonte_folha && m.fonte_folha !== "MANUAL" ? `apurado: ${money(m.folha)}` : ""} onChange={(e) => setF({ ...f, folha: e.target.value })} /></Field>
        <Field label="Receita bruta (R$)"><Input inputMode="decimal" value={f.receita} placeholder={m.fonte_receita && m.fonte_receita !== "MANUAL" ? `apurado: ${money(m.receita)}` : ""} onChange={(e) => setF({ ...f, receita: e.target.value })} /></Field>
        <Field label="Observação"><Input value={f.observacao} maxLength={300} onChange={(e) => setF({ ...f, observacao: e.target.value })} /></Field>
        <div className="flex justify-between gap-2">
          <div>{manual && <Button variant="secondary" loading={busy} onClick={() => save(true)}>Voltar ao apurado</Button>}</div>
          <div className="flex gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={() => save()}>Salvar</Button></div>
        </div>
      </div>
    </Modal>
  );
}
