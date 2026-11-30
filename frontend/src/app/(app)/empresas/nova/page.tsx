"use client";
import { useApp } from "@/components/app-context";
import { CompanyForm } from "@/components/company-form";
import { PageHeader } from "@/components/ui";

export default function NovaEmpresa() {
  const { reload, setCompanyId } = useApp();
  return (
    <div>
      <PageHeader title="Nova empresa" />
      <CompanyForm onSaved={async (c) => { await reload(); setCompanyId(c.id); window.location.href = "/painel"; }} />
    </div>
  );
}
