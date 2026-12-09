"use client";
import { Plus } from "lucide-react";
import React, { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CONTRATO, PARENTESCO, StatusBadge } from "@/components/payroll";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, Money, PageHeader, Select, Table, Textarea, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { amount, date, today } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="folha.ver">{(cid) => <Employees cid={cid} />}</CompanyPage>;
}

function Employees({ cid }: { cid: number }) {
  const { can } = useApp();
  const [f, setF] = useState({ situacao: "", q: "" });
  const list = useData<any[]>(() => api(`/companies/${cid}/employees`, { query: f }), [cid, f]);
  const [creating, setCreating] = useState(false);
  const [detail, setDetail] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const items = list.data || [];
  const canEdit = can("folha.editar");

  return (
    <div>
      <PageHeader title="Funcionários e sócios" subtitle="Cadastro, dependentes e histórico contratual e salarial."
        actions={canEdit && <Button onClick={() => setCreating(true)}><Plus size={16} /> Novo cadastro</Button>} />
      {msg && <div className="mb-3"><Alert tone="green">{msg}</Alert></div>}
      <Card>
        <div className="mb-3 grid gap-2 sm:grid-cols-3">
          <Select aria-label="Situação" value={f.situacao} onChange={(e) => setF({ ...f, situacao: e.target.value })}>
            <option value="">Todas as situações</option><option value="ATIVO">Ativos</option><option value="AFASTADO">Afastados</option><option value="DESLIGADO">Desligados</option>
          </Select>
          <Input className="sm:col-span-2" placeholder="Nome ou matrícula" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        </div>
        {list.error && <Alert>{list.error}</Alert>}
        {list.loading && !list.data ? <Loading /> : !items.length ? <Empty>Nenhum funcionário ou sócio cadastrado.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Matrícula</th><th className={th}>Nome</th><th className={th}>Cargo</th><th className={th}>Admissão</th>
              <th className={th + " text-right"}>Salário</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{items.map((e) => (
              <tr key={e.id}>
                <td className={td}>{e.matricula}</td>
                <td className={td}><div className="font-medium">{e.nome}</div><div className="text-xs text-slate-500">{e.tipo === "SOCIO" ? "Sócio (pró-labore)" : CONTRATO[e.contrato]} · CPF {e.cpf}</div></td>
                <td className={td}>{e.cargo}</td>
                <td className={td + " whitespace-nowrap"}>{date(e.admissao)}</td>
                <td className={td + " text-right"}><Money value={e.salario} /></td>
                <td className={td}><StatusBadge s={e.situacao} /></td>
                <td className={td + " text-right"}><button className="text-navy-700 hover:underline" onClick={() => setDetail(e.id)}>Abrir</button></td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      {creating && <EmployeeForm cid={cid} onClose={() => setCreating(false)} onDone={(m) => { setMsg(m); setCreating(false); list.refresh(); }} />}
      {detail && <EmployeeDetail cid={cid} id={detail} canEdit={canEdit} onClose={() => setDetail(null)} onChanged={(m) => { setMsg(m); list.refresh(); }} />}
    </div>
  );
}

function EmployeeForm({ cid, emp, onClose, onDone }: { cid: number; emp?: any; onClose: () => void; onDone: (m: string) => void }) {
  const ccs = useData<any[]>(() => api(`/companies/${cid}/cost-centers`), [cid]);
  const editing = !!emp;
  const [f, setF] = useState<any>(emp ? {
    name: emp.nome, pis: emp.pis || "", birth_date: emp.nascimento || "", email: emp.email || "", contract_type: emp.contrato,
    contract_end: emp.fim_contrato || "", cbo: emp.cbo || "", weekly_hours: emp.jornada_semanal, cost_center_id: emp.centro_custo?.id || "",
    bank_info: emp.dados_bancarios || "", notes: emp.observacoes || "",
  } : {
    kind: "EMPREGADO", registration: "", name: "", cpf: "", pis: "", birth_date: "", email: "", admission_date: today(),
    contract_type: "INDETERMINADO", contract_end: "", job_title: "", cbo: "", salary: "", weekly_hours: "44", cost_center_id: "", bank_info: "", notes: "",
  });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const socio = (emp?.tipo || f.kind) === "SOCIO";

  async function save() {
    setErr(null); setBusy(true);
    const body: any = { ...f };
    for (const k of ["pis", "birth_date", "email", "contract_end", "cbo", "bank_info", "notes"]) body[k] = body[k] || null;
    body.cost_center_id = f.cost_center_id ? Number(f.cost_center_id) : null;
    if (socio) delete body.contract_type;
    try {
      if (editing) await api(`/companies/${cid}/employees/${emp.id}`, { method: "PATCH", body });
      else await api(`/companies/${cid}/employees`, { body });
      onDone(editing ? "Cadastro atualizado." : "Cadastro criado.");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title={editing ? `Editar cadastro de ${emp.nome}` : "Novo funcionário ou sócio"}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="grid gap-3 sm:grid-cols-3">
          {!editing && <Field label="Tipo"><Select value={f.kind} onChange={set("kind")}><option value="EMPREGADO">Empregado (CLT)</option><option value="SOCIO">Sócio (pró-labore)</option></Select></Field>}
          {!editing && <Field label="Matrícula"><Input value={f.registration} onChange={set("registration")} /></Field>}
          <Field label="Nome completo" className={editing ? "sm:col-span-3" : ""}><Input value={f.name} onChange={set("name")} /></Field>
          {!editing && <Field label="CPF"><Input inputMode="numeric" value={f.cpf} onChange={set("cpf")} /></Field>}
          <Field label="PIS/PASEP/NIT" hint="Opcional"><Input inputMode="numeric" value={f.pis} onChange={set("pis")} /></Field>
          <Field label="Nascimento"><Input type="date" value={f.birth_date} onChange={set("birth_date")} /></Field>
          <Field label="E-mail"><Input type="email" value={f.email} onChange={set("email")} /></Field>
          {!editing && <Field label="Admissão"><Input type="date" value={f.admission_date} onChange={set("admission_date")} /></Field>}
          {!socio && <Field label="Contrato"><Select value={f.contract_type} onChange={set("contract_type")}>
            {["INDETERMINADO", "DETERMINADO", "EXPERIENCIA", "APRENDIZ"].map((k) => <option key={k} value={k}>{CONTRATO[k]}</option>)}</Select></Field>}
          {!socio && f.contract_type !== "INDETERMINADO" && <Field label="Fim do contrato"><Input type="date" value={f.contract_end} onChange={set("contract_end")} /></Field>}
          {!editing && <Field label="Cargo"><Input value={f.job_title} onChange={set("job_title")} /></Field>}
          <Field label="CBO" hint="Opcional"><Input inputMode="numeric" value={f.cbo} onChange={set("cbo")} /></Field>
          {!editing && <Field label={socio ? "Pró-labore mensal" : "Salário mensal"}><Input inputMode="decimal" value={f.salary} onChange={set("salary")} /></Field>}
          {!socio && <Field label="Jornada semanal (horas)"><Input inputMode="decimal" value={f.weekly_hours} onChange={set("weekly_hours")} /></Field>}
          <Field label="Centro de custo"><Select value={f.cost_center_id} onChange={set("cost_center_id")}><option value="">Nenhum</option>
            {ccs.data?.filter((c) => c.ativo).map((c) => <option key={c.id} value={c.id}>{c.codigo} {c.nome}</option>)}</Select></Field>
          <Field label="Dados bancários" className="sm:col-span-2" hint="Guardados criptografados."><Input value={f.bank_info} onChange={set("bank_info")} placeholder="Banco, agência, conta ou chave PIX" /></Field>
          <Field label="Observações" className="sm:col-span-3"><Textarea rows={2} value={f.notes} onChange={set("notes")} /></Field>
        </div>
        {editing && <p className="text-xs text-slate-500">Salário e cargo mudam por “Alteração contratual”, para manter o histórico.</p>}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}>Salvar</Button></div>
      </div>
    </Modal>
  );
}

function EmployeeDetail({ cid, id, canEdit, onClose, onChanged }: { cid: number; id: number; canEdit: boolean; onClose: () => void; onChanged: (m: string) => void }) {
  const d = useData<any>(() => api(`/companies/${cid}/employees/${id}`), [cid, id]);
  const [mode, setMode] = useState<null | "edit" | "contract" | "leave" | "dep" | "esocial" | "fim">(null);
  const [dep, setDep] = useState<any | null>(null);
  const e = d.data;
  const done = (m: string) => { setMode(null); setDep(null); d.refresh(); onChanged(m); };

  if (mode === "edit" && e) return <EmployeeForm cid={cid} emp={e} onClose={() => setMode(null)} onDone={done} />;
  return (
    <Modal open wide onClose={onClose} title={e ? `${e.matricula} · ${e.nome}` : "Cadastro"}>
      {d.error && <Alert>{d.error}</Alert>}
      {!e ? <Loading /> : (
        <div className="space-y-4 text-sm">
          <div className="grid gap-3 sm:grid-cols-4">
            <Info k="Situação" v={<StatusBadge s={e.situacao} />} />
            <Info k="Tipo" v={e.tipo === "SOCIO" ? "Sócio (pró-labore)" : CONTRATO[e.contrato]} />
            <Info k="Cargo" v={`${e.cargo}${e.cbo ? ` (CBO ${e.cbo})` : ""}`} />
            <Info k={e.tipo === "SOCIO" ? "Pró-labore" : "Salário"} v={<Money value={e.salario} />} />
            <Info k="CPF" v={e.cpf} />
            <Info k="PIS" v={e.pis || "—"} />
            <Info k="Admissão" v={date(e.admissao)} />
            <Info k={e.desligamento ? "Desligamento" : "Jornada semanal"} v={e.desligamento ? date(e.desligamento) : `${amount(e.jornada_semanal)} h`} />
            {e.centro_custo && <Info k="Centro de custo" v={`${e.centro_custo.codigo} ${e.centro_custo.nome}`} />}
            {e.email && <Info k="E-mail" v={e.email} />}
            {e.dados_bancarios && <Info k="Dados bancários" v={e.dados_bancarios} />}
          </div>
          {e.ferias && (
            <div className="rounded-lg bg-slate-50 p-3">
              <div className="font-medium text-navy-900">Férias</div>
              <div className="mt-1 text-slate-700">Períodos aquisitivos completos: {e.ferias.periodos_completos} · vencidos (não gozados): {e.ferias.periodos_vencidos} ·
                período atual desde {date(e.ferias.inicio_periodo_atual)} com {e.ferias.avos_proporcionais}/12 avos.</div>
            </div>
          )}
          {canEdit && e.situacao !== "DESLIGADO" && (
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setMode("edit")}>Editar cadastro</Button>
              <Button variant="secondary" onClick={() => setMode("contract")}>Alteração contratual</Button>
              <Button variant="secondary" onClick={() => setMode("leave")}>{e.situacao === "AFASTADO" ? "Registrar retorno" : "Registrar afastamento"}</Button>
              {e.tipo === "EMPREGADO" && <Button variant="secondary" onClick={() => { setDep(null); setMode("dep"); }}>Adicionar dependente</Button>}
              <Button variant="secondary" onClick={() => setMode("esocial")}>Dados do eSocial</Button>
              {e.tipo === "SOCIO" && <Button variant="secondary" onClick={() => setMode("fim")}>Encerrar sócio/diretor</Button>}
            </div>
          )}
          {mode === "contract" && <ContractChange cid={cid} e={e} onCancel={() => setMode(null)} onDone={done} />}
          {mode === "leave" && <Leave cid={cid} e={e} onCancel={() => setMode(null)} onDone={done} />}
          {mode === "esocial" && <EsocialData cid={cid} e={e} onCancel={() => setMode(null)} onDone={done} />}
          {mode === "fim" && <TsvEnd cid={cid} e={e} onCancel={() => setMode(null)} onDone={done} />}
          {mode === "dep" && <DependentForm cid={cid} e={e} dep={dep} onCancel={() => setMode(null)} onDone={done} />}
          {e.tipo === "EMPREGADO" && (
            <div>
              <div className="mb-1 font-medium text-navy-900">Dependentes</div>
              {!e.dependentes.length ? <p className="text-slate-500">Nenhum dependente.</p> : (
                <Table>
                  <thead><tr><th className={th}>Nome</th><th className={th}>Parentesco</th><th className={th}>Nascimento</th><th className={th}>IRRF</th><th className={th}></th></tr></thead>
                  <tbody>{e.dependentes.map((x: any) => (
                    <tr key={x.id}>
                      <td className={td}>{x.nome}{!x.ativo && <span className="ml-2"><Badge>Inativo</Badge></span>}<div className="text-xs text-slate-500">{x.cpf && `CPF ${x.cpf}`}</div></td>
                      <td className={td}>{PARENTESCO[x.parentesco]}</td>
                      <td className={td}>{date(x.nascimento)}</td>
                      <td className={td}>{x.irrf ? "Deduz" : "Não deduz"}</td>
                      <td className={td + " text-right"}>{canEdit && <button className="text-navy-700 hover:underline" onClick={() => { setDep(x); setMode("dep"); }}>Editar</button>}</td>
                    </tr>))}</tbody>
                </Table>
              )}
            </div>
          )}
          <div>
            <div className="mb-1 font-medium text-navy-900">Histórico</div>
            <Table>
              <thead><tr><th className={th}>Data</th><th className={th}>Evento</th><th className={th}>Descrição</th></tr></thead>
              <tbody>{e.historico.map((h: any) => (
                <tr key={h.id}><td className={td + " whitespace-nowrap"}>{date(h.data)}</td><td className={td}>{h.tipo_nome}</td><td className={td}>{h.descricao}</td></tr>))}</tbody>
            </Table>
          </div>
        </div>
      )}
    </Modal>
  );
}

function Box({ title, children, err, busy, onCancel, onSave }: { title: string; children: React.ReactNode; err: string | null; busy: boolean; onCancel: () => void; onSave: () => void }) {
  return (
    <div className="space-y-3 rounded-lg border border-slate-200 p-3">
      <div className="font-medium text-navy-900">{title}</div>
      {err && <Alert>{err}</Alert>}
      {children}
      <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onCancel}>Cancelar</Button><Button loading={busy} onClick={onSave}>Salvar</Button></div>
    </div>
  );
}

function useSubmit(onDone: (m: string) => void) {
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>, m: string) => {
    setErr(null); setBusy(true);
    try { await fn(); onDone(m); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return { err, busy, run };
}

function ContractChange({ cid, e, onCancel, onDone }: { cid: number; e: any; onCancel: () => void; onDone: (m: string) => void }) {
  const [f, setF] = useState({ date: today(), salary: e.salario, job_title: e.cargo, cbo: e.cbo || "", reason: "" });
  const s = useSubmit(onDone);
  const set = (k: string) => (ev: any) => setF({ ...f, [k]: ev.target.value });
  return (
    <Box title="Alteração contratual" err={s.err} busy={s.busy} onCancel={onCancel}
      onSave={() => s.run(() => api(`/companies/${cid}/employees/${e.id}/contract-changes`, { body: { ...f, cbo: f.cbo || null } }), "Alteração registrada no histórico.")}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Vigência"><Input type="date" value={f.date} onChange={set("date")} /></Field>
        <Field label={e.tipo === "SOCIO" ? "Pró-labore" : "Salário"}><Input inputMode="decimal" value={f.salary} onChange={set("salary")} /></Field>
        <Field label="Cargo"><Input value={f.job_title} onChange={set("job_title")} /></Field>
        <Field label="CBO"><Input value={f.cbo} onChange={set("cbo")} /></Field>
        <Field label="Motivo" className="sm:col-span-4"><Input value={f.reason} onChange={set("reason")} placeholder="Ex.: reajuste por convenção coletiva" /></Field>
      </div>
    </Box>
  );
}

function Leave({ cid, e, onCancel, onDone }: { cid: number; e: any; onCancel: () => void; onDone: (m: string) => void }) {
  const back = e.situacao === "AFASTADO";
  const [f, setF] = useState({ date: today(), reason: "", cod_mot_afast: "" });
  const s = useSubmit(onDone);
  return (
    <Box title={back ? "Retorno de afastamento" : "Afastamento"} err={s.err} busy={s.busy} onCancel={onCancel}
      onSave={() => s.run(() => api(`/companies/${cid}/employees/${e.id}/leave`, { body: { ...f, cod_mot_afast: back ? null : f.cod_mot_afast || null, afastado: !back } }), back ? "Retorno registrado." : "Afastamento registrado.")}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Data"><Input type="date" value={f.date} onChange={(ev) => setF({ ...f, date: ev.target.value })} /></Field>
        <Field label="Descrição" className="sm:col-span-3"><Input value={f.reason} onChange={(ev) => setF({ ...f, reason: ev.target.value })} /></Field>
        {!back && e.tipo === "EMPREGADO" && (
          <Field label="Motivo no eSocial (Tabela 18)" className="sm:col-span-4" hint="Necessário para gerar o evento S-2230.">
            <Select value={f.cod_mot_afast} onChange={(ev) => setF({ ...f, cod_mot_afast: ev.target.value })}>
              <option value="">Não informar agora</option>
              {Object.entries(MOTIVOS_AFAST).map(([k, v]) => <option key={k} value={k}>{k} · {v}</option>)}
            </Select>
          </Field>
        )}
      </div>
      {!back && <p className="text-xs text-slate-500">Os dias sem salário no mês devem ser lançados como faltas na folha mensal.</p>}
    </Box>
  );
}

const MOTIVOS_AFAST: Record<string, string> = {
  "01": "Acidente/doença do trabalho", "03": "Acidente/doença não relacionada ao trabalho",
  "07": "Licença para acompanhamento de membro da família enfermo", "15": "Gozo de férias",
  "17": "Licença maternidade", "21": "Licença não remunerada ou suspensão contratual",
};
const RACA: Record<string, string> = { "1": "Branca", "2": "Preta", "3": "Parda", "4": "Amarela", "5": "Indígena", "6": "Não informado" };
const EST_CIV: Record<string, string> = { "1": "Solteiro(a)", "2": "Casado(a)", "3": "Divorciado(a)", "4": "Separado(a)", "5": "Viúvo(a)" };
const GRAU: Record<string, string> = {
  "01": "Analfabeto", "02": "Até o 5º ano incompleto", "03": "5º ano completo", "04": "6º ao 9º ano incompleto",
  "05": "Fundamental completo", "06": "Médio incompleto", "07": "Médio completo", "08": "Superior incompleto",
  "09": "Superior completo", "10": "Pós-graduação", "11": "Mestrado", "12": "Doutorado",
};
const JORNADA: Record<string, string> = {
  "2": "Jornada 12x36", "3": "Jornada com horário diário fixo e folga variável", "4": "Horário diário fixo e folga fixa (domingo)",
  "5": "Horário diário fixo e folga fixa (exceto domingo)", "6": "Horário diário fixo e folga fixa (outro dia)",
  "7": "Turno ininterrupto de revezamento", "9": "Demais tipos de jornada",
};

const CATEG_SOCIO: Record<string, string> = {
  "723": "723 · Empresário, sócio ou membro de conselho", "721": "721 · Diretor não empregado, com FGTS",
  "722": "722 · Diretor não empregado, sem FGTS",
};
const MOTIVOS_TSV: Record<string, string> = {
  "01": "Exoneração do diretor não empregado sem justa causa", "02": "Término de mandato do diretor não empregado",
  "03": "Exoneração a pedido de diretor não empregado", "04": "Exoneração por culpa recíproca ou força maior",
  "05": "Morte do diretor não empregado", "06": "Exoneração por falência, encerramento ou supressão de parte da empresa",
  "07": "Mudança de CPF", "99": "Outros",
};

function TsvEnd({ cid, e, onCancel, onDone }: { cid: number; e: any; onCancel: () => void; onDone: (m: string) => void }) {
  const [f, setF] = useState({ data: today(), motivo: "" });
  const s = useSubmit(onDone);
  return (
    <Box title="Encerramento do sócio/diretor (S-2399)" err={s.err} busy={s.busy} onCancel={onCancel}
      onSave={() => s.run(() => api(`/companies/${cid}/employees/${e.id}/tsv-end`, { body: { data: f.data, motivo: f.motivo || null } }),
        "Encerramento registrado. Gere o S-2399 em eSocial › Gerar eventos.")}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Data do término"><Input type="date" value={f.data} onChange={(ev) => setF({ ...f, data: ev.target.value })} /></Field>
        <Field label="Motivo (obrigatório para diretor com FGTS)" className="sm:col-span-3">
          <Select value={f.motivo} onChange={(ev) => setF({ ...f, motivo: ev.target.value })}>
            <option value="">Não informar</option>
            {Object.entries(MOTIVOS_TSV).map(([k, v]) => <option key={k} value={k}>{k} · {v}</option>)}
          </Select>
        </Field>
      </div>
      <p className="text-xs text-slate-500">O pró-labore entra na folha mensal até o mês do término; a partir do mês seguinte deixa de ser calculado.</p>
    </Box>
  );
}

function EsocialData({ cid, e, onCancel, onDone }: { cid: number; e: any; onCancel: () => void; onDone: (m: string) => void }) {
  const d = e.esocial || {};
  const socio = e.tipo === "SOCIO";
  const [f, setF] = useState<any>({ sexo: "", raca_cor: "", est_civ: "", grau_instr: "", logradouro: "", numero: "", complemento: "", bairro: "",
    cep: "", cod_municipio: "", uf: "", telefone: "", tp_jornada: "9", dsc_jorn: "", cnpj_sindicato: "", cod_categ: socio ? "723" : "", ...d });
  const s = useSubmit(onDone);
  const set = (k: string) => (ev: any) => setF({ ...f, [k]: ev.target.value });
  const opts = (m: Record<string, string>) => [<option key="" value="">Selecione</option>, ...Object.entries(m).map(([k, v]) => <option key={k} value={k}>{v}</option>)];
  return (
    <Box title={socio ? "Dados exigidos pelo eSocial (S-2300, sócio/diretor)" : "Dados exigidos pelo eSocial (S-2200)"} err={s.err} busy={s.busy} onCancel={onCancel}
      onSave={() => s.run(() => api(`/companies/${cid}/employees/${e.id}/esocial`, { method: "PUT", body: f }), "Dados do eSocial salvos.")}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Sexo"><Select value={f.sexo} onChange={set("sexo")}>{opts({ M: "Masculino", F: "Feminino" })}</Select></Field>
        <Field label="Raça/cor"><Select value={f.raca_cor} onChange={set("raca_cor")}>{opts(RACA)}</Select></Field>
        <Field label="Estado civil"><Select value={f.est_civ} onChange={set("est_civ")}>{opts(EST_CIV)}</Select></Field>
        <Field label="Grau de instrução"><Select value={f.grau_instr} onChange={set("grau_instr")}>{opts(GRAU)}</Select></Field>
        <Field label="Logradouro" className="sm:col-span-2"><Input value={f.logradouro} onChange={set("logradouro")} /></Field>
        <Field label="Número"><Input value={f.numero} onChange={set("numero")} /></Field>
        <Field label="Complemento"><Input value={f.complemento} onChange={set("complemento")} /></Field>
        <Field label="Bairro"><Input value={f.bairro} onChange={set("bairro")} /></Field>
        <Field label="CEP"><Input value={f.cep} onChange={set("cep")} /></Field>
        <Field label="Município (código IBGE)" hint="7 dígitos"><Input value={f.cod_municipio} onChange={set("cod_municipio")} /></Field>
        <Field label="UF"><Input value={f.uf} maxLength={2} onChange={set("uf")} /></Field>
        <Field label="Telefone"><Input value={f.telefone} onChange={set("telefone")} /></Field>
        {socio ? (
          <Field label="Categoria no eSocial" className="sm:col-span-3"><Select value={f.cod_categ} onChange={set("cod_categ")}>{Object.entries(CATEG_SOCIO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        ) : (<>
          <Field label="Tipo de jornada" className="sm:col-span-3"><Select value={f.tp_jornada} onChange={set("tp_jornada")}>{Object.entries(JORNADA).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
          <Field label="Descrição da jornada" className="sm:col-span-4"><Input value={f.dsc_jorn} onChange={set("dsc_jorn")} placeholder="Ex.: segunda a sexta, das 8h às 17h, com 1h de intervalo" /></Field>
          <Field label="CNPJ do sindicato" hint="Em branco: o da configuração do eSocial"><Input value={f.cnpj_sindicato} onChange={set("cnpj_sindicato")} /></Field>
        </>)}
      </div>
      <p className="text-xs text-slate-500">Nascimento, CPF, cargo, CBO e {socio ? "pró-labore" : "salário"} vêm do cadastro principal{socio ? "" : "; os dependentes precisam de data de nascimento"}.
        Depois que a admissão (ou o início do sócio) for aceita pelo eSocial, mudanças nestes dados geram a alteração cadastral (S-2205).</p>
    </Box>
  );
}

function DependentForm({ cid, e, dep, onCancel, onDone }: { cid: number; e: any; dep: any | null; onCancel: () => void; onDone: (m: string) => void }) {
  const [f, setF] = useState<any>(dep ? { name: dep.nome, cpf: "", birth_date: dep.nascimento || "", relation: dep.parentesco, irrf: dep.irrf, active: dep.ativo }
    : { name: "", cpf: "", birth_date: "", relation: "FILHO", irrf: true, active: true });
  const s = useSubmit(onDone);
  const set = (k: string) => (ev: any) => setF({ ...f, [k]: ev.target.value });
  const body = { ...f, cpf: f.cpf || null, birth_date: f.birth_date || null };
  return (
    <Box title={dep ? `Editar dependente ${dep.nome}` : "Novo dependente"} err={s.err} busy={s.busy} onCancel={onCancel}
      onSave={() => s.run(() => dep ? api(`/companies/${cid}/employees/${e.id}/dependents/${dep.id}`, { method: "PUT", body })
        : api(`/companies/${cid}/employees/${e.id}/dependents`, { body }), "Dependente salvo.")}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Nome" className="sm:col-span-2"><Input value={f.name} onChange={set("name")} /></Field>
        <Field label="Parentesco"><Select value={f.relation} onChange={set("relation")}>{Object.entries(PARENTESCO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        <Field label="Nascimento"><Input type="date" value={f.birth_date} onChange={set("birth_date")} /></Field>
        <Field label="CPF" hint={dep ? "Deixe em branco para não informar" : "Opcional"}><Input value={f.cpf} onChange={set("cpf")} /></Field>
        <label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" checked={f.irrf} onChange={(ev) => setF({ ...f, irrf: ev.target.checked })} /> Deduz no IRRF</label>
        <label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" checked={f.active} onChange={(ev) => setF({ ...f, active: ev.target.checked })} /> Ativo</label>
      </div>
    </Box>
  );
}

function Info({ k, v }: { k: string; v: React.ReactNode }) {
  return <div><div className="text-xs text-slate-500">{k}</div><div className="font-medium">{v}</div></div>;
}
