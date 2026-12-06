"""Exportação de relatórios em CSV, Excel (XLSX) e PDF a partir de uma representação tabular comum."""
import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.common import DomainError


@dataclass
class Col:
    label: str
    kind: str = "text"  # text | money | dc


@dataclass
class Row:
    cells: list
    bold: bool = False
    indent: int = 0


@dataclass
class TableReport:
    title: str
    company: str
    period: str
    columns: list[Col]
    rows: list[Row] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Bloco de assinaturas ao final: (nome, cargo/qualificação)
    signatures: list[tuple[str, str]] = field(default_factory=list)


BLANK = "_" * 40


def signatures(company) -> list[dict]:
    """Assinaturas das demonstrações: representante legal e contador (com CRC), a partir do cadastro da empresa.

    CPFs não são impressos. Campos não cadastrados saem em branco para assinatura manual.
    """
    crc = (company.contador_crc or "").strip()
    return [
        {"nome": (company.responsavel_nome or "").strip() or None, "cargo": "Representante legal",
         "faltando": not (company.responsavel_nome or "").strip()},
        {"nome": (company.contador_nome or "").strip() or None,
         "cargo": f"Contador(a) - CRC {crc}" if crc else "Contador(a) - CRC ____________",
         "faltando": not ((company.contador_nome or "").strip() and crc)},
    ]


def signature_pairs(company) -> list[tuple[str, str]]:
    return [(s["nome"] or "", s["cargo"]) for s in signatures(company)]


def _d(v) -> str:
    if isinstance(v, (date, datetime)):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-":
        return f"{v[8:]}/{v[5:7]}/{v[:4]}"
    return str(v)


def br_money(v) -> str:
    if v is None or v == "":
        return ""
    s = f"{Decimal(str(v)):,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _cell_text(col: Col, v) -> str:
    if v is None:
        return ""
    if col.kind == "money":
        return br_money(v)
    if col.kind == "dc":
        return f"{br_money(v['valor'])} {v['dc']}".strip() if isinstance(v, dict) else br_money(v)
    return _d(v)


# ------------------------------------------------------------------ renderizadores

