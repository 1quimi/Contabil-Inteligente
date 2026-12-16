"use client";
import {
  FilePlus2, Package, Scale,
  BarChart3, BookOpen, Building2, CalendarCheck, FileSpreadsheet, GitCompare, Landmark, LayoutDashboard, ListTree,
  LogOut, Menu, NotebookPen, ScrollText, Shield, Upload, Users, Wand2, X, UserCog,
  ArrowDownCircle, ArrowLeftRight, ArrowUpCircle, Contact, FileText, PieChart, TrendingUp, Waves,
  BadgeCheck, Calculator, Settings2, Table2, KeyRound, Send, Receipt, Percent, Sparkles, ShieldCheck, PlayCircle,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import React, { useState } from "react";
import { api } from "@/lib/api";
import { cnpj } from "@/lib/format";
import { useApp } from "./app-context";
import { cx } from "./ui";

type Item = { href: string; label: string; icon: React.ElementType; perm?: string; office?: string };
const NAV: { group: string; items: Item[] }[] = [
  { group: "Geral", items: [
    { href: "/painel", label: "Painel", icon: LayoutDashboard },
    { href: "/empresas", label: "Empresas", icon: Building2 },
    { href: "/rotina", label: "Rotina do mês", icon: PlayCircle, perm: "financeiro.ver" },
    { href: "/assistente", label: "Assistente", icon: Sparkles, perm: "assistente.usar" },
  ] },
  { group: "Contabilidade", items: [
    { href: "/plano-contas", label: "Plano de contas", icon: ListTree, perm: "contabil.ver" },
    { href: "/lancamentos", label: "Lançamentos", icon: NotebookPen, perm: "contabil.ver" },
    { href: "/periodos", label: "Períodos e encerramento", icon: CalendarCheck, perm: "contabil.ver" },
  ] },
  { group: "Bancos", items: [
    { href: "/bancos", label: "Contas e importação OFX", icon: Upload, perm: "banco.ver" },
    { href: "/bancos/movimentacoes", label: "Classificação", icon: Wand2, perm: "banco.ver" },
    { href: "/bancos/regras", label: "Regras de classificação", icon: Landmark, perm: "banco.ver" },
    { href: "/conciliacao", label: "Conciliação bancária", icon: GitCompare, perm: "banco.ver" },
  ] },
  { group: "Financeiro", items: [
    { href: "/financeiro/pessoas", label: "Clientes e fornecedores", icon: Contact, perm: "financeiro.ver" },
    { href: "/financeiro/pagar", label: "Contas a pagar", icon: ArrowUpCircle, perm: "financeiro.ver" },
    { href: "/financeiro/receber", label: "Contas a receber", icon: ArrowDownCircle, perm: "financeiro.ver" },
    { href: "/financeiro/fluxo-caixa", label: "Fluxo de caixa", icon: TrendingUp, perm: "financeiro.ver" },
    { href: "/financeiro/transferencias", label: "Transferências", icon: ArrowLeftRight, perm: "financeiro.ver" },
  ] },
  { group: "Folha", items: [
    { href: "/folha/funcionarios", label: "Funcionários e sócios", icon: BadgeCheck, perm: "folha.ver" },
    { href: "/folha/calculos", label: "Cálculos da folha", icon: Calculator, perm: "folha.ver" },
    { href: "/folha/tabelas", label: "Tabelas INSS e IRRF", icon: Table2, perm: "folha.ver" },
    { href: "/folha/configuracao", label: "Configuração", icon: Settings2, perm: "folha.ver" },
  ] },
  { group: "Fiscal", items: [
    { href: "/fiscal/nfe", label: "NF-e e NFC-e", icon: Package, perm: "fiscal.ver" },
    { href: "/fiscal/nfse", label: "NFS-e (Ambiente Nacional)", icon: Receipt, perm: "fiscal.ver" },
    { href: "/fiscal/emitir-nfse", label: "Emitir NFS-e", icon: FilePlus2, perm: "fiscal.ver" },
    { href: "/fiscal/fator-r", label: "Fator R", icon: Percent, perm: "fiscal.ver" },
    { href: "/fiscal/simulador", label: "Simulador tributário", icon: Scale, perm: "fiscal.ver" },
  ] },
  { group: "eSocial", items: [
    { href: "/esocial", label: "Eventos e envio", icon: Send, perm: "esocial.ver" },
    { href: "/certificados", label: "Certificados digitais", icon: KeyRound, office: "certificados.gerenciar" },
  ] },
  { group: "Relatórios", items: [
    { href: "/relatorios/balancete", label: "Balancete", icon: FileSpreadsheet, perm: "relatorios.ver" },
    { href: "/relatorios/balanco", label: "Balanço patrimonial", icon: BarChart3, perm: "relatorios.ver" },
    { href: "/relatorios/dre", label: "DRE", icon: ScrollText, perm: "relatorios.ver" },
    { href: "/relatorios/dfc", label: "DFC", icon: Waves, perm: "relatorios.ver" },
    { href: "/relatorios/dmpl", label: "DMPL e DLPA", icon: PieChart, perm: "relatorios.ver" },
    { href: "/relatorios/notas", label: "Notas explicativas", icon: FileText, perm: "relatorios.ver" },
    { href: "/relatorios/diario", label: "Livro Diário", icon: BookOpen, perm: "relatorios.ver" },
    { href: "/relatorios/razao", label: "Livro Razão", icon: BookOpen, perm: "relatorios.ver" },
  ] },
  { group: "Administração", items: [
    { href: "/usuarios", label: "Usuários e permissões", icon: Users, office: "usuarios.gerenciar" },
    { href: "/auditoria", label: "Auditoria", icon: Shield, office: "auditoria.ver" },
    { href: "/sistema", label: "Segurança e sistema", icon: ShieldCheck, office: "sistema.configurar" },
    { href: "/conta", label: "Minha conta", icon: UserCog },
  ] },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const { me, company, setCompanyId, can, canOffice } = useApp();
  const path = usePathname();
  const [open, setOpen] = useState(false);

  async function logout() {
    try { await api("/auth/logout", { method: "POST" }); } finally { window.location.href = "/login"; }
  }

  const nav = (
    <nav className="flex-1 overflow-y-auto px-3 py-4">
      {NAV.map((g) => {
        const items = g.items.filter((i) => (!i.perm || can(i.perm)) && (!i.office || canOffice(i.office)));
        if (!items.length) return null;
        return (
          <div key={g.group} className="mb-4">
            <div className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-navy-100/60">{g.group}</div>
            {items.map((i) => {
              const active = path === i.href || (i.href !== "/bancos" && path.startsWith(i.href + "/"));
              const Icon = i.icon;
              return (
                <Link key={i.href} href={i.href} onClick={() => setOpen(false)}
                  className={cx("flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm", active ? "bg-white/10 text-white" : "text-navy-100/80 hover:bg-white/5 hover:text-white")}>
                  <Icon size={16} /> {i.label}
                  {i.href === "/conta" && me.alertas_nao_lidos > 0 && <span className="ml-auto rounded-full bg-amber-400 px-1.5 text-[10px] font-semibold text-navy-900">{me.alertas_nao_lidos}</span>}
                </Link>
              );
            })}
          </div>
        );
      })}
    </nav>
  );

  return (
    <div className="min-h-screen lg:flex">
      <aside className={cx("fixed inset-y-0 left-0 z-40 flex w-64 flex-col bg-navy-900 text-white transition-transform lg:static lg:translate-x-0", open ? "translate-x-0" : "-translate-x-full")}>
        <div className="flex items-center justify-between px-5 py-4">
          <div>
            <div className="text-base font-semibold tracking-tight">Contábil Inteligente</div>
            <div className="truncate text-xs text-navy-100/70">{me.escritorio}</div>
          </div>
          <button className="lg:hidden" onClick={() => setOpen(false)} aria-label="Fechar menu"><X size={18} /></button>
        </div>
        {nav}
        <div className="border-t border-white/10 px-4 py-3 text-xs">
          <div className="font-medium">{me.nome}</div>
          <div className="text-navy-100/70">{me.papel_nome}</div>
          <button onClick={logout} className="mt-2 inline-flex items-center gap-1.5 text-navy-100/80 hover:text-white"><LogOut size={14} /> Sair</button>
        </div>
      </aside>
      {open && <div className="fixed inset-0 z-30 bg-slate-900/40 lg:hidden" onClick={() => setOpen(false)} />}
      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-slate-200 bg-white/95 px-4 py-2.5 backdrop-blur">
          <button className="lg:hidden" onClick={() => setOpen(true)} aria-label="Abrir menu"><Menu size={20} /></button>
          <div className="min-w-0 flex-1">
            {me.empresas.length > 0 ? (
              <select
                value={company?.id ?? ""}
                onChange={(e) => setCompanyId(Number(e.target.value))}
                className="w-full max-w-md truncate rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-navy-900"
                aria-label="Empresa selecionada"
              >
                {me.empresas.map((e) => (
                  <option key={e.id} value={e.id}>{e.razao_social} · {cnpj(e.cnpj)}</option>
                ))}
              </select>
            ) : (
              <span className="text-sm text-slate-500">Nenhuma empresa cadastrada</span>
            )}
          </div>
        </header>
        <main className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6">{children}</main>
      </div>
    </div>
  );
}

/** Exige empresa selecionada e permissão para renderizar a página. */
export function CompanyPage({ perm, children }: { perm: string; children: (companyId: number) => React.ReactNode }) {
  const { company, can } = useApp();
  if (!company) return <div className="rounded-lg border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500">Cadastre ou selecione uma empresa para continuar. <Link className="text-navy-700 underline" href="/empresas">Ir para empresas</Link></div>;
  if (!can(perm)) return <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">Seu perfil nesta empresa não permite acessar esta página.</div>;
  return <>{children(company.id)}</>;
}
