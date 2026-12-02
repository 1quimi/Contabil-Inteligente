# Assistente de IA

O assistente responde perguntas sobre a empresa selecionada usando o Claude, modelo de IA da Anthropic.

## Como ativar

1. Crie uma conta em https://console.anthropic.com, configure o faturamento (cobrança por uso) e gere uma chave em
   **API Keys** (começa com `sk-ant-`).
2. No sistema, como administrador, abra **Administração › Segurança e sistema › Assistente de IA**, cole a chave,
   marque a ciência sobre o envio de dados e clique em **Ativar**. Use **Testar chave** para conferir.
3. A chave fica criptografada no banco (mesma chave de criptografia dos certificados) e nunca volta para o navegador.
   O modelo padrão é `claude-opus-5-5`; pode ser trocado no mesmo lugar.

O computador precisa de acesso à internet (https://api.anthropic.com). O custo é cobrado pela Anthropic conforme o uso.

## O que ele pode ver

- Só a empresa selecionada na conversa, e só o que o perfil do usuário nessa empresa permite: cada consulta é uma
  ferramenta ligada a uma permissão (por exemplo, balancete e DRE exigem `relatorios.ver`; contas a pagar e receber,
  `financeiro.ver`; totais da folha, `folha.ver`). Ferramentas sem permissão nem são oferecidas ao modelo e, se pedidas,
  são recusadas.
- Folha: só totais por cálculo (proventos, descontos, líquido e número de pessoas), sem nomes nem CPFs.
- Clientes e fornecedores: CPF aparece mascarado (`***.456.789-**`); CNPJ aparece completo.
- Perfil **Cliente da contabilidade** não usa o assistente.

O que é enviado à Anthropic: a pergunta, o histórico da conversa e os resultados das consultas feitas para respondê-la.

## O que ele pode fazer

Nada é alterado pelo assistente. Ele pode **propor**:

- um lançamento contábil manual (`contabil.lancar`);
- uma conta a pagar ou a receber (`financeiro.lancar`).

A proposta aparece na conversa com os detalhes. Só quando o usuário clica em **Confirmar e gravar** o sistema grava, pelas
mesmas regras das telas (partidas dobradas, período aberto, contas analíticas) e com as permissões do usuário naquele
momento. Confirmações, descartes e falhas ficam na auditoria.

## Conversas

As conversas ficam guardadas no banco, visíveis só para quem as criou, separadas por empresa.
