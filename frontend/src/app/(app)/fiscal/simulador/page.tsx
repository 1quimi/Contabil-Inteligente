"use client";
import { Printer, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApp } from "@/components/app-context";
import { CompanyPage } from "@/components/shell";
import { Alert, Badge, Button, Card, Field, Input, Modal, PageHeader, Select, Table, td, th } from "@/components/ui";
import { api } from "@/lib/api";
import { money } from "@/lib/format";
import { findCnaeByCode, formatCnae, searchCnae } from "@/lib/simulador/cnae";
import { calculateTaxes } from "@/lib/simulador/tax";
import type { Cnae, ObligationDetail, SimplesAnnex, TaxResult } from "@/lib/simulador/types";

export default function Page() {
  return <CompanyPage perm="fiscal.ver">{(cid) => <Simulador cid={cid} />}</CompanyPage>;
}

const pct = (v: number | string) => (typeof v === "string" ? v : `${(v * 100).toFixed(2).replace(".", ",")}%`);
const brl = (v: number | string) => (typeof v === "string" ? v : money(v));
const num = (s: string) => {
  const t = String(s || "").trim();
  return (t.includes(",") ? Number(t.replace(/\./g, "").replace(",", ".")) : Number(t)) || 0;
};
const fmt = (n: number) => (Math.round(n * 100) / 100).toFixed(2).replace(".", ",");

function thisMonth() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

type Manual = { annex: SimplesAnnex | "" | "N"; activity: Cnae["activityType"]; irpj: string; csll: string; mei: boolean };
const PRESUNCAO: Record<Cnae["activityType"], [string, string]> = { service: ["32", "32"], commerce: ["8", "12"], industry: ["8", "12"] };

