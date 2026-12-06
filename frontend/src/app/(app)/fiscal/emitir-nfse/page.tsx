"use client";
import { FilePlus2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { cnpj, date, dateTime } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="fiscal.ver">{(cid) => <Emitir cid={cid} />}</CompanyPage>;
}

const SIT: Record<string, [string, "gray" | "green" | "red" | "amber" | "blue"]> = {
  AUTORIZADA: ["Autorizada", "green"], REJEITADA: ["Rejeitada", "red"], ERRO: ["Sem resposta da SEFIN", "amber"], CANCELADA: ["Cancelada", "gray"],
};

function docFmt(v: string | null) {
  if (!v) return "";
  return v.length === 14 ? cnpj(v) : `${v.slice(0, 3)}.***.***-${v.slice(-2)}`;
}

function Emitir({ cid }: { cid: number }) {
  const { can } = useApp();
  const cfg = useData<any>(() => api(`/companies/${cid}/nfse/emit-config`), [cid]);
  const list = useData<any>(() => api(`/companies/${cid}/nfse/emissions`), [cid]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [newOpen, setNewOpen] = useState(false);
  const [cfgOpen, setCfgOpen] = useState(false);
  const [cancel, setCancel] = useState<any | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const c = cfg.data;
  const emitir = can("fiscal.emitir");

  async function check(e: any) {
    setErr(null); setMsg(null); setBusy(e.id);
    try {
      const r = await api(`/companies/${cid}/nfse/emissions/${e.id}/check`, { method: "POST" });
      setMsg(r.situacao === "AUTORIZADA" ? `NFS-e autorizada (chave ${r.chave}).` : r.mensagens[0] || "Consulta feita.");
      list.refresh();
    } catch (x: any) { setErr(x.message); } finally { setBusy(null); }
  }

  return (
    <div>
      <PageHeader title="Emitir NFS-e" subtitle="Emissão pelo Sistema Nacional da NFS-e (SEFIN Nacional), com a DPS assinada pelo certificado A1 da empresa."
        actions={emitir && c && <Button disabled={c.pendencias.length > 0} onClick={() => setNewOpen(true)}><FilePlus2 size={16} /> Nova NFS-e</Button>} />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      {err && <div className="mb-3"><Alert>{err}</Alert></div>}
      {cfg.error && <Alert>{cfg.error}</Alert>}
      {!c ? <Loading /> : (
        <div className="mb-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Badge tone={c.ambiente === 1 ? "red" : "blue"}>Ambiente: {c.ambiente_nome}</Badge>
            {c.certificado ? <Badge tone={c.certificado.alerta}>Certificado: {c.certificado.nome}</Badge> : <Badge tone="amber">Sem certificado</Badge>}
            <span className="text-slate-600">Série {c.serie} · próximo número {c.proximo_numero}</span>
            {emitir && <Button variant="secondary" onClick={() => setCfgOpen(true)}>Configurar emissão</Button>}
          </div>
          {c.pendencias.length > 0 && <Alert tone="amber">Antes de emitir: <ul className="ml-4 list-disc">{c.pendencias.map((p: string) => <li key={p}>{p}</li>)}</ul></Alert>}
          <p className="text-xs text-slate-500">Requisitos: o município da empresa precisa ter aderido ao emissor nacional (convênio com a NFS-e Nacional) e a empresa precisa
            estar habilitada nele. Comece pela produção restrita, que é o ambiente oficial de testes, sem validade jurídica. As notas autorizadas entram em{" "}
            <Link className="underline" href="/fiscal/nfse">NFS-e (Ambiente Nacional)</Link> e no faturamento do Fator R.</p>
        </div>
      )}
      <Card title="Notas emitidas pelo sistema">
        {list.error && <Alert>{list.error}</Alert>}
        {!list.data ? <Loading /> : !list.data.emissoes.length ? <Empty>Nenhuma NFS-e emitida pelo sistema.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Série/nº DPS</th><th className={th}>Competência</th><th className={th}>Tomador</th><th className={th + " text-right"}>Valor</th>
              <th className={th}>Situação</th><th className={th}>Emitida em</th><th className={th}></th></tr></thead>
            <tbody>{list.data.emissoes.map((e: any) => (
              <tr key={e.id}>
                <td className={td + " whitespace-nowrap"}>{e.serie}/{e.numero}{e.ambiente === 2 && <div className="text-xs text-slate-500">produção restrita</div>}</td>
                <td className={td}>{date(e.competencia)}</td>
                <td className={td}>{e.tomador || "Não identificado"}<div className="text-xs text-slate-500">{docFmt(e.tomador_documento)}</div></td>
                <td className={td + " text-right"}><Money value={e.valor} /></td>
                <td className={td}><Badge tone={SIT[e.situacao][1]}>{SIT[e.situacao][0]}</Badge>
                  {e.mensagens.length > 0 && <div className="mt-1 max-w-md text-xs text-slate-600">{e.mensagens.slice(0, 3).map((m: string, i: number) => <div key={i}>{m}</div>)}</div>}
                  {e.chave && <div className="text-xs text-slate-500">Chave {e.chave}</div>}</td>
                <td className={td + " whitespace-nowrap"}>{dateTime(e.criado_em)}</td>
                <td className={td + " whitespace-nowrap text-right"}>
                  <a className="text-navy-700 hover:underline" href={`/api/companies/${cid}/nfse/emissions/${e.id}/xml`}>DPS</a>
                  {emitir && e.situacao === "ERRO" && <Button className="ml-2" variant="secondary" loading={busy === e.id} onClick={() => check(e)}>Consultar / reenviar</Button>}
                  {emitir && e.situacao === "AUTORIZADA" && <button className="ml-3 text-red-700 hover:underline" onClick={() => setCancel(e)}>Cancelar</button>}
                </td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {newOpen && c && <NewNfse cid={cid} cfg={c} onClose={() => setNewOpen(false)}
        onDone={(r) => { setNewOpen(false); list.refresh(); cfg.refresh();
          if (r.situacao === "AUTORIZADA") { setErr(null); setMsg(`NFS-e autorizada: DPS ${r.serie}/${r.numero}, chave ${r.chave}.`); }
          else { setMsg(null); setErr(`DPS ${r.serie}/${r.numero}: ${SIT[r.situacao][0]}. ${r.mensagens.join(" ")}`); } }} />}
      {cfgOpen && c && <ConfigModal cid={cid} c={c} onClose={() => setCfgOpen(false)} onSaved={(d) => { cfg.setData(d); setCfgOpen(false); setMsg("Configuração da emissão salva."); }} />}
      {cancel && c && <CancelModal cid={cid} e={cancel} motivos={c.opcoes.motivos_cancelamento} onClose={() => setCancel(null)}
        onDone={() => { setCancel(null); list.refresh(); setMsg("Cancelamento registrado pela SEFIN Nacional."); }} />}
    </div>
  );
}

function NewNfse({ cid, cfg, onClose, onDone }: { cid: number; cfg: any; onClose: () => void; onDone: (r: any) => void }) {
  const today = new Date().toISOString().slice(0, 10);
  const [f, setF] = useState<any>({ competencia: today, valor: "", descricao: cfg.descricao || "", c_trib_nac: cfg.c_trib_nac || "", aliquota: cfg.aliquota ?? "",
    iss_retido: false, tom: true, documento: "", nome: "", email: "", endereco: false, logradouro: "", numero: "", complemento: "", bairro: "", cep: "", cod_municipio: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });

  async function send() {
    const amb = cfg.ambiente === 1 ? "PRODUÇÃO (nota com validade jurídica)" : "produção restrita (testes, sem validade jurídica)";
    if (!window.confirm(`Assinar e transmitir a DPS à SEFIN Nacional no ambiente de ${amb}?`)) return;
    setErr(null); setBusy(true);
    try {
      const body: any = { competencia: f.competencia, valor: String(f.valor).replace(",", "."), descricao: f.descricao, c_trib_nac: f.c_trib_nac || null,
        aliquota: f.aliquota === "" ? null : String(f.aliquota).replace(",", "."), iss_retido: f.iss_retido };
      if (f.tom) {
        body.tomador = { documento: f.documento, nome: f.nome, email: f.email || null,
          endereco: f.endereco ? { logradouro: f.logradouro, numero: f.numero || null, complemento: f.complemento || null, bairro: f.bairro || null, cep: f.cep, cod_municipio: f.cod_municipio } : null };
      }
      onDone(await api(`/companies/${cid}/nfse/emissions`, { body }));
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title="Nova NFS-e">
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="Competência"><Input type="date" value={f.competencia} onChange={set("competencia")} /></Field>
          <Field label="Valor do serviço (R$)"><Input inputMode="decimal" value={f.valor} onChange={set("valor")} /></Field>
          <Field label="Código de tributação nacional" hint="6 dígitos (item, subitem e desdobro da LC 116)"><Input value={f.c_trib_nac} maxLength={6} onChange={set("c_trib_nac")} /></Field>
          <Field label="Alíquota do ISS (%)" hint="Em branco: a do município"><Input inputMode="decimal" value={f.aliquota} onChange={set("aliquota")} /></Field>
          <Field label="Descrição do serviço" className="sm:col-span-4"><Textarea rows={3} value={f.descricao} onChange={set("descricao")} /></Field>
          <label className="flex items-center gap-2"><input type="checkbox" checked={f.iss_retido} onChange={(e) => setF({ ...f, iss_retido: e.target.checked })} /> ISS retido pelo tomador</label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={f.tom} onChange={(e) => setF({ ...f, tom: e.target.checked })} /> Identificar o tomador</label>
        </div>
        {f.tom && (
          <div className="grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-4">
            <Field label="CPF ou CNPJ do tomador"><Input value={f.documento} onChange={set("documento")} /></Field>
            <Field label="Nome / razão social" className="sm:col-span-2"><Input value={f.nome} onChange={set("nome")} /></Field>
            <Field label="E-mail"><Input value={f.email} onChange={set("email")} /></Field>
            <label className="flex items-center gap-2 sm:col-span-4"><input type="checkbox" checked={f.endereco} onChange={(e) => setF({ ...f, endereco: e.target.checked })} /> Informar endereço do tomador</label>
            {f.endereco && <>
              <Field label="Logradouro" className="sm:col-span-2"><Input value={f.logradouro} onChange={set("logradouro")} /></Field>
              <Field label="Número"><Input value={f.numero} onChange={set("numero")} /></Field>
              <Field label="Complemento"><Input value={f.complemento} onChange={set("complemento")} /></Field>
              <Field label="Bairro"><Input value={f.bairro} onChange={set("bairro")} /></Field>
              <Field label="CEP"><Input value={f.cep} onChange={set("cep")} /></Field>
              <Field label="Município (código IBGE)"><Input value={f.cod_municipio} maxLength={7} onChange={set("cod_municipio")} /></Field>
            </>}
          </div>
        )}
        <p className="text-xs text-slate-500">A DPS é validada no leiaute nacional antes de usar o número. A SEFIN calcula o ISS conforme a parametrização do município e devolve a NFS-e,
          que fica guardada no sistema.</p>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Fechar</Button><Button loading={busy} onClick={send}>Assinar e emitir</Button></div>
      </div>
    </Modal>
  );
}

function ConfigModal({ cid, c, onClose, onSaved }: { cid: number; c: any; onClose: () => void; onSaved: (d: any) => void }) {
  const certs = useData<any>(() => api(`/companies/${cid}/nfse/certificates`), [cid]);
  const [f, setF] = useState<any>({ environment: c.ambiente, certificate_id: c.certificado_id ?? "", serie: c.serie, proximo_numero: c.proximo_numero,
    op_simp_nac: c.op_simp_nac || "1", reg_ap_trib_sn: c.reg_ap_trib_sn || "1", reg_esp_trib: c.reg_esp_trib || "0", c_trib_nac: c.c_trib_nac || "",
    c_trib_mun: c.c_trib_mun || "", c_nbs: c.c_nbs || "", descricao: c.descricao || "", aliquota: c.aliquota ?? "", p_tot_trib_sn: c.p_tot_trib_sn ?? "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const o = c.opcoes;
  const [xml, setXml] = useState<File | null>(null);
  const [lido, setLido] = useState<any>(null);
  const [lendo, setLendo] = useState(false);

  async function fromXml(useFile: boolean) {
    if (useFile && !xml) { setErr("Escolha o arquivo XML de uma NFS-e emitida pela empresa."); return; }
    setErr(null); setLendo(true);
    try {
      let r: any;
      if (useFile) { const form = new FormData(); form.append("file", xml as File); r = await api(`/companies/${cid}/nfse/emit-config/from-xml`, { form }); }
      else r = await api(`/companies/${cid}/nfse/emit-config/from-xml`, { method: "POST" });
      const keep = (v: any, old: any) => (v === null || v === undefined || v === "" ? old : v);
      setF((p: any) => ({ ...p, op_simp_nac: keep(r.op_simp_nac, p.op_simp_nac), reg_ap_trib_sn: keep(r.reg_ap_trib_sn, p.reg_ap_trib_sn),
        reg_esp_trib: keep(r.reg_esp_trib, p.reg_esp_trib), c_trib_nac: keep(r.c_trib_nac, p.c_trib_nac), c_trib_mun: keep(r.c_trib_mun, p.c_trib_mun),
        c_nbs: keep(r.c_nbs, p.c_nbs), descricao: keep(r.descricao, p.descricao), aliquota: keep(r.aliquota, p.aliquota),
        p_tot_trib_sn: keep(r.p_tot_trib_sn, p.p_tot_trib_sn), serie: keep(r.serie, p.serie),
        proximo_numero: r.proximo_numero && Number(r.proximo_numero) > Number(p.proximo_numero) ? r.proximo_numero : p.proximo_numero }));
      setLido(r);
    } catch (e: any) { setErr(e.message); } finally { setLendo(false); }
  }

  async function save() {
    let confirm_production = false;
    if (Number(f.environment) === 1 && c.ambiente !== 1) {
      if (!window.confirm("Em produção as notas têm validade jurídica e geram ISS. Use-a depois de testar na produção restrita. Confirmar?")) return;
      confirm_production = true;
    }
    setErr(null); setBusy(true);
    const n = (v: any) => (v === "" || v === null ? null : String(v).replace(",", "."));
    try {
      onSaved(await api(`/companies/${cid}/nfse/emit-config`, { method: "PUT", body: {
        environment: Number(f.environment), certificate_id: f.certificate_id ? Number(f.certificate_id) : null, serie: String(f.serie),
        proximo_numero: Number(f.proximo_numero), op_simp_nac: f.op_simp_nac, reg_ap_trib_sn: f.op_simp_nac === "3" ? f.reg_ap_trib_sn : null,
        reg_esp_trib: f.reg_esp_trib, c_trib_nac: f.c_trib_nac, c_trib_mun: f.c_trib_mun || null, c_nbs: f.c_nbs || null, descricao: f.descricao || null,
        aliquota: n(f.aliquota), p_tot_trib_sn: f.op_simp_nac === "3" ? n(f.p_tot_trib_sn) : null, confirm_production } }));
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title="Configuração da emissão de NFS-e">
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <div className="rounded border border-slate-200 bg-slate-50 p-3">
          <p className="mb-2 font-medium">Preencher a partir de uma nota já emitida</p>
          <p className="mb-2 text-xs text-slate-600">Envie o XML de uma NFS-e que a empresa emitiu (baixado do Emissor Nacional ou do portal) ou use a última nota emitida já
            importada. O sistema copia a situação no Simples, o regime, os códigos do serviço, a alíquota, a descrição, a série e o número seguinte; confira e salve.</p>
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-56 flex-1"><Input type="file" accept=".xml" onChange={(e) => setXml(e.target.files?.[0] || null)} /></div>
            <Button variant="secondary" loading={lendo} onClick={() => fromXml(true)}>Ler XML</Button>
            <Button variant="secondary" loading={lendo} onClick={() => fromXml(false)}>Usar a última nota importada</Button>
          </div>
          {lido && <div className="mt-2 text-xs text-slate-600">
            Lida a NFS-e {lido.numero_nfse || ""}{lido.emissao ? ` de ${dateTime(lido.emissao)}` : ""}: série {lido.serie || "-"}, DPS nº {lido.ultimo_numero ?? "-"}
            {lido.proximo_numero ? `; próximo número sugerido ${lido.proximo_numero}` : ""}. {lido.ambiente === 2 ? "Atenção: a nota é da produção restrita." : ""}
            {(lido.avisos || []).map((a: string) => <div key={a} className="text-amber-700">{a}</div>)}
          </div>}
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Ambiente"><Select value={f.environment} onChange={set("environment")}><option value={2}>Produção restrita (testes)</option><option value={1}>Produção</option></Select></Field>
          <Field label="Certificado (e-CNPJ da empresa)" hint="Em branco: o da busca de NFS-e ou o do eSocial">
            <Select value={f.certificate_id} onChange={set("certificate_id")}>
              <option value="">Usar o já escolhido para a empresa</option>
              {(certs.data?.certificados || []).map((x: any) => <option key={x.id} value={x.id}>{x.nome} · {x.titular} · até {date(x.valido_ate)}</option>)}
            </Select>
          </Field>
          <Field label="Série da DPS"><Input value={f.serie} maxLength={5} onChange={set("serie")} /></Field>
          <Field label="Próximo número da DPS" hint="Se a empresa já emitiu DPS por API nesta série, continue a numeração"><Input inputMode="numeric" value={f.proximo_numero} onChange={set("proximo_numero")} /></Field>
          <Field label="Situação no Simples Nacional"><Select value={f.op_simp_nac} onChange={set("op_simp_nac")}>{Object.entries(o.op_simp_nac).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</Select></Field>
          {f.op_simp_nac === "3" && <Field label="Regime de apuração (ME/EPP)"><Select value={f.reg_ap_trib_sn} onChange={set("reg_ap_trib_sn")}>{Object.entries(o.reg_ap_trib_sn).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</Select></Field>}
          <Field label="Regime especial de tributação"><Select value={f.reg_esp_trib} onChange={set("reg_esp_trib")}>{Object.entries(o.reg_esp_trib).map(([k, v]: any) => <option key={k} value={k}>{k} · {v}</option>)}</Select></Field>
          <Field label="Código de tributação nacional padrão" hint="6 dígitos"><Input value={f.c_trib_nac} maxLength={6} onChange={set("c_trib_nac")} /></Field>
          <Field label="Código de tributação municipal (opcional)" hint="3 dígitos, se o município usar"><Input value={f.c_trib_mun} maxLength={3} onChange={set("c_trib_mun")} /></Field>
          <Field label="Código NBS (opcional)" hint="9 dígitos"><Input value={f.c_nbs} maxLength={9} onChange={set("c_nbs")} /></Field>
          <Field label="Alíquota do ISS padrão (%)" hint="Em branco: a parametrizada pelo município"><Input inputMode="decimal" value={f.aliquota} onChange={set("aliquota")} /></Field>
          {f.op_simp_nac === "3" && <Field label="Percentual aproximado dos tributos do Simples (%)" hint="Opcional; em branco a nota não informa estimativa de tributos"><Input inputMode="decimal" value={f.p_tot_trib_sn} onChange={set("p_tot_trib_sn")} /></Field>}
          <Field label="Descrição padrão do serviço" className="sm:col-span-2"><Textarea rows={2} value={f.descricao} onChange={set("descricao")} /></Field>
        </div>
        <p className="text-xs text-slate-500">Município de emissão (IBGE {c.municipio || "não cadastrado"}) e inscrição municipal ({c.inscricao_municipal || "não cadastrada"}) vêm do cadastro da empresa.</p>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Salvar</Button></div>
      </div>
    </Modal>
  );
}

function CancelModal({ cid, e, motivos, onClose, onDone }: { cid: number; e: any; motivos: Record<string, string>; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ motivo: "1", justificativa: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function send() {
    if (!window.confirm("Enviar o pedido de cancelamento desta NFS-e à SEFIN Nacional?")) return;
    setErr(null); setBusy(true);
    try { await api(`/companies/${cid}/nfse/emissions/${e.id}/cancel`, { body: f }); onDone(); }
    catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`Cancelar NFS-e (DPS ${e.serie}/${e.numero})`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <Field label="Motivo"><Select value={f.motivo} onChange={(x) => setF({ ...f, motivo: x.target.value })}>{Object.entries(motivos).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        <Field label="Justificativa" hint="Mínimo de 15 caracteres"><Textarea rows={3} value={f.justificativa} onChange={(x) => setF({ ...f, justificativa: x.target.value })} /></Field>
        <p className="text-xs text-slate-500">O município pode limitar o prazo do cancelamento; fora do prazo, a SEFIN recusa e a nota continua autorizada.</p>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Voltar</Button><Button loading={busy} disabled={f.justificativa.trim().length < 15} onClick={send}>Pedir cancelamento</Button></div>
      </div>
    </Modal>
  );
}
