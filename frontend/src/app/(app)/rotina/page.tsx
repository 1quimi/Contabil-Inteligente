"use client";
import Link from "next/link";
import { CheckCircle2, CircleDashed, Loader2, PlayCircle, XCircle } from "lucide-react";
import { useState } from "react";
import { useApp } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Button, Card, PageHeader } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

export default function Page() {
  return <CompanyPage perm="financeiro.ver">{(cid) => <Rotina cid={cid} />}</CompanyPage>;
}

type Step = { key: string; title: string; state: "wait" | "run" | "ok" | "error" | "skip"; lines: string[] };

const STEPS: Omit<Step, "state" | "lines">[] = [
  { key: "notas", title: "1. Importar as notas fiscais (NFS-e)" },
  { key: "lancar", title: "2. Lançar as notas na contabilidade e no financeiro" },
  { key: "ofx", title: "3. Importar os extratos OFX" },
  { key: "baixas", title: "4. Dar baixa nas contas a pagar e a receber conforme o extrato" },
];

function Rotina({ cid }: { cid: number }) {
  const { can } = useApp();
  const [buscar, setBuscar] = useState(true);
  const [xmls, setXmls] = useState<File[]>([]);
  const [ofx, setOfx] = useState<File[]>([]);
  const [classificadas, setClassificadas] = useState(false);
  const [relancar, setRelancar] = useState(true);
  const [steps, setSteps] = useState<Step[] | null>(null);
  const [running, setRunning] = useState(false);
  const fiscal = can("fiscal.editar"), banco = can("banco.importar"), fin = can("financeiro.lancar");

  async function run() {
    const st: Step[] = STEPS.map((s) => ({ ...s, state: "wait", lines: [] }));
    const upd = (k: string, state: Step["state"], line?: string) => {
      const s = st.find((x) => x.key === k)!;
      s.state = state; if (line) s.lines.push(line);
      setSteps(st.map((x) => ({ ...x, lines: [...x.lines] })));
    };
    setSteps(st); setRunning(true);
    try {
      // 1. notas
      if (!fiscal) upd("notas", "skip", "Sem permissão para importar notas.");
      else if (!buscar && !xmls.length) upd("notas", "skip", "Nenhuma busca nem arquivo escolhido.");
      else {
        upd("notas", "run");
        let erro = false;
        if (buscar) {
          try {
            const r = await api(`/companies/${cid}/nfse/sync`, { method: "POST" });
            if (r.situacao === "ERRO") { erro = true; upd("notas", "run", `Ambiente Nacional: ${r.mensagem}`); }
            else upd("notas", "run", `Ambiente Nacional: ${r.novas} nota(s) nova(s) e ${r.eventos} evento(s) de cancelamento.`);
          } catch (e: any) { erro = true; upd("notas", "run", `Ambiente Nacional: ${e.message}`); }
        }
        if (xmls.length) {
          const fd = new FormData(); xmls.forEach((f) => fd.append("files", f));
          try {
            const r = await api(`/companies/${cid}/nfse/files`, { form: fd });
            upd("notas", "run", `Arquivos XML: ${r.novas} nota(s) nova(s), ${r.existentes} já existente(s), ${r.eventos} evento(s).`
              + (r.erros?.length ? ` ${r.erros.length} arquivo(s) com erro.` : ""));
          } catch (e: any) { erro = true; upd("notas", "run", `Arquivos XML: ${e.message}`); }
        }
        upd("notas", erro ? "error" : "ok");
      }
      // 2. lançar notas pendentes
      if (!fiscal) upd("lancar", "skip", "Sem permissão.");
      else {
        upd("lancar", "run");
        try {
          const r = await api(`/companies/${cid}/nfse/accounting/post`, { body: { relancar_estornadas: relancar } });
          upd("lancar", r.erros ? "error" : "ok", `${r.lancadas} nota(s) lançada(s)${r.erros ? `, ${r.erros} não lançada(s)` : ""}.`);
          (r.mensagens || []).slice(0, 5).forEach((m: string) => upd("lancar", r.erros ? "error" : "ok", m));
        } catch (e: any) { upd("lancar", "error", e.message); }
      }
      // 3. OFX
      if (!banco) upd("ofx", "skip", "Sem permissão para importar extratos.");
      else if (!ofx.length) upd("ofx", "skip", "Nenhum arquivo OFX escolhido (as movimentações já importadas entram nas baixas).");
      else {
        upd("ofx", "run");
        let erro = false;
        for (const f of ofx) {
          const fd = new FormData(); fd.append("file", f);
          try {
            const r = await api(`/companies/${cid}/ofx-imports`, { form: fd });
            r.extratos.forEach((x: any) => upd("ofx", "run", `${f.name}: ${x.importadas} nova(s), ${x.duplicadas} já importada(s), `
              + `${x.titulos_baixados} título(s) baixado(s), ${x.contabilizadas_automaticamente} classificada(s) automaticamente.`));
          } catch (e: any) {
            erro = true;
            upd("ofx", "run", e instanceof ApiError && e.code === "conta_nao_identificada"
              ? `${f.name}: a conta ${e.extra?.conta} não está cadastrada. Cadastre em Contas e importação OFX e rode de novo.`
              : `${f.name}: ${e.message}`);
          }
        }
        upd("ofx", erro ? "error" : "ok");
      }
      // 4. baixas
      if (!fin) upd("baixas", "skip", "Sem permissão para dar baixa em títulos.");
      else {
        upd("baixas", "run");
        try {
          const r = await api(`/companies/${cid}/titles/auto-settle`, { body: { incluir_classificadas: classificadas } });
          upd("baixas", "ok", r.baixados ? `${r.baixados} título(s) baixado(s): ${r.recebimentos} recebimento(s) e ${r.pagamentos} pagamento(s)`
            + `${r.substituidos ? `; ${r.substituidos} lançamento(s) do extrato trocado(s) pela baixa` : ""}.`
            : "Nenhuma outra movimentação do extrato correspondeu a um título em aberto.");
        } catch (e: any) { upd("baixas", "error", e.message); }
      }
    } finally { setRunning(false); }
  }

  const Icon = ({ s }: { s: Step["state"] }) => s === "ok" ? <CheckCircle2 size={18} className="text-pos" /> : s === "error" ? <XCircle size={18} className="text-neg" />
    : s === "run" ? <Loader2 size={18} className="animate-spin text-navy-700" /> : <CircleDashed size={18} className="text-slate-400" />;

  return (
    <div className="space-y-4">
      <PageHeader title="Rotina do mês" subtitle="Em um clique: importa as notas, faz os lançamentos, importa os extratos e dá baixa nas contas a pagar e a receber pelo extrato." />
      <Card title="1. Notas fiscais (NFS-e)">
        <div className="space-y-2 text-sm">
          <label className="flex items-center gap-2"><input type="checkbox" checked={buscar} disabled={!fiscal} onChange={(e) => setBuscar(e.target.checked)} />
            Buscar notas novas no Ambiente Nacional (com o certificado da empresa; precisa de internet)</label>
          <div>Arquivos XML de notas (opcional): <input type="file" multiple accept=".xml,.zip" disabled={!fiscal} className="text-sm"
            onChange={(e) => setXmls(Array.from(e.target.files || []))} /></div>
          <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={relancar} disabled={!fiscal} onChange={(e) => setRelancar(e.target.checked)} />
            <span>Lançar de novo as notas cujo lançamento foi excluído (estornado), por exemplo depois de "Excluir todos os lançamentos". Notas canceladas e as
              marcadas "Não lançar" ficam de fora.</span></label>
          <p className="text-xs text-slate-500">Depois de importar, as notas pendentes de todos os períodos são lançadas (lançamento e título no financeiro). Nota que
            você não quer lançar: marque "Não lançar" em <Link className="underline" href="/fiscal/nfse">NFS-e</Link> antes de rodar.</p>
        </div>
      </Card>
      <Card title="2. Extratos bancários (OFX)">
        <div className="space-y-2 text-sm">
          <div>Arquivos OFX: <input type="file" multiple accept=".ofx,.OFX" disabled={!banco} className="text-sm" onChange={(e) => setOfx(Array.from(e.target.files || []))} /></div>
          <p className="text-xs text-slate-500">Movimentações já importadas são ignoradas, então pode mandar o mesmo arquivo de novo sem duplicar.</p>
        </div>
      </Card>
      <Card title="3. Baixas pelo extrato">
        <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={classificadas} disabled={!fin} onChange={(e) => setClassificadas(e.target.checked)} />
          <span>Incluir movimentações que já foram classificadas como receita ou despesa (o lançamento do extrato é estornado e trocado pela baixa do título, para não ficar em dobro).</span></label>
      </Card>
      <div className="flex justify-end"><Button loading={running} onClick={run}><PlayCircle size={16} /> Executar rotina</Button></div>
      {steps && (
        <Card title="Resultado">
          <ol className="space-y-3 text-sm">
            {steps.map((s) => (
              <li key={s.key} className="flex gap-2"><Icon s={s.state} />
                <div><div className={"font-medium " + (s.state === "skip" ? "text-slate-500" : "text-navy-900")}>{s.title}{s.state === "skip" && " (pulado)"}</div>
                  {s.lines.map((l, i) => <div key={i} className="text-slate-600">{l}</div>)}</div></li>))}
          </ol>
          {!running && <div className="mt-3"><Alert tone="green">Rotina concluída. Confira as <Link className="underline" href="/financeiro/receber">contas a receber</Link>,
            as <Link className="underline" href="/financeiro/pagar">contas a pagar</Link> e o que ficou para <Link className="underline" href="/bancos/movimentacoes?status=PENDENTE">classificar</Link>.</Alert></div>}
        </Card>
      )}
    </div>
  );
}
