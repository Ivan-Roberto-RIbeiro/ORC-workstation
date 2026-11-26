---
name: verificar
description: Roda as verificações do AGENTS.md (compileall, testes offscreen, git diff --check). Use antes de declarar uma alteração pronta, antes de commit, ou quando o usuário pedir para verificar o projeto.
---

# Verificar

Rode os três comandos a partir da raiz do projeto, mesmo que um deles falhe.

Windows (PowerShell):

```powershell
.venv\Scripts\python.exe -m compileall -q src tests
$env:QT_QPA_PLATFORM = 'offscreen'; .venv\Scripts\python.exe -m unittest discover -s tests -v
git diff --check
```

macOS / Linux:

```sh
.venv/bin/python -m compileall -q src tests
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
git diff --check
```

## Regras

- Testes que constroem `MainWindow` com controlador falso e fazem scan devem
  selecionar antes o modo `tiresias`; o modo padrão `orc_ble` usa Bleak real.
- Não faça scan Bluetooth, conexão física ou teste de hardware sem pedido
  explícito do desenvolvedor. Testes usam transportes falsos.
- `git diff --check` não cobre arquivos não rastreados; informe quando houver.
- Não instale nem atualize dependências para fazer um teste passar sem pedir.

## Relatório

Informe, para cada comando, o código de saída. Para os testes, informe quantos
rodaram, falharam e foram pulados, com a saída das falhas. Não declare como
executado o que não rodou.
