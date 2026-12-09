"""Matriz de permissões por perfil. Permissões são avaliadas por empresa."""
from app.models import Role

ALL = {
    "empresa.ver", "empresa.editar",
    "contabil.ver", "contabil.lancar", "contabil.estornar", "contabil.plano", "contabil.encerrar", "contabil.reabrir",
    "banco.ver", "banco.importar", "banco.classificar", "banco.regras", "banco.conciliar",
    "financeiro.ver", "financeiro.lancar", "financeiro.estornar",
    "relatorios.ver", "relatorios.notas",
    "folha.ver", "folha.editar", "folha.fechar", "folha.tabelas",
    "esocial.ver", "esocial.gerar", "esocial.enviar", "certificados.gerenciar",
    "fiscal.ver", "fiscal.editar", "fiscal.emitir",
    "usuarios.gerenciar", "auditoria.ver", "sistema.configurar", "assistente.usar",
}

ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.ADMIN: set(ALL),
    Role.SOCIO: set(ALL),
    Role.CONTADOR: ALL - {"usuarios.gerenciar", "sistema.configurar"},
    Role.AUXILIAR: {
        "empresa.ver", "contabil.ver", "contabil.lancar", "banco.ver", "banco.importar",
        "banco.classificar", "banco.conciliar", "relatorios.ver", "financeiro.ver", "financeiro.lancar",
        "fiscal.ver", "fiscal.editar", "assistente.usar",
    },
    Role.FINANCEIRO: {"empresa.ver", "contabil.ver", "banco.ver", "banco.importar", "banco.conciliar", "relatorios.ver",
                      "financeiro.ver", "financeiro.lancar", "financeiro.estornar", "folha.ver", "fiscal.ver", "assistente.usar"},
    Role.DP: {"empresa.ver", "relatorios.ver", "folha.ver", "folha.editar", "folha.fechar", "folha.tabelas", "esocial.ver",
               "esocial.gerar", "esocial.enviar", "fiscal.ver", "assistente.usar"},
    Role.CLIENTE: {"empresa.ver", "contabil.ver", "banco.ver", "relatorios.ver", "financeiro.ver", "fiscal.ver"},
}

OFFICE_WIDE_ROLES = {Role.ADMIN, Role.SOCIO}

ROLE_LABELS = {
    Role.ADMIN: "Administrador geral",
    Role.SOCIO: "Sócio do escritório",
    Role.CONTADOR: "Contador",
    Role.DP: "Departamento pessoal",
    Role.AUXILIAR: "Auxiliar contábil",
    Role.FINANCEIRO: "Financeiro",
    Role.CLIENTE: "Cliente da contabilidade",
}


def has_permission(role: Role, perm: str) -> bool:
    return perm in ROLE_PERMISSIONS.get(role, set())
