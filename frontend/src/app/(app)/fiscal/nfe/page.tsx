"use client";
import { CheckCheck, FileDown, FileUp, FolderUp, KeyRound, RefreshCw, Search, Trash2 } from "lucide-react";
import React, { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { PeriodFilter } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { cnpj, date, dateTime, money } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="fiscal.ver">{(cid) => <Nfe cid={cid} />}</CompanyPage>;
}

type Tone = "gray" | "green" | "red" | "amber" | "blue";
const SYNC: Record<string, [string, Tone]> = {
  NUNCA: ["Nunca buscado", "gray"], OK: ["Em dia", "green"], ERRO: ["Com problema", "red"], AGUARDANDO: ["Bloqueado pela SEFAZ por 1 hora", "amber"],
};
const SIT: Record<string, Tone> = { AUTORIZADA: "green", CANCELADA: "red", DENEGADA: "red", SEM_PROTOCOLO: "amber" };
const MANIF: Record<string, string> = {
  CIENCIA: "Ciência da operação", CONFIRMADA: "Confirmar a operação", DESCONHECIDA: "Desconhecer a operação", NAO_REALIZADA: "Operação não realizada",
};
const PAG: Record<string, string> = {
  "01": "Dinheiro", "02": "Cheque", "03": "Cartão de crédito", "04": "Cartão de débito", "05": "Crédito loja", "10": "Vale alimentação",
  "11": "Vale refeição", "12": "Vale presente", "13": "Vale combustível", "15": "Boleto", "16": "Depósito", "17": "PIX", "18": "Transferência",
  "19": "Fidelidade/cashback", "90": "Sem pagamento", "99": "Outros",
};
const LOTE_BYTES = 40 * 1024 * 1024;
const LOTE_ARQS = 400;

function doc(v: string | null | undefined) {
  if (!v) return "";
  return v.length === 14 ? cnpj(v) : v.length === 11 ? `${v.slice(0, 3)}.***.***-${v.slice(-2)}` : v;
}

