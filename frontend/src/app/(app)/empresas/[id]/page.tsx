"use client";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useApp, useData } from "@/components/app-context";
import { CompanyForm } from "@/components/company-form";
import { Alert, Loading, PageHeader } from "@/components/ui";
import { api } from "@/lib/api";

export default function EditarEmpresa() {
  const { id } = useParams<{ id: string }>();
  const { me, reload } = useApp();
  const [saved, setSaved] = useState(false);
  const { data, error, loading } = useData<any>(() => api(`/companies/${id}`), [id]);
  const perms = me.empresas.find((e) => e.id === Number(id))?.permissoes || [];
  if (loading) return <Loading />;
  if (error) return <Alert>{error}</Alert>;
  return (
    <div>
      <PageHeader title={data.razao_social} subtitle="Dados cadastrais da empresa" />
      {saved && <div className="mb-4"><Alert tone="green">Alterações salvas.</Alert></div>}
      <CompanyForm key={JSON.stringify(data)} initial={data} id={Number(id)} readOnly={!perms.includes("empresa.editar")}
        onSaved={async () => { setSaved(true); await reload(); window.scrollTo({ top: 0 }); }} />
    </div>
  );
}
