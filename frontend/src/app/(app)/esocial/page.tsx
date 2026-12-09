"use client";
import { RefreshCw, Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { ImportTab } from "@/components/esocial-import";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, PageHeader, Select, Table, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, dateTime } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="esocial.ver">{(cid) => <ESocial cid={cid} />}</CompanyPage>;
}

const TABS = [["pendencias", "Gerar eventos"], ["eventos", "Eventos"], ["lotes", "Lotes enviados"], ["sst", "Saúde e segurança (SST)"], ["importar", "Importar do eSocial"], ["config", "Configuração"]] as const;
type Tab = (typeof TABS)[number][0];

const SITUACAO: Record<string, [string, "gray" | "green" | "red" | "amber" | "blue"]> = {
  PENDENTE: ["Pronto para envio", "blue"], INVALIDO: ["Inválido no leiaute", "red"], ENVIADO: ["Aguardando processamento", "amber"],
  ACEITO: ["Aceito", "green"], REJEITADO: ["Rejeitado", "red"], SUBSTITUIDO: ["Substituído", "gray"],
  RETIFICADO: ["Retificado (substituído por retificação aceita)", "gray"], EXCLUIDO: ["Excluído (S-3000 aceito)", "gray"],
};

function ESocial({ cid }: { cid: number }) {
  const cfg = useData<any>(() => api(`/companies/${cid}/esocial/config`), [cid]);
  const [tab, setTab] = useState<Tab>("pendencias");
  const [msg, setMsg] = useState<string | null>(null);
  const c = cfg.data;
  useEffect(() => { if (c && c.pendencias.length && !c.inicio) setTab("config"); }, [c]);
  const notify = (m: string) => { setMsg(m); cfg.refresh(); };

  return (
    <div>
      <PageHeader title="eSocial" subtitle="Eventos gerados a partir do cadastro e da folha, assinados com o certificado A1 e transmitidos em lote." />
      {cfg.error && <Alert>{cfg.error}</Alert>}
      {!c ? <Loading /> : (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <Badge tone={c.ambiente === 1 ? "red" : "blue"}>Ambiente: {c.ambiente_nome}</Badge>
            {c.certificado ? <Badge tone={c.certificado.alerta}>Certificado: {c.certificado.nome} ({c.certificado.situacao})</Badge> : <Badge tone="amber">Sem certificado</Badge>}
          </div>
          {c.pendencias.length > 0 && (
            <Alert tone="amber">Antes de transmitir: <ul className="ml-4 list-disc">{c.pendencias.map((p: string) => <li key={p}>{p}</li>)}</ul></Alert>
          )}
          {msg && <Alert tone="green">{msg}</Alert>}
          <div className="mb-3 flex gap-1 overflow-x-auto border-b border-slate-200">
            {TABS.map(([k, l]) => (
              <button key={k} onClick={() => { setTab(k); setMsg(null); }}
                className={cx("-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm", tab === k ? "border-navy-700 font-medium text-navy-900" : "border-transparent text-slate-500 hover:text-slate-800")}>{l}</button>
            ))}
          </div>
          {tab === "pendencias" && <Generate cid={cid} cfg={c} onDone={(m) => { notify(m); setTab("eventos"); }} />}
          {tab === "eventos" && <Events cid={cid} cfg={c} onSent={(m) => { notify(m); setTab("lotes"); }} onGenerated={(m) => notify(m)} />}
          {tab === "sst" && <Sst cid={cid} onGenerated={(m) => { notify(m); setTab("eventos"); }} />}
          {tab === "lotes" && <Batches cid={cid} />}
          {tab === "importar" && <ImportTab cid={cid} onImported={() => cfg.refresh()} />}
          {tab === "config" && <Config cid={cid} c={c} onSaved={(d) => { cfg.setData(d); setMsg("Configuração salva."); }} onImport={() => setTab("importar")} />}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ geração

function Generate({ cid, cfg, onDone }: { cid: number; cfg: any; onDone: (m: string) => void }) {
  const { can } = useApp();
  const p = useData<any>(() => api(`/companies/${cid}/esocial/pending`), [cid]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const now = new Date();
  const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  const [dctf, setDctf] = useState(true);
  const [periodo, setPeriodo] = useState(`${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, "0")}`);
  const edit = can("esocial.gerar");
  const [compl, setCompl] = useState(false);

  async function gen(key: string, body: any) {
    setErr(null); setBusy(key);
    try {
      const r = await api(`/companies/${cid}/esocial/generate`, { body });
      const n = r.eventos.length;
      onDone(r.invalidos ? `${n} evento(s) gerado(s), ${r.invalidos} com erro de leiaute. Veja os detalhes na lista.` : `${n} evento(s) gerado(s) e validado(s) no leiaute oficial.`);
    } catch (e: any) { setErr(e.message); p.refresh(); } finally { setBusy(null); }
  }

  return (
    <div className="space-y-4">
      {err && <Alert>{err}</Alert>}
      <Card title="Eventos de tabela e do trabalhador">
        {p.error && <Alert>{p.error}</Alert>}
        {!p.data ? <Loading /> : !p.data.pendentes.length ? <Empty>Nada pendente: o cadastro e os desligamentos já têm eventos gerados.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Evento</th><th className={th}>Descrição</th><th className={th}></th></tr></thead>
            <tbody>{p.data.pendentes.map((x: any) => {
              const key = `${x.tipo}:${x.id ?? ""}`;
              return (
                <tr key={key}>
                  <td className={td + " whitespace-nowrap font-medium"}>{x.tipo === "TABELAS" ? "Tabelas" : x.tipo}</td>
                  <td className={td}>{x.descricao}
                    {x.pendencias?.length > 0 && <div className="text-xs text-amber-700">Falta no cadastro: {x.pendencias.join(", ")}. <Link className="underline" href="/folha/funcionarios">Completar em Funcionários › Dados do eSocial</Link></div>}
                    {x.tipo === "S-2205" && <div className="text-xs text-slate-500">O evento leva o cadastro atual; uma alteração cobre as anteriores.</div>}
                  </td>
                  <td className={td + " text-right"}>{edit && <Button variant="secondary" loading={busy === key} onClick={() => gen(key, { tipo: x.tipo, id: x.id ?? null })}>Gerar</Button>}</td>
                </tr>);
            })}</tbody>
          </Table>
        )}
      </Card>
      <Card title="Eventos periódicos (folha fechada)">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Período" hint="AAAA-MM; para o 13º salário (S-1200 anual) use AAAA"><Input value={periodo} onChange={(e) => setPeriodo(e.target.value)} className="w-32" /></Field>
          {edit && <>
            <Button variant="secondary" loading={busy === "S-1200"} onClick={() => gen("S-1200", { tipo: "S-1200", periodo })}>S-1200 Remuneração</Button>
            <Button variant="secondary" loading={busy === "S-1210"} onClick={() => gen("S-1210", { tipo: "S-1210", periodo })}>S-1210 Pagamentos</Button>
            <Button variant="secondary" onClick={() => setCompl(true)}>S-1280 Informações complementares</Button>
            <Button variant="secondary" loading={busy === "S-1299"} onClick={() => gen("S-1299", { tipo: "S-1299", periodo, transmitir_dctfweb: dctf })}>S-1299 Fechamento</Button>
            <label className="flex items-center gap-1 text-sm text-slate-700"><input type="checkbox" checked={dctf} onChange={(e) => setDctf(e.target.checked)} /> Transmitir a DCTFWeb no fechamento</label>
            <Button variant="secondary" loading={busy === "S-1298"} onClick={() => { if (window.confirm(`Gerar a reabertura (S-1298) do período ${periodo}? Depois de corrigir, feche o período de novo (S-1299).`)) gen("S-1298", { tipo: "S-1298", periodo }); }}>S-1298 Reabertura</Button>
          </>}
        </div>
        <p className="mt-2 text-xs text-slate-500">O S-1200 usa os cálculos fechados com competência no período; o S-1210 usa os pagamentos feitos no mês (ex.: folha de março paga em abril entra no S-1210 de abril).
          Envie o fechamento (S-1299) depois que remuneração e pagamentos forem aceitos. Para corrigir um período já fechado, envie a reabertura (S-1298),
          retifique ou exclua os eventos na lista de Eventos e feche de novo.</p>
        <p className="mt-1 text-xs text-slate-500">Com "Transmitir a DCTFWeb no fechamento", o S-1299 pede à Receita a transmissão imediata da DCTFWeb do período (campo transDCTFWeb,
          o mesmo do portal do eSocial). O DARF continua sendo emitido na DCTFWeb, no e-CAC. Se a empresa também tiver EFD-Reinf no mês, confira a declaração no e-CAC.</p>
      </Card>
      {compl && <Complementary cid={cid} cfg={cfg} periodo={periodo} onClose={() => setCompl(false)} onDone={(m) => { setCompl(false); onDone(m); }} />}
    </div>
  );
}

// ------------------------------------------------------------------ eventos

function Events({ cid, cfg, onSent, onGenerated }: { cid: number; cfg: any; onSent: (m: string) => void; onGenerated: (m: string) => void }) {
  const { can } = useApp();
  const [sit, setSit] = useState("");
  const d = useData<any>(() => api(`/companies/${cid}/esocial/events`, { query: { situacao: sit } }), [cid, sit]);
  const [open, setOpen] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const pend = (d.data?.eventos || []).filter((e: any) => e.situacao === "PENDENTE");
  const gerar = can("esocial.gerar");

  async function act(ev: any, kind: "rectify" | "exclude") {
    const q = kind === "rectify"
      ? `Gerar a retificação do ${ev.tipo} com os dados atuais do sistema? O evento aceito continua valendo até a retificação ser aceita.`
      : `Gerar o S-3000 para excluir o ${ev.tipo} (recibo ${ev.recibo}) do eSocial? Use quando o evento foi enviado por engano.`;
    if (!window.confirm(q)) return;
    setErr(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/esocial/events/${ev.id}/${kind}`, { method: "POST" });
      setOpen(null); d.refresh();
      onGenerated(r.situacao === "INVALIDO" ? `${r.tipo} gerado com erro de leiaute: veja os detalhes.` : `${r.tipo} ${kind === "rectify" ? "de retificação" : "(exclusão)"} gerado e pronto para envio.`);
    } catch (e: any) { setErr(e.message); setOpen(null); } finally { setBusy(false); }
  }

  async function send() {
    const amb = cfg.ambiente === 1 ? "PRODUÇÃO (com efeito jurídico)" : "produção restrita (testes)";
    if (!window.confirm(`Assinar e transmitir os eventos prontos para o ambiente de ${amb}?`)) return;
    setErr(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/esocial/send`, { body: {} });
      const ok = r.lotes.filter((l: any) => l.situacao === "ENVIADO").length;
      onSent(ok ? `${ok} lote(s) recebido(s) pelo eSocial. O processamento é consultado automaticamente.` : `O eSocial não recebeu o lote: ${r.lotes[0]?.mensagem || "verifique a lista de lotes"}.`);
    } catch (e: any) { setErr(e.message); d.refresh(); } finally { setBusy(false); }
  }

  return (
    <Card title="Eventos" actions={<div className="flex items-center gap-2">
      <Select value={sit} onChange={(e) => setSit(e.target.value)} className="w-56">
        <option value="">Todos (exceto substituídos)</option>
        {Object.entries(SITUACAO).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}
      </Select>
      {can("esocial.enviar") && <Button disabled={!pend.length || cfg.pendencias.length > 0} loading={busy} onClick={send}><Send size={16} /> Assinar e enviar</Button>}
    </div>}>
      {(err || d.error) && <Alert>{err || d.error}</Alert>}
      <p className="mb-2 text-xs text-slate-500">Cada envio leva o primeiro grupo pendente: tabelas, depois eventos do trabalhador, depois periódicos. O grupo seguinte só vai depois que o anterior for processado.</p>
      {!d.data ? <Loading /> : !d.data.eventos.length ? <Empty>Nenhum evento.</Empty> : (
        <Table>
          <thead><tr><th className={th}>Evento</th><th className={th}>Descrição</th><th className={th}>Situação</th><th className={th}>Recibo</th><th className={th}>Gerado em</th><th className={th}></th></tr></thead>
          <tbody>{d.data.eventos.map((e: any) => {
            const [l, tone] = SITUACAO[e.situacao];
            return (
              <tr key={e.id}>
                <td className={td + " whitespace-nowrap"}><span className="font-medium">{e.tipo}</span>{e.retificacao && <span className="ml-1"><Badge tone="blue">retificação</Badge></span>}<div className="text-xs text-slate-500">{e.nome}</div></td>
                <td className={td}>{e.descricao}{e.erros.length > 0 && <div className="text-xs text-red-700">{e.erros[0]}{e.erros.length > 1 && ` (+${e.erros.length - 1})`}</div>}</td>
                <td className={td + " whitespace-nowrap"}><Badge tone={tone}>{l}</Badge></td>
                <td className={td + " text-xs"}>{e.recibo || "—"}</td>
                <td className={td + " whitespace-nowrap"}>{dateTime(e.criado_em)}</td>
                <td className={td + " whitespace-nowrap text-right"}>
                  <button className="text-navy-700 hover:underline" onClick={() => setOpen(e)}>Detalhes</button>
                  <a className="ml-3 text-navy-700 hover:underline" href={`/api/companies/${cid}/esocial/events/${e.id}/xml`}>XML</a>
                </td>
              </tr>);
          })}</tbody>
        </Table>
      )}
      {open && (
        <Modal open wide onClose={() => setOpen(null)} title={`${open.tipo} · ${open.descricao}`}>
          <div className="space-y-2 text-sm">
            <div>Id do evento: <code className="text-xs">{open.event_id}</code></div>
            <div>Situação: <Badge tone={SITUACAO[open.situacao][1]}>{SITUACAO[open.situacao][0]}</Badge> {open.assinado && <Badge tone="green">assinado</Badge>}</div>
            {open.recibo && <div>Recibo: <b>{open.recibo}</b></div>}
            {open.recibo_referenciado && <div>{open.tipo === "S-3000" ? "Exclui o evento de recibo" : "Retifica o evento de recibo"}: <b>{open.recibo_referenciado}</b></div>}
            {open.erros.length > 0 && <Alert>{open.erros.map((x: string, i: number) => <div key={i}>{x}</div>)}</Alert>}
            {open.situacao === "INVALIDO" && <p className="text-slate-600">Corrija o cadastro ou a folha e gere o evento de novo: a nova versão substitui esta.</p>}
            {open.situacao === "REJEITADO" && <p className="text-slate-600">Corrija a causa apontada pelo eSocial e gere o evento de novo para reenviar.</p>}
            {gerar && (open.pode_retificar || open.pode_excluir) && (
              <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-3">
                {open.pode_retificar && <Button variant="secondary" loading={busy} onClick={() => act(open, "rectify")}>Retificar</Button>}
                {open.pode_excluir && <Button variant="secondary" loading={busy} onClick={() => act(open, "exclude")}>Excluir no eSocial (S-3000)</Button>}
                <span className="text-xs text-slate-500">Corrija antes o cadastro, a folha ou o registro de SST: a retificação leva os dados atuais.</span>
              </div>
            )}
          </div>
        </Modal>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ lotes

function Batches({ cid }: { cid: number }) {
  const { can } = useApp();
  const d = useData<any>(() => api(`/companies/${cid}/esocial/batches`), [cid]);
  const [busy, setBusy] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [detail, setDetail] = useState<any | null>(null);
  const GRUPO: Record<number, string> = { 1: "Tabelas", 2: "Não periódicos", 3: "Periódicos" };

  async function query(id: number) {
    setErr(null); setBusy(id);
    try { setDetail(await api(`/companies/${cid}/esocial/batches/${id}/query`, { method: "POST" })); d.refresh(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  }
  async function show(id: number) {
    setErr(null);
    try { setDetail(await api(`/companies/${cid}/esocial/batches/${id}`)); } catch (e: any) { setErr(e.message); }
  }

  return (
    <Card title="Lotes enviados" actions={<Button variant="secondary" onClick={() => d.refresh()}><RefreshCw size={16} /> Atualizar</Button>}>
      {(err || d.error) && <Alert>{err || d.error}</Alert>}
      {!d.data ? <Loading /> : !d.data.lotes.length ? <Empty>Nenhum lote enviado.</Empty> : (
        <Table>
          <thead><tr><th className={th}>Enviado em</th><th className={th}>Grupo</th><th className={th}>Ambiente</th><th className={th}>Protocolo</th><th className={th}>Situação</th><th className={th}>Resposta</th><th className={th}></th></tr></thead>
          <tbody>{d.data.lotes.map((b: any) => (
            <tr key={b.id}>
              <td className={td + " whitespace-nowrap"}>{dateTime(b.enviado_em)}</td>
              <td className={td}>{GRUPO[b.grupo]}</td>
              <td className={td}>{b.ambiente === 1 ? "Produção" : "Produção restrita"}</td>
              <td className={td + " text-xs"}>{b.protocolo || "—"}</td>
              <td className={td}><Badge tone={b.situacao === "PROCESSADO" ? "green" : b.situacao === "ENVIADO" ? "amber" : "red"}>{b.situacao === "ENVIADO" ? "Aguardando processamento" : b.situacao === "PROCESSADO" ? "Processado" : "Não recebido"}</Badge></td>
              <td className={td + " text-xs"}>{b.codigo_resposta && `${b.codigo_resposta} · `}{b.mensagem}</td>
              <td className={td + " whitespace-nowrap text-right"}>
                <button className="text-navy-700 hover:underline" onClick={() => show(b.id)}>Eventos</button>
                {b.situacao === "ENVIADO" && can("esocial.enviar") && <Button className="ml-2" variant="secondary" loading={busy === b.id} onClick={() => query(b.id)}>Consultar agora</Button>}
              </td>
            </tr>))}</tbody>
        </Table>
      )}
      {detail && (
        <Modal open wide onClose={() => setDetail(null)} title={`Lote ${detail.protocolo || detail.id}`}>
          <div className="space-y-2 text-sm">
            <div>{detail.codigo_resposta && <b>{detail.codigo_resposta}</b>} {detail.mensagem}</div>
            <Table>
              <thead><tr><th className={th}>Evento</th><th className={th}>Descrição</th><th className={th}>Situação</th><th className={th}>Recibo / ocorrências</th></tr></thead>
              <tbody>{detail.eventos.map((e: any) => (
                <tr key={e.id}><td className={td}>{e.tipo}</td><td className={td}>{e.descricao}</td>
                  <td className={td}><Badge tone={SITUACAO[e.situacao][1]}>{SITUACAO[e.situacao][0]}</Badge></td>
                  <td className={td + " text-xs"}>{e.recibo || e.erros.join(" · ") || "—"}</td></tr>))}</tbody>
            </Table>
          </div>
        </Modal>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ configuração

const CLASS_TRIB: Record<string, string> = {
  "01": "01 · Simples Nacional com tributação previdenciária substituída",
  "02": "02 · Simples Nacional com tributação previdenciária não substituída",
  "03": "03 · Simples Nacional com tributação substituída e não substituída",
  "04": "04 · MEI", "99": "99 · Pessoa jurídica em geral",
};

function Config({ cid, c, onSaved, onImport }: { cid: number; c: any; onSaved: (d: any) => void; onImport: () => void }) {
  const { can } = useApp();
  const edit = can("esocial.enviar");
  const certs = useData<any>(() => (edit ? api(`/companies/${cid}/esocial/certificates`) : null), [cid, edit]);
  const [f, setF] = useState<any>({
    environment: c.ambiente, certificate_id: c.certificado?.id ?? "", class_trib: c.class_trib || "", fpas: c.fpas || "", cod_tercs: c.cod_tercs || "",
    cnpj_sindicato: c.cnpj_sindicato || "", data_base: c.data_base ?? "", start_period: c.inicio || "", ind_des_folha: c.ind_des_folha,
    ind_opt_reg_eletron: c.ind_opt_reg_eletron, ind_simples: c.ind_simples ?? "1",
  });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });

  async function save() {
    let confirm_production = false;
    if (Number(f.environment) === 1 && c.ambiente !== 1) {
      if (!window.confirm("No ambiente de produção os eventos têm efeito jurídico perante o eSocial. Use-o só depois de testar na produção restrita. Confirmar?")) return;
      confirm_production = true;
    }
    setErr(null); setBusy(true);
    try {
      const body = {
        ...f, environment: Number(f.environment), certificate_id: f.certificate_id ? Number(f.certificate_id) : null,
        data_base: f.data_base ? Number(f.data_base) : null, ind_simples: f.class_trib === "03" && f.ind_simples ? Number(f.ind_simples) : null,
        ind_des_folha: Number(f.ind_des_folha), ind_opt_reg_eletron: Number(f.ind_opt_reg_eletron), confirm_production,
      };
      onSaved(await api(`/companies/${cid}/esocial/config`, { method: "PUT", body }));
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Card className="max-w-4xl">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Ambiente" hint="Comece pela produção restrita: é o ambiente oficial de testes, sem efeito jurídico.">
            <Select disabled={!edit} value={f.environment} onChange={set("environment")}><option value={2}>Produção restrita (testes)</option><option value={1}>Produção</option></Select>
          </Field>
          <Field label="Certificado digital" hint="e-CNPJ da empresa ou do escritório com procuração eletrônica no e-CAC.">
            <Select disabled={!edit} value={f.certificate_id} onChange={set("certificate_id")}>
              <option value="">Selecione</option>
              {(certs.data?.certificados || []).map((x: any) => <option key={x.id} value={x.id}>{x.nome} · {x.titular} · até {date(x.valido_ate)}</option>)}
            </Select>
          </Field>
          <Field label="Classificação tributária (Tabela 08)" className="sm:col-span-2">
            <Select disabled={!edit} value={f.class_trib} onChange={set("class_trib")}><option value="">Selecione</option>{Object.entries(CLASS_TRIB).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
          </Field>
          {f.class_trib === "03" && (
            <Field label="Indicador de contribuição substituída (Simples, anexos mistos)">
              <Select disabled={!edit} value={f.ind_simples} onChange={set("ind_simples")}>
                <option value="1">1 · Contribuição substituída integralmente</option><option value="2">2 · Não substituída</option><option value="3">3 · Parcialmente substituída</option>
              </Select>
            </Field>
          )}
          <Field label="FPAS (Tabela 04)" hint="Ex.: 515 para comércio e serviços"><Input disabled={!edit} value={f.fpas} onChange={set("fpas")} /></Field>
          <Field label="Código de terceiros" hint="Ex.: 0115 para FPAS 515"><Input disabled={!edit} value={f.cod_tercs} onChange={set("cod_tercs")} /></Field>
          <Field label="CNPJ do sindicato da categoria (opcional)" hint="Pode ficar em branco. Só a admissão precisa dele, e cada funcionário pode ter o seu."><Input disabled={!edit} value={f.cnpj_sindicato} onChange={set("cnpj_sindicato")} /></Field>
          <Field label="Mês da data-base da categoria (opcional)"><Input disabled={!edit} type="number" min={1} max={12} value={f.data_base} onChange={set("data_base")} /></Field>
          <Field label="Início das informações (AAAA-MM)" hint="Mês a partir do qual a empresa informa o eSocial (início de validade das tabelas)."><Input disabled={!edit} value={f.start_period} onChange={set("start_period")} placeholder="2026-01" /></Field>
          <Field label="Desoneração da folha"><Select disabled={!edit} value={f.ind_des_folha} onChange={set("ind_des_folha")}><option value={0}>Não aplicável</option><option value={1}>Empresa enquadrada (Lei 12.546/2011)</option></Select></Field>
          <Field label="Registro eletrônico de empregados"><Select disabled={!edit} value={f.ind_opt_reg_eletron} onChange={set("ind_opt_reg_eletron")}><option value={1}>Optou pelo registro eletrônico</option><option value={0}>Não optou</option></Select></Field>
        </div>
        <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-sm text-slate-600">
          A empresa já envia o eSocial? Salve com o certificado escolhido e use <button type="button" className="font-medium text-slate-900 underline" onClick={onImport}>Importar do eSocial</button>:
          o sistema baixa, com o certificado, o que já foi enviado e preenche sozinho o sindicato, a data-base, a lotação, os funcionários
          e as rubricas.
        </div>
        <p className="text-xs text-slate-500">CNPJ, CNAE e endereço vêm do cadastro da empresa; RAT e FAP vêm da configuração da folha. Certificados são cadastrados em <Link className="underline" href="/certificados">Certificados digitais</Link>.</p>
        {edit && <div className="flex justify-end"><Button loading={busy} onClick={save}>Salvar</Button></div>}
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------ S-1280

function Complementary({ cid, cfg, periodo, onClose, onDone }: { cid: number; cfg: any; periodo: string; onClose: () => void; onDone: (m: string) => void }) {
  const [f, setF] = useState<any>({ ind_subst_patr: "", perc_red_contrib: "", fator_mes: "", fator_13: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const simples3 = cfg.class_trib === "03";
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  async function save() {
    setErr(null); setBusy(true);
    const n = (v: string) => (v === "" ? null : v.replace(",", "."));
    try {
      const r = await api(`/companies/${cid}/esocial/generate`, { body: { tipo: "S-1280", periodo, complementar: {
        ind_subst_patr: f.ind_subst_patr ? Number(f.ind_subst_patr) : null, perc_red_contrib: n(f.perc_red_contrib),
        fator_mes: n(f.fator_mes), fator_13: n(f.fator_13) } } });
      onDone(r.invalidos ? "S-1280 gerado com erro de leiaute: veja os detalhes." : "S-1280 gerado e validado no leiaute oficial.");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`S-1280 · Informações complementares (${periodo})`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Substituição da contribuição patronal (desoneração)" className="sm:col-span-2">
            <Select value={f.ind_subst_patr} onChange={set("ind_subst_patr")}>
              <option value="">Não se aplica</option><option value="1">1 · Integralmente substituída</option><option value="2">2 · Parcialmente substituída</option>
            </Select>
          </Field>
          {f.ind_subst_patr && <Field label="Percentual de redução da contribuição (%)"><Input inputMode="decimal" value={f.perc_red_contrib} onChange={set("perc_red_contrib")} /></Field>}
          {simples3 && <>
            <Field label="Fator do mês, atividades concomitantes (%)" hint="Simples Nacional com atividades dos anexos IV e outros"><Input inputMode="decimal" value={f.fator_mes} onChange={set("fator_mes")} /></Field>
            <Field label="Fator do 13º salário (%)"><Input inputMode="decimal" value={f.fator_13} onChange={set("fator_13")} /></Field>
          </>}
        </div>
        {!simples3 && <p className="text-xs text-slate-500">Os fatores de atividades concomitantes só valem para a classificação tributária 03 (Simples Nacional com tributação substituída e não substituída).</p>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Gerar S-1280</Button></div>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ SST

const SST_TIPOS: Record<string, string> = { "S-2220": "ASO (monitoramento da saúde)", "S-2240": "Condições ambientais (agentes nocivos)", "S-2210": "CAT (acidente de trabalho)" };
const EXAME_OCUP: Record<string, string> = { "0": "Admissional", "1": "Periódico", "2": "Retorno ao trabalho", "3": "Mudança de risco ocupacional", "4": "Monitoração pontual", "9": "Demissional" };
const UF_LIST = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"];

function Sst({ cid, onGenerated }: { cid: number; onGenerated: (m: string) => void }) {
  const { can } = useApp();
  const edit = can("esocial.gerar");
  const d = useData<any>(() => api(`/companies/${cid}/esocial/sst`), [cid]);
  const emps = useData<any>(() => api(`/companies/${cid}/employees`), [cid]);
  const [form, setForm] = useState<{ tipo: string; rec?: any } | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function gen(r: any) {
    setErr(null); setBusy(r.id);
    try {
      const res = await api(`/companies/${cid}/esocial/generate`, { body: { tipo: r.tipo, id: r.id } });
      onGenerated(res.invalidos ? `${r.tipo} gerado com erro de leiaute: veja os detalhes.` : `${r.tipo} gerado e validado no leiaute oficial.`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  }

  const list = Array.isArray(emps.data) ? emps.data : emps.data?.funcionarios || [];
  return (
    <div className="space-y-4">
      <Card title="Registros de saúde e segurança do trabalho" actions={edit && <div className="flex flex-wrap gap-2">
        {Object.entries(SST_TIPOS).map(([k, v]) => <Button key={k} variant="secondary" onClick={() => setForm({ tipo: k })}>Novo {k}: {v.split(" (")[0]}</Button>)}
      </div>}>
        {(err || d.error) && <Alert>{err || d.error}</Alert>}
        <p className="mb-2 text-xs text-slate-500">Informe os dados do ASO emitido pelo médico do trabalho, do laudo das condições ambientais (LTCAT/PGR) e das CATs. Cada registro gera o seu evento;
          se o evento já foi aceito, corrija o registro e use Retificar na lista de Eventos.</p>
        {!d.data ? <Loading /> : !d.data.registros.length ? <Empty>Nenhum registro de SST.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Evento</th><th className={th}>Trabalhador</th><th className={th}>Data</th><th className={th}>Situação no eSocial</th><th className={th}></th></tr></thead>
            <tbody>{d.data.registros.map((r: any) => (
              <tr key={r.id}>
                <td className={td}><span className="font-medium">{r.tipo}</span><div className="text-xs text-slate-500">{SST_TIPOS[r.tipo]}</div></td>
                <td className={td}>{r.funcionario}</td>
                <td className={td}>{date(r.data)}</td>
                <td className={td}>{r.evento ? <Badge tone={SITUACAO[r.evento.situacao][1]}>{SITUACAO[r.evento.situacao][0]}</Badge> : <Badge tone="amber">Não gerado</Badge>}</td>
                <td className={td + " whitespace-nowrap text-right"}>
                  {edit && <button className="text-navy-700 hover:underline" onClick={() => setForm({ tipo: r.tipo, rec: r })}>Editar</button>}
                  {edit && (!r.evento || ["INVALIDO", "REJEITADO", "PENDENTE"].includes(r.evento.situacao)) &&
                    <Button className="ml-2" variant="secondary" loading={busy === r.id} onClick={() => gen(r)}>{r.evento ? "Gerar de novo" : "Gerar evento"}</Button>}
                </td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {form && <SstForm cid={cid} tipo={form.tipo} rec={form.rec} emps={list} onClose={() => setForm(null)} onSaved={() => { setForm(null); d.refresh(); }} />}
    </div>
  );
}

function SstForm({ cid, tipo, rec, emps, onClose, onSaved }: { cid: number; tipo: string; rec?: any; emps: any[]; onClose: () => void; onSaved: () => void }) {
  const init: any = {
    "S-2220": { tpExameOcup: "1", dtAso: "", resAso: "1", exames: [{ dtExm: "", procRealizado: "" }], nmMed: "", nrCRM: "", ufCRM: "", nmResp: "", crmResp: "", ufCrmResp: "", cpfResp: "" },
    "S-2240": { dtIniCondicao: "", dtFimCondicao: "", localAmb: "1", dscSetor: "", cnpjAmb: "", dscAtivDes: "", agentes: [{ codAgNoc: "09.01.001", dscAgNoc: "" }], responsaveis: [{ cpf: "", ideOC: "4", nrOC: "", ufOC: "" }], obs: "" },
    "S-2210": { cat: { dtAcid: "", tpAcid: "1", hrAcid: "", hrsTrabAntesAcid: "", tpCat: "1", indCatObito: false, indComunPolicia: false, codSitGeradora: "", iniciatCAT: "1", obsCAT: "", ultDiaTrab: "", houveAfast: false, codParteAting: "", lateralidade: "0", codAgntCausador: "" },
                local: { tpLocal: "1", dscLocal: "", dscLograd: "", nrLograd: "", bairro: "", cep: "", codMunic: "", uf: "", cnpjLocal: "" },
                atestado: { dtAtendimento: "", hrAtendimento: "", indInternacao: false, durTrat: "", indAfast: false, dscLesao: "", dscCompLesao: "", diagProvavel: "", codCID: "", observacao: "", nmEmit: "", ideOC: "1", nrOC: "", ufOC: "" } },
  }[tipo];
  const merge = (a: any, b: any): any => {
    if (!b) return a;
    if (Array.isArray(a)) return b;
    const out: any = { ...a };
    for (const k of Object.keys(b)) out[k] = a && typeof a[k] === "object" && a[k] !== null && !Array.isArray(a[k]) ? merge(a[k], b[k]) : b[k] ?? a?.[k];
    return out;
  };
  const [emp, setEmp] = useState<string>(rec ? String(rec.funcionario_id) : "");
  const [f, setF] = useState<any>(merge(init, rec?.dados));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const setPath = (path: (string | number)[], v: any) => setF((old: any) => {
    const copy = structuredClone(old);
    let o = copy;
    for (const k of path.slice(0, -1)) o = o[k];
    o[path[path.length - 1]] = v;
    return copy;
  });
  const inp = (path: (string | number)[], props: any = {}) => {
    let v: any = f; for (const k of path) v = v?.[k];
    return <Input value={v ?? ""} onChange={(e) => setPath(path, e.target.value)} {...props} />;
  };
  const sel = (path: (string | number)[], opts: Record<string, string>) => {
    let v: any = f; for (const k of path) v = v?.[k];
    return <Select value={v ?? ""} onChange={(e) => setPath(path, e.target.value)}>{Object.entries(opts).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select>;
  };
  const chk = (path: (string | number)[], label: string) => {
    let v: any = f; for (const k of path) v = v?.[k];
    return <label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" checked={!!v} onChange={(e) => setPath(path, e.target.checked)} /> {label}</label>;
  };
  const ufs = Object.fromEntries([["", "—"], ...UF_LIST.map((u) => [u, u])]);

  const INT_KEYS = new Set(["tpExameOcup", "resAso", "localAmb", "ideOC", "tpAcid", "tpCat", "lateralidade", "iniciatCAT", "tpLocal", "durTrat",
    "ordExame", "indResult", "tpAval", "unMed", "utilizEPC", "utilizEPI"]);
  function clean(v: any, key = ""): any {
    if (Array.isArray(v)) return v.map((x) => clean(x));
    if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).filter(([, x]) => x !== "" && x !== null).map(([k, x]) => [k, clean(x, k)]));
    if (typeof v === "string" && INT_KEYS.has(key) && v.trim() !== "") return Number(v);
    return v;
  }
  async function save() {
    setErr(null); setBusy(true);
    const key = { "S-2220": "aso", "S-2240": "risco", "S-2210": "cat" }[tipo] as string;
    try {
      const dados = clean(f);
      const body = { employee_id: Number(emp), tipo, [key]: dados };
      if (rec) await api(`/companies/${cid}/esocial/sst/${rec.id}`, { method: "PUT", body });
      else await api(`/companies/${cid}/esocial/sst`, { body });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title={`${rec ? "Editar" : "Novo"} ${tipo} · ${SST_TIPOS[tipo]}`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <Field label="Trabalhador">
          <Select value={emp} onChange={(e) => setEmp(e.target.value)}>
            <option value="">Selecione</option>
            {emps.map((x: any) => <option key={x.id} value={x.id}>{x.matricula} · {x.nome}</option>)}
          </Select>
        </Field>
        {tipo === "S-2220" && <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Tipo de exame">{sel(["tpExameOcup"], EXAME_OCUP)}</Field>
            <Field label="Data do ASO">{inp(["dtAso"], { type: "date" })}</Field>
            <Field label="Resultado">{sel(["resAso"], { "1": "Apto", "2": "Inapto" })}</Field>
          </div>
          <div className="font-medium text-navy-900">Exames (Tabela 27 do eSocial)</div>
          {f.exames.map((_: any, i: number) => (
            <div key={i} className="grid gap-3 sm:grid-cols-4">
              <Field label="Data do exame">{inp(["exames", i, "dtExm"], { type: "date" })}</Field>
              <Field label="Procedimento (4 dígitos, Tabela 27)">{inp(["exames", i, "procRealizado"], { maxLength: 4 })}</Field>
              <Field label="Observação" className="sm:col-span-2">{inp(["exames", i, "obsProc"])}</Field>
            </div>))}
          <Button variant="secondary" onClick={() => setPath(["exames"], [...f.exames, { dtExm: f.dtAso, procRealizado: "" }])}>Adicionar exame</Button>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Médico que emitiu o ASO" className="sm:col-span-2">{inp(["nmMed"])}</Field>
            <Field label="CRM">{inp(["nrCRM"])}</Field>
            <Field label="UF do CRM">{sel(["ufCRM"], ufs)}</Field>
            <Field label="Médico responsável pelo PCMSO" className="sm:col-span-2">{inp(["nmResp"])}</Field>
            <Field label="CRM do responsável">{inp(["crmResp"])}</Field>
            <Field label="UF">{sel(["ufCrmResp"], ufs)}</Field>
          </div>
        </>}
        {tipo === "S-2240" && <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Início da condição">{inp(["dtIniCondicao"], { type: "date" })}</Field>
            <Field label="Fim (se encerrada)">{inp(["dtFimCondicao"], { type: "date" })}</Field>
            <Field label="Local">{sel(["localAmb"], { "1": "Estabelecimento do próprio empregador", "2": "Estabelecimento de terceiros" })}</Field>
            <Field label="CNPJ do local" hint="Em branco: o da empresa">{inp(["cnpjAmb"])}</Field>
            <Field label="Setor" className="sm:col-span-2">{inp(["dscSetor"])}</Field>
            <Field label="Atividades desempenhadas" className="sm:col-span-2">{inp(["dscAtivDes"])}</Field>
          </div>
          <div className="font-medium text-navy-900">Agentes nocivos (Tabela 24)</div>
          {f.agentes.map((_: any, i: number) => (
            <div key={i} className="grid gap-3 sm:grid-cols-4">
              <Field label="Código" hint="09.01.001 = ausência de agente nocivo">{inp(["agentes", i, "codAgNoc"])}</Field>
              <Field label="Descrição (quando exigida)" className="sm:col-span-3">{inp(["agentes", i, "dscAgNoc"])}</Field>
            </div>))}
          <Button variant="secondary" onClick={() => setPath(["agentes"], [...f.agentes, { codAgNoc: "", dscAgNoc: "" }])}>Adicionar agente</Button>
          <div className="font-medium text-navy-900">Responsável pelos registros ambientais</div>
          {f.responsaveis.map((_: any, i: number) => (
            <div key={i} className="grid gap-3 sm:grid-cols-4">
              <Field label="CPF">{inp(["responsaveis", i, "cpf"])}</Field>
              <Field label="Conselho">{sel(["responsaveis", i, "ideOC"], { "1": "CRM", "4": "CREA", "9": "Outros" })}</Field>
              <Field label="Número no conselho">{inp(["responsaveis", i, "nrOC"])}</Field>
              <Field label="UF">{sel(["responsaveis", i, "ufOC"], ufs)}</Field>
            </div>))}
          <Field label="Observação">{inp(["obs"])}</Field>
        </>}
        {tipo === "S-2210" && <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Data do acidente">{inp(["cat", "dtAcid"], { type: "date" })}</Field>
            <Field label="Hora (HHMM)">{inp(["cat", "hrAcid"], { maxLength: 4 })}</Field>
            <Field label="Horas trabalhadas antes (HHMM)">{inp(["cat", "hrsTrabAntesAcid"], { maxLength: 4 })}</Field>
            <Field label="Tipo de acidente">{sel(["cat", "tpAcid"], { "1": "Típico", "2": "Doença", "3": "Trajeto" })}</Field>
            <Field label="Tipo de CAT">{sel(["cat", "tpCat"], { "1": "Inicial", "2": "Reabertura", "3": "Comunicação de óbito" })}</Field>
            <Field label="Situação geradora (Tabela 16, 9 dígitos)">{inp(["cat", "codSitGeradora"], { maxLength: 9 })}</Field>
            <Field label="Parte atingida (Tabela 13)">{inp(["cat", "codParteAting"], { maxLength: 9 })}</Field>
            <Field label="Lateralidade">{sel(["cat", "lateralidade"], { "0": "Não aplicável", "1": "Esquerda", "2": "Direita", "3": "Ambas" })}</Field>
            <Field label="Agente causador (Tabela 14/15)">{inp(["cat", "codAgntCausador"], { maxLength: 9 })}</Field>
            <Field label="Último dia trabalhado">{inp(["cat", "ultDiaTrab"], { type: "date" })}</Field>
            {chk(["cat", "houveAfast"], "Houve afastamento")}
            {chk(["cat", "indComunPolicia"], "Comunicado à polícia")}
            {chk(["cat", "indCatObito"], "Houve óbito")}
            {f.cat.indCatObito && <Field label="Data do óbito">{inp(["cat", "dtObito"], { type: "date" })}</Field>}
            <Field label="Observação" className="sm:col-span-4">{inp(["cat", "obsCAT"])}</Field>
          </div>
          <div className="font-medium text-navy-900">Local do acidente</div>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Tipo de local">{sel(["local", "tpLocal"], { "1": "Estabelecimento do empregador no Brasil", "3": "Estabelecimento de terceiros", "4": "Via pública", "5": "Área rural", "9": "Outros" })}</Field>
            <Field label="Logradouro" className="sm:col-span-2">{inp(["local", "dscLograd"])}</Field>
            <Field label="Número">{inp(["local", "nrLograd"])}</Field>
            <Field label="Bairro">{inp(["local", "bairro"])}</Field>
            <Field label="CEP">{inp(["local", "cep"], { maxLength: 8 })}</Field>
            <Field label="Município (IBGE)">{inp(["local", "codMunic"], { maxLength: 7 })}</Field>
            <Field label="UF">{sel(["local", "uf"], ufs)}</Field>
            <Field label="CNPJ do local (estabelecimento)">{inp(["local", "cnpjLocal"])}</Field>
          </div>
          <div className="font-medium text-navy-900">Atestado médico</div>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Data do atendimento">{inp(["atestado", "dtAtendimento"], { type: "date" })}</Field>
            <Field label="Hora (HHMM)">{inp(["atestado", "hrAtendimento"], { maxLength: 4 })}</Field>
            <Field label="Duração do tratamento (dias)">{inp(["atestado", "durTrat"], { inputMode: "numeric" })}</Field>
            <Field label="CID (ex.: S610)">{inp(["atestado", "codCID"], { maxLength: 4 })}</Field>
            <Field label="Natureza da lesão (Tabela 17)">{inp(["atestado", "dscLesao"], { maxLength: 9 })}</Field>
            <Field label="Diagnóstico provável" className="sm:col-span-3">{inp(["atestado", "diagProvavel"])}</Field>
            {chk(["atestado", "indInternacao"], "Houve internação")}
            {chk(["atestado", "indAfast"], "Afastamento indicado")}
            <Field label="Médico emitente" className="sm:col-span-2">{inp(["atestado", "nmEmit"])}</Field>
            <Field label="Conselho">{sel(["atestado", "ideOC"], { "1": "CRM", "2": "CRO", "3": "RMS" })}</Field>
            <Field label="Número no conselho">{inp(["atestado", "nrOC"])}</Field>
            <Field label="UF">{sel(["atestado", "ufOC"], ufs)}</Field>
          </div>
        </>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} disabled={!emp} onClick={save}>Salvar</Button></div>
      </div>
    </Modal>
  );
}