def to_csv(t: TableReport) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([t.company])
    w.writerow([t.title])
    w.writerow([t.period])
    w.writerow([c.label for c in t.columns])
    for r in t.rows:
        w.writerow([("  " * r.indent if i == 0 else "") + _cell_text(c, v) for i, (c, v) in enumerate(zip(t.columns, r.cells))])
    for n in t.notes:
        w.writerow([n])
    if t.signatures:
        w.writerow([])
        w.writerow([BLANK for _ in t.signatures])
        w.writerow([name for name, _ in t.signatures])
        w.writerow([role for _, role in t.signatures])
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(t: TableReport) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = t.title[:31]
    ws.append([t.company])
    ws.append([t.title])
    ws.append([t.period])
    ws["A1"].font = Font(bold=True)
    ws["A2"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([c.label for c in t.columns])
    header_row = ws.max_row
    for cell in ws[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0B1F3A")
    for r in t.rows:
        values = []
        for c, v in zip(t.columns, r.cells):
            if c.kind == "money" and v not in (None, ""):
                values.append(float(Decimal(str(v))))
            elif c.kind == "dc" and isinstance(v, dict):
                n = float(Decimal(str(v["valor"])))
                values.append(-n if v["dc"] == "C" else n)
            else:
                values.append(_cell_text(c, v))
        ws.append(values)
        row = ws.max_row
        for i, c in enumerate(t.columns, start=1):
            cell = ws.cell(row=row, column=i)
            if c.kind in ("money", "dc"):
                cell.number_format = '#,##0.00;[Red]-#,##0.00'
            if r.bold:
                cell.font = Font(bold=True)
        if r.indent:
            ws.cell(row=row, column=1).alignment = Alignment(indent=r.indent)
    for n in t.notes:
        ws.append([n])
    if any(c.kind == "dc" for c in t.columns):
        ws.append(["Colunas D/C: valores positivos = saldo devedor; negativos = saldo credor."])
    if t.signatures:
        ws.append([])
        ws.append([])
        ws.append([BLANK for _ in t.signatures])
        ws.append([name for name, _ in t.signatures])
        ws.append([role for _, role in t.signatures])
    for i, c in enumerate(t.columns, start=1):
        width = max([len(c.label)] + [len(_cell_text(c, r.cells[i - 1])) + r.indent * 2 for r in t.rows] or [10])
        ws.column_dimensions[ws.cell(row=header_row, column=i).column_letter].width = min(max(width + 2, 10), 70)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def to_pdf(t: TableReport) -> bytes:
    buf = io.BytesIO()
    wide = len(t.columns) > 5
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4) if wide else A4, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=t.title, author=t.company)
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=7.5, leading=9)
    small_b = small.clone("smallb", fontName="Helvetica-Bold")
    story = [Paragraph(t.company, styles["Heading4"]), Paragraph(t.title, styles["Heading2"]), Paragraph(t.period, styles["BodyText"]),
             Spacer(1, 4 * mm)]
    data = [[Paragraph(f"<b>{c.label}</b>", small) for c in t.columns]]
    for r in t.rows:
        cells = []
        for i, (c, v) in enumerate(zip(t.columns, r.cells)):
            text = _cell_text(c, v).replace("&", "&amp;").replace("<", "&lt;")
            if i == 0 and r.indent:
                text = "&nbsp;" * (r.indent * 3) + text
            cells.append(Paragraph(text, small_b if r.bold else small))
        data.append(cells)
    avail = doc.width
    first = avail * (0.4 if len(t.columns) > 2 else 0.6)
    rest = (avail - first) / max(len(t.columns) - 1, 1)
    table = Table(data, colWidths=[first] + [rest] * (len(t.columns) - 1), repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E3EBF6")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#0B1F3A")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#E2E8F0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    for i, c in enumerate(t.columns):
        if c.kind in ("money", "dc"):
            style.append(("ALIGN", (i, 0), (i, -1), "RIGHT"))
    table.setStyle(TableStyle(style))
    for row in data:
        for i, c in enumerate(t.columns):
            if c.kind in ("money", "dc"):
                row[i].style = row[i].style.clone("r", alignment=2)
    story.append(table)
    for n in t.notes:
        story += [Spacer(1, 3 * mm), Paragraph(n, small)]
    if t.signatures:
        sig = styles["BodyText"].clone("sig", fontSize=8.5, leading=11, alignment=1)
        esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;")  # noqa: E731
        cells = [[Paragraph(f"{'_' * 45}<br/><b>{esc(name)}</b><br/>{esc(role)}" if name else f"{'_' * 45}<br/>&nbsp;<br/>{esc(role)}", sig)
                  for name, role in t.signatures]]
        sig_table = Table(cells, colWidths=[doc.width / len(t.signatures)] * len(t.signatures))
        sig_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        sig_table.keepWithPrevious = True
        story += [Spacer(1, 18 * mm), sig_table]
    story += [Spacer(1, 4 * mm), Paragraph(f"Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')} pelo Contábil Inteligente.", small)]
    doc.build(story)
    return buf.getvalue()