function Nfe({ cid }: { cid: number }) {
  const { can } = useApp();
  const y = new Date().getFullYear();
  const [tab, setTab] = useState<"ENTRADA" | "SAIDA">("ENTRADA");
  const [p, setP] = useState({ start: `${y}-01-01`, end: `${y}-12-31` });
  const [modelo, setModelo] = useState("");
  const [q, setQ] = useState("");
  const [busca, setBusca] = useState("");
  const cfg = useData<any>(() => api(`/companies/${cid}/nfe/config`), [cid]);
  const docs = useData<any>(() => api(`/companies/${cid}/nfe/documents`, { query: { ...p, direcao: tab, modelo: modelo || undefined, q: busca || undefined } }),
    [cid, p, tab, modelo, busca]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [warn, setWarn] = useState<string[]>([]);
  const [sel, setSel] = useState<number[]>([]);
  const [detail, setDetail] = useState<number | null>(null);
  const [manif, setManif] = useState<{ tipo: string; ids: number[]; todas?: boolean } | null>(null);

  function notify(m: string | null, e: string | null = null, w: string[] = []) {
    setMsg(m); setErr(e); setWarn(w); window.scrollTo(0, 0);
  }
  function refresh() { cfg.refresh(); docs.refresh(); setSel([]); }

  const c = cfg.data;
  const cont = c?.contagem || {};
  const nEnt = (cont.ENTRADA_55 || 0) + (cont.ENTRADA_65 || 0);
  const nSai = (cont.SAIDA_55 || 0) + (cont.SAIDA_65 || 0);
  const notas: any[] = docs.data?.notas || [];
  const manifestaveis = notas.filter((n) => n.modelo === "55" && n.situacao === "AUTORIZADA" && n.tp_nf !== "0"
    && !["CONFIRMADA", "DESCONHECIDA", "NAO_REALIZADA"].includes(n.manifestacao));

  async function excluir(n: any) {
    if (!window.confirm(`Tirar do sistema a ${n.modelo_nome} nº ${n.numero} de ${n.emitente.nome || "emitente não identificado"}? `
      + "Nada muda na SEFAZ. Use só para uma nota importada por engano.")) return;
    try { await api(`/companies/${cid}/nfe/documents/${n.id}`, { method: "DELETE" }); notify(`Nota nº ${n.numero} retirada do sistema.`); refresh(); }
    catch (e: any) { notify(null, e.message); }
  }

  return (
    <div>
      <PageHeader title="NF-e e NFC-e" subtitle="Notas de mercadoria da empresa, separadas em entradas (compras, devoluções recebidas) e saídas (vendas, NFC-e), lidas de arquivos XML ou buscadas na SEFAZ com o certificado A1 da empresa." />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      {err && <div className="mb-3"><Alert>{err}</Alert></div>}
      {warn.length > 0 && <div className="mb-3"><Alert tone="amber">{warn.slice(0, 8).map((w) => <div key={w}>{w}</div>)}
        {warn.length > 8 && <div>… e mais {warn.length - 8} aviso(s).</div>}</Alert></div>}

      <div className="mb-4 flex gap-1 border-b border-slate-200" role="tablist">
        {([["ENTRADA", "Entradas", nEnt], ["SAIDA", "Saídas", nSai]] as const).map(([k, l, n]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => { setTab(k); setSel([]); }}
            className={cx("-mb-px whitespace-nowrap border-b-2 px-4 py-2 text-sm", tab === k ? "border-navy-700 font-medium text-navy-900" : "border-transparent text-slate-500 hover:text-slate-800")}>
            {l} <span className="ml-1 rounded-full bg-slate-100 px-2 text-xs text-slate-600">{n}</span></button>))}
      </div>

      <div className="mb-4 grid gap-4 lg:grid-cols-2">
        {tab === "ENTRADA" ? (
          <Sefaz cid={cid} cfg={c} canEdit={can("fiscal.editar")} onResult={(m, e, w) => { notify(m, e, w); refresh(); }}
            onCiencia={() => setManif({ tipo: "CIENCIA", ids: [], todas: true })} />
        ) : (
          <Card title="De onde vêm as saídas">
            <div className="space-y-2 text-sm text-slate-600">
              <p>A SEFAZ não devolve ao emitente as notas que ele mesmo emitiu, e a NFC-e (modelo 65) não é distribuída por ela. Por isso as saídas entram pelos
                arquivos XML: exporte do seu emissor de NF-e ou do sistema do caixa (PDV) os XMLs autorizados do período, de preferência com os cancelamentos, e
                envie ao lado. Pode mandar a pasta inteira ou um .zip.</p>
              <p>Notas canceladas ficam na lista marcadas como canceladas e não entram nos totais.</p>
            </div>
          </Card>
        )}
        {can("fiscal.editar") && <Files cid={cid} onDone={(m, w) => { notify(m, null, w); refresh(); }} onError={(e) => notify(null, e)} />}
      </div>

      {manif && <Manifest cid={cid} m={manif} onClose={() => setManif(null)} onDone={(m, w) => { setManif(null); notify(m, null, w); refresh(); }} />}
      {detail && <Detail cid={cid} id={detail} canEdit={can("fiscal.editar")} onClose={() => setDetail(null)}
        onManifest={(tipo, id) => { setDetail(null); setManif({ tipo, ids: [id] }); }} />}

      <Card>
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <PeriodFilter start={p.start} end={p.end} onChange={(start, end) => setP({ start, end })} />
          <div className="w-44"><Field label="Modelo"><Select value={modelo} onChange={(e) => setModelo(e.target.value)}>
            <option value="">NF-e e NFC-e</option><option value="55">Só NF-e (55)</option><option value="65">Só NFC-e (65)</option></Select></Field></div>
          <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); setBusca(q.trim()); }}>
            <div className="w-72"><Field label="Buscar"><Input value={q} placeholder="Número, chave, CNPJ ou nome" onChange={(e) => setQ(e.target.value)} /></Field></div>
            <Button variant="secondary" type="submit"><Search size={16} /></Button>
          </form>
          {tab === "ENTRADA" && can("fiscal.editar") && sel.length > 0 && (
            <div className="ml-auto flex flex-wrap items-end gap-2">
              <span className="text-sm text-slate-600">{sel.length} selecionada(s):</span>
              <Select className="w-56" value="" onChange={(e) => e.target.value && setManif({ tipo: e.target.value, ids: sel })}>
                <option value="">Manifestar…</option>
                {Object.entries(MANIF).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
              </Select>
            </div>)}
        </div>
        {docs.error && <Alert>{docs.error}</Alert>}
        {docs.loading && !docs.data ? <Loading /> : !notas.length ? (
          <Empty>{tab === "ENTRADA" ? "Nenhuma nota de entrada no período. Busque na SEFAZ ou envie os XMLs." : "Nenhuma nota de saída no período. Envie os XMLs exportados do emissor ou do PDV."}</Empty>
        ) : (
          <div className="space-y-4">
            <Totais t={docs.data.totais} />
            {docs.data.limitado && <Alert tone="amber">Mostrando as 5.000 notas mais recentes. Diminua o período para ver todas.</Alert>}
            <Table>
              <thead><tr>
                {tab === "ENTRADA" && can("fiscal.editar") && <th className={th}>
                  <input type="checkbox" aria-label="Selecionar todas" checked={sel.length > 0 && sel.length === manifestaveis.length}
                    onChange={(e) => setSel(e.target.checked ? manifestaveis.map((n) => n.id) : [])} /></th>}
                <th className={th}>Nº / série</th><th className={th}>Emissão</th><th className={th}>Modelo</th>
                <th className={th}>{tab === "ENTRADA" ? "Fornecedor (emitente)" : "Cliente (destinatário)"}</th>
                <th className={th}>Natureza / CFOP</th><th className={th + " text-right"}>Valor da nota</th><th className={th}>Situação</th><th className={th}></th>
              </tr></thead>
              <tbody>{notas.map((n) => {
                // Contraparte: o fornecedor nas entradas e o cliente nas saídas (nota de entrada emitida pela própria empresa: o destinatário).
                const parte = (tab === "ENTRADA") === (n.tp_nf !== "0") ? n.emitente : n.destinatario;
                return (
                  <tr key={n.id} className={n.situacao === "CANCELADA" ? "text-slate-400" : ""}>
                    {tab === "ENTRADA" && can("fiscal.editar") && <td className={td}>
                      {manifestaveis.includes(n) && <input type="checkbox" aria-label={`Selecionar nota ${n.numero}`} checked={sel.includes(n.id)}
                        onChange={(e) => setSel(e.target.checked ? [...sel, n.id] : sel.filter((x) => x !== n.id))} />}</td>}
                    <td className={td}><button className="font-medium text-navy-700 hover:underline" onClick={() => setDetail(n.id)}>{n.numero}</button>
                      <span className="text-xs text-slate-500"> / {n.serie}</span></td>
                    <td className={td}>{date(n.data)}</td>
                    <td className={td}><Badge tone={n.modelo === "65" ? "blue" : "gray"}>{n.modelo_nome}</Badge></td>
                    <td className={td}>{parte.nome || (tab === "SAIDA" ? "Consumidor não identificado" : "")} <span className="text-xs text-slate-500">{doc(parte.documento)}</span>
                      {tab === "ENTRADA" && n.tp_nf === "0" && <div className="text-xs text-slate-500">Nota de entrada emitida pela própria empresa</div>}</td>
                    <td className={td}>{n.natureza || (n.completo ? "" : <span className="text-xs text-amber-700">Só o resumo (falta a ciência)</span>)}
                      {n.cfops.length > 0 && <div className="text-xs text-slate-500">CFOP {n.cfops.join(", ")}</div>}</td>
                    <td className={td + " text-right"}>{money(n.valor_total)}</td>
                    <td className={td}><Badge tone={SIT[n.situacao] || "gray"}>{n.situacao_nome}</Badge>
                      {n.manifestacao_nome && <div className="text-xs text-slate-500">{n.manifestacao_nome}</div>}</td>
                    <td className={td + " whitespace-nowrap text-right"}>
                      <a className="inline-flex items-center gap-1 text-navy-700 hover:underline" href={`/api/companies/${cid}/nfe/documents/${n.id}/xml`}><FileDown size={14} /> XML</a>
                      {can("fiscal.editar") && <button className="ml-3 inline-flex items-center text-slate-400 hover:text-red-600" title="Tirar do sistema" onClick={() => excluir(n)}><Trash2 size={14} /></button>}
                    </td>
                  </tr>);
              })}</tbody>
            </Table>
          </div>
        )}
      </Card>
    </div>
  );
}

