# Contábil Inteligente

Plataforma web de contabilidade para escritórios contábeis e empresas brasileiras: escrituração em partidas dobradas,
importação de extratos OFX, classificação automática com aprendizado, conciliação bancária, gestão financeira
(contas a pagar e a receber, fluxo de caixa), demonstrações contábeis com exportação em PDF, Excel e CSV e folha de pagamento.

**Tudo roda no seu computador**: banco de dados, API e telas. Nenhum serviço em nuvem é necessário.

O desenvolvimento é feito em fases (veja [docs/ROADMAP.md](docs/ROADMAP.md)). Esta versão entrega as **Fases 1 (fundação), 2 (financeiro e demonstrações) e 3 (folha de pagamento)**.

## Arquitetura

| Camada | Tecnologia |
|---|---|
| Backend | Python 3.12+, FastAPI, SQLAlchemy 2, Alembic |
| Banco de dados | PostgreSQL 14+ (regras de integridade contábil em triggers) |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind CSS 4, Recharts |

O navegador fala apenas com o Next.js; as chamadas `/api/*` são repassadas ao backend. A sessão é um cookie
`httpOnly` + `SameSite=Strict` com token opaco guardado (em hash) no banco, o que permite encerrar sessões.

## Instalação no seu computador (recomendado: Docker)

