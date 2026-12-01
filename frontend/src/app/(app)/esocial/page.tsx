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

const TABS = [["pendencias", "Gerar eventos"], ["eventos", "Eventos"], ["lotes", "Lotes enviados"], ["importar", "Importar do eSocial"], ["config", "Configuração"]] as const;
type Tab = (typeof TABS)[number][0];

const SITUACAO: Record<string, [string, "gray" | "green" | "red" | "amber" | "blue"]> = {
  PENDENTE: ["Pronto para envio", "blue"], INVALIDO: ["Inválido no leiaute", "red"], ENVIADO: ["Aguardando processamento", "amber"],
  ACEITO: ["Aceito", "green"], REJEITADO: ["Rejeitado", "red"], SUBSTITUIDO: ["Substituído", "gray"],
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
          {tab === "pendencias" && <Generate cid={cid} onDone={(m) => { notify(m); setTab("eventos"); }} />}
          {tab === "eventos" && <Events cid={cid} cfg={c} onSent={(m) => { notify(m); setTab("lotes"); }} />}
          {tab === "lotes" && <Batches cid={cid} />}
          {tab === "importar" && <ImportTab cid={cid} onImported={() => cfg.refresh()} />}
          {tab === "config" && <Config cid={cid} c={c} onSaved={(d) => { cfg.setData(d); setMsg("Configuração salva."); }} onImport={() => setTab("importar")} />}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ geração

function Generate({ cid, onDone }: { cid: number; onDone: (m: string) => void }) {
  const { can } = useApp();
  const p = useData<any>(() => api(`/companies/${cid}/esocial/pending`), [cid]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const now = new Date();
  const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  const [periodo, setPeriodo] = useState(`${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, "0")}`);
  const edit = can("esocial.gerar");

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
            <Button variant="secondary" loading={busy === "S-1299"} onClick={() => gen("S-1299", { tipo: "S-1299", periodo })}>S-1299 Fechamento</Button>
          </>}
        </div>
        <p className="mt-2 text-xs text-slate-500">O S-1200 usa os cálculos fechados com competência no período; o S-1210 usa os pagamentos feitos no mês (ex.: folha de março paga em abril entra no S-1210 de abril).
          Envie o fechamento (S-1299) depois que remuneração e pagamentos forem aceitos.</p>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------ eventos

function Events({ cid, cfg, onSent }: { cid: number; cfg: any; onSent: (m: string) => void }) {
  const { can } = useApp();
  const [sit, setSit] = useState("");
  const d = useData<any>(() => api(`/companies/${cid}/esocial/events`, { query: { situacao: sit } }), [cid, sit]);
  const [open, setOpen] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const pend = (d.data?.eventos || []).filter((e: any) => e.situacao === "PENDENTE");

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
                <td className={td + " whitespace-nowrap"}><span className="font-medium">{e.tipo}</span><div className="text-xs text-slate-500">{e.nome}</div></td>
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
            {open.erros.length > 0 && <Alert>{open.erros.map((x: string, i: number) => <div key={i}>{x}</div>)}</Alert>}
            {open.situacao === "INVALIDO" && <p className="text-slate-600">Corrija o cadastro ou a folha e gere o evento de novo: a nova versão substitui esta.</p>}
            {open.situacao === "REJEITADO" && <p className="text-slate-600">Corrija a causa apontada pelo eSocial e gere o evento de novo para reenviar.</p>}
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