function Simulador({ cid }: { cid: number }) {
  const { can } = useApp();
  const [sources, setSources] = useState<string[]>([""]);
  const [proLabore, setProLabore] = useState("");
  const [despesas, setDespesas] = useState("");
  const [cnaeCode, setCnaeCode] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [manual, setManual] = useState<Manual>({ annex: "", activity: "service", irpj: "32", csll: "32", mei: false });
  const [origem, setOrigem] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [res, setRes] = useState<{ results: TaxResult[]; summary: string; cnae: Cnae } | null>(null);
  const [pa, setPa] = useState(thisMonth());
  const [hist, setHist] = useState({ usar: true, folha: "", receita: "", meses: "12" });
  const [histInfo, setHistInfo] = useState<{ regra: string; avisos: string[]; fonte: string } | null>(null);

  async function loadHistory(periodo: string) {
    try {
      const fr = await api<any>(`/companies/${cid}/fator-r`, { query: { pa: periodo } });
      setHist({ usar: Number(fr.receita_12) > 0, folha: fmt(Number(fr.folha_12)), receita: fmt(Number(fr.receita_12)), meses: String(fr.meses.length) });
      setHistInfo({ regra: fr.regra, avisos: fr.avisos || [], fonte: fr.fonte_receita_nome });
      return fr;
    } catch (e: any) {
      setHistInfo({ regra: "", avisos: [`Não foi possível ler a folha e a receita dos meses anteriores: ${e.message}`], fonte: "" });
      return null;
    }
  }
  const hFolha = num(hist.folha), hReceita = num(hist.receita), hMeses = Math.max(1, Math.min(12, Number(hist.meses) || 12));
  const hFator = hist.usar && hReceita > 0 ? hFolha / hReceita : null;

  const listed = cnaeCode ? findCnaeByCode(cnaeCode) : null;
  const total = sources.reduce((s, v) => s + num(v), 0);
  const options = useMemo(() => searchCnae(query), [query]);

  async function fromCompany() {
    setLoading(true); setErr(null);
    const notes: string[] = [];
    try {
      const c = await api<any>(`/companies/${cid}`);
      if (c.cnae_principal) {
        const code = formatCnae(c.cnae_principal);
        setCnaeCode(code);
        const found = findCnaeByCode(code);
        setQuery(found ? `${found.code} - ${found.description}` : code);
        notes.push(found ? `CNAE principal ${code} (cadastro da empresa).`
          : `CNAE principal ${code} (cadastro da empresa): não está na lista do simulador, informe o anexo e a presunção abaixo.`);
      } else notes.push("A empresa não tem CNAE principal no cadastro: escolha a atividade.");
      const fr = await loadHistory(pa);
      if (fr) {
        const meses = (fr.meses || []).filter((m: any) => Number(m.receita) > 0).length;
        if (meses) {
          setSources([fmt(Number(fr.receita_12) / meses)]);
          notes.push(`Receita mensal: média dos ${meses} mês(es) com receita nos últimos 12 (${fr.fonte_receita_nome}), a mesma do Fator R.`);
        } else notes.push("Sem receita registrada nos últimos 12 meses: informe a receita mensal.");
      } else notes.push("Receita: não foi possível ler os últimos 12 meses; informe a receita mensal.");
      if (can("folha.ver")) {
        const emps = await api<any[]>(`/companies/${cid}/employees`);
        const socios = emps.filter((e) => e.tipo === "SOCIO" && e.situacao !== "DESLIGADO");
        const pl = socios.reduce((s, e) => s + Number(e.salario || 0), 0);
        if (socios.length) {
          setProLabore(fmt(pl));
          notes.push(`Pró-labore: soma dos ${socios.length} sócio(s)/diretor(es) ativos em Funcionários e sócios.`);
        } else notes.push("Nenhum sócio cadastrado em Funcionários e sócios: informe o pró-labore.");
      }
      setOrigem(notes);
    } catch (e: any) { setErr(e.message); } finally { setLoading(false); }
  }

  useEffect(() => { setRes(null); fromCompany(); }, [cid]); // eslint-disable-line react-hooks/exhaustive-deps

  function cnaeForCalc(): Cnae | null {
    if (listed) return listed;
    if (!cnaeCode || !manual.annex) return null;
    return {
      code: cnaeCode, description: `CNAE ${cnaeCode} (anexo e presunção informados na tela)`, type: "subclasse", isSelectable: true, isMeiAllowed: manual.mei,
      simplesAnnex: manual.annex === "N" ? null : manual.annex, activityType: manual.activity,
      presumedProfitRate: { irpj: num(manual.irpj) / 100, csll: num(manual.csll) / 100 },
    };
  }

  function simulate(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    if (total <= 0) return setErr("A soma das receitas deve ser maior que zero.");
    if (num(proLabore) < 0) return setErr("Pró-labore não pode ser negativo.");
    const cnae = cnaeForCalc();
    if (!cnae) return setErr("Escolha a atividade (CNAE) ou informe o código e os dados do anexo.");
    const history = hist.usar && hReceita > 0 ? { folha: hFolha, receita: hReceita, meses: hMeses } : undefined;
    const r = calculateTaxes({ revenueSources: sources.map(num), deductibleExpenses: num(despesas), proLabore: num(proLabore), cnaeCode: cnae.code, history }, cnae);
    setRes({ ...r, cnae });
  }

  return (
    <div>
      <PageHeader title="Simulador tributário 2026" subtitle="Compara a carga mensal estimada como Autônomo, MEI, Simples Nacional, Lucro Presumido e Lucro Real. Tabelas: IRPF 2026 (isenção efetiva até R$ 5.000 pelo redutor), teto do INSS R$ 8.580,00 e CBS/IBS de teste (1%) de 2026. É uma estimativa para comparar regimes, não substitui a apuração." />
      {!res ? (
        <form onSubmit={simulate} className="space-y-4">
          <Card title="Dados da simulação" actions={<Button type="button" variant="secondary" loading={loading} onClick={fromCompany}><RefreshCw size={16} /> Usar dados da empresa</Button>}>
            {err && <Alert>{err}</Alert>}
            {origem.length > 0 && <Alert tone="blue"><ul className="list-disc pl-4">{origem.map((o) => <li key={o}>{o}</li>)}</ul></Alert>}
            <div className="mt-3 grid gap-4 md:grid-cols-2">
              <Field label="Quantidade de vínculos (fontes de receita)">
                <Select value={sources.length} onChange={(e) => { const n = Number(e.target.value); setSources([...sources, ...Array(5).fill("")].slice(0, n)); }}>
                  {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
                </Select>
              </Field>
              <Field label="Pró-labore mensal (R$)" hint="Retirada dos sócios. Essencial para o Fator R.">
                <Input inputMode="decimal" value={proLabore} onChange={(e) => setProLabore(e.target.value)} placeholder="0,00" />
              </Field>
              <div className="space-y-3">
                {sources.map((v, i) => (
                  <Field key={i} label={`Receita bruta mensal${sources.length > 1 ? ` - vínculo ${i + 1}` : ""} (R$)`}>
                    <Input inputMode="decimal" required value={v} onChange={(e) => setSources(sources.map((x, j) => (j === i ? e.target.value : x)))} placeholder="0,00" />
                  </Field>
                ))}
              </div>
              <div className="rounded-md bg-slate-50 p-4">
                <div className="text-sm font-medium text-slate-600">Receita bruta total por mês</div>
                <div className="text-2xl font-semibold text-navy-800">{money(total)}</div>
                <div className="text-xs text-slate-500">Por ano: {money(total * 12)}</div>
              </div>
              <Field label="Outras despesas dedutíveis mensais (R$)" hint="Aluguel, salários de funcionários, compras. Usadas no Lucro Real e no líquido.">
                <Input inputMode="decimal" value={despesas} onChange={(e) => setDespesas(e.target.value)} placeholder="0,00" />
              </Field>
              <div className="relative">
                <Field label="Atividade (CNAE)" hint="Digite o código ou parte da descrição.">
                  <Input value={query} onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 150)}
                    onChange={(e) => { setQuery(e.target.value); setOpen(true); const d = e.target.value.replace(/\D/g, ""); setCnaeCode(d.length === 7 ? formatCnae(d) : /^\d{2}\.\d{2}-\d-\d{2}$/.test(e.target.value.trim()) ? e.target.value.trim() : ""); }}
                    placeholder="Ex.: 62.01-5-01 ou cabeleireiro" />
                </Field>
                {open && options.length > 0 && (
                  <div className="absolute z-20 mt-1 max-h-72 w-full overflow-y-auto rounded-md border border-slate-200 bg-white text-sm shadow-lg">
                    {options.map((o) => o.isSelectable ? (
                      <button key={o.code} type="button" className="block w-full px-3 py-1.5 pl-6 text-left hover:bg-slate-100"
                        onMouseDown={() => { setCnaeCode(o.code); setQuery(`${o.code} - ${o.description}`); setOpen(false); }}>
                        {o.code} - {o.description} {o.simplesAnnex && <span className="text-xs text-slate-500">· Anexo {o.simplesAnnex}</span>}
                      </button>
                    ) : <div key={o.code} className="bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-500">{o.code} - {o.description}</div>)}
                  </div>
                )}
              </div>
            </div>
            {cnaeCode && !listed && (
              <div className="mt-4 rounded-md border border-amber-200 bg-amber-50 p-3">
                <div className="mb-2 text-sm font-medium">O CNAE {cnaeCode} não está na lista do simulador: informe como ele é tributado.</div>
                <div className="grid gap-3 md:grid-cols-5">
                  <Field label="Anexo do Simples">
                    <Select required value={manual.annex} onChange={(e) => setManual({ ...manual, annex: e.target.value as Manual["annex"] })}>
                      <option value="" disabled>Escolha</option>
                      {(["I", "II", "III", "IV", "V"] as const).map((a) => <option key={a} value={a}>Anexo {a}{a === "V" ? " (Fator R)" : ""}</option>)}
                      <option value="N">Não pode optar pelo Simples</option>
                    </Select>
                  </Field>
                  <Field label="Atividade">
                    <Select value={manual.activity} onChange={(e) => { const a = e.target.value as Cnae["activityType"]; setManual({ ...manual, activity: a, irpj: PRESUNCAO[a][0], csll: PRESUNCAO[a][1] }); }}>
                      <option value="service">Serviço (ISS)</option><option value="commerce">Comércio (ICMS)</option><option value="industry">Indústria (ICMS)</option>
                    </Select>
                  </Field>
                  <Field label="Presunção IRPJ (%)"><Input inputMode="decimal" value={manual.irpj} onChange={(e) => setManual({ ...manual, irpj: e.target.value })} /></Field>
                  <Field label="Presunção CSLL (%)"><Input inputMode="decimal" value={manual.csll} onChange={(e) => setManual({ ...manual, csll: e.target.value })} /></Field>
                  <Field label="Permitida no MEI?">
                    <Select value={manual.mei ? "S" : "N"} onChange={(e) => setManual({ ...manual, mei: e.target.value === "S" })}><option value="N">Não</option><option value="S">Sim</option></Select>
                  </Field>
                </div>
                <p className="mt-2 text-xs text-slate-600">Anexo V com Fator R: vai para o Anexo III quando a folha chega a 28% da receita (veja o quadro do Simples abaixo). Presunção: serviços em geral 32%; comércio e indústria 8% (IRPJ) e 12% (CSLL).</p>
              </div>
            )}
            <div className="mt-4 rounded-md border border-slate-200 p-3">
              <div className="mb-1 text-sm font-medium">Simples Nacional: folha e receita dos meses anteriores (RBT12 e Fator R)</div>
              <p className="mb-3 text-xs text-slate-500">A faixa do Simples usa a receita dos 12 meses anteriores ao período de apuração (no início de atividade, a média
                dos meses desde a abertura × 12), e o Fator R é a folha com encargos (pró-labore, salários, 13º, FGTS) desses mesmos meses dividida pela receita deles,
                como no PGDAS-D. Os valores vêm da tela Fator R; confira com a "Folha de Salários" do PGDAS e corrija aqui se faltar algum mês.</p>
              <div className="grid gap-3 md:grid-cols-5">
                <Field label="Período de apuração"><Input type="month" value={pa} onChange={(e) => { if (e.target.value) { setPa(e.target.value); loadHistory(e.target.value); } }} /></Field>
                <Field label="Folha dos meses (R$)"><Input inputMode="decimal" value={hist.folha} onChange={(e) => setHist({ ...hist, folha: e.target.value })} placeholder="0,00" /></Field>
                <Field label="Receita dos meses (R$)"><Input inputMode="decimal" value={hist.receita} onChange={(e) => setHist({ ...hist, receita: e.target.value })} placeholder="0,00" /></Field>
                <Field label="Meses considerados"><Input type="number" min={1} max={12} value={hist.meses} onChange={(e) => setHist({ ...hist, meses: e.target.value })} /></Field>
                <div className="rounded-md bg-slate-50 p-2 text-sm">
                  <div className="text-xs text-slate-500">Fator R</div>
                  <div className="text-xl font-semibold">{hFator != null ? `${(hFator * 100).toFixed(2).replace(".", ",")}%` : "—"}</div>
                  {hFator != null && <Badge tone={hFator >= 0.28 ? "green" : "amber"}>{hFator >= 0.28 ? "Anexo III" : "Anexo V"}</Badge>}
                  {hist.usar && hReceita > 0 && <div className="text-xs text-slate-500">RBT12 {money(hMeses >= 12 ? hReceita : hReceita / hMeses * 12)}</div>}
                </div>
              </div>
              <label className="mt-2 flex items-center gap-2 text-sm"><input type="checkbox" checked={hist.usar} onChange={(e) => setHist({ ...hist, usar: e.target.checked })} />
                Usar estes valores no Simples (desmarcado: Fator R estimado pelo pró-labore e RBT12 = receita mensal × 12)</label>
              {histInfo?.regra && <p className="mt-1 text-xs text-slate-500">{histInfo.regra} Receita: {histInfo.fonte}.</p>}
              {histInfo && histInfo.avisos.length > 0 && <div className="mt-2"><Alert tone="amber"><ul className="list-disc pl-4">{histInfo.avisos.map((a) => <li key={a}>{a}</li>)}</ul>
                <div className="mt-1">Para guardar os meses que faltam, informe-os na tela <a className="underline" href="/fiscal/fator-r">Fator R</a>.</div></Alert></div>}
            </div>
            <div className="mt-4 flex justify-end"><Button type="submit">Simular</Button></div>
          </Card>
        </form>
      ) : <Results res={res} onBack={() => setRes(null)} />}
    </div>
  );
}

