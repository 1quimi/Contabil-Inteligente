"use client";
import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "@/lib/api";

export type CompanyRef = { id: number; razao_social: string; nome_fantasia: string | null; cnpj: string; papel: string; permissoes: string[] };
export type Me = {
  id: number; nome: string; email: string; papel: string; papel_nome: string; escritorio: string;
  permissoes: string[]; must_change_password: boolean; empresas: CompanyRef[];
  mfa_ativo: boolean; mfa_obrigatorio: boolean; alertas_nao_lidos: number;
};

type Ctx = {
  me: Me;
  company: CompanyRef | null;
  setCompanyId: (id: number) => void;
  can: (perm: string) => boolean;
  canOffice: (perm: string) => boolean;
  reload: () => Promise<void>;
};

const AppCtx = createContext<Ctx | null>(null);
const KEY = "ci.company";

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [companyId, setCid] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const m = await api<Me>("/auth/me");
      setMe(m);
      let saved: number | null = null;
      try { saved = Number(localStorage.getItem(KEY)) || null; } catch {}
      setCid((cur) => {
        const want = cur ?? saved;
        return m.empresas.find((e) => e.id === want)?.id ?? m.empresas[0]?.id ?? null;
      });
    } catch (e: any) {
      if (e?.status === 401) window.location.href = "/login";
      else setError(e?.message || "Falha ao carregar.");
    }
  }, []);

  useEffect(() => { reload(); }, [reload]);

  if (error) return <div className="p-8 text-sm text-red-700">{error}</div>;
  if (!me) return <div className="p-8 text-sm text-slate-500">Carregando…</div>;
  const company = me.empresas.find((e) => e.id === companyId) || null;
  const value: Ctx = {
    me,
    company,
    setCompanyId: (id) => { setCid(id); try { localStorage.setItem(KEY, String(id)); } catch {} },
    can: (perm) => !!company?.permissoes.includes(perm),
    canOffice: (perm) => me.permissoes.includes(perm),
    reload,
  };
  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>;
}

export function useApp() {
  const c = useContext(AppCtx);
  if (!c) throw new Error("useApp fora do AppProvider");
  return c;
}

/** Carrega dados da API e recarrega quando as dependências mudam. */
export function useData<T>(fn: () => Promise<T> | null, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const p = fn();
    if (!p) { setLoading(false); return; }
    let alive = true;
    setLoading(true);
    setError(null);
    p.then((d) => alive && setData(d))
      .catch((e) => alive && setError(e?.message || "Erro ao carregar."))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, loading, refresh: () => setTick((t) => t + 1), setData };
}
