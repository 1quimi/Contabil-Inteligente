"use client";
import { Download, FileUp, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Select, Table, Textarea, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime, money } from "@/lib/format";

const SIT: Record<string, [string, "gray" | "green" | "red" | "amber" | "blue"]> = {
  BAIXADO: ["Aguardando importação", "blue"], IMPORTADO: ["Importado", "green"], IGNORADO: ["Não importado", "gray"], ERRO: ["Com problema", "red"],
};

function ym(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function ImportTab({ cid, onImported }: { cid: number; onImported: () => void }) {
  const { can } = useApp();
  const jobs = useData<any>(() => api(`/companies/${cid}/esocial/import/jobs`), [cid]);
  const evs = useData<any>(() => api(`/companies/${cid}/esocial/import/events`), [cid]);
  const running = jobs.data?.buscas.find((j: any) => j.situacao === "RODANDO");
  const waiting = jobs.data?.buscas.find((j: any) => j.situacao === "PAUSADA");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<any | null>(null);

  useEffect(() => {
    if (!running && !waiting) return;
    const t = setInterval(() => { jobs.refresh(); evs.refresh(); }, running ? 3000 : 60000);
    return () => clearInterval(t);
  }, [running?.id, waiting?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function apply() {
    setErr(null); setMsg(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/esocial/import/apply`, { method: "POST" });
      setMsg(`${r.importados || 0} evento(s) importado(s) para o sistema${r.erros ? `, ${r.erros} com problema (veja abaixo)` : ""}.${cadMsg(r.cadastros)}`);
      evs.refresh(); onImported();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  const pend = evs.data?.contagem?.BAIXADO || 0;
  const probs = evs.data?.contagem?.ERRO || 0;
  return (
    <div className="space-y-4">
      {msg && <Alert tone="green">{msg}</Alert>}
      {err && <Alert>{err}</Alert>}
      <div className="grid gap-4 lg:grid-cols-2">
        {can("esocial.enviar") && <Fetch cid={cid} running={running || waiting} onStarted={() => { jobs.refresh(); evs.refresh(); }} />}
        {can("esocial.gerar") && <Files cid={cid} onDone={(m) => { setMsg(m); evs.refresh(); }} />}
      </div>
      {jobs.data?.buscas.length > 0 && <Jobs cid={cid} jobs={jobs.data.buscas} canCancel={can("esocial.enviar")} onChange={() => jobs.refresh()} />}
      <Payrolls cid={cid} onOpen={setView} key={evs.data?.contagem?.IMPORTADO || 0} />
      <Card title="Eventos encontrados" actions={<div className="flex items-center gap-2">
        <Button variant="secondary" onClick={() => evs.refresh()}><RefreshCw size={16} /> Atualizar</Button>
        {can("esocial.gerar") && <Button disabled={!(pend + probs) || !!running} loading={busy} onClick={apply}>Importar para o sistema{pend + probs ? ` (${pend + probs})` : ""}</Button>}
      </div>}>
        <p className="mb-2 text-xs text-slate-500">A importação cria ou completa a configuração, as rubricas, os funcionários (com dependentes e histórico) e guarda as folhas já enviadas
          como histórico. Cada evento importado fica marcado como já transmitido, então o sistema não o envia de novo. O que já está cadastrado aqui não é sobrescrito.</p>
        {evs.error && <Alert>{evs.error}</Alert>}
        {!evs.data ? <Loading /> : !evs.data.eventos.length ? <Empty>Nenhum evento buscado ou enviado ainda.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Evento</th><th className={th}>Resumo</th><th className={th}>Recibo</th><th className={th}>Origem</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{evs.data.eventos.map((e: any) => {
              const [l, tone] = SIT[e.situacao] || [e.situacao, "gray"];
              const r = e.resumo || {};
              return (
                <tr key={e.id}>
                  <td className={td + " whitespace-nowrap"}><span className="font-medium">{e.tipo}</span><div className="text-xs text-slate-500">{e.nome}</div></td>
                  <td className={td}>{[r.nome, r.cpf && `CPF ${r.cpf}`, r.periodo, r.cod && `rubrica ${r.cod}`, r.descricao].filter(Boolean).join(" · ") || "—"}
                    {e.mensagem && <div className={"text-xs " + (e.situacao === "ERRO" ? "text-red-700" : "text-slate-500")}>{e.mensagem}</div>}</td>
                  <td className={td + " text-xs"}>{e.recibo || "sem recibo"}</td>
                  <td className={td + " text-xs"}>{e.origem === "ESOCIAL" ? `eSocial (${e.ambiente === 1 ? "produção" : "restrita"})` : "Arquivo XML"}</td>
                  <td className={td + " whitespace-nowrap"}><Badge tone={tone}>{l}</Badge></td>
                  <td className={td + " text-right"}><a className="text-navy-700 hover:underline" href={`/api/companies/${cid}/esocial/import/events/${e.id}/xml`}>XML</a></td>
                </tr>);
            })}</tbody>
          </Table>
        )}
      </Card>
      {view && <PayrollDetail w={view} onClose={() => setView(null)} />}
    </div>
  );
}

function Fetch({ cid, running, onStarted }: { cid: number; running: any; onStarted: () => void }) {
  const now = new Date();
  const [f, setF] = useState({ ambiente: "1", inicio: ym(new Date(now.getFullYear() - 1, now.getMonth(), 1)), fim: ym(now),
    tabelas: true, trabalhadores: true, cpfs: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function go() {
    setErr(null); setBusy(true);
    try {
      await api(`/companies/${cid}/esocial/import/fetch`, { body: { ...f, periodicos: f.trabalhadores, ambiente: Number(f.ambiente), cpfs: f.cpfs.split(/[\s,;]+/).filter(Boolean) } });
      onStarted();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  const chk = (k: "tabelas" | "trabalhadores", l: string) => (
    <label className="flex items-center gap-2"><input type="checkbox" checked={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.checked })} /> {l}</label>
  );
  return (
    <Card title="Buscar no eSocial">
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p className="text-slate-600">Usa o certificado escolhido na configuração e os serviços oficiais de consulta e download. Buscar não altera nada no eSocial.</p>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Ambiente"><Select value={f.ambiente} onChange={(e) => setF({ ...f, ambiente: e.target.value })}><option value="1">Produção</option><option value="2">Produção restrita</option></Select></Field>
          <Field label="De (AAAA-MM)"><Input value={f.inicio} onChange={(e) => setF({ ...f, inicio: e.target.value })} /></Field>
          <Field label="Até (AAAA-MM)"><Input value={f.fim} onChange={(e) => setF({ ...f, fim: e.target.value })} /></Field>
        </div>
        <div className="flex flex-wrap gap-4">
          {chk("tabelas", "Tabelas (empregador, rubricas, lotação)")}{chk("trabalhadores", "Funcionários: admissões, alterações, afastamentos, desligamentos, folhas e pagamentos")}
        </div>
        {f.trabalhadores && <Field label="CPFs de outros trabalhadores (opcional)" hint="O eSocial só devolve eventos de funcionário pelo CPF. Os CPFs já cadastrados são consultados sozinhos; sem nenhum, o sistema procura os funcionários pela folha do último mês. Informe aqui quem não estiver nessa folha (por exemplo, ex-funcionários).">
          <Textarea rows={2} value={f.cpfs} onChange={(e) => setF({ ...f, cpfs: e.target.value })} placeholder="Um por linha" /></Field>}
        <p className="text-xs text-slate-500">Regras do eSocial: o download não funciona do dia 1 ao dia 7 de cada mês e cada empresa tem 10 acessos por dia.
          A busca respeita isso sozinha: usa os acessos do dia, pausa e continua no próximo dia permitido, com o sistema aberto. Nada é duplicado.</p>
        <div className="flex justify-end"><Button disabled={!!running} loading={busy} onClick={go}><Download size={16} /> {running ? (running.situacao === "PAUSADA" ? "Busca aguardando" : "Busca em andamento") : "Buscar"}</Button></div>
      </div>
    </Card>
  );
}

function Files({ cid, onDone }: { cid: number; onDone: (m: string) => void }) {
  const [files, setFiles] = useState<FileList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [warn, setWarn] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  async function send() {
    if (!files?.length) { setErr("Escolha os arquivos."); return; }
    setErr(null); setWarn([]); setBusy(true);
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    try {
      const r = await api(`/companies/${cid}/esocial/import/files`, { form });
      setWarn(r.erros || []);
      onDone(`${r.eventos} evento(s) lido(s) nos arquivos, ${r.novos} novo(s).`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Card title="Enviar arquivos XML">
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        {warn.length > 0 && <Alert tone="amber">{warn.slice(0, 5).map((w) => <div key={w}>{w}</div>)}{warn.length > 5 && <div>e mais {warn.length - 5}.</div>}</Alert>}
        <p className="text-slate-600">XMLs dos eventos exportados pelo sistema de folha anterior (um ou vários eventos por arquivo, ou um .zip com todos).
          Eventos com o recibo junto ficam marcados como já transmitidos; sem recibo, os dados entram mas o sistema não considera o evento como enviado.</p>
        <Field label="Arquivos (.xml ou .zip, até 50 MB)"><Input type="file" multiple accept=".xml,.zip" onChange={(e) => setFiles(e.target.files)} /></Field>
        <div className="flex justify-end"><Button variant="secondary" loading={busy} onClick={send}><FileUp size={16} /> Ler arquivos</Button></div>
      </div>
    </Card>
  );
}

const JOB: Record<string, [string, "gray" | "green" | "red" | "amber" | "blue"]> = {
  RODANDO: ["Em andamento", "amber"], PAUSADA: ["Aguardando o próximo dia", "blue"], CONCLUIDA: ["Concluída", "green"],
  CANCELADA: ["Cancelada", "gray"], ERRO: ["Interrompida", "red"],
};

function Jobs({ cid, jobs, canCancel, onChange }: { cid: number; jobs: any[]; canCancel: boolean; onChange: () => void }) {
  const [open, setOpen] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const j = jobs[0];
  const [label, tone] = JOB[j.situacao] || [j.situacao, "gray"];
  async function cancel() {
    if (!window.confirm("Cancelar esta busca? O que já foi baixado continua guardado.")) return;
    setErr(null); setBusy(true);
    try { await api(`/companies/${cid}/esocial/import/jobs/${j.id}/cancel`, { method: "POST" }); onChange(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Card title="Última busca no eSocial" actions={<div className="flex items-center gap-3">
      {canCancel && j.situacao === "PAUSADA" && <Button variant="secondary" loading={busy} onClick={cancel}>Cancelar busca</Button>}
      <button className="text-sm text-navy-700 hover:underline" onClick={() => setOpen(j)}>Ver registro</button>
    </div>}>
      {err && <Alert>{err}</Alert>}
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge tone={tone}>{label}</Badge>
        <span>{j.progresso}</span><span className="text-xs text-slate-500">iniciada em {dateTime(j.iniciada_em)}</span>
      </div>
      {open && (
        <Modal open wide onClose={() => setOpen(null)} title="Registro da busca">
          <div className="max-h-[60vh] space-y-1 overflow-y-auto text-xs">
            {open.registro.map((l: any, i: number) => <div key={i}><span className="text-slate-500">{dateTime(l.em)}</span> {l.msg}</div>)}
          </div>
        </Modal>
      )}
    </Card>
  );
}

function cadMsg(c: any): string {
  if (!c) return "";
  const parts = [];
  if (c.socios_cadastrados) parts.push(`${c.socios_cadastrados} sócio(s)/diretor(es) cadastrado(s) pelas folhas`);
  if (c.cadastros_completados) parts.push(`${c.cadastros_completados} cadastro(s) completado(s)`);
  if (c.folhas_vinculadas) parts.push(`${c.folhas_vinculadas} folha(s) ligada(s) ao cadastro`);
  return parts.length ? ` ${parts.join("; ")}.` : "";
}

function Payrolls({ cid, onOpen }: { cid: number; onOpen: (w: any) => void }) {
  const { can } = useApp();
  const [per, setPer] = useState<string>("");
  const [res, setRes] = useState<any | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const d = useData<any>(() => api(`/companies/${cid}/esocial/import/payrolls`, { query: { periodo: per } }), [cid, per]);
  if (!d.data?.periodos.length) return null;
  async function registrations() {
    setErr(null); setRes(null); setBusy(true);
    try {
      setRes(await api(`/companies/${cid}/esocial/import/registrations`, { method: "POST" }));
      d.refresh();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Card title="Folhas já enviadas ao eSocial (histórico importado)" actions={<div className="flex items-center gap-2">
      {can("folha.editar") && <Button variant="secondary" loading={busy} onClick={registrations}>Aproveitar cadastros das folhas</Button>}
      <Select value={d.data.periodo || ""} onChange={(e) => setPer(e.target.value)} className="w-36">
        {d.data.periodos.map((p: string) => <option key={p} value={p}>{p}</option>)}
      </Select></div>}>
      {err && <Alert>{err}</Alert>}
      {res && (
        <div className="mb-3 space-y-2">
          <Alert tone="green">{cadMsg(res).trim() || "Nenhum cadastro novo: os trabalhadores das folhas já estão cadastrados e completos."}</Alert>
          {res.avisos?.length > 0 && <Alert tone="amber"><ul className="list-disc pl-4">{res.avisos.map((a: string, i: number) => <li key={i}>{a}</li>)}</ul></Alert>}
        </div>
      )}
      <p className="mb-2 text-xs text-slate-500">Valores exatamente como foram enviados ao eSocial pelo sistema anterior; não são recalculados nem contabilizados.
        Eles servem para cadastrar sócios e diretores (com nome, nascimento e pró-labore informados nas folhas), completar cadastros, repetir a folha
        anterior em um novo cálculo e compor a folha dos últimos 12 meses no Fator R.</p>
      {!d.data.trabalhadores.length ? <Empty>Nada neste período.</Empty> : (
        <Table>
          <thead><tr><th className={th}>Trabalhador</th><th className={th + " text-right"}>Proventos</th><th className={th + " text-right"}>Descontos</th><th className={th + " text-right"}>Líquido pago</th><th className={th}></th></tr></thead>
          <tbody>{d.data.trabalhadores.map((w: any, i: number) => (
            <tr key={i}>
              <td className={td}>{w.nome}<div className="text-xs text-slate-500">{w.cpf}</div></td>
              <td className={td + " text-right"}>{w.demonstrativos.length ? money(w.proventos) : "—"}</td>
              <td className={td + " text-right"}>{w.demonstrativos.length ? money(w.descontos) : "—"}</td>
              <td className={td + " text-right"}>{w.pagamentos.length ? money(w.pagamentos.reduce((s: number, p: any) => s + Number(p.liquido || 0), 0)) : "—"}</td>
              <td className={td + " text-right"}><button className="text-navy-700 hover:underline" onClick={() => onOpen(w)}>Detalhes</button></td>
            </tr>))}</tbody>
        </Table>
      )}
    </Card>
  );
}

function PayrollDetail({ w, onClose }: { w: any; onClose: () => void }) {
  return (
    <Modal open wide onClose={onClose} title={`${w.nome}${w.cpf ? ` · ${w.cpf}` : ""}`}>
      <div className="space-y-3 text-sm">
        {w.demonstrativos.map((dm: any) => (
          <div key={dm.id}>
            <div className="mb-1 font-medium">Demonstrativo {dm.id} {dm.recibo && <span className="text-xs text-slate-500">· recibo {dm.recibo}</span>}</div>
            <Table>
              <thead><tr><th className={th}>Rubrica</th><th className={th}>Tipo</th><th className={th + " text-right"}>Qtd.</th><th className={th + " text-right"}>Valor</th></tr></thead>
              <tbody>{dm.itens.map((it: any, i: number) => (
                <tr key={i}><td className={td}>{it.codigo} · {it.descricao}</td><td className={td}>{it.tipo === "1" ? "Provento" : it.tipo === "2" ? "Desconto" : "Informativa"}</td>
                  <td className={td + " text-right"}>{it.quantidade || ""}</td><td className={td + " text-right"}>{money(it.valor)}</td></tr>))}</tbody>
            </Table>
          </div>
        ))}
        {w.pagamentos.length > 0 && (
          <div>
            <div className="mb-1 font-medium">Pagamentos (S-1210)</div>
            <Table>
              <thead><tr><th className={th}>Data</th><th className={th}>Referência</th><th className={th}>Demonstrativo</th><th className={th + " text-right"}>Líquido</th></tr></thead>
              <tbody>{w.pagamentos.map((p: any, i: number) => (
                <tr key={i}><td className={td}>{p.data}</td><td className={td}>{p.referencia}</td><td className={td}>{p.dm_dev}</td><td className={td + " text-right"}>{money(p.liquido)}</td></tr>))}</tbody>
            </Table>
          </div>
        )}
      </div>
    </Modal>
  );
}