function Totais({ t }: { t: any }) {
  const box = (l: string, v: React.ReactNode) => <div className="rounded border border-slate-200 px-3 py-2"><div className="text-xs text-slate-500">{l}</div><div className="font-medium">{v}</div></div>;
  return (
    <div>
      <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
        {box("Notas", <>{t.quantidade} <span className="text-xs font-normal text-slate-500">({t.nfe} NF-e, {t.nfce} NFC-e)</span></>)}
        {box("Valor total", <Money value={t.valor_total} />)}
        {box("ICMS", <Money value={t.icms} />)}
        {box("ICMS ST", <Money value={t.icms_st} />)}
        {box("IPI", <Money value={t.ipi} />)}
      </div>
      <p className="mt-1 text-xs text-slate-500">Totais do período sem as notas canceladas ou denegadas. Os impostos vêm do XML; nas notas que só têm o resumo da SEFAZ eles aparecem depois da ciência.</p>
    </div>
  );
}

function Sefaz({ cid, cfg: c, canEdit, onResult, onCiencia }: { cid: number; cfg: any; canEdit: boolean; onResult: (m: string | null, e: string | null, w: string[]) => void; onCiencia: () => void }) {
  const [busy, setBusy] = useState(false);
  const [chave, setChave] = useState("");
  const [busyKey, setBusyKey] = useState(false);
  const liberado = !c?.proxima_busca_permitida || new Date(c.proxima_busca_permitida) <= new Date();

  async function sync() {
    setBusy(true);
    try {
      const r = await api(`/companies/${cid}/nfe/sync`, { method: "POST" });
      const txt = `${r.novas} nota(s) nova(s), ${r.completadas} completada(s) com o XML e ${r.eventos} evento(s) recebidos da SEFAZ. ${r.mensagem || ""}`
        + (r.resumos_sem_manifestacao ? ` ${r.resumos_sem_manifestacao} nota(s) só com o resumo: dê ciência para a SEFAZ liberar o XML completo.` : "");
      if (r.situacao === "ERRO") onResult(null, r.mensagem, r.erros || []); else onResult(txt, null, r.erros || []);
    } catch (e: any) { onResult(null, e.message, []); } finally { setBusy(false); }
  }
  async function porChave() {
    setBusyKey(true);
    try {
      const r = await api(`/companies/${cid}/nfe/fetch-key`, { body: { chave } });
      onResult(r.novas || r.completadas ? `Nota recebida da SEFAZ${r.completo ? " com o XML completo" : " (só o resumo: dê ciência para receber o XML)"}.`
        : "A nota já estava no sistema.", null, r.erros || []);
      setChave("");
    } catch (e: any) { onResult(null, e.message, []); } finally { setBusyKey(false); }
  }

  return (
    <Card title="Busca na SEFAZ (notas recebidas)" actions={canEdit && c && (
      <Button loading={busy} onClick={sync} disabled={!c.certificado || !liberado} title={!liberado ? "Aguarde o horário liberado pela SEFAZ" : undefined}>
        <RefreshCw size={16} /> Buscar notas novas</Button>)}>
      {!c ? <Loading /> : (
        <div className="space-y-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={SYNC[c.situacao]?.[1] || "gray"}>{SYNC[c.situacao]?.[0] || c.situacao}</Badge>
            <span className="text-slate-600">{c.ambiente_nome}</span>
            {c.ultima_busca && <span className="text-slate-500">· última busca {dateTime(c.ultima_busca)}</span>}
          </div>
          {c.mensagem && <p className="text-slate-600">{c.mensagem}</p>}
          {!liberado && <p className="text-amber-700">Próxima busca liberada em {dateTime(c.proxima_busca_permitida)}. A SEFAZ bloqueia a empresa por 1 hora se consultar antes.</p>}
          <p className="text-slate-600">Certificado: {c.certificado ? <>{c.certificado.nome} ({c.certificado.titular})
            {!c.certificado.valido && <> <Badge tone="red">{c.certificado.situacao}</Badge></>}</> : <b>{c.certificado_erro || "nenhum"}</b>}</p>
          <p className="text-xs text-slate-500">A SEFAZ entrega as NF-e emitidas contra o CNPJ da empresa nos últimos 90 dias, primeiro só o resumo. O XML completo vem
            depois da "ciência da operação", que o sistema registra na SEFAZ por você. Precisa ser o e-CNPJ da própria empresa (procuração não vale). Último NSU lido: {c.ultimo_nsu}.</p>
          {canEdit && c.resumos_sem_manifestacao > 0 && (
            <div className="rounded border border-amber-200 bg-amber-50 p-2">
              <p className="mb-2 text-amber-800">{c.resumos_sem_manifestacao} nota(s) só com o resumo. Dar ciência registra na SEFAZ que a empresa sabe da nota (não confirma
                a compra) e libera o XML completo na próxima busca.</p>
              <Button variant="secondary" onClick={onCiencia}><CheckCheck size={16} /> Dar ciência em todas</Button>
            </div>)}
          {canEdit && (
            <details className="rounded border border-slate-200 p-2">
              <summary className="cursor-pointer text-sm font-medium">Buscar uma nota pela chave de acesso</summary>
              <div className="mt-2 space-y-2">
                <p className="text-xs text-slate-500">Para uma NF-e de fornecedor que não veio na busca (até 90 dias). A SEFAZ permite {20} consultas por chave por hora; restam {c.consultas_chave_restantes}.</p>
                <div className="flex gap-2"><Input value={chave} inputMode="numeric" placeholder="44 números" onChange={(e) => setChave(e.target.value)} />
                  <Button variant="secondary" loading={busyKey} disabled={chave.replace(/\D/g, "").length !== 44} onClick={porChave}><KeyRound size={16} /> Buscar</Button></div>
              </div>
            </details>)}
          {canEdit && <Settings cid={cid} cfg={c} onSaved={() => onResult(null, null, [])} />}
        </div>
      )}
    </Card>
  );
}

