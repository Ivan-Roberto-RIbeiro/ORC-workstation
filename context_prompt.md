# Context prompt

Em uma conversa nova neste projeto, use `/contexto-ler`, ou copie o bloco
abaixo e cole. Para atualizar, use `/atualizar-contexto`.

```text
Você está trabalhando no projeto ORC Workstation, em C:\ORC-workstation.
Antes de agir, leia AGENTS.md, docs/ai-log.md e docs/orc.md. Confira no
repositório o que este texto afirma; ele pode estar desatualizado.

PROJETO
App desktop em Python (>=3.11), PySide6 e Bleak. A interface atual é dedicada
ao ORC (nRF5340 Audio DK): sEMG, microfone e IMU, em três modos: ECO
(Bluetooth), PRECISION (gateway USB) e TEST UART. Os módulos de aparelho
auditivo (Tiresias) seguem no repositório, ocultos da navegação.

ESTRUTURA
src/tiresias_workstation/{domain,adapters,application,presentation}
tests/ (unittest, transportes falsos)
docs/ (docs/ai-log.md registra as intervenções de IA)

REGRAS
- Siga o AGENTS.md: docstrings Google, BLE fora da thread da UI, nenhum acesso
  a Bluetooth ou hardware em testes sem pedido explícito.
- Registre toda intervenção em docs/ai-log.md. Não declare teste não executado.
- Teste com MainWindow e scan falso deve selecionar o modo "tiresias"; o modo
  padrão "orc_ble" usa Bleak real.
- Hooks do projeto bloqueiam edição de uv.lock e _backup_*.
- Skills do projeto: /verificar, /contexto-ler e /atualizar-contexto.
- Responda em português.

ESTADO (2026-11-26)
- Branch: fix/testes-e-automacoes-claude, sem push. Commit 6e84d6c (testes e
  automações) e um commit seguinte com este arquivo e o skill
  atualizar-contexto (ver git log).
- main está em f1d66c2.
- Última verificação (antes do commit 6e84d6c): 170 testes OK no Windows.

PENDÊNCIAS
- Ferramenta para sincronizar vídeo de celular (.mp4) com a gravação .mat no
  Dashboard. Hoje o app assume que vídeo e sensores começam em t = 0 s.
  Falta saber se a gravação tem um evento visível no vídeo e nos sensores.
  Há dúvida aberta se o usuário tem arquivo .m ou .mat (o app só abre .mat).
- Em 960 x 680, a prévia offscreen mostra os detalhes da conexão sobre o
  slider de modo no cabeçalho.
- O teste de navegação não cobre mais a exclusão entre conexão DSP e ORC.
- Validação com hardware não feita.
- Sincronização com C:\tiresias-workstation-main não feita (ver docs/orc.md).
```
