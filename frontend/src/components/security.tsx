"use client";
import { Badge } from "./ui";

export function AlertBadge({ g }: { g: string }) {
  return g === "CRITICO" ? <Badge tone="red">Crítico</Badge> : g === "ALERTA" ? <Badge tone="amber">Alerta</Badge> : <Badge>Aviso</Badge>;
}
