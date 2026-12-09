"""DANFSe gerado a partir do XML autorizado da NFS-e (padrão nacional), usado quando o serviço de DANFSe do
Ambiente Nacional não responde. Mostra os dados da própria nota (nada é calculado aqui), a chave de acesso e o
QR Code da consulta pública, e diz no rodapé que foi gerado pelo sistema."""
from __future__ import annotations

import io
from datetime import datetime
from decimal import Decimal, InvalidOperation

from lxml import etree
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from app.services import nfse as dist
from app.services.common import DomainError

CONSULTA = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={chave}"
TRIB_ISSQN = {"1": "Operação tributável", "2": "Imunidade", "3": "Exportação de serviço", "4": "Não incidência"}
RET_ISSQN = {"1": "Não retido", "2": "Retido pelo tomador", "3": "Retido pelo intermediário"}
OP_SIMP = {"1": "Não optante", "2": "MEI", "3": "ME/EPP"}
REG_SN = {"1": "Tributos federais e municipal pelo Simples Nacional", "2": "Federais pelo SN e ISSQN fora dele",
          "3": "Federais e municipal fora do Simples Nacional"}

_s = ParagraphStyle("s", fontName="Helvetica", fontSize=7.5, leading=9.5)
_l = ParagraphStyle("l", parent=_s, fontSize=6, leading=7.5, textColor=colors.HexColor("#555555"))
_h = ParagraphStyle("h", parent=_s, fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=colors.white)
_t = ParagraphStyle("t", parent=_s, fontName="Helvetica-Bold", fontSize=12, leading=14)


def _money(v: str | None) -> str:
    if not v:
        return "-"
    try:
        q = Decimal(v).quantize(Decimal("0.01"))
    except InvalidOperation:
        return v
    return "R$ " + f"{q:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(v: str | None) -> str:
    return f"{v.replace('.', ',')}%" if v else "-"


def _doc(v: str | None) -> str:
    if not v:
        return "-"
    if len(v) == 14:
        return f"{v[:2]}.{v[2:5]}.{v[5:8]}/{v[8:12]}-{v[12:]}"
    if len(v) == 11:
        return f"{v[:3]}.{v[3:6]}.{v[6:9]}-{v[9:]}"
    return v


def _date(v: str | None, with_time: bool = False) -> str:
    if not v:
        return "-"
    try:
        d = datetime.fromisoformat(v.strip())
    except ValueError:
        return v
    return d.strftime("%d/%m/%Y %H:%M:%S" if with_time else "%d/%m/%Y")


def _cell(label: str, value) -> list:
    return [Paragraph(escape(label), _l), Paragraph(escape(str(value if value not in (None, "") else "-")), _s)]


