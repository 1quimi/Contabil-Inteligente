"use client";
import { useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Button, Card, Field, Input, Loading, PageHeader } from "@/components/ui";
import { api } from "@/lib/api";
import { amount } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="folha.ver">{(cid) => <Settings cid={cid} />}</CompanyPage>;
}

const FIELDS: [string, string, string, string][] = [
  ["employer_inss_pct", "inss_patronal", "INSS patronal (%)", "Em regra 20%. Empresas do Simples (exceto anexo IV) e MEI: 0%."],
  ["rat_pct", "rat", "RAT/GILRAT (%)", "1%, 2% ou 3%, conforme o CNAE preponderante."],
  ["fap", "fap", "FAP (multiplicador)", "Entre 0,5 e 2,0, divulgado anualmente pela Previdência."],
  ["third_parties_pct", "terceiros", "Terceiros / outras entidades (%)", "Salário-educação, Sistema S e Incra conforme o FPAS (ex.: 5,8%)."],
  ["fgts_pct", "fgts", "FGTS (%)", "8% (aprendiz: 2%, aplicado automaticamente)."],
];

function Settings({ cid }: { cid: number }) {
  const { can } = useApp();
  const d = useData<any>(() => api(`/companies/${cid}/payroll-settings`), [cid]);
  const [f, setF] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const edit = can("folha.tabelas");

  useEffect(() => { if (d.data) setF(Object.fromEntries(FIELDS.map(([k, o]) => [k, d.data[o]]))); }, [d.data]);

  async function save() {
    setErr(null); setOk(null); setBusy(true);
    try {
      const body = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, String(v).replace(",", ".")]));
      d.setData(await api(`/companies/${cid}/payroll-settings`, { method: "PUT", body }));
      setOk("Configuração salva.");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <div>
      <PageHeader title="Configuração da folha" subtitle="Encargos patronais desta empresa, usados no cálculo e na contabilização." />
      {d.error && <Alert>{d.error}</Alert>}
      {!f ? <Loading /> : (
        <Card className="max-w-3xl">
          <div className="space-y-3">
            {!d.data.configurado && <Alert tone="amber">Valores sugeridos pelo regime tributário, ainda não conferidos. Confira com o enquadramento da empresa e salve.</Alert>}
            {err && <Alert>{err}</Alert>}
            {ok && <Alert tone="green">{ok}</Alert>}
            <div className="grid gap-3 sm:grid-cols-2">
              {FIELDS.map(([k, , label, hint]) => <Field key={k} label={label} hint={hint}>
                <Input inputMode="decimal" disabled={!edit} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>)}
            </div>
            <p className="text-sm text-slate-600">Alíquota patronal total sobre a folha de empregados: <b>{amount(d.data.aliquota_total_patronal)}%</b>.
              Sobre o pró-labore de sócios incide só o INSS patronal.</p>
            {edit && <div className="flex justify-end"><Button loading={busy} onClick={save}>Salvar</Button></div>}
          </div>
        </Card>
      )}
    </div>
  );
}
