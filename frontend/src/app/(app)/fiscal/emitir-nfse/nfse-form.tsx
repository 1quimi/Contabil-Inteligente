"use client";
import { Eye, Mail, Search, Send } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Alert, Badge, Button, Card, Field, Input, Modal, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { cnpj, date, money } from "@/lib/format";

/** Tela completa de emissão de NFS-e, nos blocos do formulário das prefeituras (leiaute nacional DPS v1.01). */

const s = (v: any) => (v === null || v === undefined ? "" : String(v));
function dec(v: any): string | null {
  const t = String(v ?? "").trim();
  if (!t) return null;
  return t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t;
}
const n = (v: string) => Number(dec(v) ?? 0) || 0;
const r2 = (x: number) => Math.round(x * 100) / 100;
const fix = (x: number) => r2(x).toFixed(2);

function blank(cfg: any) {
  const sn = cfg.op_simp_nac === "3" && cfg.p_tot_trib_sn;
  return {
    competencia: new Date().toISOString().slice(0, 10), valor: "", descricao: cfg.descricao || "", inf: "",
    c_trib_nac: cfg.c_trib_nac || "", c_trib_mun: cfg.c_trib_mun || "", c_nbs: cfg.c_nbs || "", local_prestacao: cfg.municipio || "",
    desc_inc: "", desc_cond: "", trib_issqn: "1", tp_imunidade: "", tp_ret_issqn: "1", aliquota: s(cfg.aliquota),
    tom: true, documento: "", nome: "", im: "", email: "", telefone: "", end: true, cep: "", logradouro: "", numero: "", complemento: "",
    bairro: "", cod_municipio: "", municipio: "",
    cst: "", base: "", aliq_pis: "", aliq_cofins: "", v_pis: "", v_cofins: "", tp_ret_pc: "0", ret_irrf: "", ret_csll: "", ret_cp: "",
    tt_tipo: sn ? "SIMPLES" : "NAO", tt_fed: "", tt_est: "", tt_mun: "", tt_sn: s(cfg.p_tot_trib_sn),
    ibs: false, c_ind_op: "", ind_dest: "0", ind_final: "", ibs_cst: "", c_class_trib: "",
  };
}

const docMask = (v: string) => (v.length === 14 ? cnpj(v) : v.length === 11 ? `${v.slice(0, 3)}.${v.slice(3, 6)}.${v.slice(6, 9)}-${v.slice(9)}` : v);
const br = (v: any) => (v === null || v === undefined || v === "" ? "" : String(v).replace(".", ","));

/** Dados de uma nota anterior (ou do tomador) devolvidos pela API -> campos da tela. Competência e valor não são copiados. */
function fromNote(f: any, d: any) {
  const t = d.tomador;
  const e = t?.endereco;
  const pc = d.pis_cofins;
  const tt = d.tributos_aproximados || {};
  const ib = d.ibscbs;
  return {
    ...f, descricao: d.descricao || f.descricao, inf: d.informacoes_complementares || "", c_trib_nac: d.c_trib_nac || f.c_trib_nac,
    c_trib_mun: d.c_trib_mun || "", c_nbs: d.c_nbs || "", local_prestacao: d.local_prestacao || f.local_prestacao,
    trib_issqn: d.trib_issqn === "3" ? "1" : d.trib_issqn || "1", tp_imunidade: d.tp_imunidade || "", tp_ret_issqn: d.tp_ret_issqn || "1",
    aliquota: br(d.aliquota) || f.aliquota,
    ...(t ? tomadorFields(t) : { tom: false }),
    cst: pc?.cst || "", base: "", aliq_pis: br(pc?.aliq_pis), aliq_cofins: br(pc?.aliq_cofins), v_pis: "", v_cofins: "", tp_ret_pc: pc?.tp_ret || "0",
    ret_irrf: "", ret_csll: "", ret_cp: "",
    tt_tipo: tt.tipo || f.tt_tipo, tt_fed: br(tt.fed), tt_est: br(tt.est), tt_mun: br(tt.mun), tt_sn: br(tt.sn) || f.tt_sn,
    ibs: !!ib?.c_ind_op, c_ind_op: ib?.c_ind_op || "", ind_dest: ib?.ind_dest || "0", ind_final: ib?.ind_final || "", ibs_cst: ib?.cst || "",
    c_class_trib: ib?.c_class_trib || "",
  };
  function tomadorFields(t: any) {
    return { tom: true, documento: t.documento || "", nome: t.nome || "", im: t.inscricao_municipal || "", email: t.email || "", telefone: t.telefone || "",
      end: !!e, cep: e?.cep || "", logradouro: e?.logradouro || "", numero: e?.numero || "", complemento: e?.complemento || "", bairro: e?.bairro || "",
      cod_municipio: e?.cod_municipio || "", municipio: "" };
  }
}

