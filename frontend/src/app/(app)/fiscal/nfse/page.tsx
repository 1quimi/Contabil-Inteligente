"use client";
import { BookCheck, FileDown, FileText, FileUp, RefreshCw } from "lucide-react";
import { useState } from "react";
import { AccountSelect } from "@/components/account-select";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, td, th } from "@/components/ui";
import { api, download } from "@/lib/api";
import { cnpj, date, dateTime, money } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="fiscal.ver">{(cid) => <Nfse cid={cid} />}</CompanyPage>;
}

const SIT: Record<string, [string, "gray" | "green" | "red" | "amber" | "blue"]> = {
  NUNCA: ["Nunca buscado", "gray"], OK: ["Em dia", "green"], ERRO: ["Com problema", "red"], AGUARDANDO: ["Aguardando o limite de consultas", "amber"],
};
const CONTAB: Record<string, "gray" | "green" | "red" | "amber" | "blue"> = {
  PENDENTE: "amber", LANCADA: "green", ERRO: "red", ESTORNADA: "gray", ATENCAO: "red", NAO_SE_APLICA: "gray", IGNORADA: "gray",
};
const DIR: Record<string, string> = { EMITIDA: "Emitida (serviço prestado)", RECEBIDA: "Recebida (serviço tomado)", TERCEIRO: "Intermediário" };

function doc(v: string | null) {
  if (!v) return "";
  return v.length === 14 ? cnpj(v) : v.length === 11 ? `${v.slice(0, 3)}.***.***-${v.slice(-2)}` : v;
}

