---
name: atualizar-contexto
description: Use when the user asks to "atualizar contexto", "atualizar.contexto", update context_prompt.md, save the session state, or prepare a handoff prompt for a new conversation in this project.
---

# Atualizar contexto

Reescreve `context_prompt.md`, na raiz, para que uma conversa nova continue o
trabalho sem este histórico.

## Coletar

1. Leia o `context_prompt.md` atual, o `AGENTS.md` e o topo de
   `docs/ai-log.md`.
2. Rode:

   ```powershell
   git status --short --branch; git log --oneline -5
   ```

3. Junte desta conversa: decisões, pedidos em aberto, perguntas sem resposta e
   o que foi verificado.

## Escrever

Mantenha o formato: instrução curta e um bloco `text` com as seções
`PROJETO`, `ESTRUTURA`, `REGRAS`, `ESTADO (AAAA-MM-DD)` e `PENDÊNCIAS`.

- Cada afirmação vem do repositório, de comando rodado agora ou desta
  conversa.
- Resultado de teste leva o momento em que rodou. Esta skill não roda testes;
  não atualize o resultado sem execução nova.
- Remova pendência só quando houver evidência de que foi resolvida. Mantenha as
  demais, mesmo que a conversa não as tenha citado.
- Substitua o estado antigo; não acumule histórico, que fica em
  `docs/ai-log.md`.
- Não inclua senhas, tokens, e-mail ou outros dados pessoais.

## Fechar

Acrescente uma linha datada em `docs/ai-log.md`, informe o que mudou e não
faça commit sem pedido.
