# Contábil Inteligente

Plataforma web de contabilidade para escritórios contábeis e empresas brasileiras: escrituração em partidas dobradas,
importação de extratos OFX, classificação automática com aprendizado, conciliação bancária e demonstrações contábeis.

O desenvolvimento é feito em fases (veja [docs/ROADMAP.md](docs/ROADMAP.md)). Esta versão entrega a **Fase 1 (fundação)**.

## Arquitetura

| Camada | Tecnologia |
|---|---|
| Backend | Python 3.12+, FastAPI, SQLAlchemy 2, Alembic |
| Banco de dados | PostgreSQL 14+ (regras de integridade contábil em triggers) |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind CSS 4, Recharts |

O navegador fala apenas com o Next.js; as chamadas `/api/*` são repassadas ao backend. A sessão é um cookie
`httpOnly` + `SameSite=Strict` com token opaco guardado (em hash) no banco, o que permite encerrar sessões.

## Como rodar localmente

```bash
# 1. Banco
createuser -P contabil         # defina uma senha
createdb -O contabil contabil

# 2. Backend
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env           # preencha CI_DATABASE_URL e CI_ENCRYPTION_KEY
alembic upgrade head
uvicorn app.main:app --port 8000

# 3. Frontend (outro terminal)
cd frontend
npm ci
npm run build && npm start     # ou: npm run dev
```

Abra http://localhost:3000. No primeiro acesso o sistema pede o cadastro do escritório e do administrador geral.
Se o backend não estiver em `localhost:8000`, defina `API_URL` ao iniciar o frontend.

## Testes

```bash
createdb -O contabil contabil_test
cd backend && pytest
```

Os testes recriam o esquema do banco `contabil_test` (ou o informado em `CI_TEST_DATABASE_URL`) e cobrem:
partidas dobradas, bloqueio de períodos, estorno, rateio, apuração do resultado, imutabilidade no próprio banco,
leitura OFX (SGML e XML, formatos numéricos brasileiros), duplicidades, classificação e aprendizado,
conciliação, balancete, balanço, DRE, Diário, Razão, autenticação, bloqueio por tentativas, permissões por empresa
e isolamento entre escritórios.

## Regras de integridade contábil

Garantidas no PostgreSQL (não só na aplicação):

- todo lançamento tem ao menos duas partidas e débitos = créditos;
- partidas só em contas analíticas, ativas e da mesma empresa;
- nenhum lançamento em período encerrado;
- lançamentos contabilizados não podem ser alterados nem excluídos; correção apenas por **estorno** (lançamento inverso vinculado);
- a trilha de auditoria não pode ser alterada nem excluída.

## Segurança

- Senhas com bcrypt; bloqueio temporário após 5 tentativas inválidas; troca obrigatória de senha temporária.
- Perfis: administrador geral, sócio, contador, departamento pessoal, auxiliar contábil, financeiro e cliente da contabilidade;
  permissões avaliadas por empresa.
- Isolamento por escritório: um escritório nunca enxerga dados de outro (a API responde 404).
- CPFs criptografados em repouso (Fernet) e exibidos mascarados; senhas e dados sensíveis nunca entram na auditoria.
- Auditoria de login, alterações cadastrais, lançamentos, estornos, períodos, importações, regras e conciliações.

Ainda não incluído nesta fase (planejado): autenticação multifator, recuperação de senha por e-mail (exige SMTP),
backups automáticos e monitoramento de atividade suspeita. Hoje a redefinição de senha é feita pelo administrador.