RENDERERS = {
    "csv": (to_csv, "text/csv; charset=utf-8", "csv"),
    "xlsx": (to_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "pdf": (to_pdf, "application/pdf", "pdf"),
}


def render(t: TableReport, fmt: str) -> tuple[bytes, str, str]:
    if fmt not in RENDERERS:
        raise DomainError("Formato inválido. Use pdf, xlsx ou csv.")
    fn, mime, ext = RENDERERS[fmt]
    return fn(t), mime, ext


# ------------------------------------------------------------------ conversão dos relatórios

def period(a, b) -> str:
    return f"Período: {_d(a)} a {_d(b)}"


def trial_balance_table(d: dict, company: str) -> TableReport:
    t = TableReport("Balancete de verificação", company, period(d["inicio"], d["fim"]),
                    [Col("Conta"), Col("Saldo anterior", "dc"), Col("Débitos", "money"), Col("Créditos", "money"), Col("Saldo atual", "dc")])
    for l in d["linhas"]:
        t.rows.append(Row([f"{l['codigo']} {l['nome']}", l["saldo_anterior"], l["debitos"], l["creditos"], l["saldo_atual"]],
                          bold=not l["analitica"], indent=l["nivel"] - 1))
    t.rows.append(Row(["Totais do período", None, d["total_debitos"], d["total_creditos"], None], bold=True))
    return t


def balance_sheet_table(d: dict, company: str) -> TableReport:
    cmp_ = d.get("data_comparativo")
    cols = [Col("Conta"), Col("Saldo anterior", "money"), Col("Débitos", "money"), Col("Créditos", "money"), Col(f"Saldo em {_d(d['data'])}", "money")]
    if cmp_:
        cols.append(Col(f"Saldo em {_d(cmp_)}", "money"))
    t = TableReport("Balanço patrimonial", company, f"Em {_d(d['data'])}", cols)
    for sec in ("ativo", "passivo"):
        for r in d[sec]:
            cells = [f"{r['codigo']} {r['nome']}", r["saldo_anterior"], r["debitos"], r["creditos"], r["saldo_atual"]]
            if cmp_:
                cells.append(r["comparativo"])
            t.rows.append(Row(cells, bold=not r["analitica"], indent=r["nivel"] - 1))
        if sec == "passivo":
            re = d["resultado_exercicio"]
            cells = ["Resultado do exercício (não apurado)", re["saldo_anterior"], None, None, re["saldo_atual"]]
            if cmp_:
                cells.append(re["comparativo"])
            t.rows.append(Row(cells, indent=2))
    t.rows.append(Row(["Total do ativo", None, None, None, d["totais"]["ativo"]] + ([d["totais_comparativo"]["ativo"]] if cmp_ else []), bold=True))
    t.rows.append(Row(["Total do passivo + patrimônio líquido", None, None, None, d["totais"]["passivo_mais_pl"]]
                      + ([d["totais_comparativo"]["passivo_mais_pl"]] if cmp_ else []), bold=True))
    t.notes.append("Validação: ativo = passivo + patrimônio líquido." if d["fechado"] else f"ATENÇÃO: diferença de {br_money(d['diferenca'])}.")
    return t


def income_statement_table(d: dict, company: str) -> TableReport:
    cmp_ = d.get("comparativo_inicio")
    cols = [Col("Descrição"), Col(f"{_d(d['inicio'])} a {_d(d['fim'])}", "money")]
    if cmp_:
        cols.append(Col(f"{_d(d['comparativo_inicio'])} a {_d(d['comparativo_fim'])}", "money"))
    t = TableReport("Demonstração do Resultado do Exercício", company, period(d["inicio"], d["fim"]), cols)
    for l in d["linhas"]:
        t.rows.append(Row([l["descricao"], l["valor"]] + ([l["comparativo"]] if cmp_ else []), bold=True))
        for c in l["contas"]:
            t.rows.append(Row([f"{c['codigo']} {c['nome']}", c["valor"]] + ([c["comparativo"]] if cmp_ else []), indent=max(c["nivel"] - 1, 1)))
    return t


def journal_table(entries: list, company: str, start, end) -> TableReport:
    t = TableReport("Livro Diário", company, period(start, end),
                    [Col("Data / lançamento / conta"), Col("Histórico"), Col("Débito", "money"), Col("Crédito", "money")])
    for e in entries:
        label = f"{_d(e['data'])} - Nº {e['numero']} - {e.get('origem_descricao') or e['origem']}"
        if e.get("conciliado"):
            label += " (conciliado)"
        if e["status"] == "ESTORNADO":
            label += " (estornado)"
        t.rows.append(Row([label, e["historico"], None, None], bold=True))
        for p in e["partidas"]:
            t.rows.append(Row([f"{p['codigo']} {p['conta']}", "", p["debito"] if Decimal(str(p["debito"])) else None,
                               p["credito"] if Decimal(str(p["credito"])) else None], indent=1))
    return t


def ledger_table(d: dict, company: str) -> TableReport:
    t = TableReport(f"Livro Razão - {d['conta']['codigo']} {d['conta']['nome']}", company, period(d["inicio"], d["fim"]),
                    [Col("Data"), Col("Lanç."), Col("Histórico"), Col("Débito", "money"), Col("Crédito", "money"), Col("Saldo", "dc")])
    t.rows.append(Row(["Saldo anterior", "", "", None, None, d["saldo_anterior"]], bold=True))
    for m in d["movimentos"]:
        t.rows.append(Row([m["data"], str(m["lancamento"]), m["historico"], m["debito"] if Decimal(str(m["debito"])) else None,
                           m["credito"] if Decimal(str(m["credito"])) else None, m["saldo"]]))
    t.rows.append(Row(["Saldo final", "", "", None, None, d["saldo_final"]], bold=True))
    return t


def dfc_table(d: dict, company: str) -> TableReport:
    t = TableReport("Demonstração dos Fluxos de Caixa (método direto)", company, period(d["inicio"], d["fim"]),
                    [Col("Descrição"), Col("Entradas", "money"), Col("Saídas", "money"), Col("Líquido", "money")])
    for a in d["atividades"]:
        t.rows.append(Row([a["descricao"], None, None, None], bold=True))
        for l in a["linhas"]:
            t.rows.append(Row([l["descricao"].capitalize(), l["entradas"], l["saidas"], l["valor"]], indent=1))
        t.rows.append(Row([f"Caixa líquido: {a['descricao'].lower().replace('fluxo de caixa das ', '')}", None, None, a["total"]], bold=True))
    t.rows.append(Row(["Variação líquida de caixa e equivalentes", None, None, d["variacao_liquida"]], bold=True))
    t.rows.append(Row(["Caixa e equivalentes no início do período", None, None, d["saldo_inicial"]]))
    t.rows.append(Row(["Caixa e equivalentes no fim do período", None, None, d["saldo_final"]], bold=True))
    return t


def dmpl_table(d: dict, company: str) -> TableReport:
    cols = [Col("Descrição")] + [Col(c["nome"], "money") for c in d["colunas"]] + [Col("Total", "money")]
    t = TableReport("Demonstração das Mutações do Patrimônio Líquido", company, period(d["inicio"], d["fim"]), cols)
    ids = [c["id"] for c in d["colunas"]]

    def row(label, block, bold=False):
        t.rows.append(Row([label] + [block["valores"][i] for i in ids] + [block["total"]], bold=bold))

    row(f"Saldo em {_d(d['inicio'])} (início)", d["saldo_inicial"], True)
    for m in d["movimentos"]:
        row(m["descricao"], m)
    row(f"Saldo em {_d(d['fim'])}", d["saldo_final"], True)
    return t


def dlpa_table(d: dict, company: str) -> TableReport:
    t = TableReport("Demonstração de Lucros ou Prejuízos Acumulados", company, period(d["inicio"], d["fim"]), [Col("Descrição"), Col("Valor", "money")])
    t.rows.append(Row(["Saldo no início do período", d["saldo_inicial"]], bold=True))
    for m in d["movimentos"]:
        t.rows.append(Row([m["descricao"], m["valor"]], indent=1))
    t.rows.append(Row(["Saldo no fim do período", d["saldo_final"]], bold=True))
    if Decimal(str(d["resultado_nao_apurado"])):
        t.notes.append(f"Resultado do exercício ainda não apurado/transferido: {br_money(d['resultado_nao_apurado'])}.")
    return t


def notes_table(d: dict, company: str) -> TableReport:
    t = TableReport(f"Notas explicativas - exercício {d['ano']}", company, f"Exercício de {d['ano']}", [Col("Nota"), Col("Texto")])
    for i, s in enumerate(d["secoes"], start=1):
        if (s.get("texto") or "").strip():
            t.rows.append(Row([f"{i}. {s['titulo']}", s["texto"]]))
    return t


# ------------------------------------------------------------------ recibos de pagamento (folha)

def payslips_pdf(run: dict, company: str) -> bytes:
    """Um recibo por página, com proventos, descontos, líquido, bases e campo de assinatura."""
    from reportlab.platypus import PageBreak

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Recibos - {run['tipo_nome']}", author=company)
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=8, leading=10)
    right = small.clone("right", alignment=2)
    bold = small.clone("bold", fontName="Helvetica-Bold")
    comp = run["competencia"]
    comp_txt = comp.strftime("%m/%Y") if hasattr(comp, "strftime") else str(comp)[:7]
    story = []
    for n, r in enumerate(run["recibos"]):
        if n:
            story.append(PageBreak())
        f = r["funcionario"]
        story += [Paragraph(company, styles["Heading4"]),
                  Paragraph(f"Recibo de pagamento - {run['tipo_nome']} - competência {comp_txt}", styles["Heading3"]),
                  Paragraph(f"{f['matricula']} - {f['nome']} - {f['cargo']}", small), Spacer(1, 3 * mm)]
        data = [[Paragraph("<b>Cód.</b>", small), Paragraph("<b>Descrição</b>", small), Paragraph("<b>Referência</b>", small),
                 Paragraph("<b>Proventos</b>", right), Paragraph("<b>Descontos</b>", right)]]
        info = []
        for i in r["rubricas"]:
            if i["tipo"] == "I":
                info.append(i)
                continue
            data.append([Paragraph(i["codigo"], small), Paragraph(i["descricao"].replace("&", "&amp;"), small), Paragraph(i["referencia"], small),
                         Paragraph(br_money(i["valor"]) if i["tipo"] == "P" else "", right),
                         Paragraph(br_money(i["valor"]) if i["tipo"] == "D" else "", right)])
        data.append([Paragraph("", small), Paragraph("<b>Totais</b>", small), Paragraph("", small),
                     Paragraph(f"<b>{br_money(r['proventos'])}</b>", right), Paragraph(f"<b>{br_money(r['descontos'])}</b>", right)])
        data.append([Paragraph("", small), Paragraph("<b>Valor líquido</b>", small), Paragraph("", small), Paragraph("", right),
                     Paragraph(f"<b>{br_money(r['liquido'])}</b>", right)])
        t = Table(data, colWidths=[14 * mm, 78 * mm, 28 * mm, 31 * mm, 31 * mm], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E3EBF6")),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
                               ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#0B1F3A"))]))
        story.append(t)
        b = r["bases"]
        bases = [f"Base INSS: {br_money(b.get('base_inss', 0))}", f"Base FGTS: {br_money(b.get('base_fgts', 0))}",
                 f"FGTS do mês: {br_money(b.get('fgts', 0))}", f"Base IRRF: {br_money(b.get('base_irrf', 0))}"]
        story += [Spacer(1, 2 * mm), Paragraph(" | ".join(bases), small)]
        for i in info:
            story.append(Paragraph(f"{i['descricao']}: {br_money(i['valor'])} ({i['referencia'] or 'informativo'})", small))
        story += [Spacer(1, 3 * mm), Paragraph("<b>Memória de cálculo</b>", bold)]
        story += [Paragraph(m.replace("&", "&amp;").replace("<", "&lt;"), small) for m in r["memoria"]]
        story += [Spacer(1, 14 * mm), Paragraph("Declaro ter recebido a importância líquida discriminada neste recibo.", small),
                  Spacer(1, 10 * mm), Paragraph("_______________________________________ &nbsp;&nbsp; Data: ____/____/______", small),
                  Paragraph(f["nome"], small)]
    if not story:
        story.append(Paragraph("Nenhum recibo.", small))
    doc.build(story)
    return buf.getvalue()