function Settings({ cid, cfg, onSaved }: { cid: number; cfg: any; onSaved: () => void }) {
  const list = useData<any>(() => api(`/companies/${cid}/nfe/certificates`), [cid]);
  const [f, setF] = useState({ environment: String(cfg.ambiente), certificate_id: cfg.certificado_id ? String(cfg.certificado_id) : "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setErr(null); setBusy(true);
    try {
      await api(`/companies/${cid}/nfe/config`, { method: "PUT", body: { environment: Number(f.environment), certificate_id: f.certificate_id ? Number(f.certificate_id) : null } });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <details className="rounded border border-slate-200 p-2">
      <summary className="cursor-pointer text-sm font-medium">Certificado e ambiente</summary>
      <div className="mt-2 space-y-2">
        {err && <Alert>{err}</Alert>}
        <Field label="Certificado (e-CNPJ da empresa)" hint="Sem escolha, usa o e-CNPJ da empresa já usado na NFS-e ou no eSocial.">
          <Select value={f.certificate_id} onChange={(e) => setF({ ...f, certificate_id: e.target.value })}>
            <option value="">Automático (e-CNPJ da empresa)</option>
            {(list.data?.certificados || []).map((c: any) => <option key={c.id} value={c.id} disabled={!c.valido}>{c.nome} · {c.titular} ({c.origem === "WINDOWS" ? "instalado no Windows" : "arquivo .pfx"}){!c.valido ? ` · ${c.situacao}` : ""}</option>)}
          </Select>
        </Field>
        <Field label="Ambiente" hint="Trocar de ambiente recomeça a leitura do NSU zero.">
          <Select value={f.environment} onChange={(e) => setF({ ...f, environment: e.target.value })}>
            <option value="1">Produção (notas reais)</option><option value="2">Homologação (testes)</option>
          </Select>
        </Field>
        <div className="flex justify-end"><Button variant="secondary" loading={busy} onClick={save}>Salvar</Button></div>
      </div>
    </details>
  );
}

function Files({ cid, onDone, onError }: { cid: number; onDone: (m: string, warn: string[]) => void; onError: (e: string) => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState("");
  const dirProps = { webkitdirectory: "", directory: "" } as unknown as React.InputHTMLAttributes<HTMLInputElement>;

  function pick(list: FileList | null) {
    setFiles(Array.from(list || []).filter((f) => /\.(xml|zip)$/i.test(f.name)));
  }
  async function send() {
    if (!files.length) { onError("Escolha os arquivos .xml ou .zip (ou uma pasta com eles)."); return; }
    // Vários lotes para não passar do limite de 50 MB por envio.
    const lotes: File[][] = [];
    let atual: File[] = [], tam = 0;
    for (const f of files) {
      if (atual.length && (tam + f.size > LOTE_BYTES || atual.length >= LOTE_ARQS)) { lotes.push(atual); atual = []; tam = 0; }
      atual.push(f); tam += f.size;
    }
    if (atual.length) lotes.push(atual);
    const tot: any = { novas: 0, completadas: 0, existentes: 0, eventos: 0, outra_empresa: 0, entradas: 0, saidas: 0, nfce: 0, erros: [] as string[] };
    setBusy(true);
    try {
      for (let i = 0; i < lotes.length; i++) {
        setProg(lotes.length > 1 ? `Enviando parte ${i + 1} de ${lotes.length}…` : "");
        const form = new FormData();
        lotes[i].forEach((f) => form.append("files", f, (f as any).webkitRelativePath || f.name));
        const r = await api(`/companies/${cid}/nfe/files`, { form });
        Object.keys(tot).forEach((k) => { if (k === "erros") tot.erros.push(...(r.erros || [])); else tot[k] += r[k] || 0; });
      }
      onDone(`${tot.novas} nota(s) nova(s): ${tot.entradas} de entrada e ${tot.saidas} de saída (${tot.nfce} NFC-e). `
        + `${tot.existentes} já existiam${tot.completadas ? `, ${tot.completadas} resumo(s) completado(s)` : ""}, ${tot.eventos} evento(s) (cancelamentos e outros)`
        + `${tot.outra_empresa ? `, ${tot.outra_empresa} de outra empresa (ignoradas)` : ""}.`, tot.erros);
      setFiles([]);
    } catch (e: any) { onError(e.message); } finally { setBusy(false); setProg(""); }
  }
  return (
    <Card title="Importar XML (entradas e saídas)">
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">XMLs de NF-e e NFC-e autorizadas (nfeProc) e dos eventos de cancelamento, avulsos, em .zip ou uma pasta inteira. O sistema separa sozinho
          entradas e saídas pelo CNPJ da empresa e ignora notas de outras empresas e as repetidas.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Arquivos (.xml ou .zip)"><Input type="file" multiple accept=".xml,.zip" onChange={(e) => pick(e.target.files)} /></Field>
          <Field label="Ou uma pasta"><Input type="file" {...dirProps} onChange={(e) => pick(e.target.files)} /></Field>
        </div>
        <div className="flex items-center justify-end gap-3">
          {files.length > 0 && <span className="text-slate-500">{files.length} arquivo(s) escolhido(s)</span>}
          {prog && <span className="text-slate-500">{prog}</span>}
          <Button variant="secondary" loading={busy} onClick={send}>{files.length > 1 ? <FolderUp size={16} /> : <FileUp size={16} />} Ler arquivos</Button>
        </div>
      </div>
    </Card>
  );
}

function Manifest({ cid, m, onClose, onDone }: { cid: number; m: { tipo: string; ids: number[]; todas?: boolean }; onClose: () => void; onDone: (msg: string, w: string[]) => void }) {
  const [just, setJust] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const textos: Record<string, string> = {
    CIENCIA: "Registra na SEFAZ que a empresa tomou conhecimento da nota. Não confirma nem recusa a compra, e libera o XML completo na próxima busca.",
    CONFIRMADA: "Confirma na SEFAZ que a operação aconteceu e a mercadoria foi recebida. É a manifestação final e não pode ser trocada depois.",
    DESCONHECIDA: "Informa à SEFAZ que a empresa não reconhece esta nota (emitida contra o CNPJ sem que houvesse compra). É manifestação final.",
    NAO_REALIZADA: "Informa à SEFAZ que a operação foi combinada mas não aconteceu (mercadoria recusada ou devolvida sem nota, por exemplo). É manifestação final.",
  };
  async function send() {
    setErr(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/nfe/manifest`, { body: { tipo: m.tipo, ids: m.ids, todas_pendentes: !!m.todas, justificativa: just || null } });
      onDone(`${MANIF[m.tipo]}: ${r.registradas} nota(s) registrada(s) na SEFAZ.${m.tipo !== "CONFIRMADA" && r.registradas ? " Busque as notas novas depois do horário liberado para receber os XMLs completos." : ""}`, r.erros || []);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={onClose} title={`${MANIF[m.tipo]}${m.todas ? " em todas as notas só com resumo" : ` (${m.ids.length} nota(s))`}`}>
      <div className="space-y-3 text-sm">
        {err && <Alert>{err}</Alert>}
        <p className="text-slate-600">{textos[m.tipo]}</p>
        <p className="text-xs text-slate-500">O evento é assinado com o certificado da empresa e enviado ao Ambiente Nacional da NF-e.</p>
        {m.tipo === "NAO_REALIZADA" && <Field label="Justificativa" hint="De 15 a 255 caracteres"><Textarea rows={2} value={just} onChange={(e) => setJust(e.target.value)} /></Field>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Voltar</Button>
          <Button loading={busy} disabled={m.tipo === "NAO_REALIZADA" && just.trim().length < 15} onClick={send}>Enviar à SEFAZ</Button></div>
      </div>
    </Modal>
  );
}

function Detail({ cid, id, canEdit, onClose, onManifest }: { cid: number; id: number; canEdit: boolean; onClose: () => void; onManifest: (tipo: string, id: number) => void }) {
  const d = useData<any>(() => api(`/companies/${cid}/nfe/documents/${id}`), [cid, id]);
  const n = d.data;
  const v = (l: string, x: any) => x !== null && x !== undefined && <div><span className="text-slate-500">{l}: </span><Money value={x} /></div>;
  const podeManifestar = n && canEdit && n.direcao === "ENTRADA" && n.modelo === "55" && n.situacao === "AUTORIZADA" && !["CONFIRMADA", "DESCONHECIDA", "NAO_REALIZADA"].includes(n.manifestacao);
  return (
    <Modal open wide onClose={onClose} title={n ? `${n.modelo_nome} nº ${n.numero} / série ${n.serie}` : "Nota"}>
      {d.error ? <Alert>{d.error}</Alert> : !n ? <Loading /> : (
        <div className="space-y-4 text-sm">
          <div className="grid gap-3 sm:grid-cols-2">
            <div><div className="text-xs uppercase text-slate-500">Emitente</div>{n.emitente.nome} <span className="text-slate-500">{doc(n.emitente.documento)} {n.emitente.uf}</span></div>
            <div><div className="text-xs uppercase text-slate-500">Destinatário</div>{n.destinatario.nome || (n.completo ? "Não identificado (consumidor)" : "A empresa")} <span className="text-slate-500">{doc(n.destinatario.documento)}</span></div>
            <div><div className="text-xs uppercase text-slate-500">Emissão</div>{dateTime(n.emissao)} · {n.natureza || "natureza não informada no resumo"}</div>
            <div><div className="text-xs uppercase text-slate-500">Situação</div><Badge tone={SIT[n.situacao] || "gray"}>{n.situacao_nome}</Badge>
              {n.manifestacao_nome && <span className="ml-2 text-slate-600">{n.manifestacao_nome}</span>}
              {n.protocolo && <span className="ml-2 text-xs text-slate-500">protocolo {n.protocolo}</span>}</div>
          </div>
          <div className="break-all font-mono text-xs text-slate-500">Chave {n.chave}</div>
          {!n.completo && <Alert tone="amber">A SEFAZ mandou só o resumo desta nota. Dê ciência da operação para receber o XML completo (itens e impostos) na próxima busca.</Alert>}
          {n.itens.length > 0 && (
            <Table>
              <thead><tr><th className={th}>Item</th><th className={th}>Produto</th><th className={th}>NCM</th><th className={th}>CFOP</th>
                <th className={th + " text-right"}>Qtd.</th><th className={th + " text-right"}>Unitário</th><th className={th + " text-right"}>Total</th><th className={th + " text-right"}>ICMS</th></tr></thead>
              <tbody>{n.itens.map((i: any) => (
                <tr key={i.item}><td className={td}>{i.item}</td><td className={td}>{i.descricao}<div className="text-xs text-slate-500">{i.codigo}</div></td>
                  <td className={td}>{i.ncm}</td><td className={td}>{i.cfop}</td><td className={td + " text-right"}>{Number(i.quantidade || 0).toLocaleString("pt-BR")} {i.unidade}</td>
                  <td className={td + " text-right"}>{money(i.valor_unitario)}</td><td className={td + " text-right"}>{money(i.valor)}</td><td className={td + " text-right"}>{i.icms ? money(i.icms) : ""}</td></tr>))}</tbody>
            </Table>)}
          <div className="grid gap-1 sm:grid-cols-3">
            {v("Produtos", n.valor_produtos)}{v("Frete", n.valor_frete)}{v("Desconto", n.valor_desconto)}{v("ICMS", n.valor_icms)}{v("ICMS ST", n.valor_icms_st)}
            {v("IPI", n.valor_ipi)}{v("PIS", n.valor_pis)}{v("COFINS", n.valor_cofins)}
            <div className="font-medium"><span className="text-slate-500">Total da nota: </span><Money value={n.valor_total} /></div>
          </div>
          {n.pagamentos.length > 0 && <div><span className="text-slate-500">Pagamento: </span>{n.pagamentos.map((x: any) => `${PAG[x.forma] || x.forma} ${money(x.valor)}`).join(" · ")}</div>}
          {n.duplicatas.length > 0 && <div><span className="text-slate-500">Duplicatas: </span>{n.duplicatas.map((x: any) => `${x.numero || ""} venc. ${date(x.vencimento)} ${money(x.valor)}`).join(" · ")}</div>}
          {n.informacoes && <div className="whitespace-pre-wrap text-xs text-slate-600">{n.informacoes}</div>}
          {n.eventos.length > 0 && <div><div className="text-xs uppercase text-slate-500">Eventos</div>
            {n.eventos.map((e: any, k: number) => <div key={k}>{e.descricao} · {dateTime(e.data)}{e.protocolo ? ` · protocolo ${e.protocolo}` : ""}</div>)}</div>}
          <div className="flex flex-wrap justify-end gap-2">
            {podeManifestar && Object.entries(MANIF).filter(([k]) => !(k === "CIENCIA" && n.manifestacao)).map(([k, l]) =>
              <Button key={k} variant="secondary" onClick={() => onManifest(k, n.id)}>{l}</Button>)}
            <a className="inline-flex items-center gap-1 rounded border border-slate-300 px-3 py-2 text-navy-700 hover:bg-slate-50" href={`/api/companies/${cid}/nfe/documents/${n.id}/xml`}><FileDown size={16} /> Baixar XML</a>
          </div>
        </div>
      )}
    </Modal>
  );
}
