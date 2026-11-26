# Registro de intervenções de IA

## 2026-11-26: play do microfone e barra de rolagem no Dashboard

**Objetivo.** Pedido do usuário: botão de play com o som do microfone, cursor de
tempo percorrendo os gráficos e arraste horizontal para ver a gravação toda.
Os botões do painel de vídeo não faziam nada sem .mp4.

**Código (presentation/).** Novo orc_playback.py (OrcPlayback, playback_pcm8),
que reutiliza o OrcAudio. TimelineWidget ganhou view_changed, view, bounds,
cursor_s, set_view_start e zoom. O Dashboard ganhou Play/Pausar, volume (1 a
16 vezes, padrão 1) e barra de rolagem. OrcWebcamPlayer ganhou play_from e
desativa os botões de transporte sem vídeo.

**Parâmetros novos.** Tick do cursor 20 ms; áudio adiantado 100 ms; espera
final 150 ms; blocos de no máximo 200 ms; PCM8 obtido dividindo por
2^(bits - 8), com corte em -128 a 127.

**Bibliotecas.** PySide6 6.11.1 e scipy (resample_poly), já presentes; nada
instalado. Sem impacto em firmware ou gateway; sincronização com
C:	iresias-workstation-main não feita.

**Verificações.** compileall e git diff --check com código 0; unittest offscreen:
191 testes OK, com áudio e relógio falsos. Prévia offscreen em 960 x 680.

**Limitações e pendências.** Som não ouvido em saída real; sincronismo entre som,
cursor e vídeo não medido (a latência da saída não é compensada). A barra só se
move com zoom. Em 960 px o texto de seleção é cortado. Nada commitado.

## 2026-11-26: novo layout do Dashboard ML

**Objetivo.** A pedido do usuário, que não conseguia ver microfone, sEMG e IMU,
redistribuir o Dashboard ML. Desenho e plano em `docs/superpowers/`.

**Código (`presentation/`).**

| Item | Antes | Depois |
|---|---|---|
| Cabeçalho da janela no Dashboard | visível | oculto (`main_window.py`) |
| Abas | Revisar e Rotular, ML, Exportar | Revisar, Eventos, ML, Exportar |
| Tabela de eventos | sob a linha do tempo | aba Eventos; duplo clique volta |
| Vídeo | cartão sempre visível | painel fechado por padrão, botão `🎬 Vídeo` |
| Largura mínima do painel de vídeo | sem valor fixo | 340 px, para o slider ser usável |
| Margens da tela (esq./topo/dir./base) | 28/18/28/16 px | 20/12/20/10 px |
| Botões de abrir/puxar e resumo | linha própria, com subtítulo | linha do título, sem subtítulo |
| Botões de rótulo | empilhados | uma linha, textos curtos e tooltips |

`OrcWebcamPlayer` ganhou o sinal `video_changed(bool)`, `has_video()` e
`pause()` público. Teste novo: `tests/test_orc_analysis_screen.py` (8 testes);
no Windows ele define `QT_QPA_FONTDIR`, pois o backend offscreen não tem fontes.

**Dependências.** PySide6 6.11.1 instalada (faixa declarada `>=6.8,<7`); nenhuma
mudança. Sem impacto em firmware ou gateway; sincronização com
`C:\tiresias-workstation-main` não feita.

**Verificações.** `compileall -q src tests` e `git diff --check` com código 0;
`unittest discover -s tests` offscreen: 178 testes OK. Prévia offscreen em
960 x 680 inspecionada com o vídeo fechado e aberto.

**Limitações e pendências.** Em 960 px com o vídeo aberto, os títulos das faixas
são cortados. Não testado com gravação, vídeo ou tela reais. Nada commitado.

## 2026-11-26: skill contexto-ler

A pedido do usuário, criado `.claude/skills/contexto-ler/SKILL.md`, que lê
`context_prompt.md` e o compara com o git, sem editar nada. O
`context_prompt.md` passou a citá-lo. Sem mudança em código, parâmetros ou
dependências; sem impacto em firmware ou gateway. Nenhum teste executado; o
skill não foi testado em uso nem com subagentes.

