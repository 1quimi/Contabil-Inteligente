"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { date, money, toNumber } from "@/lib/format";
import { useData } from "./app-context";
import { Alert, Badge, Button, Field, Input, Modal, Money, Select } from "./ui";

export const TITLE_STATUS: Record<string, [string, "gray" | "green" | "amber" | "blue" | "red"]> = {
  ABERTO: ["Em aberto", "blue"], PARCIAL: ["Parcial", "amber"], QUITADO: ["Quitado", "green"], CANCELADO: ["Cancelado", "gray"], VENCIDO: ["Vencido", "red"],
};

export function TitleBadge({ t }: { t: any }) {
  const [label, tone] = TITLE_STATUS[t.situacao] || TITLE_STATUS[t.status];
  return <Badge tone={tone}>{label}</Badge>;
}

const two = (n: number) => (Math.round(n * 100) / 100).toFixed(2);

/**
 * Baixa de título. Sem movimentação bancária: escolhe a conta (banco ou caixa) e a data.
 * Com movimentação (tx): data e conta vêm do extrato e o total precisa ser igual ao valor da movimentação.
 */
export function SettleModal({ cid, title, tx, onClose, onDone }: { cid: number; title: any; tx?: any; onClose: () => void; onDone: (msg: string) => void }) {
  const banks = useData<any[]>(() => (tx ? null : api(`/companies/${cid}/bank-accounts`)), [cid, tx]);
  const open = toNumber(title.em_aberto);
  const txAbs = tx ? Math.abs(toNumber(tx.valor)) : 0;
  const [f, setF] = useState({ date: tx ? tx.data : new Date().toISOString().slice(0, 10), principal: two(tx ? Math.min(open, txAbs) : open),
    interest: "0.00", fine: "0.00", discount: "0.00", bank_account_id: "" });
  const [hint, setHint] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!f.date) return;
    let alive = true;
    api(`/companies/${cid}/titles/${title.id}/charges`, { query: { date: f.date } }).then((r) => alive && setHint(r)).catch(() => {});
    return () => { alive = false; };
  }, [cid, title.id, f.date]);

  const total = toNumber(f.principal) + toNumber(f.interest) + toNumber(f.fine) - toNumber(f.discount);
  const mismatch = tx && Math.abs(total - txAbs) > 0.004;
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });

  async function save() {
    setErr(null); setBusy(true);
    try {
      const body: any = { principal: f.principal, interest: f.interest || "0", fine: f.fine || "0", discount: f.discount || "0" };
      if (tx) body.bank_transaction_id = tx.id;
      else { body.date = f.date; body.bank_account_id = f.bank_account_id ? Number(f.bank_account_id) : null; }
      const r = await api(`/companies/${cid}/titles/${title.id}/settlements`, { body });
      onDone(`Baixa registrada (lançamento nº ${r.lancamento}).`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  const verb = title.tipo === "PAGAR" ? "pagamento" : "recebimento";
  return (
    <Modal open onClose={onClose} title={`Registrar ${verb}`}>
      <div className="space-y-3">
        {err && <Alert>{err}</Alert>}
        <div className="rounded-lg bg-slate-50 p-3 text-sm">
          <div className="font-medium">{title.descricao}</div>
          <div>{title.pessoa.nome} · vencimento {date(title.vencimento)} · em aberto <b>{money(title.em_aberto)}</b></div>
          {tx && <div className="mt-1 text-slate-600">Movimentação: {date(tx.data)} · {tx.descricao} · <Money value={tx.valor} signed /></div>}
        </div>
        {!tx && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Data"><Input type="date" value={f.date} onChange={set("date")} /></Field>
            <Field label="Conta"><Select value={f.bank_account_id} onChange={set("bank_account_id")}>
              <option value="">Caixa</option>
              {banks.data?.filter((b) => b.ativa).map((b) => <option key={b.id} value={b.id}>{b.nome_banco} {b.agencia}/{b.conta}</option>)}
            </Select></Field>
          </div>
        )}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Field label="Principal"><Input inputMode="decimal" value={f.principal} onChange={set("principal")} /></Field>
          <Field label="Juros"><Input inputMode="decimal" value={f.interest} onChange={set("interest")} /></Field>
          <Field label="Multa"><Input inputMode="decimal" value={f.fine} onChange={set("fine")} /></Field>
          <Field label="Desconto"><Input inputMode="decimal" value={f.discount} onChange={set("discount")} /></Field>
        </div>
        {hint && hint.dias_atraso > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-sm text-amber-900">
            <span>{hint.dias_atraso} dia(s) de atraso. Pelas condições do título: multa {money(hint.multa)} e juros {money(hint.juros)}.</span>
            <button className="text-navy-700 underline" onClick={() => setF({ ...f, fine: hint.multa, interest: hint.juros })}>Aplicar</button>
          </div>
        )}
        <div className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2 text-sm">
          <span>Total {title.tipo === "PAGAR" ? "pago" : "recebido"}</span><b className={mismatch ? "text-neg" : ""}>{money(total)}</b>
        </div>
        {mismatch && <Alert tone="amber">O total deve ser igual ao valor da movimentação ({money(txAbs)}). Ajuste principal, juros, multa ou desconto.</Alert>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button onClick={save} loading={busy} disabled={!!mismatch || total <= 0 || !f.principal}>Confirmar baixa</Button>
        </div>
      </div>
    </Modal>
  );
}

/** Baixa de título a partir de uma movimentação do extrato bancário. */
export function SettleFromTxModal({ cid, tx, onClose, onDone }: { cid: number; tx: any; onClose: () => void; onDone: (msg: string) => void }) {
  const kind = toNumber(tx.valor) > 0 ? "RECEBER" : "PAGAR";
  const cands = useData<any[]>(() => api(`/companies/${cid}/bank-transactions/${tx.id}/title-candidates`), [cid, tx.id]);
  const all = useData<any>(() => api(`/companies/${cid}/titles`, { query: { kind, status: "EM_ABERTO" } }), [cid, kind]);
  const [chosen, setChosen] = useState<any | null>(null);
  const [other, setOther] = useState("");
  if (chosen) return <SettleModal cid={cid} title={chosen} tx={tx} onClose={onClose} onDone={onDone} />;
  const others = (all.data?.itens || []).filter((t: any) => !cands.data?.some((c) => c.id === t.id));
  return (
    <Modal open onClose={onClose} title={`Baixar título ${kind === "PAGAR" ? "a pagar" : "a receber"}`} wide>
      <div className="space-y-3">
        <div className="rounded-lg bg-slate-50 p-3 text-sm">{date(tx.data)} · {tx.descricao} · <Money value={tx.valor} signed /></div>
        <div>
          <div className="mb-1 text-sm font-medium">Títulos com o mesmo valor em aberto e vencimento próximo</div>
          {cands.loading ? <div className="text-sm text-slate-500">Procurando…</div> : !cands.data?.length ? (
            <div className="text-sm text-slate-500">Nenhum título com o mesmo valor. Escolha abaixo para baixa parcial ou com juros/desconto.</div>
          ) : (
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {cands.data.map((t) => (
                <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                  <span>{t.pessoa.nome} · {t.descricao} · venc. {date(t.vencimento)} · {money(t.em_aberto)}</span>
                  <Button onClick={() => setChosen(t)}>Selecionar</Button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <Field label="Outro título em aberto">
          <div className="flex gap-2">
            <Select value={other} onChange={(e) => setOther(e.target.value)}>
              <option value="">Selecione</option>
              {others.map((t: any) => <option key={t.id} value={t.id}>{t.pessoa.nome} · {t.descricao} · venc. {date(t.vencimento)} · {money(t.em_aberto)}</option>)}
            </Select>
            <Button variant="secondary" disabled={!other} onClick={() => setChosen(others.find((t: any) => String(t.id) === other))}>Usar</Button>
          </div>
        </Field>
      </div>
    </Modal>
  );
}
