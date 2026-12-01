"use client";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { ExportButtons } from "@/components/report-bits";
import { CompanyPage } from "@/components/shell";
import { Alert, Button, Card, Field, Input, Loading, PageHeader, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime } from "@/lib/format";

export default function Page() {
  return <CompanyPage perm="relatorios.ver">{(cid) => <Notas cid={cid} />}</CompanyPage>;
}

type Sec = { titulo: string; texto: string };

function Notas({ cid }: { cid: number }) {
  const { can } = useApp();
  const now = new Date().getFullYear();
  const [year, setYear] = useState(now - 1);
  const d = useData<any>(() => api(`/companies/${cid}/reports/notes/${year}`), [cid, year]);
  const [secs, setSecs] = useState<Sec[]>([]);
  const [msg, setMsg] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const canEdit = can("relatorios.notas");
  useEffect(() => { if (d.data) setSecs(d.data.secoes); }, [d.data]);
  const upd = (i: number, k: keyof Sec, v: string) => setSecs(secs.map((s, j) => (j === i ? { ...s, [k]: v } : s)));
  const move = (i: number, dir: number) => { const n = [...secs]; const [x] = n.splice(i, 1); n.splice(i + dir, 0, x); setSecs(n); };

  async function save() {
    setMsg(null); setBusy(true);
    try {
      const r = await api(`/companies/${cid}/reports/notes/${year}`, { method: "PUT", body: { secoes: secs.filter((s) => s.titulo.trim()) } });
      d.setData(r); setMsg({ tone: "green", text: "Notas explicativas salvas." });
    } catch (e: any) { setMsg({ tone: "red", text: e.message }); } finally { setBusy(false); }
  }
  const hasText = (d.data?.secoes || []).some((s: Sec) => s.texto.trim());

  return (
    <div className="space-y-4">
      <PageHeader title="Notas explicativas" subtitle="Redigidas pelo contador responsável. O sistema sugere apenas a estrutura usual; nenhum texto é gerado automaticamente."
        actions={<>
          <Select value={year} onChange={(e) => setYear(Number(e.target.value))} aria-label="Exercício">{Array.from({ length: 8 }, (_, i) => now - i).map((y) => <option key={y}>{y}</option>)}</Select>
          <ExportButtons cid={cid} name="notes" query={{ year }} disabled={!hasText} />
        </>} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {d.error && <Alert>{d.error}</Alert>}
      {d.loading && !d.data ? <Loading /> : d.data && (
        <>
          <p className="text-sm text-slate-500">{d.data.salvo ? `Última alteração: ${dateTime(d.data.atualizado_em)}` : "Ainda não salvas para este exercício."} Notas sem texto não aparecem na exportação.</p>
          {secs.map((s, i) => (
            <Card key={i} title={`Nota ${i + 1}`} actions={canEdit && <>
              <button className="rounded p-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Subir"><ArrowUp size={16} /></button>
              <button className="rounded p-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30" disabled={i === secs.length - 1} onClick={() => move(i, 1)} aria-label="Descer"><ArrowDown size={16} /></button>
              <button className="rounded p-1 text-neg hover:bg-red-50" onClick={() => setSecs(secs.filter((_, j) => j !== i))} aria-label="Remover nota"><Trash2 size={16} /></button>
            </>}>
              <div className="space-y-2">
                <Field label="Título"><Input value={s.titulo} disabled={!canEdit} onChange={(e) => upd(i, "titulo", e.target.value)} /></Field>
                <Field label="Texto"><Textarea rows={4} value={s.texto} disabled={!canEdit} onChange={(e) => upd(i, "texto", e.target.value)} /></Field>
              </div>
            </Card>
          ))}
          {canEdit && (
            <div className="flex flex-wrap justify-between gap-2">
              <Button variant="secondary" onClick={() => setSecs([...secs, { titulo: "Nova nota", texto: "" }])}><Plus size={16} /> Adicionar nota</Button>
              <Button onClick={save} loading={busy}>Salvar notas</Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
