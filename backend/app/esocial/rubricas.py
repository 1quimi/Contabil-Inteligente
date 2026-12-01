"""Tabela de rubricas do empregador (S-1010) e correspondência com as rubricas do cálculo da folha.

Naturezas: Tabela 03 do eSocial; incidências: codIncCP (leiaute S-1010), codIncIRRF (Tabela 21), codIncFGTS (leiaute S-1010).
Conferidas com o Anexo I dos leiautes S-1.3 (cons. até NT 06/2026). O contador deve revisar as incidências antes do
primeiro envio em produção, como em qualquer sistema de folha: elas determinam as bases enviadas à Receita.
"""
from dataclasses import dataclass

ID_TABELA = "CONTABIL"  # ideTabRubr


@dataclass(frozen=True)
class Rubrica:
    codigo: str
    descricao: str
    natureza: str  # natRubr
    tipo: int  # tpRubr: 1 provento, 2 desconto, 3 informativa
    cp: str  # codIncCP
    irrf: str  # codIncIRRF
    fgts: str  # codIncFGTS


_R = [
    Rubrica("001", "Salário", "1000", 1, "11", "11", "11"),
    Rubrica("002", "Horas extras 50%", "1003", 1, "11", "11", "11"),
    Rubrica("003", "Horas extras 100%", "1003", 1, "11", "11", "11"),
    Rubrica("004", "DSR sobre horas extras", "1002", 1, "11", "11", "11"),
    Rubrica("010", "Pró-labore", "3508", 1, "11", "11", "00"),
    Rubrica("101", "Férias", "1016", 1, "11", "13", "11"),
    Rubrica("102", "1/3 constitucional de férias", "1017", 1, "11", "13", "11"),
    Rubrica("103", "Abono pecuniário de férias", "1023", 1, "00", "75", "00"),
    Rubrica("104", "1/3 sobre abono pecuniário", "1023", 1, "00", "75", "00"),
    Rubrica("201", "13º salário - adiantamento (1ª parcela)", "5504", 1, "00", "9", "12"),
    Rubrica("202", "13º salário", "5001", 1, "12", "12", "12"),
    Rubrica("203", "Desconto do adiantamento do 13º", "9214", 2, "00", "9", "00"),
    Rubrica("301", "Saldo de salário na rescisão", "6000", 1, "11", "11", "11"),
    Rubrica("302", "Aviso prévio indenizado", "6003", 1, "00", "74", "21"),
    Rubrica("303", "13º salário proporcional na rescisão", "6002", 1, "12", "12", "12"),
    Rubrica("304", "Desconto do adiantamento do 13º na rescisão", "9214", 2, "00", "9", "00"),
    Rubrica("305", "Férias vencidas na rescisão", "6007", 1, "00", "74", "00"),
    Rubrica("306", "1/3 sobre férias vencidas", "6007", 1, "00", "74", "00"),
    Rubrica("307", "Férias proporcionais", "6006", 1, "00", "74", "00"),
    Rubrica("308", "1/3 sobre férias proporcionais", "6006", 1, "00", "74", "00"),
    Rubrica("309", "Férias em dobro na rescisão", "6004", 1, "00", "74", "00"),
    Rubrica("310", "1/3 sobre férias em dobro", "6004", 1, "00", "74", "00"),
    Rubrica("501", "Faltas", "9207", 2, "11", "11", "11"),
    Rubrica("503", "Vale-transporte", "9216", 2, "00", "9", "00"),
    Rubrica("504", "Desconto de adiantamento salarial", "9200", 2, "00", "9", "00"),
    Rubrica("520", "Desconto do aviso prévio não cumprido", "6901", 2, "00", "9", "00"),
    Rubrica("601", "INSS", "9201", 2, "31", "41", "00"),
    Rubrica("601F", "INSS sobre férias", "9201", 2, "31", "43", "00"),
    Rubrica("601D", "INSS sobre 13º salário", "9201", 2, "32", "42", "00"),
    Rubrica("602", "IRRF", "9203", 2, "00", "31", "00"),
    Rubrica("602F", "IRRF sobre férias", "9203", 2, "00", "33", "00"),
    Rubrica("602D", "IRRF sobre 13º salário", "9203", 2, "00", "32", "00"),
    Rubrica("OD", "Outros descontos", "9299", 2, "00", "9", "00"),
]
# Outros proventos: uma rubrica para cada combinação de incidências escolhida no cálculo.
for _cp in (True, False):
    for _ir in (True, False):
        for _fg in (True, False):
            _R.append(Rubrica(f"OP{int(_cp)}{int(_ir)}{int(_fg)}",
                              "Outros proventos (" + ", ".join(f"{n} {'sim' if v else 'não'}" for n, v in
                                                               (("INSS", _cp), ("IRRF", _ir), ("FGTS", _fg))) + ")",
                              "1099", 1, "11" if _cp else "00", "11" if _ir else "79", "11" if _fg else "00"))

RUBRICAS = {r.codigo: r for r in _R}
SKIP = {"900", "901"}  # FGTS e multa: informativos do cálculo, apurados pelo próprio eSocial/FGTS Digital


def codigo_esocial(item: dict, run_kind: str) -> str | None:
    """Rubrica do eSocial para um item do recibo calculado (None = não vai ao eSocial)."""
    c = item["codigo"]
    if c in SKIP:
        return None
    if c == "601":
        return {"FERIAS": "601F", "DECIMO_SEGUNDA": "601D"}.get(run_kind, "601")
    if c == "602":
        return {"FERIAS": "602F", "DECIMO_SEGUNDA": "602D"}.get(run_kind, "602")
    if c == "603":
        return "601D"
    if c == "604":
        return "602D"
    if len(c) == 3 and c.startswith("7"):
        return _outros(item)
    if len(c) == 3 and c.startswith("8"):
        return "OD"
    if c in RUBRICAS:
        return c
    raise ValueError(f"Rubrica {c} ({item.get('descricao')}) sem correspondência no eSocial.")



def _outros(item: dict) -> str:
    inc = item.get("incidencias") or {}
    return f"OP{int(inc.get('inss', True))}{int(inc.get('irrf', True))}{int(inc.get('fgts', True))}"