/** Mesma conta do servidor (services/nfse_emissao.totals). */
function totals(f: any) {
  const valor = n(f.valor);
  const descontos = n(f.desc_inc) + n(f.desc_cond);
  let fed = n(f.ret_irrf) + n(f.ret_csll) + n(f.ret_cp);
  if (f.cst && ["1", "3", "4", "5", "9"].includes(f.tp_ret_pc)) fed += n(f.v_pis);
  if (f.cst && ["1", "3", "4", "6", "7"].includes(f.tp_ret_pc)) fed += n(f.v_cofins);
  const iss = f.trib_issqn === "1" && ["2", "3"].includes(f.tp_ret_issqn) && f.aliquota !== "" ? r2(((valor - n(f.desc_inc)) * n(f.aliquota)) / 100) : 0;
  return { valor, descontos, fed, iss, liquido: r2(valor - descontos - fed - iss), base: valor - n(f.desc_inc) };
}

function body(f: any) {
  const b: any = {
    competencia: f.competencia, valor: dec(f.valor), descricao: f.descricao, informacoes_complementares: f.inf.trim() || null,
    c_trib_nac: f.c_trib_nac || null, c_trib_mun: f.c_trib_mun || null, c_nbs: f.c_nbs || null, local_prestacao: f.local_prestacao || null,
    desconto_incondicionado: dec(f.desc_inc), desconto_condicionado: dec(f.desc_cond), trib_issqn: f.trib_issqn,
    tp_imunidade: f.trib_issqn === "2" ? f.tp_imunidade || null : null, tp_ret_issqn: f.trib_issqn === "1" ? f.tp_ret_issqn : "1",
    aliquota: f.trib_issqn === "1" ? dec(f.aliquota) : null, ret_irrf: dec(f.ret_irrf), ret_csll: dec(f.ret_csll), ret_cp: dec(f.ret_cp),
    pis_cofins: f.cst ? { cst: f.cst, base: dec(f.base), aliq_pis: dec(f.aliq_pis), aliq_cofins: dec(f.aliq_cofins), v_pis: dec(f.v_pis),
      v_cofins: dec(f.v_cofins), tp_ret: f.tp_ret_pc } : null,
    tributos_aproximados: { tipo: f.tt_tipo, fed: dec(f.tt_fed), est: dec(f.tt_est), mun: dec(f.tt_mun), sn: dec(f.tt_sn) },
    ibscbs: f.ibs ? { c_ind_op: f.c_ind_op || null, ind_dest: f.ind_dest, ind_final: f.ind_final || null, cst: f.ibs_cst || null,
      c_class_trib: f.c_class_trib || null } : null,
  };
  if (f.tom) {
    b.tomador = { documento: f.documento, nome: f.nome, inscricao_municipal: f.im || null, email: f.email || null, telefone: f.telefone || null,
      endereco: f.end ? { logradouro: f.logradouro, numero: f.numero || null, complemento: f.complemento || null, bairro: f.bairro || null,
        cep: f.cep, cod_municipio: f.cod_municipio } : null };
  }
  return b;
}

const Opt = ({ o, empty }: { o: Record<string, string>; empty?: string }) => (
  <>{empty !== undefined && <option value="">{empty}</option>}{Object.entries(o).map(([k, v]) => <option key={k} value={k}>{k} - {v}</option>)}</>
);

function Ro({ label, value, className }: { label: string; value: React.ReactNode; className?: string }) {
  return <div className={className}><div className="text-xs font-medium text-slate-500">{label}</div><div className="text-sm text-slate-800">{value || "—"}</div></div>;
}

