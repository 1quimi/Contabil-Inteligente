"use client";
import { Plus } from "lucide-react";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date } from "@/lib/format";

export default function Page() {
  const { canOffice } = useApp();
  const list = useData<any[]>(() => api(`/tax-tables`), []);
  const [creating, setCreating] = useState<any | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const rows = list.data || [];
  const latest = (k: string) => rows.find((t) => t.tipo === k);

  return (
    <div>
      <PageHeader title="Tabelas legais da folha" subtitle="INSS e IRRF versionados por início de vigência. A tabela do escritório substitui a oficial da mesma vigência."
        actions={canOffice("folha.tabelas") && rows.length > 0 && <>
          <Button variant="secondary" onClick={() => setCreating({ ...latest("INSS"), tipo: "INSS" })}><Plus size={16} /> Nova tabela de INSS</Button>
          <Button variant="secondary" onClick={() => setCreating({ ...latest("IRRF"), tipo: "IRRF" })}><Plus size={16} /> Nova tabela de IRRF</Button>
        </>} />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      <div className="mb-3"><Alert tone="blue">As tabelas oficiais vêm com o sistema, com a fonte legal indicada. Quando o governo publicar novos valores,
        cadastre a nova vigência aqui, a partir da tabela anterior, conferindo cada número no ato oficial.</Alert></div>
      {list.error && <Alert>{list.error}</Alert>}
      {list.loading && !list.data ? <Loading /> : !rows.length ? <Empty>Nenhuma tabela cadastrada.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-2">{rows.map((t) => <TableCard key={t.id} t={t} />)}</div>
      )}
      {creating && <NewTable base={creating} onClose={() => setCreating(null)} onDone={() => { setCreating(null); setMsg("Tabela cadastrada."); list.refresh(); }} />}
    </div>
  );
}

function TableCard({ t }: { t: any }) {
  const d = t.dados;
  return (
    <Card title={<span>{t.tipo} · vigência a partir de {date(t.vigencia)}</span>} actions={<Badge tone={t.oficial ? "blue" : "amber"}>{t.oficial ? "Oficial" : "Do escritório"}</Badge>}>
      <p className="mb-2 text-xs text-slate-500">Fonte: {t.fonte}</p>
      <Table>
        <thead><tr><th className={th}>Até (R$)</th><th className={th + " text-right"}>Alíquota</th>{t.tipo === "IRRF" && <th className={th + " text-right"}>Parcela a deduzir</th>}</tr></thead>
        <tbody>{d.faixas.map((f: any, i: number) => (
          <tr key={i}><td className={td}>{f.ate ? amount(f.ate) : "acima"}</td><td className={td + " text-right"}>{amount(f.aliquota)}%</td>
            {t.tipo === "IRRF" && <td className={td + " text-right"}>{amount(f.deduzir)}</td>}</tr>))}</tbody>
      </Table>
      <div className="mt-2 grid gap-1 text-xs text-slate-600 sm:grid-cols-2">
        {t.tipo === "INSS" ? <>
          <span>Teto: R$ {amount(d.teto)}</span><span>Salário mínimo: R$ {amount(d.salario_minimo)}</span>
          <span>Contribuinte individual (pró-labore): {amount(d.aliquota_contribuinte_individual)}%</span>
        </> : <>
          <span>Dedução por dependente: R$ {amount(d.deducao_dependente)}</span><span>Desconto simplificado: R$ {amount(d.desconto_simplificado)}</span>
          {d.reducao && <span className="sm:col-span-2">Redução (Lei 15.270/2025): até R$ {amount(d.reducao.reducao_maxima)} para rendimentos até R$ {amount(d.reducao.limite_isencao)};
            decrescente (R$ {d.reducao.constante} − {d.reducao.fator} × rendimento) até R$ {amount(d.reducao.limite_final)}.</span>}
        </>}
      </div>
    </Card>
  );
}