def _section(title: str, rows: list[list[tuple[str, object]]], width: float) -> Table:
    data = [[Paragraph(escape(title), _h)]]
    for row in rows:
        inner = Table([[_cell(lbl, val) for lbl, val in row]], colWidths=[width / len(row)] * len(row))
        inner.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 1),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
        data.append([inner])
    t = Table(data, colWidths=[width])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2a44")),
                           ("LINEBELOW", (0, 1), (-1, -2), 0.25, colors.HexColor("#cccccc")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    return t


def _end(el) -> str:
    if el is None:
        return "-"
    t = lambda n: dist._txt(el, n)  # noqa: E731
    parts = [t("xLgr"), t("nro"), t("xCpl"), t("xBairro")]
    cep = t("CEP")
    return ", ".join(p for p in parts if p) + (f" - CEP {cep[:5]}-{cep[5:]}" if cep and len(cep) == 8 else "")


def render(xml: str, situacao: str = "NORMAL") -> bytes:
    try:
        root = etree.fromstring(xml.encode("utf-8"), parser=dist.PARSER)
    except etree.XMLSyntaxError:
        raise DomainError("XML da nota inválido; não foi possível montar o PDF.") from None
    inf = dist._ln(root, "infNFSe") if etree.QName(root).localname != "infNFSe" else root
    dps = dist._ln(inf, "infDPS") if inf is not None else None
    if inf is None or dps is None:
        raise DomainError("O XML não é de uma NFS-e autorizada do padrão nacional; não há PDF a montar.")
    t = lambda el, n: dist._txt(el, n)  # noqa: E731
    chave = (inf.get("Id") or "")[3:]
    emit, prest, toma = dist._ln(inf, "emit"), dist._ln(dps, "prest"), dist._ln(dps, "toma")
    val, vdps = dist._child(inf, "valores"), dist._ln(dps, "valores")
    tm, tf, pc = dist._ln(dps, "tribMun"), dist._ln(dps, "tribFed"), dist._ln(dps, "piscofins")
    amb = t(dps, "tpAmb")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=12 * mm,
                            title=f"DANFSe {t(inf, 'nNFSe') or ''}", author="Contábil Inteligente")
    w = A4[0] - 20 * mm
    story = []

    code = qr.QrCodeWidget(CONSULTA.format(chave=chave))
    b = code.getBounds()
    size = 26 * mm
    dr = Drawing(size, size, transform=[size / (b[2] - b[0]), 0, 0, size / (b[3] - b[1]), 0, 0])
    dr.add(code)
    head_left = [Paragraph("DANFSe - Documento Auxiliar da NFS-e", _t),
                 Paragraph(escape(f"NFS-e nº {t(inf, 'nNFSe') or '-'}   ·   Competência {_date(t(dps, 'dCompet'))}   ·   "
                                  f"Emissão {_date(t(inf, 'dhProc') or t(dps, 'dhEmi'), True)}"), _s),
                 Paragraph(escape(f"DPS série {t(dps, 'serie') or '-'} nº {t(dps, 'nDPS') or '-'}   ·   "
                                  f"Município emissor: {t(inf, 'xLocEmi') or t(dps, 'cLocEmi') or '-'}"), _s),
                 Spacer(1, 2 * mm), Paragraph("Chave de acesso", _l), Paragraph(escape(chave), ParagraphStyle("k", parent=_s, fontName="Courier-Bold")),
                 Paragraph("Consulte a autenticidade em www.nfse.gov.br/consultapublica", _l)]
    head = Table([[head_left, dr]], colWidths=[w - size - 4 * mm, size + 4 * mm])
    head.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(head)
    if amb == "2":
        story.append(Paragraph("<b>PRODUÇÃO RESTRITA - NFS-e SEM VALIDADE JURÍDICA</b>",
                               ParagraphStyle("w", parent=_s, textColor=colors.red, fontSize=10, leading=13)))
    if situacao != "NORMAL":
        story.append(Paragraph(f"<b>NFS-e {'CANCELADA' if situacao == 'CANCELADA' else 'SUBSTITUÍDA'}</b>",
                               ParagraphStyle("c", parent=_s, textColor=colors.red, fontSize=12, leading=15)))
    story.append(Spacer(1, 2 * mm))

    pe = emit if emit is not None else prest
    reg = dist._ln(prest, "regTrib")
    story.append(_section("PRESTADOR DO SERVIÇO", [
        [("CNPJ / CPF", _doc(dist._doc(pe))), ("Inscrição municipal", t(pe, "IM") or t(prest, "IM")), ("Telefone", t(pe, "fone"))],
        [("Nome / razão social", t(pe, "xNome")), ("E-mail", t(pe, "email"))],
        [("Endereço", _end(dist._ln(pe, "enderNac") if dist._ln(pe, "enderNac") is not None else dist._ln(pe, "end")))],
        [("Simples Nacional", OP_SIMP.get(t(reg, "opSimpNac") or "", "-")),
         ("Regime de apuração", REG_SN.get(t(reg, "regApTribSN") or "", "-"))],
    ], w))
    story.append(Spacer(1, 1.5 * mm))
    if toma is not None:
        story.append(_section("TOMADOR DO SERVIÇO", [
            [("CNPJ / CPF", _doc(dist._doc(toma))), ("Inscrição municipal", t(toma, "IM")), ("Telefone", t(toma, "fone"))],
            [("Nome / razão social", t(toma, "xNome")), ("E-mail", t(toma, "email"))],
            [("Endereço", _end(dist._ln(toma, "end")))],
        ], w))
    else:
        story.append(_section("TOMADOR DO SERVIÇO", [[("Tomador", "Não identificado na NFS-e")]], w))
    story.append(Spacer(1, 1.5 * mm))
    cs = dist._ln(dps, "cServ")
    story.append(_section("SERVIÇO PRESTADO", [
        [("Código de tributação nacional", f"{t(cs, 'cTribNac') or '-'} - {t(inf, 'xTribNac') or ''}".strip(" -")),
         ("Código municipal", f"{t(cs, 'cTribMun') or '-'} {t(inf, 'xTribMun') or ''}".strip())],
        [("Local da prestação", t(inf, "xLocPrestacao") or t(dps, "cLocPrestacao")), ("Código NBS", t(cs, "cNBS"))],
        [("Descrição do serviço", t(cs, "xDescServ"))],
    ], w))
    story.append(Spacer(1, 1.5 * mm))
    story.append(_section("TRIBUTAÇÃO MUNICIPAL (ISSQN)", [
        [("Tributação do ISSQN", TRIB_ISSQN.get(t(tm, "tribISSQN") or "", "-")),
         ("Município de incidência", t(inf, "xLocIncid") or t(inf, "cLocIncid")),
         ("Retenção do ISSQN", RET_ISSQN.get(t(tm, "tpRetISSQN") or "", "-"))],
        [("Valor do serviço", _money(t(vdps, "vServ"))), ("Desconto incondicionado", _money(t(vdps, "vDescIncond"))),
         ("Base de cálculo", _money(t(val, "vBC"))), ("Alíquota aplicada", _pct(t(val, "pAliqAplic") or t(tm, "pAliq"))),
         ("ISSQN apurado", _money(t(val, "vISSQN")))],
    ], w))
    story.append(Spacer(1, 1.5 * mm))
    story.append(_section("TRIBUTAÇÃO FEDERAL", [
        [("PIS", _money(t(pc, "vPis"))), ("COFINS", _money(t(pc, "vCofins"))), ("IRRF", _money(t(tf, "vRetIRRF"))),
         ("CSLL", _money(t(tf, "vRetCSLL"))), ("Contribuição previdenciária", _money(t(tf, "vRetCP")))],
    ], w))
    story.append(Spacer(1, 1.5 * mm))
    story.append(_section("VALOR TOTAL DA NFS-e", [
        [("Valor do serviço", _money(t(vdps, "vServ"))), ("Desconto condicionado", _money(t(vdps, "vDescCond"))),
         ("Desconto incondicionado", _money(t(vdps, "vDescIncond"))), ("Total de retenções", _money(t(val, "vTotalRet"))),
         ("VALOR LÍQUIDO", _money(t(val, "vLiq")))],
    ], w))
    tt = dist._ln(dps, "totTrib")
    aprox = ("Percentual do Simples Nacional: " + _pct(t(tt, "pTotTribSN"))) if t(tt, "pTotTribSN") else \
        (f"Federais {_pct(t(tt, 'pTotTribFed'))}, estaduais {_pct(t(tt, 'pTotTribEst'))}, municipais {_pct(t(tt, 'pTotTribMun'))}"
         if dist._ln(tt, "pTotTrib") is not None else
         (f"Federais {_money(t(tt, 'vTotTribFed'))}, estaduais {_money(t(tt, 'vTotTribEst'))}, municipais {_money(t(tt, 'vTotTribMun'))}"
          if dist._ln(tt, "vTotTrib") is not None else "Não informado"))
    story.append(Spacer(1, 1.5 * mm))
    story.append(_section("INFORMAÇÕES COMPLEMENTARES", [
        [("Valor aproximado dos tributos (Lei 12.741/2012)", aprox)],
        [("Informações complementares", t(dps, "xInfComp") or t(inf, "xOutInf"))],
    ], w))

    def footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawString(10 * mm, 6 * mm, "Gerado pelo Contábil Inteligente a partir do XML autorizado da NFS-e, porque o serviço de DANFSe do "
                                            "Ambiente Nacional não respondeu. Confira a autenticidade pela chave de acesso.")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