## 2026-11-26: prompt de contexto

**Objetivo.** A pedido do usuário, criar `context_prompt.md` (raiz) e o skill
`.claude/skills/atualizar-contexto/SKILL.md`, que o reescreve. O nome pedido,
`atualizar.contexto`, virou `atualizar-contexto` porque nomes de skill aceitam
letras, números e hífens.

Sem mudança em código, parâmetros ou dependências; sem impacto em firmware ou
gateway. Nenhum teste executado. O skill não foi testado com subagentes.

## 2026-11-26: correção das falhas de teste

**Objetivo.** Corrigir as 15 falhas diagnosticadas abaixo, a pedido do usuário.

**Código.**

| Arquivo | Alteração |
|---|---|
| `presentation/main_window.py` | Os botões ocultos entram no layout da barra lateral e passam a ter pai |
| `presentation/device_discovery_screen.py` | `objectName` do botão de auto-conexão UART: antes `connectButton`, depois `autoUartButton` |
| `presentation/theme.py` | `#autoUartButton` incluído nos mesmos estilos de `#connectButton` |

**Testes.**

- Descoberta e tema selecionam o modo `tiresias`, sem Bleak real; o teste de
  scan confirma que nenhuma tela ORC foi criada.
- Testes de gráficos abrem a página `graphs`.
- Falsos de áudio aceitam `source_rate` (Hz).
- Mensagem esperada de firmware atualizada.
- No teste de navegação, o cabeçalho agora é visível e a página Devices segue
  habilitada. Foram **removidas** as asserções sobre `_can_connect()`: a janela
  não injeta mais esse bloqueio na página ORC.
- O teste de tema define `QT_QPA_FONTDIR` no Windows.

**Correção do diagnóstico anterior.** O texto cortado era artefato do Qt
offscreen sem fontes. Com as fontes do Windows, o leiaute original passa;
nenhuma largura foi alterada.

**Parâmetros e dependências.** Sem mudança. Sem impacto em firmware ou gateway.

**Versionamento.** A pedido do usuário, as alterações desta data foram
registradas em um commit no branch `fix/testes-e-automacoes-claude`, sem push.
Os testes não foram repetidos depois desta nota.

**Verificações (Windows, Python 3.14.7).** Primeiro, a suíte com um substituto
que bloqueia o Bleak: 170 testes OK, nenhuma tentativa de acesso. Depois:
`compileall` 0; `unittest discover` offscreen 0, 170 testes OK, nenhum pulado.

**Limitações e pendências.**

- Não houve teste com hardware nem conferência na tela real.
- Em 960 x 680, a prévia offscreen mostra os detalhes da conexão sobrepostos ao
  controle deslizante de modo no cabeçalho. Não corrigido.
- A exclusão mútua entre conexão DSP e ORC não é coberta pelo teste de
  navegação.

## 2026-11-26: verificação e diagnóstico das falhas de teste

**Objetivo.** Rodar o skill `verificar` e achar a causa das falhas.

**Alterações.** Só este registro e um aviso em
`.claude/skills/verificar/SKILL.md`. Nada em `src/` ou `tests/`. Sem mudança de
parâmetros ou dependências. Sem impacto em firmware ou gateway.

**Resultado (Windows, Python 3.14.7).** `compileall`: 0. `git diff --check`: 0.
`unittest`: 170 testes, 10 falhas, 5 erros.

**Incidente.** `test_scan_populates_table_and_connects_selected_device` constrói
o `BleakScanner` real, porque o `MainWindow` inicia no modo `orc_ble` e cria um
`OrcController` com o transporte padrão. Isso contraria o `AGENTS.md`. A suíte
completa foi executada duas vezes por IA nesta data antes da descoberta; um scan
BLE real provavelmente foi iniciado. A confirmação usou um substituto que
bloqueia o Bleak.

**Causas.** Confirmadas por correções aplicadas apenas em memória, salvo
indicação.

