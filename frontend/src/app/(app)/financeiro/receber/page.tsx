"use client";
import { CompanyPage } from "@/components/shell";
import { TitlesPage } from "@/components/titles-page";

export default function Page() {
  return <CompanyPage perm="financeiro.ver">{(cid) => <TitlesPage cid={cid} kind="RECEBER" />}</CompanyPage>;
}