export function NfseForm({ cid, cfg, onClose, onDone }: { cid: number; cfg: any; onClose: () => void; onDone: (r: any, note?: string) => void }) {
  const [f, setF] = useState<any>(() => blank(cfg));
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [loadNum, setLoadNum] = useState(cfg.ultima_nota ? String(cfg.ultima_nota) : "");
  const [prev, setPrev] = useState<any | null>(null);
  const [tomMsg, setTomMsg] = useState<string | null>(null);
  const [cepMsg, setCepMsg] = useState<string | null>(null);
  const [busca, setBusca] = useState("");
  const [sugestoes, setSugestoes] = useState<any[] | null>(null);
  const lastDoc = useRef("");
  const lastCep = useRef("");
  const filledDoc = useRef("");  // CPF/CNPJ cujos dados estão na tela
  const o = cfg.opcoes;
  const p = cfg.prestador || {};
  const t = totals(f);

  const up = (patch: any) => setF((cur: any) => recalc({ ...cur, ...patch }, Object.keys(patch)));
  const set = (k: string) => (e: any) => up({ [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });

  /** PIS/COFINS: base e valores acompanham valor, desconto e alíquotas enquanto não forem digitados à mão. */
  function recalc(x: any, changed: string[]) {
    if (!x.cst) return x;
    const drivers = ["valor", "desc_inc", "cst", "aliq_pis", "aliq_cofins", "base"];
    if (!changed.some((k) => drivers.includes(k))) return x;
    const base = changed.includes("base") ? n(x.base) : n(x.valor) - n(x.desc_inc);
    return { ...x, base: changed.includes("base") ? x.base : base > 0 ? br(fix(base)) : "",
      v_pis: x.aliq_pis !== "" ? br(fix((base * n(x.aliq_pis)) / 100)) : x.v_pis,
      v_cofins: x.aliq_cofins !== "" ? br(fix((base * n(x.aliq_cofins)) / 100)) : x.v_cofins };
  }

  async function run(name: string, fn: () => Promise<void>) {
    setErr(null); setInfo(null); setBusy(name);
    try { await fn(); } catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  }

  const loadNote = () => run("load", async () => {
    const d = await api(`/companies/${cid}/nfse/emissions/load?numero=${encodeURIComponent(loadNum)}`);
    lastDoc.current = filledDoc.current = (d.tomador?.documento || "").replace(/\D/g, "");
    lastCep.current = d.tomador?.endereco?.cep || "";
    setTomMsg(null);
    setF((cur: any) => fromNote(cur, d));
    setInfo(`Dados da NFS-e nº ${d.origem.numero} (${date(d.origem.emissao)}) carregados. Confira competência, valor, descontos e retenções desta nota.`);
  });
  function fillTomador(d: any) {
    lastDoc.current = filledDoc.current = (d.documento || "").replace(/\D/g, "");
    if (d.endereco?.cep) lastCep.current = d.endereco.cep;
    const e = d.endereco || {};
    setF((cur: any) => ({ ...cur, tom: true, documento: d.documento, nome: d.nome || "", im: d.inscricao_municipal || "", email: d.email || "",
      telefone: d.telefone || "", end: d.endereco ? true : cur.end, cep: e.cep || "", logradouro: e.logradouro || "", numero: e.numero || "",
      complemento: e.complemento || "", bairro: e.bairro || "", cod_municipio: e.cod_municipio || "", municipio: e.municipio || "" }));
    const extra = d.situacao_cadastral && d.situacao_cadastral !== "ATIVA" ? ` Atenção: situação cadastral ${d.situacao_cadastral}.` : "";
    setTomMsg(`Preenchido a partir de: ${d.fonte}.${extra}`);
  }

  async function lookupTomador(documento: string) {
    const digits = documento.replace(/\D/g, "");
    lastDoc.current = digits;
    setBusy("tom"); setTomMsg("Consultando...");
    try { fillTomador(await api(`/companies/${cid}/nfse/tomador?documento=${digits}`)); }
    catch (e: any) {
      setTomMsg(e.message);
      if (filledDoc.current && filledDoc.current !== digits) {  // não deixa na tela os dados do tomador anterior
        filledDoc.current = "";
        setF((cur: any) => ({ ...cur, nome: "", im: "", email: "", telefone: "", cep: "", logradouro: "", numero: "", complemento: "", bairro: "",
          cod_municipio: "", municipio: "" }));
      }
    } finally { setBusy(null); }
  }

  // CPF/CNPJ completo: puxa os dados sozinho (notas emitidas, clientes e, para CNPJ, a Receita)
  const doc = f.documento.replace(/\D/g, "");
  useEffect(() => {
    if ((doc.length === 11 || doc.length === 14) && doc !== lastDoc.current) {
      const t = setTimeout(() => lookupTomador(doc), 400);
      return () => clearTimeout(t);
    }
  }, [doc]); // eslint-disable-line react-hooks/exhaustive-deps

  // CEP completo: puxa o endereço sozinho
  const cepDigits = f.cep.replace(/\D/g, "");
  useEffect(() => {
    if (cepDigits.length !== 8 || cepDigits === lastCep.current) return;
    const t = setTimeout(async () => {
      lastCep.current = cepDigits; setCepMsg("Consultando...");
      try {
        const d = await api(`/companies/${cid}/cep/${cepDigits}`);
        setF((cur: any) => ({ ...cur, cep: d.cep, logradouro: d.logradouro || cur.logradouro, bairro: d.bairro || cur.bairro,
          complemento: cur.complemento || d.complemento, cod_municipio: d.cod_municipio, municipio: `${d.municipio}/${d.uf}` }));
        setCepMsg(null);
      } catch (e: any) { setCepMsg(e.message); }
    }, 400);
    return () => clearTimeout(t);
  }, [cepDigits]); // eslint-disable-line react-hooks/exhaustive-deps

  // lista de tomadores para escolher (notas emitidas e clientes)
  useEffect(() => {
    if (sugestoes === null) return;
    const t = setTimeout(async () => {
      try { setSugestoes((await api(`/companies/${cid}/nfse/tomadores?q=${encodeURIComponent(busca)}`)).tomadores); } catch { setSugestoes([]); }
    }, 250);
    return () => clearTimeout(t);
  }, [busca, sugestoes === null]); // eslint-disable-line react-hooks/exhaustive-deps

  function pickServico(i: string) {
    const sv = cfg.servicos_usados?.[Number(i)];
    if (!sv) return;
    up({ c_trib_nac: sv.c_trib_nac || "", c_trib_mun: sv.c_trib_mun || "", c_nbs: sv.c_nbs || "", descricao: sv.descricao || f.descricao,
      ...(sv.aliquota ? { aliquota: br(sv.aliquota) } : {}) });
  }

  const preview = () => run("prev", async () => setPrev(await api(`/companies/${cid}/nfse/emissions/preview`, { body: body(f) })));

  function emit(sendMail: boolean) {
    const amb = cfg.ambiente === 1 ? "PRODUÇÃO (nota com validade jurídica)" : "produção restrita (testes, sem validade jurídica)";
    if (sendMail && !f.email) { setErr("Informe o e-mail do tomador para enviar a nota."); return; }
    if (!window.confirm(`Assinar e transmitir a DPS à SEFIN Nacional no ambiente de ${amb}?`)) return;
    run(sendMail ? "mail" : "emit", async () => {
      const r = await api(`/companies/${cid}/nfse/emissions`, { body: body(f) });
      let note: string | undefined;
      if (sendMail && r.situacao === "AUTORIZADA") {
        try {
          await api(`/companies/${cid}/nfse/emissions/${r.id}/email`, { body: { para: [f.email] } });
          note = `Enviada por e-mail para ${f.email}.`;
        } catch (e: any) { note = `A nota foi autorizada, mas o e-mail não foi enviado: ${e.message}`; }
      }
      onDone(r, note);
    });
  }

  return (
    <div className="space-y-4 text-sm">
      <Card title="Identificação da nota" actions={<Button variant="secondary" onClick={onClose}>Voltar à lista</Button>}>
        <div className="grid gap-3 sm:grid-cols-6">
          <Ro label="Ambiente" value={<Badge tone={cfg.ambiente === 1 ? "red" : "blue"}>{cfg.ambiente_nome}</Badge>} />
          <Ro label="Série / nº da DPS" value={`${cfg.serie} / ${cfg.proximo_numero}`} />
          <Ro label="Última nota emitida" value={cfg.ultima_nota ? `NFS-e nº ${cfg.ultima_nota}` : "Nenhuma importada"} />
          <Field label="Competência"><Input type="date" value={f.competencia} onChange={set("competencia")} /></Field>
          <Field label="Carregar dados da nota fiscal nº" className="sm:col-span-2">
            <div className="flex gap-2"><Input value={loadNum} inputMode="numeric" onChange={(e) => setLoadNum(e.target.value)} />
              <Button variant="secondary" disabled={!loadNum} loading={busy === "load"} onClick={loadNote}>Carregar</Button></div>
          </Field>
        </div>
        <p className="mt-2 text-xs text-slate-500">Carregar copia tomador, serviço, códigos e tributação de uma NFS-e que a empresa já emitiu (ela precisa estar importada em
          Fiscal › NFS-e). Competência, valor, descontos e retenções ficam para você informar.</p>
      </Card>
      {info && <Alert tone="blue">{info}</Alert>}

      <Card title="Prestador de serviço">
        <div className="grid gap-3 sm:grid-cols-4">
          <Ro label="CNPJ" value={cnpj(p.cnpj)} />
          <Ro label="Nome / razão social" value={p.razao_social} className="sm:col-span-2" />
          <Ro label="Inscrição municipal" value={p.inscricao_municipal} />
          <Ro label="Endereço" className="sm:col-span-3" value={[p.logradouro, p.numero, p.complemento, p.bairro, p.municipio && `${p.municipio}/${p.uf}`].filter(Boolean).join(", ")} />
          <Ro label="CEP" value={p.cep} />
          <Ro label="Optante pelo Simples Nacional" value={o.op_simp_nac[cfg.op_simp_nac]} />
          {cfg.op_simp_nac === "3" && <Ro label="Regime de apuração" className="sm:col-span-2" value={o.reg_ap_trib_sn[cfg.reg_ap_trib_sn]} />}
          <Ro label="Regime especial de tributação" value={o.reg_esp_trib[cfg.reg_esp_trib || "0"]} />
        </div>
        <p className="mt-2 text-xs text-slate-500">Dados do cadastro da empresa e da configuração da emissão.</p>
      </Card>

      <Card title="Tomador de serviço">
        <div className="mb-3 flex gap-4">
          <label className="flex items-center gap-2"><input type="radio" checked={f.tom} onChange={() => up({ tom: true })} /> Identificado (CPF/CNPJ)</label>
          <label className="flex items-center gap-2"><input type="radio" checked={!f.tom} onChange={() => up({ tom: false })} /> Não identificado</label>
        </div>
        {f.tom && (
          <div className="grid gap-3 sm:grid-cols-6">
            <Field label="Escolher tomador" hint="Digite parte do nome ou do CPF/CNPJ: aparecem os tomadores das notas emitidas e os clientes cadastrados" className="relative sm:col-span-6">
              <div className="relative">
                <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <Input className="pl-9" placeholder="Buscar tomador..." value={busca} onChange={(e) => { setBusca(e.target.value); if (sugestoes === null) setSugestoes([]); }}
                  onFocus={() => { if (sugestoes === null) setSugestoes([]); }} onBlur={() => setTimeout(() => setSugestoes(null), 200)} />
                {sugestoes !== null && sugestoes.length > 0 && (
                  <ul className="absolute z-20 mt-1 max-h-64 w-full overflow-auto rounded-lg border border-slate-200 bg-white shadow-lg">
                    {sugestoes.map((t) => (
                      <li key={t.documento}><button type="button" className="flex w-full justify-between gap-3 px-3 py-2 text-left hover:bg-slate-50"
                        onMouseDown={(e) => e.preventDefault()} onClick={() => { setSugestoes(null); setBusca(""); lookupTomador(t.documento); }}>
                        <span className="font-medium text-slate-800">{t.nome}</span>
                        <span className="whitespace-nowrap text-xs text-slate-500">{docMask(t.documento)} · {t.fonte}</span></button></li>))}
                  </ul>)}
              </div>
            </Field>
            <Field label="CPF / CNPJ" className="sm:col-span-2" hint={busy === "tom" ? "Consultando..." : "Ao completar, os dados são puxados sozinhos"}>
              <Input value={f.documento} onChange={set("documento")} />
            </Field>
            <Field label="Nome / razão social" className="sm:col-span-3"><Input value={f.nome} maxLength={300} onChange={set("nome")} /></Field>
            <Field label="Inscrição municipal"><Input value={f.im} maxLength={15} onChange={set("im")} /></Field>
            {tomMsg && <p className={"text-xs sm:col-span-6 " + (tomMsg.startsWith("Preenchido") || tomMsg === "Consultando..." ? "text-emerald-700" : "text-amber-700")}>{tomMsg}</p>}
            <Field label="E-mail" className="sm:col-span-3"><Input type="email" value={f.email} maxLength={80} onChange={set("email")} /></Field>
            <Field label="Telefone" className="sm:col-span-2"><Input value={f.telefone} onChange={set("telefone")} /></Field>
            <label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" checked={f.end} onChange={set("end")} /> Informar endereço</label>
            {f.end && <>
              <Field label="CEP" className="sm:col-span-2" hint={cepMsg || "Ao completar, o endereço é puxado sozinho"}>
                <Input value={f.cep} onChange={set("cep")} />
              </Field>
              <Field label="Logradouro" className="sm:col-span-3"><Input value={f.logradouro} onChange={set("logradouro")} /></Field>
              <Field label="Número"><Input value={f.numero} onChange={set("numero")} /></Field>
              <Field label="Complemento" className="sm:col-span-2"><Input value={f.complemento} onChange={set("complemento")} /></Field>
              <Field label="Bairro" className="sm:col-span-2"><Input value={f.bairro} onChange={set("bairro")} /></Field>
              <Field label="Município (código IBGE)" hint={f.municipio || undefined} className="sm:col-span-2"><Input value={f.cod_municipio} maxLength={7} onChange={set("cod_municipio")} /></Field>
            </>}
          </div>
        )}
        {!f.tom && <p className="text-xs text-slate-500">Sem tomador não é possível reter ISS nem enviar a nota por e-mail.</p>}
      </Card>

      <Card title="Serviço prestado">
        <div className="grid gap-3 sm:grid-cols-6">
          {cfg.servicos_usados?.length > 0 && (
            <Field label="Escolher serviço já emitido" className="sm:col-span-6">
              <Select value="" onChange={(e) => pickServico(e.target.value)}>
                <option value="">Selecione para preencher códigos e descrição...</option>
                {cfg.servicos_usados.map((sv: any, i: number) => (
                  <option key={i} value={i}>{sv.c_trib_nac}{sv.c_trib_mun ? `/${sv.c_trib_mun}` : ""} - {(sv.descricao || "").slice(0, 90)} ({sv.notas} nota{sv.notas > 1 ? "s" : ""})</option>))}
              </Select>
            </Field>)}
          <Field label="Código de tributação nacional" hint="6 dígitos (item, subitem e desdobro)"><Input value={f.c_trib_nac} maxLength={6} onChange={set("c_trib_nac")} /></Field>
          <Field label="Código municipal" hint="3 dígitos, se o município usar"><Input value={f.c_trib_mun} maxLength={3} onChange={set("c_trib_mun")} /></Field>
          <Field label="Código NBS" hint="9 dígitos (opcional)"><Input value={f.c_nbs} maxLength={9} onChange={set("c_nbs")} /></Field>
          <Field label="Local da prestação (IBGE)" className="sm:col-span-3" hint={f.local_prestacao === cfg.municipio ? "Município do prestador" : f.local_prestacao && f.local_prestacao === f.cod_municipio ? "Município do tomador" : undefined}>
            <div className="flex gap-2"><Input value={f.local_prestacao} maxLength={7} onChange={set("local_prestacao")} />
              <Button variant="secondary" onClick={() => up({ local_prestacao: cfg.municipio || "" })}>Prestador</Button>
              <Button variant="secondary" disabled={!f.tom || f.cod_municipio.length !== 7} onClick={() => up({ local_prestacao: f.cod_municipio })}>Tomador</Button></div>
          </Field>
          <Field label="Descrição do serviço" className="sm:col-span-6"><Textarea rows={4} maxLength={2000} value={f.descricao} onChange={set("descricao")} /></Field>
          <Field label="Valor do serviço (R$)"><Input inputMode="decimal" value={f.valor} onChange={set("valor")} /></Field>
          <Field label="Desconto incondicionado (R$)" hint="Reduz a base do ISS"><Input inputMode="decimal" value={f.desc_inc} onChange={set("desc_inc")} /></Field>
          <Field label="Desconto condicionado (R$)" hint="Não reduz a base"><Input inputMode="decimal" value={f.desc_cond} onChange={set("desc_cond")} /></Field>
          <Field label="Informações complementares" className="sm:col-span-3"><Textarea rows={2} maxLength={2000} value={f.inf} onChange={set("inf")} /></Field>
        </div>
      </Card>

      <Card title="Tributação municipal (ISSQN)">
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="Tributação do ISSQN"><Select value={f.trib_issqn} onChange={set("trib_issqn")}><Opt o={o.trib_issqn} /></Select></Field>
          {f.trib_issqn === "2" && <Field label="Tipo de imunidade" className="sm:col-span-3"><Select value={f.tp_imunidade} onChange={set("tp_imunidade")}><Opt o={o.tp_imunidade} empty="Selecione" /></Select></Field>}
          {f.trib_issqn === "1" && <>
            <Field label="Retenção do ISSQN"><Select value={f.tp_ret_issqn} onChange={set("tp_ret_issqn")}><Opt o={o.tp_ret_issqn} /></Select></Field>
            {cfg.op_simp_nac === "3" && (cfg.reg_ap_trib_sn || "1") === "1" && f.tp_ret_issqn === "1"
              ? <Ro label="Alíquota do ISS" value="Pela faixa do Simples Nacional (sem retenção, a alíquota não vai na nota)" />
              : <Field label="Alíquota do ISS (%)" hint="Em branco: a SEFIN usa a do município"><Input inputMode="decimal" value={f.aliquota} onChange={set("aliquota")} /></Field>}
            <Ro label="Base de cálculo estimada" value={money(t.base)} />
          </>}
        </div>
        <p className="mt-2 text-xs text-slate-500">A SEFIN Nacional calcula o ISSQN pela parametrização do município; o valor de ISS retido abaixo é a estimativa pela alíquota informada.
          Exportação de serviço, deduções/reduções, obra e evento não são emitidos por esta tela.</p>
      </Card>

      <Card title="Tributação federal (PIS/COFINS e retenções)">
        <div className="grid gap-3 sm:grid-cols-6">
          <Field label="Situação tributária do PIS/COFINS (CST)" className="sm:col-span-3"><Select value={f.cst} onChange={set("cst")}><Opt o={o.cst_pis_cofins} empty="Não informar PIS/COFINS" /></Select></Field>
          {f.cst && <>
            <Field label="Retenção de PIS/COFINS/CSLL" className="sm:col-span-3"><Select value={f.tp_ret_pc} onChange={set("tp_ret_pc")}><Opt o={o.tp_ret_pis_cofins} /></Select></Field>
            <Field label="Base PIS/COFINS (R$)"><Input inputMode="decimal" value={f.base} onChange={set("base")} /></Field>
            <Field label="Alíquota PIS (%)"><Input inputMode="decimal" value={f.aliq_pis} onChange={set("aliq_pis")} /></Field>
            <Field label="Valor PIS (R$)"><Input inputMode="decimal" value={f.v_pis} onChange={set("v_pis")} /></Field>
            <Field label="Alíquota COFINS (%)"><Input inputMode="decimal" value={f.aliq_cofins} onChange={set("aliq_cofins")} /></Field>
            <Field label="Valor COFINS (R$)"><Input inputMode="decimal" value={f.v_cofins} onChange={set("v_cofins")} /></Field>
            <div />
          </>}
          <Field label="IRRF retido (R$)" className="sm:col-span-2"><Input inputMode="decimal" value={f.ret_irrf} onChange={set("ret_irrf")} /></Field>
          <Field label="CSLL retida (R$)" className="sm:col-span-2"><Input inputMode="decimal" value={f.ret_csll} onChange={set("ret_csll")} /></Field>
          <Field label="Contribuição previdenciária retida (R$)" className="sm:col-span-2"><Input inputMode="decimal" value={f.ret_cp} onChange={set("ret_cp")} /></Field>
        </div>
        <p className="mt-2 text-xs text-slate-500">PIS e COFINS só entram no valor líquido quando a opção de retenção diz que foram retidos.</p>
      </Card>

      <Card title="Valor aproximado dos tributos (Lei 12.741/2012)">
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="Forma de informar"><Select value={f.tt_tipo} onChange={set("tt_tipo")}>
            <option value="NAO">Não informar</option><option value="PERCENTUAL">Percentuais</option><option value="VALOR">Valores</option>
            {cfg.op_simp_nac === "3" && <option value="SIMPLES">Percentual do Simples Nacional</option>}</Select></Field>
          {(f.tt_tipo === "PERCENTUAL" || f.tt_tipo === "VALOR") && <>
            <Field label={`Federais (${f.tt_tipo === "VALOR" ? "R$" : "%"})`}><Input inputMode="decimal" value={f.tt_fed} onChange={set("tt_fed")} /></Field>
            <Field label={`Estaduais (${f.tt_tipo === "VALOR" ? "R$" : "%"})`}><Input inputMode="decimal" value={f.tt_est} onChange={set("tt_est")} /></Field>
            <Field label={`Municipais (${f.tt_tipo === "VALOR" ? "R$" : "%"})`}><Input inputMode="decimal" value={f.tt_mun} onChange={set("tt_mun")} /></Field>
          </>}
          {f.tt_tipo === "SIMPLES" && <Field label="Percentual do Simples Nacional (%)"><Input inputMode="decimal" value={f.tt_sn} onChange={set("tt_sn")} /></Field>}
        </div>
      </Card>

      <Card title="IBS e CBS (Reforma Tributária)">
        <label className="mb-3 flex items-center gap-2"><input type="checkbox" checked={f.ibs} onChange={set("ibs")} /> Informar o grupo IBS/CBS nesta nota</label>
        {f.ibs && (
          <div className="grid gap-3 sm:grid-cols-5">
            <Field label="Indicador da operação (cIndOp)" hint="6 dígitos (tabela oficial)"><Input value={f.c_ind_op} maxLength={6} onChange={set("c_ind_op")} /></Field>
            <Field label="CST do IBS/CBS" hint="3 dígitos"><Input value={f.ibs_cst} maxLength={3} onChange={set("ibs_cst")} /></Field>
            <Field label="Classificação tributária" hint="cClassTrib, 6 dígitos"><Input value={f.c_class_trib} maxLength={6} onChange={set("c_class_trib")} /></Field>
            <Field label="Destinatário"><Select value={f.ind_dest} onChange={set("ind_dest")}><option value="0">0 - O próprio tomador</option><option value="1">1 - Outra pessoa</option></Select></Field>
            <Field label="Consumidor final"><Select value={f.ind_final} onChange={set("ind_final")}><option value="">Não informar</option><option value="0">0 - Não</option><option value="1">1 - Sim</option></Select></Field>
          </div>
        )}
        <p className="mt-2 text-xs text-slate-500">Os valores de IBS e CBS são calculados pela SEFIN Nacional a partir desses códigos. Use os códigos da tabela oficial de
          classificação tributária; ao carregar uma nota anterior, eles vêm dela.</p>
      </Card>

      <Card title="Totalizadores">
        <div className="grid gap-3 sm:grid-cols-5">
          <Ro label="Valor do serviço" value={money(t.valor)} />
          <Ro label="(-) Descontos" value={money(t.descontos)} />
          <Ro label="(-) Retenções federais" value={money(t.fed)} />
          <Ro label="(-) ISS retido (estimado)" value={money(t.iss)} />
          <Ro label="Valor líquido" value={<span className={t.liquido < 0 ? "font-semibold text-red-700" : "font-semibold"}>{money(t.liquido)}</span>} />
        </div>
      </Card>

      {err && <Alert>{err}</Alert>}
      <div className="flex flex-wrap justify-end gap-2 pb-6">
        <Button variant="secondary" onClick={onClose}>Cancelar</Button>
        <Button variant="secondary" loading={busy === "prev"} onClick={preview}><Eye size={16} /> Visualizar</Button>
        <Button loading={busy === "emit"} disabled={!!busy} onClick={() => emit(false)}><Send size={16} /> Assinar e emitir</Button>
        <Button loading={busy === "mail"} disabled={!!busy || !f.tom || !f.email} onClick={() => emit(true)}><Mail size={16} /> Emitir e enviar por e-mail</Button>
      </div>

      {prev && (
        <Modal open wide onClose={() => setPrev(null)} title={`Visualizar DPS ${prev.serie}/${prev.numero}`}>
          <div className="space-y-3 text-sm">
            <div className="flex flex-wrap gap-2"><Badge tone={prev.ambiente === 1 ? "red" : "blue"}>{prev.ambiente_nome}</Badge>
              {prev.erros.length ? <Badge tone="red">{prev.erros.length} erro(s) no leiaute</Badge> : <Badge tone="green">DPS válida no leiaute nacional</Badge>}</div>
            {prev.erros.length > 0 && <Alert><ul className="ml-4 list-disc">{prev.erros.map((e: string, i: number) => <li key={i}>{e}</li>)}</ul></Alert>}
            <div className="grid gap-3 sm:grid-cols-5">
              <Ro label="Valor" value={money(prev.totais.valor)} /><Ro label="Descontos" value={money(prev.totais.descontos)} />
              <Ro label="Retenções federais" value={money(prev.totais.retencoes_federais)} /><Ro label="ISS retido (estimado)" value={money(prev.totais.iss_retido_estimado)} />
              <Ro label="Líquido" value={money(prev.totais.liquido)} />
            </div>
            <p className="text-xs text-slate-500">Prévia sem assinatura e sem transmissão; o número {prev.numero} só é usado ao emitir. Leiaute de {prev.leiaute}. Identificador: {prev.dps_id}</p>
            <pre className="max-h-96 overflow-auto rounded bg-slate-50 p-3 text-xs">{prev.xml.replace(/></g, ">\n<")}</pre>
            <div className="flex justify-end"><Button variant="secondary" onClick={() => setPrev(null)}>Fechar</Button></div>
          </div>
        </Modal>
      )}
    </div>
  );
}