| Falhas | Causa | Onde corrigir |
|---|---|---|
| 5 erros de navegação (`test_device_discovery_screen`, `test_presentation_theme`) | Botões ocultos em `main_window.py` não têm pai, então `findChild` retorna `None` | Código |
| `test_connected_session_...` | Modo padrão `orc_ble` abre a página ORC em vez de Board information | Teste |
| `test_scan_populates_...` | Modo padrão `orc_ble`; e dois botões com `objectName` `connectButton` | Teste e código |
| 3 testes de gráficos em `test_orc` | Gráficos só atualizam com a página `graphs` visível | Teste |
| 2 em `test_orc_audio_process` e `test_listen_failure_...` | Falsos não aceitam o argumento `source_rate` | Teste |
| `test_legacy_and_inconsistent_encoding_flags_rejected` | Mensagem esperada `v4 required` está desatualizada | Teste |
| `test_shell_navigation_guards_...` | Espera cabeçalho oculto, hoje sempre visível; clica no botão de scan oculto, que deixa o controlador ocupado | Teste (restante do teste não verificado) |

**Segunda camada.** Corrigida a navegação, o teste de renderização ainda falha:
os rótulos `MODO PRECISION` e `MODO TEST UART` ficam sem a margem de 12 px, e
`New output-stage configuration` excede o botão (360 px de texto, 346 px de
botão). Medido só no Qt offscreen; não conferido em tela.

**Pendências.** Corrigir as causas acima; nenhuma correção foi aplicada.

## 2026-11-26: automações do Claude Code

**Objetivo.** Criar um skill de verificação e dois hooks, a pedido do usuário.

**Arquivos criados.**

| Arquivo | Comportamento |
|---|---|
| `.claude/settings.json` | Registra os dois hooks do projeto |
| `.claude/hooks/guard_paths.py` | Antes de `Write`, `Edit` ou `NotebookEdit`, bloqueia `uv.lock` e pastas `_backup_*` |
| `.claude/hooks/check_syntax.py` | Depois de `Write` ou `Edit` em `.py`, reporta erro de sintaxe sem gravar bytecode |
| `.claude/skills/verificar/SKILL.md` | Roda as três verificações do `AGENTS.md`, com comandos para Windows e Unix |

Também mudaram este registro e o índice `docs/README.md`.

**Parâmetros.**

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| `timeout` de cada hook | sem hook | 10 s | Impedir que um hook preso trave a edição |

**Bibliotecas e versões.** Os hooks usam só a biblioteca padrão. Verificados:
Python 3.14.7 no `.venv` e uv 0.12.7. O `pyproject.toml` declara Python >=3.11,
Bleak >=1.0,<4, lz4 >=4.3,<5 e PySide6 >=6.8,<7 (faixas declaradas, versões
instaladas não conferidas).

**Impacto entre projetos.** Nenhum em firmware ou gateway; não há
sincronização pendente.

**Verificações (Windows, Git Bash).**

- Hooks testados com entradas simuladas: `uv.lock` e `_backup_*` retornam 2,
  inclusive com caminho Windows e com `..`; `pyproject.toml` e `README.md`
  retornam 0; erro de sintaxe retorna 2; arquivo válido retorna 0.
- Os dois hooks dispararam em chamadas reais da ferramenta `Write`.
- `compileall -q src tests`: código 0.
- `unittest discover -s tests` com `QT_QPA_PLATFORM=offscreen`: 170 testes,
  10 falhas e 5 erros (código 1).
- `git diff --check`: código 0 (não cobre arquivos não rastreados).

**Limitações.**

- Os hooks não interceptam comandos de shell que escrevam nos mesmos arquivos.
- Sem `.venv`, os hooks falham sem bloquear a edição.
- Execução em macOS e Linux não testada.

**Pendências.** As 15 falhas de teste ocorrem sem alteração em `src/` ou
`tests/` nesta intervenção e não foram investigadas. Entre elas: um backend de
áudio falso não aceita o argumento `source_rate`, e um teste espera a mensagem
`v4 required`, diferente da atual.