function Results({ res, onBack }: { res: { results: TaxResult[]; summary: string; cnae: Cnae }; onBack: () => void }) {
  const [comp, setComp] = useState<TaxResult | null>(null);
  const [obr, setObr] = useState<{ regime: string; list: ObligationDetail[] } | null>(null);
  const applicable = res.results.filter((r) => r.isApplicable);
  const best = [...applicable].sort((a, b) => (a.totalTax as number) - (b.totalTax as number))[0];
  const chart = applicable.map((r) => ({ name: r.regime, total: r.totalTax as number }));
  return (
    <div className="space-y-4">
      <Card>
        <div className="text-sm text-slate-600">Atividade: <span className="font-medium">{res.cnae.code} - {res.cnae.description}</span>
          {res.cnae.simplesAnnex && <> · Anexo {res.cnae.simplesAnnex}</>}</div>
        <p className="mt-2">{res.summary}</p>
        {best && <p className="mt-1 font-semibold">O regime de menor custo neste cenário é o <span className="text-green-700">{best.regime}</span> ({money(best.totalTax as number)} por mês).</p>}
      </Card>
      <Card title="Custo total por regime (mensal)">
        <div style={{ width: "100%", height: 320 }}>
          <ResponsiveContainer>
            <BarChart data={chart} margin={{ top: 10, right: 20, left: 10, bottom: 10 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
              <XAxis dataKey="name" tick={{ fontSize: 12 }} />
              <YAxis tickFormatter={(v) => `R$ ${(v / 1000).toFixed(1).replace(".", ",")} mil`} width={90} tick={{ fontSize: 12 }} />
              <Tooltip formatter={(v: number) => [money(v), "Custo total"]} />
              <Bar dataKey="total" radius={[4, 4, 0, 0]} maxBarSize={60}>
                {chart.map((c) => <Cell key={c.name} fill={c.name === best?.regime ? "#15803d" : "#1e3a5f"} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Card>
      <Card title="Comparação detalhada">
        <Table>
          <thead><tr><th className={th}>Regime</th><th className={th + " text-right"}>Impostos</th><th className={th + " text-right"}>% da receita</th>
            <th className={th + " text-right"}>Líquido</th><th className={th}>Obrigações acessórias</th></tr></thead>
          <tbody>{res.results.map((r) => (
            <tr key={r.regime} className={r.isApplicable ? "" : "text-slate-400"}>
              <td className={td}><span className="font-medium">{r.regime}</span> {r === best && <Badge tone="green">menor custo</Badge>}
                {r.notes && <div className="mt-1 whitespace-pre-line text-xs text-slate-500">{r.notes}</div>}</td>
              <td className={td + " text-right"}>{r.isApplicable && r.taxBreakdown?.length
                ? <button className="text-navy-700 hover:underline" onClick={() => setComp(r)}>{brl(r.totalTax)}</button> : brl(r.totalTax)}</td>
              <td className={td + " text-right"}>{pct(r.effectiveRate)}</td>
              <td className={td + " text-right font-medium"}>{brl(r.netIncome)}</td>
              <td className={td}>{r.isApplicable && r.obligations.length > 0
                ? <button className="text-navy-700 hover:underline" onClick={() => setObr({ regime: r.regime, list: r.obligations })}>Ver {r.obligations.length} obrigações</button>
                : "—"}</td>
            </tr>))}</tbody>
        </Table>
        <p className="mt-2 text-xs text-slate-500">Clique no valor dos impostos para ver a composição. O líquido desconta impostos e despesas dedutíveis.</p>
      </Card>
      <div className="flex justify-center gap-3 print:hidden">
        <Button variant="secondary" onClick={onBack}>Simular outro cenário</Button>
        <Button onClick={() => window.print()}><Printer size={16} /> Imprimir ou salvar em PDF</Button>
      </div>
      {comp && (
        <Modal open onClose={() => setComp(null)} title={`Composição dos impostos - ${comp.regime}`}>
          <div className="space-y-2 text-sm">
            {comp.taxBreakdown?.map((t) => <div key={t.name} className="flex justify-between border-b border-slate-100 py-1"><span>{t.name}</span><span className="font-medium">{money(t.value)}</span></div>)}
            <div className="flex justify-between pt-1 font-semibold"><span>Total mensal</span><span>{brl(comp.totalTax)}</span></div>
            {comp.calculationDetails?.length ? (
              <div className="mt-3 rounded-md bg-slate-50 p-3 font-mono text-xs">
                <div className="mb-1 font-sans font-semibold">Memória de cálculo (lucro)</div>
                {comp.calculationDetails.map((d, i) => <div key={i} className={d === "" ? "h-2" : d.startsWith("(=)") ? "font-bold" : ""}>{d}</div>)}
              </div>
            ) : null}
          </div>
        </Modal>
      )}
      {obr && (
        <Modal open onClose={() => setObr(null)} title={`Obrigações acessórias - ${obr.regime}`}>
          <div className="space-y-2 text-sm">
            {obr.list.map((o) => (
              <div key={o.name} className="rounded-md border border-slate-200 p-2">
                <div className="font-semibold">{o.name} <span className="text-xs font-normal text-slate-500">· {o.deadline}</span></div>
                <div className="text-xs text-slate-600">{o.description}</div>
              </div>
            ))}
          </div>
        </Modal>
      )}
    </div>
  );
}