function Nfse({ cid }: { cid: number }) {
  const { can } = useApp();
  const y = new Date().getFullYear();
  const [p, setP] = useState({ start: `${y}-01-01`, end: `${y}-12-31` });
  const [dir, setDir] = useState("");
  const cfg = useData<any>(() => api(`/companies/${cid}/nfse/config`), [cid]);
  const docs = useData<any>(() => api(`/companies/${cid}/nfse/documents`, { query: { ...p, direcao: dir || undefined } }), [cid, p, dir]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [warn, setWarn] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [posting, setPosting] = useState(false);
  const [contas, setContas] = useState(false);
  const [ignorar, setIgnorar] = useState<any>(null);
  const [pdf, setPdf] = useState<number | null>(null);
  const [reimp, setReimp] = useState<number | null>(null);

  async function reimportar(n: any) {
    if (!window.confirm(`Reimportar a NFS-e nº ${n.numero}? O sistema relê o XML guardado e faz o lançamento na contabilidade e o título no financeiro, `
      + "como numa importação nova. Se essa receita ou despesa já foi lançada de outra forma (por exemplo, pelo extrato), não reimporte.")) return;
    setErr(null); setMsg(null); setWarn([]); setReimp(n.id);
    try {
      const r = await api(`/companies/${cid}/nfse/documents/${n.id}/reimport`, { method: "POST" });
      if (r.contabil.situacao === "LANCADA") setMsg(`NFS-e nº ${n.numero} reimportada e lançada na contabilidade e no financeiro.`);
      else if (r.contabil.situacao === "ERRO") setErr(`NFS-e nº ${n.numero} reimportada, mas não lançada: ${r.contabil.mensagem}`);
      else setMsg(`NFS-e nº ${n.numero} reimportada: ${r.contabil.situacao_nome.toLowerCase()}.`);
      cfg.refresh(); docs.refresh();
    } catch (e: any) { setErr(e.message); } finally { setReimp(null); window.scrollTo(0, 0); }
  }

  async function baixarPdf(n: any) {
    setErr(null); setPdf(n.id);
    try { await download(`/companies/${cid}/nfse/documents/${n.id}/pdf`, `NFSe-${n.numero}.pdf`); }
    catch (e: any) { setErr(e.message); window.scrollTo(0, 0); } finally { setPdf(null); }
  }

  async function postPending() {
    if (!window.confirm("Reimportar as notas pendentes com competência no período escolhido? O sistema relê o XML de cada uma e faz o lançamento e o título. "
      + "Se a receita ou a despesa de alguma delas já foi lançada "
      + "de outra forma (por exemplo, classificando o extrato bancário), marque essa nota como \"Não lançar\" antes.")) return;
    setErr(null); setMsg(null); setWarn([]); setPosting(true);
    try {
      const r = await api(`/companies/${cid}/nfse/accounting/post`, { body: { start: p.start, end: p.end } });
      setMsg(`${r.lancadas} nota(s) reimportada(s) e lançada(s) na contabilidade e no financeiro.${r.erros ? ` ${r.erros} não lançada(s): veja o motivo na lista.` : ""}`);
      setWarn(r.mensagens || []);
      cfg.refresh(); docs.refresh();
    } catch (e: any) { setErr(e.message); } finally { setPosting(false); }
  }

  async function sync() {
    setErr(null); setMsg(null); setWarn([]); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/nfse/sync`, { method: "POST" });
      setWarn(r.erros || []);
      if (r.situacao === "ERRO") setErr(r.mensagem);
      else setMsg(`${r.novas} nota(s) nova(s) e ${r.eventos} evento(s) (cancelamentos) recebidos do Ambiente Nacional. ${r.mensagem || ""}`);
      cfg.refresh(); docs.refresh();
    } catch (e: any) { setErr(e.message); cfg.refresh(); } finally { setBusy(false); }
  }

  const c = cfg.data;
  return (
    <div>
      <PageHeader title="NFS-e (Ambiente Nacional)" subtitle="Notas de serviço emitidas e recebidas pela empresa, buscadas no Ambiente de Dados Nacional da NFS-e com o certificado A1 da empresa, ou lidas de arquivos XML." />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      {err && <div className="mb-3"><Alert>{err}</Alert></div>}
      {warn.length > 0 && <div className="mb-3"><Alert tone="amber">{warn.slice(0, 5).map((w) => <div key={w}>{w}</div>)}</Alert></div>}
      <div className="mb-4 grid gap-4 lg:grid-cols-2">
        <Card title="Busca no Ambiente Nacional" actions={can("fiscal.editar") && c && (
          <Button loading={busy} onClick={sync} disabled={!c.certificado}><RefreshCw size={16} /> Buscar notas novas</Button>)}>
          {!c ? <Loading /> : (
            <div className="space-y-2 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={SIT[c.situacao]?.[1] || "gray"}>{SIT[c.situacao]?.[0] || c.situacao}</Badge>
                <span className="text-slate-600">{c.ambiente_nome}</span>
                {c.ultima_busca && <span className="text-slate-500">· última busca {dateTime(c.ultima_busca)}</span>}
              </div>
              {c.mensagem && <p className="text-slate-600">{c.mensagem}</p>}
              <p className="text-slate-600">Certificado: {c.certificado ? <>{c.certificado.nome} ({c.certificado.titular}){c.certificado_do_esocial && " · o mesmo do eSocial"}
                {!c.certificado.valido && <Badge tone="red">{c.certificado.situacao}</Badge>}</> : <b>nenhum escolhido</b>}</p>
              <p className="text-xs text-slate-500">Notas guardadas: {c.contagem.EMITIDA || 0} emitida(s), {c.contagem.RECEBIDA || 0} recebida(s). Último NSU lido: {c.ultimo_nsu}.
                {c.eventos_aguardando_nota > 0 && ` ${c.eventos_aguardando_nota} evento(s) aguardando a nota correspondente.`}</p>
              {can("fiscal.editar") && <Settings cid={cid} cfg={c} onSaved={() => cfg.refresh()} />}
            </div>
          )}
        </Card>
        {can("fiscal.editar") && <Files cid={cid} onDone={(m, w) => { setMsg(m); setWarn(w); docs.refresh(); cfg.refresh(); }} />}
      </div>
      <div className="mb-4">
        <Card title="Contabilização das notas" actions={can("fiscal.editar") && <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => setContas(true)}>Contas da contabilização</Button>
          <Button loading={posting} disabled={!c?.contab_pendentes} onClick={postPending}><BookCheck size={16} /> Reimportar pendentes do período</Button></div>}>
          <div className="space-y-1 text-sm text-slate-600">
            <p>Cada nota importada (do Ambiente Nacional, por XML ou emitida pelo sistema) gera o lançamento na competência e o título no financeiro pelo valor líquido:
              serviço prestado em <b>Clientes × Receita de serviços</b>, serviço tomado em <b>Despesa × Fornecedores</b>, com ISS e tributos federais retidos em contas
              próprias. Nota cancelada ou substituída tem o título cancelado e o lançamento estornado.</p>
            <p>Dê baixa no título a partir do extrato (o recebimento ou pagamento entra no título), em vez de classificar o crédito do banco direto em receita, para não
              lançar a mesma receita duas vezes.</p>
            {c && c.contab_pendentes > 0 && <p className="text-amber-700">{c.contab_pendentes} nota(s) pendente(s) ou não lançada(s) no total (inclui as importadas antes desta
              função). Reimporte uma a uma pelo link "Reimportar" na lista ou todas as do período abaixo pelo botão acima.</p>}
          </div>
        </Card>
      </div>
      {contas && <Contas cid={cid} onClose={() => setContas(false)} />}
      {ignorar && <Ignorar cid={cid} n={ignorar} onClose={() => setIgnorar(null)} onDone={() => { setIgnorar(null); docs.refresh(); cfg.refresh(); }} />}
      <Card>
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} />
          <div className="w-64"><Field label="Notas"><Select value={dir} onChange={(e) => setDir(e.target.value)}>
            <option value="">Emitidas e recebidas</option><option value="EMITIDA">Emitidas (serviços prestados)</option><option value="RECEBIDA">Recebidas (serviços tomados)</option>
          </Select></Field></div>
        </div>
        {docs.error && <Alert>{docs.error}</Alert>}
        {docs.loading && !docs.data ? <Loading /> : !docs.data?.notas.length ? <Empty>Nenhuma nota com competência no período.</Empty> : (
          <div className="space-y-4">
            <Table>
              <thead><tr><th className={th}>Competência</th><th className={th + " text-right"}>Emitidas</th><th className={th + " text-right"}>Faturamento (serviços prestados)</th>
                <th className={th + " text-right"}>ISS das emitidas</th><th className={th + " text-right"}>Recebidas</th><th className={th + " text-right"}>Serviços tomados</th></tr></thead>
              <tbody>{docs.data.meses.map((m: any) => (
                <tr key={m.competencia}><td className={td}>{date(m.competencia).slice(3)}</td><td className={td + " text-right"}>{m.qtd_emitidas}</td>
                  <td className={td + " text-right"}><Money value={m.emitidas} /></td><td className={td + " text-right"}><Money value={m.iss_emitidas} /></td>
                  <td className={td + " text-right"}>{m.qtd_recebidas}</td><td className={td + " text-right"}><Money value={m.recebidas} /></td></tr>))}</tbody>
            </Table>
            <p className="text-xs text-slate-500">Totais sem as notas canceladas ou substituídas. O faturamento das notas emitidas alimenta o Fator R.</p>
            <Table>
              <thead><tr><th className={th}>Nº</th><th className={th}>Competência</th><th className={th}>Tipo</th><th className={th}>Prestador / tomador</th>
                <th className={th + " text-right"}>Valor dos serviços</th><th className={th}>Situação</th><th className={th}>Contabilização</th><th className={th}></th></tr></thead>
              <tbody>{docs.data.notas.map((n: any) => (
                <tr key={n.id}>
                  <td className={td}>{n.numero}<div className="text-xs text-slate-500">{dateTime(n.emissao)}</div></td>
                  <td className={td}>{date(n.competencia)}</td>
                  <td className={td}>{DIR[n.direcao]}</td>
                  <td className={td}>{n.direcao === "EMITIDA" ? <>Tomador: {n.tomador.nome || "não identificado"} <span className="text-xs text-slate-500">{doc(n.tomador.documento)}</span></>
                    : <>Prestador: {n.emitente.nome} <span className="text-xs text-slate-500">{doc(n.emitente.documento)}</span></>}
                    {n.descricao && <div className="text-xs text-slate-500">{n.descricao.slice(0, 120)}</div>}</td>
                  <td className={td + " text-right"}>{money(n.valor_servicos)}</td>
                  <td className={td}>{n.situacao === "NORMAL" ? <Badge tone="green">Normal</Badge> : <Badge tone="red">{n.situacao === "CANCELADA" ? "Cancelada" : "Substituída"}</Badge>}</td>
                  <td className={td}><Badge tone={CONTAB[n.contabil.situacao] || "gray"}>{n.contabil.situacao_nome}</Badge>
                    {n.contabil.mensagem && <div className="max-w-xs text-xs text-slate-500">{n.contabil.mensagem}</div>}
                    {can("fiscal.editar") && <div className="flex flex-wrap gap-x-3">
                      {(["PENDENTE", "ERRO", "IGNORADA"].includes(n.contabil.situacao)
                        || (["NAO_SE_APLICA", "ESTORNADA"].includes(n.contabil.situacao) && n.situacao === "NORMAL")) &&
                        <button className="text-xs font-medium text-navy-700 hover:underline disabled:opacity-50" disabled={reimp === n.id}
                          onClick={() => reimportar(n)}>{reimp === n.id ? "Reimportando..." : "Reimportar"}</button>}
                      {["PENDENTE", "ERRO"].includes(n.contabil.situacao) &&
                        <button className="text-xs text-navy-700 hover:underline" onClick={() => setIgnorar(n)}>Não lançar</button>}</div>}</td>
                  <td className={td + " whitespace-nowrap text-right"}>
                    <button className="inline-flex items-center gap-1 text-navy-700 hover:underline disabled:opacity-50" disabled={pdf === n.id} onClick={() => baixarPdf(n)}>
                      <FileText size={14} /> {pdf === n.id ? "Baixando..." : "PDF"}</button>
                    <a className="ml-3 inline-flex items-center gap-1 text-navy-700 hover:underline" href={`/api/companies/${cid}/nfse/documents/${n.id}/xml`}><FileDown size={14} /> XML</a></td>
                </tr>))}</tbody>
            </Table>
          </div>
        )}
      </Card>
    </div>
  );
}

function Settings({ cid, cfg, onSaved }: { cid: number; cfg: any; onSaved: () => void }) {
  const list = useData<any>(() => api(`/companies/${cid}/nfse/certificates`), [cid]);
  const [f, setF] = useState({ environment: String(cfg.ambiente), certificate_id: cfg.certificado_id ? String(cfg.certificado_id) : "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setErr(null); setBusy(true);
    try {
      await api(`/companies/${cid}/nfse/config`, { method: "PUT", body: { environment: Number(f.environment), certificate_id: f.certificate_id ? Number(f.certificate_id) : null } });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <details className="rounded border border-slate-200 p-2">
      <summary className="cursor-pointer text-sm font-medium">Certificado e ambiente</summary>
      <div className="mt-2 space-y-2">
        {err && <Alert>{err}</Alert>}
        <Field label="Certificado (e-CNPJ da empresa)" hint="O Ambiente Nacional só aceita certificado com a mesma raiz de CNPJ da empresa. Sem escolha, usa o certificado configurado no eSocial.">
          <Select value={f.certificate_id} onChange={(e) => setF({ ...f, certificate_id: e.target.value })}>
            <option value="">O mesmo do eSocial</option>
            {(list.data?.certificados || []).map((c: any) => <option key={c.id} value={c.id} disabled={!c.valido}>{c.nome} · {c.titular} ({c.origem === "WINDOWS" ? "instalado no Windows" : "arquivo .pfx"}){!c.valido ? ` · ${c.situacao}` : ""}</option>)}
          </Select>
        </Field>
        <Field label="Ambiente" hint="Trocar de ambiente recomeça a leitura do NSU zero (cada ambiente tem sua própria sequência).">
          <Select value={f.environment} onChange={(e) => setF({ ...f, environment: e.target.value })}>
            <option value="1">Produção (notas reais)</option><option value="2">Produção restrita (testes)</option>
          </Select>
        </Field>
        <div className="flex justify-end"><Button variant="secondary" loading={busy} onClick={save}>Salvar</Button></div>
      </div>
    </details>
  );
}

function Files({ cid, onDone }: { cid: number; onDone: (m: string, warn: string[]) => void }) {
  const [files, setFiles] = useState<FileList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function send() {
    if (!files?.length) { setErr("Escolha os arquivos."); return; }
    setErr(null); setBusy(true);
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    try {
      const r = await api(`/companies/${cid}/nfse/files`, { form });
      onDone(`${r.novas} nota(s) nova(s), ${r.existentes} já existente(s), ${r.eventos} evento(s)${r.outra_empresa ? `, ${r.outra_empresa} de outra empresa (ignoradas)` : ""}.`, r.erros || []);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Card title="Enviar arquivos XML">
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p className="text-slate-600">XMLs de NFS-e no padrão nacional (por exemplo, baixados do Emissor Nacional ou enviados pelo cliente), avulsos ou em .zip.
          Também aceita os XMLs de eventos de cancelamento. Notas no padrão antigo da prefeitura (ABRASF) não são lidas.</p>
        <Field label="Arquivos (.xml ou .zip, até 50 MB)"><Input type="file" multiple accept=".xml,.zip" onChange={(e) => setFiles(e.target.files)} /></Field>
        <div className="flex justify-end"><Button variant="secondary" loading={busy} onClick={send}><FileUp size={16} /> Ler arquivos</Button></div>
      </div>
    </Card>
  );
}

function Contas({ cid, onClose }: { cid: number; onClose: () => void }) {
  const cfg = useData<any>(() => api(`/companies/${cid}/nfse/accounting`), [cid]);
  const accounts = useData<any[]>(() => api(`/companies/${cid}/accounts`), [cid]);
  const [f, setF] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const data = cfg.data;
  const form = f || (data && { contas: Object.fromEntries(data.contas.map((x: any) => [x.funcao, x.conta_id])), prazo_receber: data.prazo_receber, prazo_pagar: data.prazo_pagar });
  async function save() {
    setErr(null); setBusy(true);
    try {
      await api(`/companies/${cid}/nfse/accounting`, { method: "PUT", body: { contas: form.contas, prazo_receber: Number(form.prazo_receber), prazo_pagar: Number(form.prazo_pagar) } });
      onClose();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open wide onClose={onClose} title="Contas da contabilização das NFS-e">
      {!form || !accounts.data ? <Loading /> : (
        <div className="space-y-3 text-sm">
          {err && <Alert>{err}</Alert>}
          <p className="text-xs text-slate-500">Vêm preenchidas com as contas do plano padrão. Se o cliente ou fornecedor tiver uma conta padrão no cadastro, ela é usada no lugar da
            receita ou da despesa. Contas a receber e a pagar usam as funções "Clientes" e "Fornecedores" do plano de contas.</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {data.contas.map((x: any) => (
              <Field key={x.funcao} label={x.rotulo}>
                <AccountSelect accounts={accounts.data!} value={form.contas[x.funcao]} placeholder="Nenhuma (a nota que precisar dela não é lançada)"
                  onChange={(id) => setF({ ...form, contas: { ...form.contas, [x.funcao]: id } })} />
              </Field>))}
            <Field label="Vencimento dos títulos a receber (dias após a emissão)"><Input inputMode="numeric" value={form.prazo_receber} onChange={(e) => setF({ ...form, prazo_receber: e.target.value })} /></Field>
            <Field label="Vencimento dos títulos a pagar (dias após a emissão)"><Input inputMode="numeric" value={form.prazo_pagar} onChange={(e) => setF({ ...form, prazo_pagar: e.target.value })} /></Field>
          </div>
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Salvar</Button></div>
        </div>
      )}
    </Modal>
  );
}

function Ignorar({ cid, n, onClose, onDone }: { cid: number; n: any; onClose: () => void; onDone: () => void }) {
  const [motivo, setMotivo] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function send() {
    setErr(null); setBusy(true);
    try { await api(`/companies/${cid}/nfse/documents/${n.id}/ignore`, { body: { motivo } }); onDone(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`Não lançar a NFS-e nº ${n.numero}`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p className="text-slate-600">Use quando a receita ou a despesa desta nota já foi lançada de outra forma. A nota continua no Fator R e nos relatórios fiscais.</p>
        <Field label="Motivo" hint="Mínimo de 5 caracteres"><Textarea rows={2} value={motivo} onChange={(e) => setMotivo(e.target.value)} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Voltar</Button><Button loading={busy} disabled={motivo.trim().length < 5} onClick={send}>Não lançar</Button></div>
      </div>
    </Modal>
  );
}
