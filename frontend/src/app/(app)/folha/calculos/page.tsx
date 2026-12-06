"use client";
import { FileDown, Plus, Trash2 } from "lucide-react";
import React, { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { RESCISAO, RUN_KINDS, RunBadge, competence } from "@/components/payroll";
import { CompanyPage } from "@/components/shell";
import { Alert, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, cx, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, money, today } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="folha.ver">{(cid) => <Runs cid={cid} />}</CompanyPage>;
}

function Runs({ cid }: { cid: number }) {
  const { can } = useApp();
  const [year, setYear] = useState(String(new Date().getFullYear()));
  const list = useData<any[]>(() => api(`/companies/${cid}/payroll-runs`, { query: { year } }), [cid, year]);
  const settings = useData<any>(() => api(`/companies/${cid}/payroll-settings`), [cid]);
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const items = list.data || [];

  return (
    <div>
      <PageHeader title="Cálculos da folha" subtitle="Folha mensal, férias, 13º salário e rescisões, com contabilização automática no fechamento."
        actions={can("folha.editar") && <Button onClick={() => setCreating(true)}><Plus size={16} /> Novo cálculo</Button>} />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      {settings.data && !settings.data.configurado && (
        <div className="mb-3"><Alert tone="amber">Os encargos patronais (INSS, RAT/FAP e terceiros) desta empresa ainda não foram conferidos.
          Revise em <a className="underline" href="/folha/configuracao">Folha &gt; Configuração</a> antes de fechar uma folha.</Alert></div>
      )}
      <Card>
        <div className="mb-3 flex gap-2">
          <Input type="number" aria-label="Ano" className="w-32" value={year} onChange={(e) => setYear(e.target.value)} />
        </div>
        {list.error && <Alert>{list.error}</Alert>}
        {list.loading && !list.data ? <Loading /> : !items.length ? <Empty>Nenhum cálculo neste ano.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Competência</th><th className={th}>Cálculo</th><th className={th}>Pagamento</th><th className={th + " text-right"}>Pessoas</th>
              <th className={th + " text-right"}>Proventos</th><th className={th + " text-right"}>Líquido</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{items.map((r) => (
              <tr key={r.id}>
                <td className={td}>{competence(r.competencia)}</td>
                <td className={td}>{r.tipo_nome}{r.parametros.funcionario && <div className="text-xs text-slate-500">{r.parametros.funcionario}{r.parametros.tipo_nome && ` · ${r.parametros.tipo_nome}`}</div>}</td>
                <td className={td + " whitespace-nowrap"}>{date(r.pagamento)}</td>
                <td className={td + " text-right"}>{r.funcionarios}</td>
                <td className={td + " text-right"}><Money value={r.totais.proventos} /></td>
                <td className={td + " text-right"}><Money value={r.totais.liquido} /></td>
                <td className={td}><RunBadge s={r.situacao} />{r.lancamento && <div className="text-xs text-slate-500">Lançamento nº {r.lancamento}</div>}</td>
                <td className={td + " text-right"}><button className="text-navy-700 hover:underline" onClick={() => setOpen(r.id)}>Abrir</button></td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {creating && <NewRun cid={cid} onClose={() => setCreating(false)} onDone={(r) => { setCreating(false); setMsg(null); list.refresh(); setOpen(r.id); }} />}
      {open && <RunDetail cid={cid} id={open} onClose={() => { setOpen(null); list.refresh(); }} onMessage={(m) => { setMsg(m); list.refresh(); }} />}
    </div>
  );
}

function nextMonth5(comp: string) {
  const [y, m] = comp.split("-").map(Number);
  const d = new Date(y, m, 5);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-05`;
}

function NewRun({ cid, onClose, onDone }: { cid: number; onClose: () => void; onDone: (r: any) => void }) {
  const emps = useData<any[]>(() => api(`/companies/${cid}/employees`), [cid]);
  const now = today();
  const [f, setF] = useState<any>({ kind: "MENSAL", month: now.slice(0, 7), payment_date: nextMonth5(now.slice(0, 7)), employee_id: "",
    inicio: now, dias: "30", abono_dias: "0", data_desligamento: now, tipo: "SEM_JUSTA_CAUSA", aviso: "INDENIZADO", replicar: true });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const perEmployee = f.kind === "FERIAS" || f.kind === "RESCISAO";
  const empregados = (emps.data || []).filter((e) => e.tipo === "EMPREGADO" && e.situacao !== "DESLIGADO");

  async function save() {
    setErr(null); setBusy(true);
    const body: any = { kind: f.kind, payment_date: f.payment_date, params: {} };
    if (!perEmployee) body.competence = `${f.month}-01`;
    if (f.kind === "MENSAL") body.params = { replicar: f.replicar };
    if (f.kind === "FERIAS") body.params = { employee_id: Number(f.employee_id), inicio: f.inicio, dias: Number(f.dias), abono_dias: Number(f.abono_dias) };
    if (f.kind === "RESCISAO") body.params = { employee_id: Number(f.employee_id), data_desligamento: f.data_desligamento, tipo: f.tipo, aviso: f.aviso };
    try { onDone(await api(`/companies/${cid}/payroll-runs`, { body })); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open onClose={onClose} title="Novo cálculo">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Tipo de cálculo"><Select value={f.kind} onChange={set("kind")}>{Object.entries(RUN_KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        {!perEmployee && <Field label="Competência" hint={f.kind === "DECIMO_SEGUNDA" ? "A 2ª parcela é da competência de dezembro." : f.kind === "DECIMO_PRIMEIRA" ? "Paga até 30 de novembro; os avos contam até o mês escolhido." : undefined}>
          <Input type="month" value={f.month} onChange={set("month")} /></Field>}
        {f.kind === "MENSAL" && (
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1" checked={f.replicar} onChange={(e) => setF({ ...f, replicar: e.target.checked })} />
            <span>Replicar a folha anterior
              <span className="block text-xs text-slate-500">Copia horas extras, faltas, vale-transporte, adiantamento e demais rubricas do último cálculo mensal
                do sistema ou, se não houver, da última folha importada do eSocial. Salário, pró-labore, INSS e IRRF são recalculados. Confira os valores que mudam de um mês para o outro.</span></span>
          </label>
        )}
        {perEmployee && <Field label="Empregado"><Select value={f.employee_id} onChange={set("employee_id")}><option value="">Selecione</option>
          {empregados.map((e) => <option key={e.id} value={e.id}>{e.matricula} · {e.nome}</option>)}</Select></Field>}
        {f.kind === "FERIAS" && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Início do gozo"><Input type="date" value={f.inicio} onChange={set("inicio")} /></Field>
            <Field label="Dias de gozo"><Input type="number" min={5} max={30} value={f.dias} onChange={set("dias")} /></Field>
            <Field label="Abono pecuniário (dias)"><Input type="number" min={0} max={10} value={f.abono_dias} onChange={set("abono_dias")} /></Field>
          </div>
        )}
        {f.kind === "RESCISAO" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Data do desligamento"><Input type="date" value={f.data_desligamento} onChange={set("data_desligamento")} /></Field>
            <Field label="Motivo"><Select value={f.tipo} onChange={set("tipo")}>{Object.entries(RESCISAO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
            <Field label="Aviso prévio" className="sm:col-span-2"><Select value={f.aviso} onChange={set("aviso")}>
              <option value="INDENIZADO">Indenizado (pago pela empresa)</option>
              <option value="TRABALHADO">Trabalhado ou dispensado</option>
              {f.tipo === "PEDIDO_DEMISSAO" && <option value="DESCONTADO">Não cumprido pelo empregado (descontar)</option>}
            </Select></Field>
          </div>
        )}
        <Field label="Data de pagamento"><Input type="date" value={f.payment_date} onChange={set("payment_date")} /></Field>
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Calcular</Button></div>
      </div>
    </Modal>
  );
}

function RunDetail({ cid, id, onClose, onMessage }: { cid: number; id: number; onClose: () => void; onMessage: (m: string) => void }) {
  const { can } = useApp();
  const d = useData<any>(() => api(`/companies/${cid}/payroll-runs/${id}`), [cid, id]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [inputs, setInputs] = useState<any | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [reopen, setReopen] = useState<string | null>(null);
  const [discard, setDiscard] = useState(false);
  const r = d.data;
  const draft = r?.situacao === "RASCUNHO";

  async function act(key: string, fn: () => Promise<any>, m?: string) {
    setErr(null); setBusy(key);
    try {
      const res = await fn();
      if (res && res.id) d.setData(res); else d.refresh();
      if (m) onMessage(m);
      return true;
    } catch (e: any) { setErr(e.message); return false; } finally { setBusy(null); }
  }

  const base = `/companies/${cid}/payroll-runs/${id}`;
  return (
    <Modal open wide onClose={onClose} title={r ? `${r.tipo_nome} · ${competence(r.competencia)}` : "Cálculo"}>
      {d.error && <Alert>{d.error}</Alert>}
      {!r ? <Loading /> : (
        <div className="space-y-4 text-sm">
          {err && <Alert>{err}</Alert>}
          <div className="flex flex-wrap items-center gap-3">
            <RunBadge s={r.situacao} />
            <span>Pagamento em {date(r.pagamento)}</span>
            {r.parametros.funcionario && <span>{r.parametros.funcionario}{r.parametros.tipo_nome && ` · ${r.parametros.tipo_nome}`}</span>}
            {r.lancamento && <span className="text-slate-600">Contabilizado no lançamento nº {r.lancamento}</span>}
          </div>
          {r.parametros.replicada && (
            <Alert tone={r.parametros.replicada.funcionarios ? "blue" : "amber"}>
              {r.parametros.replicada.funcionarios
                ? <>Lançamentos de {r.parametros.replicada.funcionarios} funcionário(s) copiados da folha de {r.parametros.replicada.competencia}
                  {r.parametros.replicada.origem === "ESOCIAL" ? " importada do eSocial" : " calculada no sistema"}. Confira horas extras, faltas e adiantamentos antes de fechar.</>
                : <>Não havia folha anterior (calculada no sistema ou importada do eSocial) para replicar: informe os lançamentos de cada funcionário.</>}
              {r.parametros.replicada.avisos?.length > 0 && <ul className="mt-1 list-disc pl-4 text-xs">{r.parametros.replicada.avisos.map((a: string, i: number) => <li key={i}>Não copiado: {a}</li>)}</ul>}
            </Alert>
          )}
          <div className="grid gap-2 sm:grid-cols-4">
            <Tot k="Proventos" v={r.totais.proventos} /><Tot k="Descontos" v={r.totais.descontos} /><Tot k="Líquido a pagar" v={r.totais.liquido} />
            <Tot k="INSS retido" v={r.totais.inss_empregados} /><Tot k="IRRF retido" v={r.totais.irrf} />
            <Tot k="INSS patronal" v={r.totais.inss_patronal} /><Tot k="FGTS" v={r.totais.fgts} />
          </div>
          <div className="flex flex-wrap gap-2">
            {draft && can("folha.editar") && <Button variant="secondary" loading={busy === "recalc"} onClick={() => act("recalc", () => api(`${base}/recalculate`, { method: "POST" }))}>Recalcular</Button>}
            {draft && can("folha.fechar") && <Button loading={busy === "close"} onClick={() => act("close", () => api(`${base}/close`, { method: "POST" }), "Cálculo fechado e contabilizado.")}>Fechar e contabilizar</Button>}
            {!draft && can("folha.fechar") && reopen === null && <Button variant="secondary" onClick={() => setReopen("")}>Reabrir</Button>}
            {r.funcionarios > 0 && <a className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-navy-900 hover:bg-slate-50"
              href={`/api${base}/payslips.pdf`} download><FileDown size={16} /> Recibos (PDF)</a>}
            {draft && can("folha.editar") && !discard && <Button variant="ghost" onClick={() => setDiscard(true)}><Trash2 size={16} /> Descartar rascunho</Button>}
          </div>
          {reopen !== null && (
            <div className="space-y-2 rounded-lg border border-red-200 bg-red-50 p-3">
              <div className="font-medium text-red-800">Reabrir cálculo</div>
              <p className="text-red-800">O lançamento contábil será estornado (nada é apagado) e o cálculo volta a rascunho.{r.tipo === "RESCISAO" && " O empregado volta a ficar ativo."}</p>
              <Field label="Motivo (mínimo 10 caracteres)"><Textarea rows={2} value={reopen} onChange={(e) => setReopen(e.target.value)} /></Field>
              <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setReopen(null)}>Voltar</Button>
                <Button variant="danger" disabled={reopen.trim().length < 10} loading={busy === "reopen"}
                  onClick={async () => { if (await act("reopen", () => api(`${base}/reopen`, { body: { reason: reopen } }), "Cálculo reaberto; lançamento estornado.")) setReopen(null); }}>Confirmar</Button></div>
            </div>
          )}
          {discard && (
            <div className="space-y-2 rounded-lg border border-red-200 bg-red-50 p-3">
              <p className="text-red-800">Descartar este rascunho? Ele nunca foi contabilizado. A ação fica registrada na auditoria.</p>
              <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setDiscard(false)}>Voltar</Button>
                <Button variant="danger" loading={busy === "del"} onClick={async () => {
                  setBusy("del"); setErr(null);
                  try { await api(base, { method: "DELETE" }); onMessage("Rascunho descartado."); onClose(); } catch (e: any) { setErr(e.message); setDiscard(false); } finally { setBusy(null); }
                }}>Descartar</Button></div>
            </div>
          )}
          <Table>
            <thead><tr><th className={th}>Pessoa</th><th className={th + " text-right"}>Proventos</th><th className={th + " text-right"}>Descontos</th>
              <th className={th + " text-right"}>Líquido</th><th className={th}></th></tr></thead>
            <tbody>{r.recibos.map((s: any) => (
              <React.Fragment key={s.id}>
                <tr>
                  <td className={td}><div className="font-medium">{s.funcionario.matricula} · {s.funcionario.nome}</div><div className="text-xs text-slate-500">{s.funcionario.cargo}</div></td>
                  <td className={td + " text-right"}><Money value={s.proventos} /></td>
                  <td className={td + " text-right"}><Money value={s.descontos} /></td>
                  <td className={td + " text-right font-medium"}><Money value={s.liquido} /></td>
                  <td className={td + " whitespace-nowrap text-right"}>
                    <div className="flex flex-col items-end gap-1">
                      <button className="text-navy-700 hover:underline" onClick={() => setExpanded(expanded === s.id ? null : s.id)}>{expanded === s.id ? "Ocultar" : "Ver recibo"}</button>
                      {draft && can("folha.editar") && <button className="text-navy-700 hover:underline" onClick={() => setInputs(s)}>Lançamentos</button>}
                    </div>
                  </td>
                </tr>
                {expanded === s.id && <tr><td colSpan={5} className="border-b border-slate-100 bg-slate-50 p-3"><Slip s={s} /></td></tr>}
              </React.Fragment>))}</tbody>
          </Table>
        </div>
      )}
      {inputs && r && <Inputs cid={cid} run={r} slip={inputs} onClose={() => setInputs(null)}
        onSaved={(res) => { d.setData(res); setInputs(null); }} />}
    </Modal>
  );
}

function Tot({ k, v }: { k: string; v: string }) {
  return <div className="rounded-lg bg-slate-50 px-3 py-2"><div className="text-xs text-slate-500">{k}</div><div className="font-semibold text-navy-900">{money(v)}</div></div>;
}

function Slip({ s }: { s: any }) {
  const tipo: Record<string, string> = { P: "Provento", D: "Desconto", I: "Informativo" };
  return (
    <div className="space-y-3">
      <Table>
        <thead><tr><th className={th}>Código</th><th className={th}>Rubrica</th><th className={th}>Referência</th><th className={th}>Tipo</th><th className={th + " text-right"}>Valor</th></tr></thead>
        <tbody>{s.rubricas.map((i: any, n: number) => (
          <tr key={n} className={cx(i.tipo === "I" && "text-slate-500")}>
            <td className={td}>{i.codigo}</td><td className={td}>{i.descricao}</td><td className={td}>{i.referencia}</td><td className={td}>{tipo[i.tipo]}</td>
            <td className={td + " text-right"}><span className={cx(i.tipo === "D" && "text-neg")}><Money value={i.valor} /></span></td>
          </tr>))}</tbody>
      </Table>
      {s.memoria?.length > 0 && (
        <div>
          <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Memória de cálculo</div>
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-slate-700">{s.memoria.map((m: string, n: number) => <li key={n}>{m}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

function ExtraList({ title, list, setList, flags }: { title: string; list: Extra[]; setList: (l: Extra[]) => void; flags: boolean }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between"><div className="font-medium text-navy-900">{title}</div>
        <Button variant="ghost" onClick={() => setList([...list, { descricao: "", valor: "", inss: true, irrf: true, fgts: true }])}><Plus size={14} /> Adicionar</Button></div>
      {list.map((x, n) => {
        const upd = (p: Partial<Extra>) => setList(list.map((y, m) => (m === n ? { ...y, ...p } : y)));
        return (
          <div key={n} className="grid items-center gap-2 sm:grid-cols-[1fr_8rem_auto_auto]">
            <Input placeholder="Descrição" value={x.descricao} onChange={(e) => upd({ descricao: e.target.value })} />
            <Input placeholder="Valor" inputMode="decimal" value={x.valor} onChange={(e) => upd({ valor: e.target.value })} />
            {flags ? <div className="flex gap-3 text-xs">
              {(["inss", "irrf", "fgts"] as const).map((k) => <label key={k} className="flex items-center gap-1"><input type="checkbox" checked={x[k]} onChange={(e) => upd({ [k]: e.target.checked })} /> {k.toUpperCase()}</label>)}
            </div> : <span />}
            <button className="text-xs text-neg hover:underline" onClick={() => setList(list.filter((_, m) => m !== n))}>Remover</button>
          </div>
        );
      })}
    </div>
  );
}

type Extra = { descricao: string; valor: string; inss: boolean; irrf: boolean; fgts: boolean };

function Inputs({ cid, run, slip, onClose, onSaved }: { cid: number; run: any; slip: any; onClose: () => void; onSaved: (r: any) => void }) {
  const i = slip.lancamentos || {};
  const socio = slip.funcionario.tipo === "SOCIO";
  const kind = run.tipo;
  const fields: [string, string, string?][] = [];
  if (kind === "MENSAL" && !socio) fields.push(
    ["horas_extras_50", "Horas extras 50% (horas)"], ["horas_extras_100", "Horas extras 100% (horas)"],
    ["feriados", "Feriados no mês (para o DSR)", "Domingos já são contados."], ["faltas_dias", "Faltas (dias)"],
    ["vale_transporte_custo", "Custo do vale-transporte (R$)", "Desconto de até 6% do salário."], ["adiantamento", "Adiantamento pago (R$)"]);
  if (kind === "FERIAS" || kind === "DECIMO_PRIMEIRA" || kind === "DECIMO_SEGUNDA" || kind === "RESCISAO")
    fields.push(["media_variaveis", "Média mensal de variáveis (R$)", "Horas extras, comissões e adicionais habituais."]);
  if (kind === "RESCISAO") fields.push(
    ["saldo_fgts", "Saldo da conta do FGTS para fins rescisórios (R$)", "Consulte o extrato da Caixa; base da multa."],
    ["periodos_vencidos", "Períodos de férias vencidos", "Em branco: usa o controle de férias do sistema."]);
  const allowExtras = kind === "MENSAL" || kind === "RESCISAO";
  const [f, setF] = useState<any>(Object.fromEntries(fields.map(([k]) => [k, i[k] ?? ""])));
  const [prov, setProv] = useState<Extra[]>(i.outros_proventos || []);
  const [desc, setDesc] = useState<Extra[]>(i.outros_descontos || []);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    setErr(null); setBusy(true);
    const inputs: any = {};
    for (const [k] of fields) if (String(f[k]).trim() !== "") inputs[k] = String(f[k]).replace(",", ".");
    if (allowExtras) {
      const clean = (l: Extra[]) => l.filter((x) => x.descricao.trim() && Number(String(x.valor).replace(",", ".")) > 0).map((x) => ({ ...x, valor: String(x.valor).replace(",", ".") }));
      if (prov.length) inputs.outros_proventos = clean(prov);
      if (desc.length) inputs.outros_descontos = clean(desc);
    }
    try { onSaved(await api(`/companies/${cid}/payroll-runs/${run.id}/payslips/${slip.funcionario.id}`, { method: "PUT", body: { inputs } })); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title={`Lançamentos · ${slip.funcionario.nome}`}>
      <div className="space-y-4 text-sm">
        {err && <Alert>{err}</Alert>}
        {!fields.length && !allowExtras && <p className="text-slate-500">Este cálculo não tem lançamentos variáveis.</p>}
        {fields.length > 0 && <div className="grid gap-3 sm:grid-cols-2">
          {fields.map(([k, label, hint]) => <Field key={k} label={label} hint={hint}><Input inputMode="decimal" value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>)}
        </div>}
        {allowExtras && <ExtraList title="Outros proventos" list={prov} setList={setProv} flags />}
        {allowExtras && <ExtraList title="Outros descontos" list={desc} setList={setDesc} flags={false} />}
        {allowExtras && <p className="text-xs text-slate-500">Marque em quais bases (INSS, IRRF, FGTS) cada provento incide. Ex.: comissões incidem em todas; reembolsos em nenhuma.</p>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Salvar e recalcular</Button></div>
      </div>
    </Modal>
  );
}
