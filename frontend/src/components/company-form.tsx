"use client";
import { useState } from "react";
import { Alert, Button, Card, Field, Input, Select } from "@/components/ui";
import { api } from "@/lib/api";

export const REGIMES: Record<string, string> = {
  MEI: "MEI", SIMPLES_NACIONAL: "Simples Nacional", LUCRO_PRESUMIDO: "Lucro Presumido", LUCRO_REAL: "Lucro Real",
  LUCRO_ARBITRADO: "Lucro Arbitrado", IMUNE_ISENTA: "Imune / Isenta",
};
const UFS = "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO".split(" ");

const EMPTY = {
  razao_social: "", nome_fantasia: "", cnpj: "", inscricao_estadual: "", inscricao_municipal: "", cnae_principal: "", cnaes_secundarios: "",
  logradouro: "", numero: "", complemento: "", bairro: "", municipio: "", codigo_municipio_ibge: "", uf: "", cep: "",
  regime_tributario: "SIMPLES_NACIONAL", natureza_juridica: "", data_abertura: "", responsavel_nome: "", responsavel_cpf: "",
  contador_nome: "", contador_crc: "", contador_cpf: "", auto_post_high_confidence: true, instalar_plano_padrao: true,
};

export function CompanyForm({ initial, id, onSaved, readOnly }: { initial?: any; id?: number; onSaved: (c: any) => void; readOnly?: boolean }) {
  const [f, setF] = useState<any>(() => {
    if (!initial) return EMPTY;
    const o: any = { ...EMPTY };
    Object.keys(EMPTY).forEach((k) => { if (initial[k] !== undefined && initial[k] !== null) o[k] = initial[k]; });
    o.cnaes_secundarios = (initial.cnaes_secundarios || []).join(", ");
    // CPFs chegam mascarados; em branco = manter o valor atual
    o.responsavel_cpf = ""; o.contador_cpf = "";
    return o;
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    const body: any = { ...f };
    body.cnaes_secundarios = f.cnaes_secundarios.split(/[,;\s]+/).filter(Boolean);
    Object.keys(body).forEach((k) => { if (body[k] === "") body[k] = null; });
    if (id) delete body.instalar_plano_padrao;
    try {
      const c = await api(id ? `/companies/${id}` : "/companies", { method: id ? "PUT" : "POST", body });
      onSaved(c);
    } catch (err: any) { setError(err.message); window.scrollTo({ top: 0, behavior: "smooth" }); } finally { setBusy(false); }
  }

  const I = (k: string, label: string, props: any = {}) => (
    <Field label={label} className={props.span}><Input value={f[k] ?? ""} onChange={set(k)} disabled={readOnly} {...props} /></Field>
  );

  return (
    <form onSubmit={submit} className="space-y-4">
      {error && <Alert>{error}</Alert>}
      <Card title="Identificação">
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {I("razao_social", "Razão social", { required: true, span: "lg:col-span-2" })}
          {I("nome_fantasia", "Nome fantasia")}
          {I("cnpj", "CNPJ", { required: true, placeholder: "00.000.000/0000-00" })}
          {I("inscricao_estadual", "Inscrição estadual")}
          {I("inscricao_municipal", "Inscrição municipal")}
          {I("cnae_principal", "CNAE principal", { placeholder: "0000-0/00" })}
          {I("cnaes_secundarios", "CNAEs secundários", { placeholder: "separados por vírgula", span: "lg:col-span-2" })}
          <Field label="Regime tributário">
            <Select value={f.regime_tributario} onChange={set("regime_tributario")} disabled={readOnly}>
              {Object.entries(REGIMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </Select>
          </Field>
          {I("natureza_juridica", "Natureza jurídica", { placeholder: "206-2" })}
          {I("data_abertura", "Data de abertura", { type: "date" })}
        </div>
      </Card>
      <Card title="Endereço">
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
          {I("cep", "CEP")}
          {I("logradouro", "Logradouro", { span: "lg:col-span-2" })}
          {I("numero", "Número")}
          {I("complemento", "Complemento")}
          {I("bairro", "Bairro")}
          {I("municipio", "Município")}
          <Field label="UF"><Select value={f.uf || ""} onChange={set("uf")} disabled={readOnly}><option value="">—</option>{UFS.map((u) => <option key={u}>{u}</option>)}</Select></Field>
          {I("codigo_municipio_ibge", "Código IBGE do município")}
        </div>
      </Card>
      <Card title="Responsáveis">
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {I("responsavel_nome", "Responsável legal")}
          {I("responsavel_cpf", "CPF do responsável", { placeholder: initial?.responsavel_cpf ? `${initial.responsavel_cpf} (em branco mantém)` : "" })}
          <div className="hidden lg:block" />
          {I("contador_nome", "Contador responsável")}
          {I("contador_crc", "CRC do contador")}
          {I("contador_cpf", "CPF do contador", { placeholder: initial?.contador_cpf ? `${initial.contador_cpf} (em branco mantém)` : "" })}
        </div>
        <p className="mt-2 text-xs text-slate-500">CPFs são armazenados criptografados e exibidos mascarados. Dados bancários ficam em Bancos; o certificado digital será vinculado na central de certificados.</p>
      </Card>
      <Card title="Automação">
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={!!f.auto_post_high_confidence} onChange={set("auto_post_high_confidence")} disabled={readOnly} />
          <span>Contabilizar automaticamente movimentações bancárias de <b>alta confiança</b> (somente as que casam com regras aprovadas e marcadas como automáticas).</span>
        </label>
        {!id && (
          <label className="mt-2 flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1" checked={!!f.instalar_plano_padrao} onChange={set("instalar_plano_padrao")} />
            <span>Criar o plano de contas padrão (editável depois).</span>
          </label>
        )}
      </Card>
      {!readOnly && <div className="flex justify-end"><Button type="submit" loading={busy}>{id ? "Salvar alterações" : "Cadastrar empresa"}</Button></div>}
    </form>
  );
}
