"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Loading, PageHeader, Textarea, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime, money } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="assistente.usar">{(cid) => <Assistente cid={cid} />}</CompanyPage>;
}

const EXEMPLOS = [
  "Quais contas a pagar vencem nos próximos 7 dias?",
  "Resuma a DRE do último trimestre e compare receitas e despesas.",
  "Como está o Fator R deste mês? Quanto falta de folha para o Anexo III?",
  "Quais eventos do eSocial foram rejeitados e por quê?",
];

function Assistente({ cid }: { cid: number }) {
  const { canOffice } = useApp();
  const status = useData<any>(() => api("/assistant/status"), []);
  const convs = useData<any[]>(() => api("/assistant/conversations", { query: { company_id: cid } }), [cid]);
  const [convId, setConvId] = useState<number | null>(null);
  const [msgs, setMsgs] = useState<any[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => { setConvId(null); setMsgs([]); }, [cid]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  async function open(id: number) {
    setErr(null); setConvId(id);
    try { setMsgs((await api(`/assistant/conversations/${id}`)).mensagens); } catch (e: any) { setErr(e.message); }
  }
  async function send() {
    const t = text.trim();
    if (!t || busy) return;
    setBusy(true); setErr(null);
    setMsgs((m) => [...m, { id: `tmp-${Date.now()}`, papel: "usuario", texto: t, pendente: true }]);
    setText("");
    try {
      const r = convId
        ? await api(`/assistant/conversations/${convId}/messages`, { body: { texto: t } })
        : await api("/assistant/conversations", { body: { company_id: cid, texto: t } });
      if (!convId) { setConvId(r.conversa.id); convs.refresh(); }
      setMsgs((m) => [...m.filter((x) => !x.pendente), ...r.mensagens]);
    } catch (e: any) {
      setErr(e.message);
      if (convId) open(convId); else setMsgs((m) => m.filter((x) => !x.pendente));
      setText(t);
    } finally { setBusy(false); }
  }
  async function decide(actionId: number, what: "confirm" | "discard") {
    setErr(null);
    try {
      const a = await api(`/assistant/actions/${actionId}/${what}`, { method: "POST" });
      setMsgs((m) => m.map((x) => x.propostas ? { ...x, propostas: x.propostas.map((p: any) => (p.id === a.id ? a : p)) } : x));
    } catch (e: any) { setErr(e.message); if (convId) open(convId); }
  }

  if (status.loading) return <Loading />;
  if (!status.data?.disponivel) return (
    <div className="space-y-4">
      <PageHeader title="Assistente" />
      <Alert tone="amber">O assistente de IA ainda não foi ativado neste escritório.{" "}
        {canOffice("sistema.configurar") ? <>Ative em <Link className="underline" href="/sistema">Segurança e sistema</Link> com uma chave da API da Anthropic.</> : "Peça ao administrador para ativá-lo."}</Alert>
    </div>
  );

  return (
    <div className="space-y-4">
      <PageHeader title="Assistente" subtitle="Pergunte sobre a empresa selecionada. O assistente só consulta o que o seu perfil pode ver e nunca grava nada sem a sua confirmação." />
      <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
        <Card title="Conversas" actions={<Button variant="ghost" onClick={() => { setConvId(null); setMsgs([]); setErr(null); }}>Nova</Button>}>
          {convs.loading ? <Loading /> : !convs.data?.length ? <p className="text-sm text-slate-500">Nenhuma conversa ainda.</p> : (
            <ul className="-mx-2 space-y-0.5 text-sm">{convs.data.map((c) => (
              <li key={c.id}><button onClick={() => open(c.id)} className={cx("w-full rounded-lg px-2 py-1.5 text-left hover:bg-slate-50", c.id === convId && "bg-navy-50 text-navy-900")}>
                <div className="truncate">{c.titulo}</div><div className="text-xs text-slate-500">{dateTime(c.atualizada_em)}</div></button></li>))}</ul>
          )}
        </Card>
        <Card>
          <div className="flex min-h-[50vh] flex-col">
            <div className="flex-1 space-y-4 overflow-y-auto pb-4">
              {msgs.length === 0 && !busy && (
                <div className="space-y-2 text-sm text-slate-600">
                  <p>Exemplos de perguntas:</p>
                  <div className="flex flex-wrap gap-2">{EXEMPLOS.map((e) => <button key={e} onClick={() => setText(e)} className="rounded-full border border-slate-200 px-3 py-1 text-left text-xs hover:bg-slate-50">{e}</button>)}</div>
                </div>
              )}
              {msgs.map((m) => m.papel === "usuario" ? (
                <div key={m.id} className="flex justify-end"><div className={cx("max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-navy-900 px-3.5 py-2 text-sm text-white", m.pendente && "opacity-70")}>{m.texto}</div></div>
              ) : (
                <div key={m.id} className="max-w-[90%] space-y-2">
                  {m.consultas?.length > 0 && <div className="text-xs text-slate-500">Consultou: {Array.from(new Set(m.consultas)).join(", ")}</div>}
                  {m.texto && <div className="whitespace-pre-wrap rounded-2xl rounded-bl-sm bg-slate-100 px-3.5 py-2 text-sm text-slate-800">{m.texto}</div>}
                  {m.cortada && <div className="text-xs text-amber-700">Resposta interrompida por tamanho. Peça para continuar.</div>}
                  {m.propostas?.map((p: any) => <Proposal key={p.id} p={p} onDecide={decide} />)}
                </div>
              ))}
              {busy && <div className="text-sm text-slate-500">O assistente está consultando os dados…</div>}
              <div ref={end} />
            </div>
            {err && <div className="mb-2"><Alert>{err}</Alert></div>}
            <div className="flex items-end gap-2 border-t border-slate-100 pt-3">
              <Textarea rows={2} className="flex-1" placeholder="Escreva sua pergunta…" value={text} maxLength={4000} onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
              <Button loading={busy} disabled={!text.trim()} onClick={send}>Enviar</Button>
            </div>
            <p className="mt-1 text-[11px] text-slate-400">Respostas geradas por IA podem conter erros. Confira valores importantes nos relatórios antes de usar.</p>
          </div>
        </Card>
      </div>
    </div>
  );
}

function Proposal({ p, onDecide }: { p: any; onDecide: (id: number, what: "confirm" | "discard") => void }) {
  const [busy, setBusy] = useState(false);
  const d = p.dados || {};
  const go = async (w: "confirm" | "discard") => { setBusy(true); try { await onDecide(p.id, w); } finally { setBusy(false); } };
  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-3 text-sm">
      <div className="mb-1 flex items-center gap-2"><span className="font-medium text-navy-900">Proposta: {p.tipo === "lancamento" ? "lançamento contábil" : "conta a pagar/receber"}</span>
        {p.situacao === "PENDENTE" ? <Badge tone="amber">Aguardando sua confirmação</Badge> : p.situacao === "CONFIRMADA" ? <Badge tone="green">Confirmada</Badge>
          : p.situacao === "FALHOU" ? <Badge tone="red">Não gravada</Badge> : <Badge>Descartada</Badge>}</div>
      <div className="text-slate-700">{p.resumo}</div>
      {p.tipo === "lancamento" && d.partidas && (
        <table className="mt-2 w-full text-xs"><thead><tr className="text-left text-slate-500"><th className="py-0.5">Conta</th><th className="text-right">Débito</th><th className="text-right">Crédito</th></tr></thead>
          <tbody>{d.partidas.map((x: any, i: number) => <tr key={i}><td className="py-0.5">{x.conta}</td><td className="text-right">{Number(x.debito) ? money(x.debito) : ""}</td><td className="text-right">{Number(x.credito) ? money(x.credito) : ""}</td></tr>)}</tbody></table>
      )}
      {p.tipo === "titulo" && <div className="mt-1 text-xs text-slate-600">{d.pessoa} · conta {d.conta} · emissão {d.emissao?.split("-").reverse().join("/")}</div>}
      {p.resultado?.mensagem && <div className={cx("mt-1 text-xs", p.situacao === "FALHOU" ? "text-red-700" : "text-green-700")}>{p.resultado.mensagem}</div>}
      {p.situacao === "PENDENTE" && <div className="mt-2 flex gap-2"><Button loading={busy} onClick={() => go("confirm")}>Confirmar e gravar</Button><Button variant="secondary" disabled={busy} onClick={() => go("discard")}>Descartar</Button></div>}
    </div>
  );
}
