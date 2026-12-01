"use client";
import { KeyRound, MonitorSmartphone, Upload } from "lucide-react";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { Alert, Badge, Button, Card, Empty, Field, Input, Loading, Modal, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { cnpj, date, dateTime } from "@/lib/format";

const ACOES: Record<string, string> = {
  cadastro: "Cadastro", assinatura: "Assinatura de eventos", transmissao: "Transmissão ao eSocial", consulta: "Consulta de lote",
  desativacao: "Desativação",
};

function doc(v: string | null) {
  if (!v) return "—";
  return v.length === 14 ? cnpj(v) : `CPF ${v.slice(0, 3)}.${v.slice(3, 6)}.${v.slice(6, 9)}-${v.slice(9)}`;
}

export default function Page() {
  const { canOffice } = useApp();
  if (!canOffice("certificados.gerenciar"))
    return <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">Seu perfil não permite gerenciar certificados digitais.</div>;
  return <Certificates />;
}

function Certificates() {
  const d = useData<any>(() => api("/certificates"), []);
  const [mode, setMode] = useState<null | "pfx" | "windows">(null);
  const [uses, setUses] = useState<any | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const done = (m: string) => { setMode(null); setMsg(m); d.refresh(); };

  async function deactivate(c: any) {
    if (!window.confirm(`Desativar o certificado "${c.nome}"? O arquivo e a senha guardados serão descartados; o histórico de uso permanece.`)) return;
    setErr(null);
    try { await api(`/certificates/${c.id}/deactivate`, { method: "POST" }); done("Certificado desativado."); } catch (e: any) { setErr(e.message); }
  }

  return (
    <div>
      <PageHeader title="Certificados digitais" subtitle="Certificados A1 usados para assinar e transmitir os eventos do eSocial."
        actions={<div className="flex gap-2">
          <Button variant="secondary" onClick={() => setMode("windows")}><MonitorSmartphone size={16} /> Usar certificado instalado no Windows</Button>
          <Button onClick={() => setMode("pfx")}><Upload size={16} /> Enviar arquivo .pfx</Button>
        </div>} />
      {msg && <Alert tone="green">{msg}</Alert>}
      {(err || d.error) && <Alert>{err || d.error}</Alert>}
      <Card>
        {!d.data ? <Loading /> : !d.data.certificados.length ? <Empty>Nenhum certificado cadastrado.</Empty> : (
          <Table>
            <thead><tr><th className={th}>Certificado</th><th className={th}>Titular</th><th className={th}>Origem</th><th className={th}>Validade</th><th className={th}>Situação</th><th className={th}></th></tr></thead>
            <tbody>{d.data.certificados.map((c: any) => (
              <tr key={c.id}>
                <td className={td}><div className="font-medium">{c.nome}</div><div className="text-xs text-slate-500">{c.empresa ? c.empresa.razao_social : "Do escritório (procurador)"}</div></td>
                <td className={td}>{c.titular}<div className="text-xs text-slate-500">{doc(c.documento)}</div></td>
                <td className={td}>{c.origem === "WINDOWS" ? "Windows (repositório pessoal)" : "Arquivo .pfx criptografado"}</td>
                <td className={td + " whitespace-nowrap"}>{date(c.valido_de)} a {date(c.valido_ate)}</td>
                <td className={td}>{!c.ativo ? <Badge>Desativado</Badge> : <Badge tone={c.alerta}>{c.situacao}</Badge>}</td>
                <td className={td + " whitespace-nowrap text-right"}>
                  <button className="text-navy-700 hover:underline" onClick={() => setUses(c)}>Histórico de uso</button>
                  {c.ativo && <button className="ml-3 text-red-700 hover:underline" onClick={() => deactivate(c)}>Desativar</button>}
                </td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
      <p className="mt-3 max-w-3xl text-xs text-slate-500">A senha e a chave privada nunca são exibidas nem enviadas ao navegador. O arquivo .pfx fica criptografado no banco local;
        o certificado do Windows continua no Windows e só a impressão digital é guardada aqui. Cada assinatura, transmissão e consulta fica registrada.</p>
      {mode === "pfx" && <PfxForm onClose={() => setMode(null)} onDone={done} />}
      {mode === "windows" && <WindowsPicker available={d.data?.windows_disponivel} onClose={() => setMode(null)} onDone={done} />}
      {uses && <Uses cert={uses} onClose={() => setUses(null)} />}
    </div>
  );
}

function CompanySelect({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { me } = useApp();
  return (
    <Field label="Uso" hint="O certificado do escritório (procurador) pode transmitir por todas as empresas com procuração no e-CAC.">
      <Select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Do escritório (procurador)</option>
        {me.empresas.map((c) => <option key={c.id} value={c.id}>{c.razao_social}</option>)}
      </Select>
    </Field>
  );
}

function PfxForm({ onClose, onDone }: { onClose: () => void; onDone: (m: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [label, setLabel] = useState("");
  const [company, setCompany] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    if (!file) { setErr("Escolha o arquivo do certificado."); return; }
    setErr(null); setBusy(true);
    const form = new FormData();
    form.append("file", file);
    form.append("password", password);
    form.append("label", label || file.name.replace(/\.(pfx|p12)$/i, ""));
    if (company) form.append("company_id", company);
    try {
      const c = await api("/certificates/pfx", { form });
      setPassword("");
      onDone(`Certificado de ${c.titular} cadastrado (válido até ${date(c.valido_ate)}).`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open onClose={onClose} title="Enviar certificado A1 (.pfx ou .p12)">
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <Field label="Arquivo"><Input type="file" accept=".pfx,.p12,application/x-pkcs12" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
        <Field label="Senha do certificado"><Input type="password" autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        <Field label="Nome para identificar"><Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Ex.: e-CNPJ do escritório" /></Field>
        <CompanySelect value={company} onChange={setCompany} />
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={busy} onClick={save}><KeyRound size={16} /> Cadastrar</Button></div>
      </div>
    </Modal>
  );
}

function WindowsPicker({ available, onClose, onDone }: { available: boolean; onClose: () => void; onDone: (m: string) => void }) {
  const d = useData<any>(() => (available ? api("/certificates/windows") : null), [available]);
  const [pick, setPick] = useState<any | null>(null);
  const [label, setLabel] = useState("");
  const [company, setCompany] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    setErr(null); setBusy(true);
    try {
      const c = await api("/certificates/windows", { body: { thumbprint: pick.thumbprint, label: label || pick.holder_name, company_id: company ? Number(company) : null } });
      onDone(`Certificado de ${c.titular} do Windows cadastrado.`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal open wide onClose={onClose} title="Certificados instalados no Windows">
      <div className="space-y-3 text-sm">
        {!available ? (
          <Alert tone="amber">O sistema não está rodando no Windows, então não há certificados do Windows para listar. Abra o sistema pelo atalho
            “Abrir Contabil” no computador onde o certificado está instalado, ou envie o arquivo .pfx.</Alert>
        ) : (
          <>
            <p className="text-slate-600">São os certificados do repositório pessoal do Windows, os mesmos que o Chrome e o Edge usam. A chave privada continua no Windows:
              a assinatura e a transmissão são feitas pelo próprio Windows.</p>
            {(err || d.error) && <Alert>{err || d.error}</Alert>}
            {d.loading ? <Loading /> : !d.data?.certificados.length ? <Empty>Nenhum certificado com chave privada encontrado no Windows.</Empty> : (
              <Table>
                <thead><tr><th className={th}></th><th className={th}>Titular</th><th className={th}>Emissor</th><th className={th}>Validade</th></tr></thead>
                <tbody>{d.data.certificados.map((c: any) => (
                  <tr key={c.thumbprint} className={pick?.thumbprint === c.thumbprint ? "bg-navy-50" : ""}>
                    <td className={td}><input type="radio" name="cert" disabled={!c.tem_chave || c.cadastrado} checked={pick?.thumbprint === c.thumbprint} onChange={() => setPick(c)} /></td>
                    <td className={td}>{c.holder_name}<div className="text-xs text-slate-500">{doc(c.holder_doc)}{c.cadastrado && " · já cadastrado"}{!c.tem_chave && " · sem chave privada"}</div></td>
                    <td className={td + " text-xs"}>{c.issuer}</td>
                    <td className={td + " whitespace-nowrap"}>{date(c.not_after)}</td>
                  </tr>))}</tbody>
              </Table>
            )}
            {pick && (
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Nome para identificar"><Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder={pick.holder_name} /></Field>
                <CompanySelect value={company} onChange={setCompany} />
              </div>
            )}
          </>
        )}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Fechar</Button>
          {available && <Button disabled={!pick} loading={busy} onClick={save}>Usar este certificado</Button>}</div>
      </div>
    </Modal>
  );
}

function Uses({ cert, onClose }: { cert: any; onClose: () => void }) {
  const d = useData<any>(() => api(`/certificates/${cert.id}/uses`), [cert.id]);
  return (
    <Modal open wide onClose={onClose} title={`Histórico de uso · ${cert.nome}`}>
      {d.error && <Alert>{d.error}</Alert>}
      {!d.data ? <Loading /> : !d.data.usos.length ? <Empty>Nenhum uso registrado.</Empty> : (
        <Table>
          <thead><tr><th className={th}>Data</th><th className={th}>Ação</th><th className={th}>Detalhe</th><th className={th}>Usuário</th><th className={th}>Resultado</th></tr></thead>
          <tbody>{d.data.usos.map((u: any, i: number) => (
            <tr key={i}>
              <td className={td + " whitespace-nowrap"}>{dateTime(u.data)}</td><td className={td}>{ACOES[u.acao] || u.acao}</td>
              <td className={td}>{u.detalhe || "—"}</td><td className={td}>{u.usuario || "Consulta automática"}</td>
              <td className={td}>{u.sucesso ? <Badge tone="green">ok</Badge> : <Badge tone="red">falhou</Badge>}</td>
            </tr>))}</tbody>
        </Table>
      )}
    </Modal>
  );
}