Requisitos: [Docker Desktop](https://www.docker.com/products/docker-desktop/) no Windows ou macOS, ou Docker Engine
com o plugin Compose no Linux. Não é preciso instalar Python, Node.js nem PostgreSQL.

1. Baixe o projeto (`git clone https://github.com/1quimi/Contabil-Inteligente.git` ou "Download ZIP" no GitHub).
2. Com o Docker aberto, inicie o sistema:
   - **Windows:** dê dois cliques em `scripts\iniciar.bat`
   - **Linux/macOS:** `./scripts/iniciar.sh`
   - ou, em qualquer sistema: `docker compose up -d --build`
3. Abra http://localhost:3000. No primeiro acesso o sistema pede o cadastro do escritório e do administrador geral.

A primeira inicialização demora alguns minutos (o Docker baixa e monta as imagens); as seguintes levam segundos.

| Ação | Windows | Linux/macOS |
|---|---|---|
| Iniciar | `scripts\iniciar.bat` | `./scripts/iniciar.sh` |
| Parar | `scripts\parar.bat` | `./scripts/parar.sh` |
| Backup | `scripts\backup.bat` | `./scripts/backup.sh` |
| Ver registros | `docker compose logs -f` | `docker compose logs -f` |
| Atualizar após `git pull` | `scripts\iniciar.bat` | `./scripts/iniciar.sh` |

**Onde ficam os dados.** Em dois volumes do Docker: `db-data` (banco PostgreSQL) e `api-data` (chave de criptografia,
gerada automaticamente no primeiro início). Parar ou atualizar o sistema não apaga dados. `docker compose down -v`
**apaga tudo**.

**Backup.** O script de backup grava na pasta `backups/` o banco (`.dump`) e a chave de criptografia (`.key`).
Guarde os dois juntos, fora do computador: sem a chave, CPFs e certificados criptografados ficam ilegíveis.
Para restaurar em uma instalação nova:

```bash
docker compose up -d db
docker compose exec -T db pg_restore -U contabil -d contabil --clean --if-exists < backups/contabil-AAAAMMDD-HHMMSS.dump
# informe a chave antiga antes de subir a API (arquivo .env na pasta do projeto):
echo "CI_ENCRYPTION_KEY=$(cat backups/chave-criptografia-AAAAMMDD-HHMMSS.key)" >> .env
docker compose up -d
```

**Acesso pela rede do escritório.** Por padrão o sistema só aceita conexões do próprio computador. Para liberar para
outras máquinas da rede, em `docker-compose.yml` troque `"127.0.0.1:${PORTA:-3000}:3000"` por `"3000:3000"`. Nesse caso,
coloque um proxy com HTTPS na frente e defina `CI_COOKIE_SECURE=true`.

**Configurações opcionais** (arquivo `.env` na pasta do projeto): `PORTA` (padrão 3000), `DB_PASSWORD`
(senha do banco, usada só dentro do Docker) e `CI_ENCRYPTION_KEY` (chave própria em vez da gerada).

## Windows sem Docker (só com Python)

Requisito: [Python 3.12+](https://www.python.org/downloads/). Não precisa instalar Node.js nem PostgreSQL.

1. Dê dois cliques em `Abrir Contabil.bat` (na pasta do projeto). Para ter um atalho na Área de Trabalho, rode uma
   vez `scripts\local\criar-atalho.bat`.
2. Na primeira vez o script prepara tudo dentro da pasta `.local` (alguns minutos): ambiente Python da API com um
   PostgreSQL embutido (pacote `pgserver`), Node.js portátil baixado de nodejs.org (conferido pelo SHA-256) e o build das
   telas. Nas próximas vezes abre em segundos.
3. O navegador abre em http://localhost:3000. Deixe a janela preta aberta enquanto usa; fechar a janela desliga o sistema (o banco é desligado com calma). Ctrl+C e cliques na janela preta são ignorados de propósito, para não derrubar o banco por acidente.

Os dados ficam em `.local\pgdata` (banco) e `.local\chave-criptografia.key` (chave de criptografia). Apagar a pasta
`.local` **apaga tudo**. Backups automáticos: configure horário, pasta e retenção em Administração › Segurança e sistema
(padrão: todo dia a partir das 12h, na pasta `backups\`). Backup na hora com o sistema fechado: `scripts\local\backup.bat`.
Para voltar a um backup, feche o sistema e dê dois cliques em `Restaurar backup.bat` (ou arraste o arquivo `.dump` sobre ele).

## Instalação manual (desenvolvimento, sem Docker)

Requisitos: Python 3.12+, Node.js 20+ e PostgreSQL 14+.

```bash
# 1. Banco
createuser -P contabil         # defina uma senha
createdb -O contabil contabil

# 2. Backend
cd backend
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env           # preencha CI_DATABASE_URL e CI_ENCRYPTION_KEY
alembic upgrade head
uvicorn app.main:app --port 8000

# 3. Frontend (outro terminal)
cd frontend
npm ci
npm run build && npm start     # ou: npm run dev
```

Abra http://localhost:3000. Se o backend não estiver em `localhost:8000`, defina `API_URL` antes do build do frontend.

## Testes

```bash
createdb -O contabil contabil_test
cd backend && pytest
```

Os testes recriam o esquema do banco `contabil_test` (ou o informado em `CI_TEST_DATABASE_URL`) e cobrem:
partidas dobradas, bloqueio de períodos, estorno, rateio, apuração do resultado, imutabilidade no próprio banco,
leitura OFX (SGML e XML, formatos numéricos brasileiros), duplicidades, classificação e aprendizado,
conciliação, balancete, balanço, DRE, Diário, Razão, títulos a pagar/receber (parcelas, recorrência, competência,
baixas com juros/multa/desconto, baixa pelo extrato, estornos), transferências, fluxo de caixa, inadimplência,
DFC, DMPL, DLPA, notas explicativas, exportação PDF/Excel/CSV, folha (INSS e IRRF conferidos com as tabelas oficiais,
horas extras e DSR, férias, 13º, rescisão, contabilização e reabertura), autenticação, bloqueio por tentativas, permissões por empresa
e isolamento entre escritórios.

## Regras de integridade contábil

Garantidas no PostgreSQL (não só na aplicação):

- todo lançamento tem ao menos duas partidas e débitos = créditos;
- partidas só em contas analíticas, ativas e da mesma empresa;
- nenhum lançamento em período encerrado;
- lançamentos contabilizados não podem ser alterados nem excluídos; correção apenas por **estorno** (lançamento inverso vinculado);
- a trilha de auditoria não pode ser alterada nem excluída;
- o histórico contratual e salarial dos funcionários não pode ser alterado nem excluído.

## Folha de pagamento: tabelas legais

As tabelas de INSS e IRRF ficam em **Folha > Tabelas INSS e IRRF**, versionadas pelo início da vigência e com a fonte legal.
O sistema já traz as oficiais de 2025 e 2026. Quando sair uma tabela nova, cadastre a nova vigência pela tela (ela vem
preenchida com a anterior para você alterar só o que mudou). Sem tabela vigente para a competência, o cálculo é recusado
em vez de usar valores errados. Os encargos patronais de cada empresa ficam em **Folha > Configuração**.

## eSocial e certificados digitais

Os eventos do eSocial são gerados a partir do cadastro e da folha, validados nos XSDs oficiais (leiaute S-1.3),
assinados com o certificado A1 (arquivo .pfx ou o instalado no Windows) e transmitidos em lote. Nada é enviado sem
certificado válido e configuração completa, e o padrão é o ambiente de produção restrita (testes oficiais).
Requisitos e passo a passo de ativação: [docs/ESOCIAL.md](docs/ESOCIAL.md).

## NFS-e e Fator R

Em **Fiscal**: importação das NFS-e do Ambiente Nacional (ou por XML), emissão e cancelamento pelo emissor nacional
(SEFIN Nacional) com o e-CNPJ da empresa, lançamentos contábeis e títulos gerados pelas notas prestadas e tomadas,
e a calculadora do Fator R com a folha e o faturamento dos 12 meses anteriores.
A emissão começa em produção restrita (testes oficiais). Requisitos: [docs/NFSE.md](docs/NFSE.md).

## NF-e e NFC-e

Em **Fiscal › NF-e e NFC-e**, abas de **Entradas** e **Saídas**: NF-e recebidas buscadas na SEFAZ (distribuição de DF-e)
com o e-CNPJ da empresa, ciência e demais manifestações do destinatário, e importação de XML (vários arquivos, .zip ou
uma pasta) para as notas emitidas pela empresa e as NFC-e, que a SEFAZ não distribui. Detalhes: [docs/NFE.md](docs/NFE.md).

## Segurança

- Senhas com bcrypt; bloqueio temporário após 5 tentativas inválidas; troca obrigatória de senha temporária.
- Perfis: administrador geral, sócio, contador, departamento pessoal, auxiliar contábil, financeiro e cliente da contabilidade;
  permissões avaliadas por empresa.
- Isolamento por escritório: um escritório nunca enxerga dados de outro (a API responde 404).
- CPFs criptografados em repouso (Fernet) e exibidos mascarados; senhas e dados sensíveis nunca entram na auditoria.
- Auditoria de login, alterações cadastrais, lançamentos, estornos, períodos, importações, regras e conciliações.

- Verificação em duas etapas (TOTP, RFC 6238) com aplicativo autenticador e 10 códigos de recuperação de uso único;
  o escritório pode exigi-la de todos. O segredo fica criptografado e um código não vale duas vezes.
- "Esqueci minha senha" por e-mail, com o SMTP do escritório (Gmail, Microsoft 365 ou outro; senha criptografada).
  Link de uso único válido por 30 minutos, no máximo 3 pedidos por hora, resposta igual para e-mail cadastrado ou não.
  Sem SMTP configurado, a tela avisa e a redefinição continua sendo feita pelo administrador.
- Alertas de atividade suspeita (navegador novo, conta bloqueada, muitas tentativas do mesmo IP, senha e MFA alterados,
  código de recuperação usado, backup com falha) em Minha conta e em Segurança e sistema, e por e-mail com SMTP.
- Backups automáticos diários (pg_dump conferido com pg_restore, SHA-256, retenção configurável, pasta à escolha) e
  restauração pelo atalho `Restaurar backup.bat`, que guarda o banco atual antes de trocar.
- Assistente de IA (Claude, da Anthropic): requisitos e regras em [docs/ASSISTENTE.md](docs/ASSISTENTE.md).