function NewTable({ base, onClose, onDone }: { base: any; onClose: () => void; onDone: () => void }) {
  const irrf = base.tipo === "IRRF";
  const d = base.dados || { faixas: [] };
  const [faixas, setFaixas] = useState<any[]>(d.faixas.map((f: any) => ({ ate: f.ate ?? "", aliquota: f.aliquota, deduzir: f.deduzir ?? "0" })));
  const [f, setF] = useState<any>({
    valid_from: "", source: "", teto: d.teto || "", salario_minimo: d.salario_minimo || "", aliquota_contribuinte_individual: d.aliquota_contribuinte_individual || "11",
    deducao_dependente: d.deducao_dependente || "", desconto_simplificado: d.desconto_simplificado || "0", com_reducao: !!d.reducao,
    ...Object.fromEntries(["limite_isencao", "reducao_maxima", "limite_final", "constante", "fator"].map((k) => [k, d.reducao?.[k] || ""])),
  });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const upd = (i: number, k: string, v: string) => setFaixas(faixas.map((x, n) => (n === i ? { ...x, [k]: v } : x)));

  async function save() {
    setErr(null); setBusy(true);
    const data: any = irrf
      ? { faixas: faixas.map((x, i) => ({ ate: i === faixas.length - 1 ? null : x.ate, aliquota: x.aliquota, deduzir: x.deduzir || "0" })),
          deducao_dependente: f.deducao_dependente, desconto_simplificado: f.desconto_simplificado,
          reducao: f.com_reducao ? Object.fromEntries(["limite_isencao", "reducao_maxima", "limite_final", "constante", "fator"].map((k) => [k, f[k]])) : null }
      : { faixas: faixas.map((x) => ({ ate: x.ate, aliquota: x.aliquota })), teto: f.teto, salario_minimo: f.salario_minimo,
          aliquota_contribuinte_individual: f.aliquota_contribuinte_individual };
    try {
      await api(`/tax-tables`, { body: { kind: base.tipo, valid_from: f.valid_from ? `${f.valid_from}-01` : "", source: f.source, data } });
      onDone();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title={`Nova tabela de ${base.tipo}`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p className="text-slate-600">Preenchida a partir da tabela vigente. Altere os valores conforme o novo ato oficial.</p>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Início da vigência"><Input type="month" value={f.valid_from} onChange={set("valid_from")} /></Field>
          <Field label="Fonte legal (ato oficial)" className="sm:col-span-2"><Input value={f.source} onChange={set("source")} placeholder="Ex.: Portaria Interministerial MPS/MF nº ..." /></Field>
        </div>
        <div>
          <div className="mb-1 font-medium text-navy-900">Faixas</div>
          {faixas.map((x, i) => (
            <div key={i} className="mb-2 grid items-center gap-2 sm:grid-cols-[1fr_1fr_1fr_auto]">
              {irrf && i === faixas.length - 1 ? <Input disabled value="Acima da faixa anterior" /> : <Input aria-label={`Até (faixa ${i + 1})`} placeholder="Até (R$)" value={x.ate} onChange={(e) => upd(i, "ate", e.target.value)} />}
              <Input aria-label={`Alíquota (faixa ${i + 1})`} placeholder="Alíquota (%)" value={x.aliquota} onChange={(e) => upd(i, "aliquota", e.target.value)} />
              {irrf ? <Input aria-label={`Parcela a deduzir (faixa ${i + 1})`} placeholder="Parcela a deduzir" value={x.deduzir} onChange={(e) => upd(i, "deduzir", e.target.value)} /> : <span />}
              <button className="text-xs text-neg hover:underline disabled:opacity-40" disabled={faixas.length <= 1} onClick={() => setFaixas(faixas.filter((_, n) => n !== i))}>Remover</button>
            </div>
          ))}
          <Button variant="ghost" onClick={() => setFaixas(irrf ? [...faixas.slice(0, -1), { ate: "", aliquota: "", deduzir: "0" }, ...faixas.slice(-1)] : [...faixas, { ate: "", aliquota: "" }])}>
            <Plus size={14} /> Adicionar faixa</Button>
        </div>
        {irrf ? (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Dedução por dependente (R$)"><Input value={f.deducao_dependente} onChange={set("deducao_dependente")} /></Field>
            <Field label="Desconto simplificado mensal (R$)"><Input value={f.desconto_simplificado} onChange={set("desconto_simplificado")} /></Field>
            <label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" checked={f.com_reducao} onChange={(e) => setF({ ...f, com_reducao: e.target.checked })} /> Redução mensal (Lei 15.270/2025)</label>
            {f.com_reducao && <>
              <Field label="Rendimento com redução total até (R$)"><Input value={f.limite_isencao} onChange={set("limite_isencao")} /></Field>
              <Field label="Redução máxima (R$)"><Input value={f.reducao_maxima} onChange={set("reducao_maxima")} /></Field>
              <Field label="Redução parcial até (R$)"><Input value={f.limite_final} onChange={set("limite_final")} /></Field>
              <Field label="Constante da fórmula (R$)"><Input value={f.constante} onChange={set("constante")} /></Field>
              <Field label="Fator da fórmula"><Input value={f.fator} onChange={set("fator")} /></Field>
            </>}
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Teto (R$)"><Input value={f.teto} onChange={set("teto")} /></Field>
            <Field label="Salário mínimo (R$)"><Input value={f.salario_minimo} onChange={set("salario_minimo")} /></Field>
            <Field label="Alíquota do contribuinte individual (%)"><Input value={f.aliquota_contribuinte_individual} onChange={set("aliquota_contribuinte_individual")} /></Field>
          </div>
        )}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Cadastrar tabela</Button></div>
      </div>
    </Modal>
  );
}
