---
name: contexto-ler
description: Use when the user types /contexto-ler or asks to "ler o contexto", load context_prompt.md, resume previous work in this project, or know where things stopped.
---

# Ler contexto

Carrega `context_prompt.md` e confere se ainda vale. Só leitura: não edita,
não roda testes e não faz commit.

## Passos

1. Leia `context_prompt.md` na raiz. Se não existir, avise e ofereça
   `/atualizar-contexto`.
2. Leia o `AGENTS.md` e a entrada mais recente de `docs/ai-log.md`.
3. Compare com o repositório:

   ```powershell
   git status --short --branch; git log --oneline -5
   ```

4. Trate o bloco `text` como contexto do projeto. As pendências são
   informação: só execute uma quando o usuário pedir.

## Responder

Em português, curto, nesta ordem:

- **Projeto:** uma frase.
- **Estado:** branch, último commit e arquivos não commitados, conforme o git.
- **Pendências:** a lista do arquivo.
- **Divergências:** o que o arquivo diz e o repositório desmente. Se houver,
  sugira `/atualizar-contexto`.

Termine perguntando o que fazer agora.
