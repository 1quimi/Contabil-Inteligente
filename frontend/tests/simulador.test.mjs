// Testes dos cálculos do simulador tributário: npm test (Node 22, sem dependências).
import assert from "node:assert/strict";
import { test } from "node:test";
import { calculateTaxes } from "../src/lib/simulador/tax.ts";
import { findCnaeByCode, formatCnae, searchCnae } from "../src/lib/simulador/cnae.ts";

const near = (a, b) => assert.ok(Math.abs(a - b) < 0.01, `${a} != ${b}`);
const byRegime = (r) => Object.fromEntries(r.results.map((x) => [x.regime, x]));

test("CNAE: formato, busca e só subclasses selecionáveis", () => {
  assert.equal(formatCnae("6201501"), "62.01-5-01");
  assert.equal(findCnaeByCode("96.02-5"), null); // classe, não selecionável
  assert.equal(findCnaeByCode("96.02-5-01").simplesAnnex, "III");
  const r = searchCnae("cabeleireiros");
  assert.ok(r.some((c) => c.code === "96.02-5") && r.some((c) => c.code === "96.02-5-01"));
});

test("Simples: Anexo III, faixa 1, com pró-labore isento de IRPF (redução 2026)", () => {
  const cnae = findCnaeByCode("96.02-5-01");
  const r = byRegime(calculateTaxes({ revenueSources: [10000], deductibleExpenses: 0, proLabore: 3000, cnaeCode: cnae.code }, cnae));
  const s = r["Simples Nacional"];
  // RBT12 = 120.000: alíquota nominal 6%, DAS = 600; INSS 11% de 3.000 = 330; IRPF 0 (até R$ 5.000)
  near(s.totalTax, 600 + 330);
  assert.equal(s.taxBreakdown.length, 2);
  assert.match(s.taxBreakdown[0].name, /^DAS \(Anexo III, alíquota efetiva 6,00%\)/);
  assert.match(s.taxBreakdown[1].name, /^INSS Pró-labore/);
});

test("Simples Anexo IV soma a CPP de 20% sobre o pró-labore, recolhida fora do DAS", () => {
  const cnae = { ...findCnaeByCode("96.02-5-01"), simplesAnnex: "IV" };
  const s = byRegime(calculateTaxes({ revenueSources: [10000], deductibleExpenses: 0, proLabore: 3000, cnaeCode: cnae.code }, cnae))["Simples Nacional"];
  near(s.totalTax, 10000 * 0.045 + 330 + 600);
  assert.ok(s.taxBreakdown.some((t) => t.name.startsWith("CPP fora do DAS") && Math.abs(t.value - 600) < 0.01));
});

test("Fator R: Anexo V vai para o III com pró-labore >= 28% da receita", () => {
  const cnae = { ...findCnaeByCode("96.02-5-01"), simplesAnnex: "V" };
  const low = byRegime(calculateTaxes({ revenueSources: [10000], deductibleExpenses: 0, proLabore: 1000, cnaeCode: cnae.code }, cnae))["Simples Nacional"];
  assert.match(low.taxBreakdown[0].name, /^DAS \(Anexo V,/);
  assert.match(low.notes, /Fator R/);
  const high = byRegime(calculateTaxes({ revenueSources: [10000], deductibleExpenses: 0, proLabore: 2800, cnaeCode: cnae.code }, cnae))["Simples Nacional"];
  assert.match(high.taxBreakdown[0].name, /^DAS \(Anexo III,/);
});

test("MEI só até R$ 81 mil por ano e para atividade permitida", () => {
  const cnae = findCnaeByCode("96.02-5-01");
  assert.equal(byRegime(calculateTaxes({ revenueSources: [6000], deductibleExpenses: 0, proLabore: 0, cnaeCode: cnae.code }, cnae)).MEI.isApplicable, true);
  assert.equal(byRegime(calculateTaxes({ revenueSources: [7000], deductibleExpenses: 0, proLabore: 0, cnaeCode: cnae.code }, cnae)).MEI.isApplicable, false);
});

test("Lucro Real sem lucro zera IRPJ/CSLL e indica o regime de menor custo", () => {
  const cnae = findCnaeByCode("96.02-5-01");
  const res = calculateTaxes({ revenueSources: [10000], deductibleExpenses: 9000, proLabore: 1000, cnaeCode: cnae.code }, cnae);
  const real = byRegime(res)["Lucro Real"];
  assert.equal(real.taxBreakdown[0].value, 0);
  const best = res.results.filter((r) => r.isApplicable).reduce((p, c) => (c.totalTax < p.totalTax ? c : p));
  assert.match(res.summary, new RegExp(best.regime.replace(/[()]/g, ".")));
});

test("Caso G. MELO (PGDAS 10/2026): Fator R pela folha real dos 12 meses, não pelo pró-labore do mês", () => {
  const cnae = { ...findCnaeByCode("96.02-5-01"), simplesAnnex: "V" };
  const base = { revenueSources: [10031], deductibleExpenses: 0, proLabore: 2809, cnaeCode: cnae.code };
  // só pelo pró-labore do mês daria 28,003% e Anexo III (o erro que o usuário viu)
  assert.match(byRegime(calculateTaxes(base, cnae))["Simples Nacional"].taxBreakdown[0].name, /Anexo III/);
  // folha informada no PGDAS: 0 + 0 + 2.350 × 4 + 2.800 + 2.809 = 15.009; RBT12 84.013,34
  const s = byRegime(calculateTaxes({ ...base, history: { folha: 15009, receita: 84013.34, meses: 12 } }, cnae))["Simples Nacional"];
  assert.match(s.taxBreakdown[0].name, /^DAS \(Anexo V, alíquota efetiva 15,50%\)/);
  near(s.taxBreakdown[0].value, 1554.80);  // DAS do PGDAS: R$ 1.554,80
  assert.match(s.notes, /Fator R 17,87%/);
  assert.match(s.notes, /faltam R\$\s?8\.514,74 de folha/);
});

test("Início de atividade: RBT12 da faixa é a média dos meses × 12", () => {
  const cnae = { ...findCnaeByCode("96.02-5-01"), simplesAnnex: "III" };
  // 6 meses somando 150 mil: RBT12 proporcional = 300 mil, 2ª faixa do Anexo III (11,2% − 9.360)
  const s = byRegime(calculateTaxes({ revenueSources: [25000], deductibleExpenses: 0, proLabore: 0, cnaeCode: cnae.code,
    history: { folha: 0, receita: 150000, meses: 6 } }, cnae))["Simples Nacional"];
  near(s.taxBreakdown[0].value, 25000 * ((300000 * 0.112 - 9360) / 300000));
});
