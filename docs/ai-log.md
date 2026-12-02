# Registro de intervenções de IA

## 2026-12-01: START UART com resposta perdida e qualidade do link no log

**Objetivo.** O usuário reproduziu o "travamento" com o DK (modo UART, COM7).
O `orc_diag.log` da sessão (21:32 a 21:34) mostrou que não houve travamento de
thread (nenhum `STALL`) nem queda de link: às 21:34:26, 1 s após um Stop, o Play
falhou porque a resposta ao comando START (0x03 com valor 0x01) não chegou em
3 s. Pedido: corrigir e registrar a qualidade do link.

**Causa provável (por leitura de código, sem medição no DK).** O
`sensor_hub_start()` do firmware é idempotente e não bloqueia por muito tempo;
o `control_lock` só é retido brevemente por bloco. A workstation já previa perda
de resposta por byte descartado na VCOM. Se o DK executou o START e só a resposta
se perdeu, o controller ficava com `_receiving=False` e descartava todos os
pacotes: gráficos parados, aparência de travamento. Não confirmado: o log da
sessão não registrava qualidade do link.

| Arquivo | Alteração |
|---|---|
| `adapters/orc_uart.py` | `_start_with_recovery`: após timeout do START, `CONTROL_READ` verifica se o DK transmite; se não, reenvia o START; `link_stats_line` e `_maybe_log_stats` (chamado pelo keepalive) |
| `tests/test_orc_uart.py` | 7 testes novos (recuperação do START e estatísticas) |
| `docs/orc.md` | Comportamento descrito |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| START sem resposta | falha imediata (3 s) | consulta o estado (2 s) e reenvia; até 3 tentativas (no pior caso cerca de 15 s) | DK transmitindo enquanto o PC ignorava os pacotes |
| STOP sem resposta | falha | falha (inalterado) | STOP num DK parado abre nova sessão |
| Qualidade do link UART no log | não registrada | linha `UART link` a cada 10 s: quadros válidos e corrompidos, respostas perdidas, taxa de recepção (B/s), e do DK `tx_frames`, `tx_dropped`, `rx_frames`, `rx_errors` | Confirmar ou descartar perda de bytes |

**Bibliotecas.** Sem dependência nova. **Impacto entre projetos.** Nenhuma
alteração no firmware (`C:\orc-test-mode` só foi lido: `uart_link.c`,
`sensor_hub.c`, `board_audio.c`); o protocolo é o mesmo.

**Verificações (Windows, offscreen).** Com o comportamento antigo, 4 dos 5 testes
de START falham (o do STOP passa nos dois, como esperado); com a correção, os 29
testes de `test_orc_uart` passam. `compileall` OK; `unittest discover -s tests`
rodado 2 vezes: 305 testes OK em cada (165 e 174 s); `git diff --check` OK.

**Limitações e pendências.** Sem teste com o DK. A causa das perdas na VCOM (e
das quedas intermitentes da primeira sessão, sem log) segue desconhecida; a
próxima sessão deve trazer as linhas `UART link` para isso.

## 2026-12-01: Investigação de travamento com o DK e registro de diagnóstico

**Objetivo.** O usuário relatou, em teste com o DK: ao dar Play a tela travou e o
DK desconectou (continuou ligado); após reconectar, a gravação durou cerca de 3 s
e a tela travou de novo, sem resposta. Pedido: investigar e, em seguida,
adicionar registro de diagnóstico.

**Evidências reunidas.** O app roda com `pythonw` e não deixava log. O único
rastro foi `%TEMP%\orc_webcam.log`: a GUI ainda respondia às 20:59:45 e uma
gravação de vídeo terminou sozinha 0,9 s depois de começar (a gravação dos
sensores acabou sem clique). Simulação sem hardware (tela ORC real, gráficos
visíveis, 50 pacotes/s por 70 s): coletas de lixo de no máximo 42 ms e atraso
máximo de 29 ms na thread asyncio, com o coletor na thread da GUI; não reproduziu
o travamento. A causa segue **desconhecida**; a simulação não cobre a porta
serial real, a webcam ligada nem o desenho na placa de vídeo.

| Arquivo | Alteração |
|---|---|
| `diagnostics.py` | Novo: log em `%LOCALAPPDATA%\ORC-workstation\orc_diag.log`, `faulthandler` em `orc_crash.log`, vigia de travamento por batimento (`gui`, `orc-asyncio`, `ble-asyncio`) com pilha de todas as threads, coletas de lixo lentas |
| `main.py` | Instala o diagnóstico primeiro, batimento da GUI por `QTimer` de 500 ms, `sys.excepthook` para o log, linhas de início e fim |
| `__init__.py` | `NullHandler` no logger do pacote |
| `application/orc_controller.py` | Log de cada operação (início, duração, falha), queda de link, pacote rejeitado; registra o loop no vigia; estado final publicado ainda dentro do lock |
| `application/ble_controller.py` | Registra o loop no vigia |
| `application/orc_capture.py` | Log de início e fim de gravação com motivo, inclusive fim silencioso por mudança de layout v6; `stop_recording(reason=...)` |
| `adapters/orc_uart.py`, `adapters/orc_usb.py` | Log do motivo da queda do link |
| `presentation/orc_screen.py` | Passa o motivo ao parar a gravação |
| `tests/test_diagnostics.py` | Novo; `tests/test_orc.py`: teste da corrida de publicação |
| `docs/orc.md`, `docs/architecture.md` | Onde ficam os logs e o que contêm |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Registro do app | nenhum | `orc_diag.log` (INFO+), girado acima de 5 MB | Travamentos sem rastro |
| Limite para `STALL` | — | 2 s sem batimento (GUI a cada 0,5 s; loops asyncio a cada 0,5 s) | Capturar a pilha durante o travamento |
| Despejo com GIL preso | — | `faulthandler` após 3 s sem retorno da GUI | Travamento em código nativo |
| Coleta de lixo registrada | — | acima de 100 ms | Descartar ou confirmar a hipótese do coletor |
| Publicação do estado final da operação | depois de liberar o lock | dentro do lock | Corrida: tela podia ver `busy=False` antes do estado final |

**Corrida encontrada na verificação.** `test_reset_button_works_connected_or_not_and_releases_the_shell`
falhou 1 vez em 2 suítes. Causa: o controller liberava `busy` e só depois
postava o estado final; quem lia `busy=False` podia processar os eventos antes
desse estado. Reproduzida de forma determinística com atraso de 50 ms na
publicação (falha sempre) e corrigida (passa); teste permanente adicionado, que
falha sem a correção. Não explica o travamento relatado (no app o loop de
eventos entrega o estado logo depois).

**Bibliotecas.** Só biblioteca padrão (`logging`, `faulthandler`, `gc`).
**Impacto entre projetos.** Nenhum em firmware e gateway.

**Verificações (Windows, offscreen).** Testes novos do diagnóstico falharam
antes (módulo e parâmetro inexistentes) e passam; teste de fumaça do `main()`
real com congelamento simulado de 3,5 s: `STALL gui` com pilhas, `RECOVERED gui
after 4.0 s` e despejo no `orc_crash.log`. `compileall` OK; `unittest discover -s tests`
rodado 3 vezes seguidas: 298 testes OK em cada (160 a 173 s); `git diff --check` OK.

**Pendências.** O usuário deve reproduzir com o DK e enviar `orc_diag.log` e
`orc_crash.log`. O registro não corrige o travamento.

## 2026-12-01: Biblioteca robusta, `save_mat` vetorizado e coleta de lixo na thread da GUI

**Objetivo.** Corrigir os itens 5 (app não abre com JSON de biblioteca
inesperado) e 6 (`save_mat` lento e travando a tela) de
`docs/test-campaign-2026-12-01.md`, e a causa do crash intermitente de
`tests/test_orc.py` encontrado ao verificar esses itens.

| Arquivo | Alteração |
|---|---|
| `adapters/library_store.py` | `get` converte qualquer arquivo inválido em `ValueError`; `list` ignora e registra qualquer falha por arquivo; `save` usa `atomic_destination` (temporário com nome único) |
| `adapters/json_prescription_store.py` | `list` ignora qualquer falha por arquivo (inclui `RecursionError` e `OverflowError`) |
| `application/fitting_library.py` | `import_legacy` usa identidades derivadas do id legado (`legacy-<hash>-audiogram/target`), reaproveita partes já salvas e encurta nomes para o limite de 100 caracteres |
| `application/default_prescriptions.py` | Falha ao importar um legado é registrada e não impede a inicialização |
| `application/orc_capture.py` | Novo `build_mat_payload` com NumPy; `save_mat` usa-o; removidos `_interpolate_series_1d` e `_iter_records` |
| `presentation/gui_garbage_collector.py` | Novo `GuiGarbageCollector`: desliga a coleta automática e coleta pela thread da GUI |
| `main.py` | Instala o coletor logo após criar a `QApplication` |
| `tests/helpers/qt_app.py` | Novo; os 11 módulos de teste com Qt passam a criar a aplicação por ele |
| `tests/helpers/orc_mat_reference.py` | Algoritmo anterior do `.mat`, só como referência |
| `tests/test_library_robustness.py`, `test_orc_mat_builder.py`, `test_gui_garbage_collector.py` | Novos |
| `docs/orc.md`, `docs/fitting-library.md`, `docs/architecture.md` | Comportamento descrito |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Arquivo da biblioteca com `[]`, `null`, JSON muito aninhado ou número enorme | derrubava a abertura do app | ignorado e registrado no log | App não abria |
| Falha ao importar prescrição legada | derrubava a abertura | registrada; nova tentativa no próximo início | Idem |
| Importação legada interrompida | duplicava audiograma e alvo a cada tentativa | reaproveita as partes já salvas | Duplicatas |
| Nome legado longo (+ " audiogram") | `ValueError` acima de 100 caracteres | encurtado com "…" | App não abria |
| Arquivo temporário da biblioteca | `<id>.tmp` fixo | `.<id>.json.<8 hex>.tmp` | Duas instâncias se atrapalhavam |
| `save_mat`, tomada sintética de 20 min v5 (4 kHz) | 75 s; maior pausa de outra thread 796 ms | 28 s (cerca de 22 s são a compressão zlib do `savemat`); pausa 86 ms | Lentidão e tela travada |
| Conteúdo do `.mat` | — | idêntico | Teste dourado |
| Coleta de ciclos do Python | automática, em qualquer thread | só na thread da GUI: geração jovem a cada 1 s se o limite for passado, completa a cada 30 s | Widgets destruídos por thread BLE/asyncio |

**Causa do crash de `test_orc`.** Os testes deixavam `OrcController`,
`OrcScreen` e cerca de 500 widgets presos em ciclos. O coletor de ciclos do
Python rodava na thread `tiresias-orc-ble` e destruía widgets fora da thread
da GUI: abort nativo ou travamento. Provas: módulo falhou 7 de 8 vezes com o
coletor ligado e passou 8 de 8 com ele desligado; as únicas coletas fora da
thread principal, nas rodadas com falha, foram nessa thread, logo antes do
crash; o mesmo ocorria no código do commit d917a9e. Com o coletor na thread da
GUI, o módulo passou 8 de 8 vezes. O mesmo risco existia no app (threads BLE,
ORC e pool de cálculo).

**Bibliotecas.** Sem dependência nova; NumPy e SciPy já presentes (versões do
`.venv` não alteradas). **Impacto entre projetos.** Nenhum em firmware e
gateway; formato do `.mat` e da biblioteca inalterados.

**Verificações (Windows, offscreen).** Testes novos da biblioteca falharam no
código antigo e passam; teste dourado compara o builder novo com o antigo em
dezenas de tomadas (v4, v5, três layouts v6, lacunas, flags variadas) sem
nenhuma diferença; `.mat` gravado pelo código do commit anterior e pelo novo:
500 variáveis comparadas, 0 diferenças; duas mutações propositais no builder
foram detectadas (38 e 44 falhas). O teste do coletor reproduziu antes o ciclo
sendo destruído na thread secundária. `compileall` OK; `unittest discover -s tests`
rodado 3 vezes seguidas: 290 testes OK em cada (175 a 182 s); `git diff --check` OK.

**Limitações e pendências.** Medições de tempo feitas com dados sintéticos
nesta máquina, sem gravação real. Stop/Disconnect continuam recusados durante o
salvamento. Desligar a compressão do `.mat` reduziria a gravação para cerca de
1 s, mas o arquivo passaria de 228 para 369 MiB (decisão do usuário, não
aplicada). Com a coleta na thread da GUI, ciclos podem esperar até 1 s (ou 30 s,
para os antigos) para serem liberados, e não são liberados enquanto a GUI
estiver bloqueada. Item 3 (perfis DSP N6/N7) segue aberto, em estudo pelo
usuário.

## 2026-12-01: Rótulos, campos decimais e entradas do Dashboard

**Objetivo.** Corrigir os itens 4 (rótulos), 7 (idioma pt_BR) e 8 (metadados do
Dashboard ao vivo, cabeçalho `.h`, `.mat` com taxa absurda) do relatório
`docs/test-campaign-2026-12-01.md`.

| Arquivo | Alteração |
|---|---|
| `application/orc_ml_analyzer.py` | `read_segment_labels` (estrito), `quarantine_segment_labels`, `load_segment_labels` vira leitura tolerante; `_bounded_metadata` valida taxas e bits do `.mat`; `.h` com escape de nomes, comentários seguros e `float32` exato |
| `presentation/orc_analysis_screen.py` | Sidecar validado antes de trocar o estado; seleção única de rótulo (`_selected_label`); botões Remover e Trocar classe só com rótulo selecionado; provedor ao vivo aceita quinto item |
| `presentation/orc_analysis_widgets.py` | `OrcTimeline.active_segment()` |
| `presentation/main_window.py` | `_live_orc_snapshot` usa formato dos pacotes recebidos e devolve opções |
| `presentation/numeric_input.py` | Novo `LenientDoubleSpinBox` (ponto ou vírgula) |
| `presentation/orc_screen.py`, `orc_analysis_screen.py`, `fitting_library_screen.py` | Usam `LenientDoubleSpinBox` |
| `tests/test_orc_labels_and_inputs.py` | Novo, 28 testes |
| `docs/orc.md` | Comportamento descrito |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Sidecar `.labels.json` ilegível | lido como vazio e sobrescrito no autosave | movido para `.invalid-<data>`, aviso ao usuário | Perda de rótulos (8 viravam 1) |
| Sidecar válido com 0 rótulos | ignorado (rótulos do `.mat` voltavam) | vale e substitui | Rótulos apagados ressuscitavam |
| Alvo de Remover e Trocar classe | linha atual da tabela (persistia) | rótulo selecionado; botões desabilitados sem seleção | 3 cliques apagavam 3 rótulos |
| Bits e taxas da sessão ao vivo | 8 bit mic, 12 bit sEMG, taxa do estado do link | valores dos pacotes recebidos | UART 16 bit mostrava 8 bit; taxa errada após desconectar |
| Taxa de amostragem aceita no `.mat` | qualquer inteiro | 1 a 100000 Hz | Taxa 2^30 travava o app |
| Bits aceitos no `.mat` | qualquer inteiro | 1 a 32 | `OverflowError` no Play |
| Números no `.h` | `%.6f` (desvio 1,16e-7 virava `0.000000f`) | `float32` mais curto que reproduz o valor | Divisão por zero no firmware |
| Campos decimais em pt_BR | `0.5` lido como 5 | `0.5` e `0,5` valem 0,5; exibe ponto | Ganho de escuta até 10x errado |

**Bibliotecas.** Sem dependência nova (`math`, `datetime`, NumPy, SciPy e
PySide6 já presentes; PySide6 6.11.1 no `.venv`). **Impacto entre projetos.**
Nenhum em firmware e gateway. O `.h` exportado muda de formato numérico (mesmos
valores, mais precisão); o código C do firmware não foi alterado nem recompilado.

**Verificações (Windows, offscreen).** `compileall` OK; `unittest discover -s
tests`: 270 testes OK (28 novos) em 157 s; `git diff --check` OK. O `.h` com nomes hostis foi
compilado com `arm-zephyr-eabi-gcc -std=c99 -fsyntax-only` (só sintaxe; antes
falhava). Os testes novos foram escritos antes das mudanças, mas não foram
executados contra o código antigo, então não provei que cada um falhava antes.

**Limitações e pendências.** Sem diálogos nativos nem hardware. Não corrigido:
rótulos da sessão ao vivo ainda somem ao sair do Dashboard (o aviso na tela
descreve isso); rótulos e `.mp4` de uma gravação antiga reaparecem se uma nova
gravação receber o mesmo nome; limite de 100000 Hz é uma escolha minha, bem acima
dos 4000 Hz dos perfis atuais; o campo de decimal agora exibe ponto também em
pt_BR; paridade numérica do `.h` com o classificador em Python não testada.

## 2026-12-01: Ciclo de vida do vídeo e escrita atômica

**Objetivo.** Corrigir os dois primeiros achados da campanha de testes
(`docs/test-campaign-2026-12-01.md`): vídeo de gravação anterior anexado à
seguinte e arquivo existente destruído quando a escrita falha.

| Arquivo | Alteração |
|---|---|
| `adapters/atomic_file.py` | Novo: `atomic_destination` grava em `.<nome>.<id>.tmp` na mesma pasta, faz fsync e `os.replace`; apaga o temporário em erro |
| `application/orc_capture.py` | `save_wav` e `save_mat` gravam via `atomic_destination` |
| `adapters/json_prescription_store.py` | `export` grava via `atomic_destination` |
| `presentation/orc_webcam.py` | `start_take` descarta o vídeo anterior antes de qualquer retorno antecipado e zera o último salvo; `save_take_alongside` consome o temporário, copia atomicamente, pergunta antes de substituir `.mp4` existente e não copia sobre o próprio arquivo de dados |
| `presentation/orc_screen.py` | `_refresh` para o vídeo quando a gravação dos sensores não está ativa |
| `tests/test_atomic_writes.py`, `test_orc_webcam.py`, `test_orc.py`, `test_generated_prescriptions.py` | Novos testes; falhavam antes da correção |
| `docs/orc.md` | Comportamento descrito |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Vídeo de uma gravação sem vídeo | recebia o `.mp4` da anterior | nenhum | Dado trocado |
| `.mp4` temporário após salvar | mantido e reutilizável | removido | Um vídeo por gravação |
| Parada do vídeo | só no Reset e no botão Parar | também quando a gravação dos sensores termina (verificado a cada atualização, 20 Hz) | Vídeo mais longo que o `.mat` |
| `.mp4` homônimo existente | sobrescrito sem aviso | confirmação, padrão "Não" | Perda de dados |
| Falha ao gravar `.wav`, `.mat`, `.mp4`, JSON exportado | destino truncado | destino intacto | Perda de dados |
| Temporário de escrita | nenhum | `.<nome>.<8 hex>.tmp` na pasta do destino, removido em erro | Substituição atômica |

**Bibliotecas.** Sem dependência nova (`os`, `uuid`). **Impacto entre projetos.**
Nenhum em firmware ou gateway; formato dos arquivos inalterado.

**Verificações (Windows, offscreen).** Os testes novos falharam antes da
alteração (arquivo de destino trocado por bytes parciais, vídeo anterior
anexado; o teste da tela falhou ao retirar só a alteração de `orc_screen.py`).
`compileall` OK; `unittest discover -s tests`: 242 testes OK em 110 s; `git diff --check` OK.

**Limitações.** Sem câmera real, QtMultimedia real nem diálogo nativo (falsos nos
testes). Disco cheio é simulado por exceção. Não corrigido: cancelar o fechamento
da janela ainda encerra a gravação; extensão diferente de `.mat` ainda vira WAV;
demais achados do relatório. A substituição atômica pode falhar se outro
programa mantiver o destino aberto no Windows; nesse caso o erro é exibido e o
arquivo anterior permanece.

## 2026-12-01: Campanha de testes com agentes (leigo, engenheiro, observador)

**Objetivo.** Pedido do usuário: testar a workstation como um usuário leigo e
como um engenheiro, com um observador que verifica as falhas e os pontos frágeis.

**Alterações.** Nenhum código alterado. Novo relatório completo em
`docs/test-campaign-2026-12-01.md`.

**Método.** Três subagentes, com transportes, diálogos, câmera, áudio e J-Link
falsos, Qt offscreen e perfil do usuário isolado. O observador reexecutou os
scripts principais e leu o código. Os achados estão classificados no relatório
(confirmado, parcial, refutado, não verificado).

**Principais achados confirmados.** Vídeo antigo salvo como o da gravação nova;
escrita não atômica que zera o arquivo existente em erro; rótulos sobrescritos ou
ressuscitados; Remover/Trocar classe agindo no item errado; JSON de biblioteca
inesperado impede iniciar o app; `save_mat` lento (cerca de 50 s e 1,6 GB para
20 min); perfis DSP N6/N7 com ganho de LUT incoerente entre pontos (hipótese de
interpolação da placa não verificada); campo de ganho em pt_BR lê "0.5" como 5.

**Parâmetros.** Nenhum alterado. **Bibliotecas.** Nenhuma instalada; Python 3.14.7
e PySide6 6.11.1 do `.venv`. **Impacto entre projetos.** O achado DSP N6/N7 vem
da referência `tiresias-eval` (não disponível, não comparada); firmware e gateway
não foram tocados.

**Verificações executadas.** `compileall` OK; `unittest discover` offscreen com
224 testes OK em 110 s; `git diff --check` OK. Scripts da campanha ficam só no
scratchpad da sessão.

**Limitações e pendências.** Sem hardware real, diálogos nativos do Windows,
QtMultimedia e `.mp4` reais, gravações acima de 20 min, macOS/Linux, telas
ocultas. Nenhum achado foi corrigido; correções aguardam decisão do usuário.

## 2026-12-01: Webcam exibida espelhada

**Objetivo.** Pedido do usuário: espelhar a câmera sem adicionar fragilidade nem
atraso.

| Arquivo | Alteração |
|---|---|
| `src/tiresias_workstation/presentation/orc_webcam.py` | `_VideoFrameCanvas.paintEvent` inverte o `QPainter` na horizontal ao desenhar o quadro |
| `tests/test_orc_webcam.py` | Novo: o quadro aparece invertido e a imagem de origem não muda |
| `docs/orc.md` | Descrição da exibição espelhada |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Orientação no preview e na reprodução do Dashboard | direta | espelhada na horizontal | Visão de "selfie" |
| Orientação do `.mp4` gravado | direta | direta (sem mudança) | Não processar quadros na gravação |

Vale também para vídeos vinculados à mão no Dashboard, pois usam o mesmo
componente. Limites de 15 quadros/s e 640 px de largura mantidos; sem cópia extra
do quadro. **Bibliotecas.** Sem dependências novas; PySide6 >=6.8,<7 (faixa
declarada), 6.11.1 no `.venv`. **Impacto entre projetos.** Nenhum em firmware ou
gateway.

**Verificações.** O teste novo falhou antes da alteração (cores nas posições
originais) e passou depois. O resultado da suíte completa foi informado ao usuário
na entrega. **Limitações.** Não testado com câmera real; tempo de desenho não
medido.

## 2026-12-01: IMU com eixos misturados e botão Zerar IMU

**Objetivo.** Usuário relatou dados da IMU "embananados" (linhas saltando no
gráfico e eixos misturados, modo teste UART, placa em pé ou no pescoço) e pediu
um botão ao lado do Reset DK que zere os três ângulos.

**Causas identificadas por leitura de código e testes.**

- Com a placa em pé, o Pitch do DK fica perto de ±90°, onde Roll e Yaw em ângulos
  de Euler se confundem (inferência a partir da montagem informada; não há
  gravação do problema).
- A workstation interpolava e desenhava ângulos como valores lineares: de -180°
  para +180° passava por 0°, riscava o gráfico inteiro e gerava velocidade angular
  falsa (8950 °/s no teste, para um passo de 2°).

As fórmulas de fusão e do botão 5 em `orc_controls.c` foram lidas e não se
achou erro de sinal nas revisadas; nenhum firmware foi alterado.

**Código.** Novos `domain/orientation.py` e `tests/test_orc_imu_reference.py`;
alterados `application/orc_capture.py` (`zero_imu`, `clear_imu_reference`),
`application/orc_controller.py`, `application/orc_ml_analyzer.py`,
`domain/orc.py` (`OrcSnapshot.imu_reference`), `presentation/orc_screen.py`,
`presentation/orc_waveform.py` (`wrap`) e `tests/test_orc.py`. Funcionamento e
convenção de eixos em `docs/orc.md`.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Referência da IMU no app | não havia | rotação capturada pelo botão, apagada ao conectar | Pedido do usuário |
| Idade máxima da leitura para zerar | não havia | 1 s desde o último pacote, IMU válida (≤ 100 ms) | Não referenciar dado parado |
| Zerar durante gravação | não havia | recusado | Uma referência por gravação |
| Eixo de frente da referência | não havia | normal da placa se a menos de 45° da horizontal; senão eixo X | Placa em pé; deitada segue o botão 5 |
| Passagem ±180° (gráfico, histórico, `.mat`, velocidade angular) | linear | arco curto, 360° de período | Corrigir saltos |
| `.mat` | sem referência | novo `imu_reference_deg` (graus) | Permitir interpretar os ângulos |

Um teste existente esperava Roll 0° entre -180° e +180°; passou a esperar 180°.

**Bibliotecas.** Sem dependência nova. A matemática usa só `math`; PySide6 e
numpy já presentes.

**Impacto entre projetos.** Nenhum em firmware ou gateway; protocolo inalterado.
Sincronização com `C:\tiresias-workstation-main` não feita.

**Verificações (Windows, offscreen).** Os testes novos falharam antes da
implementação e passaram depois; `unittest discover -s tests`: 220 testes, OK.
Capturas offscreen de Gráficos em 960 e 1128 px conferiram a posição do botão.

**Limitações e pendências.** Sem teste com hardware. O usuário precisa reiniciar
o app, zerar na posição de uso e conferir se cada movimento altera o eixo
esperado (sinais e troca Pitch/Roll dependem da montagem). A linha do tempo do
Dashboard e as estatísticas de ângulo por janela não tratam ±180°. No firmware, o
botão 5 com a placa em pé ainda escolhe a frente pelo eixo X, quase vertical.

## 2026-11-30: botão de reset do DK pelo J-Link

**Objetivo.** Pedido do usuário: botão para reiniciar o DK; escolhido o caminho
J-Link (sem alterar firmware). Na mesma conversa, o usuário confirmou que o
áudio corrigido em 26/11 funcionou.

**Código.** Novo `adapters/orc_jlink.py`; `domain/devices.py` (protocolo
`BoardReset`); `application/orc_controller.py` (`reset_board`, sinal
`reset_done`, parâmetro `board_reset`); `presentation/orc_screen.py` (botão e
avisos). Testes: novo `tests/test_orc_jlink.py` e três em `tests/test_orc.py`.
Funcionamento descrito em `docs/orc.md`.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Reset do DK pelo app | não havia | `RESET_PIN` no J-Link `PCA10121` | Equivale ao botão da placa e evita o gateway |
| Limite por chamada do `nrfutil` | não havia | 30 s | Não prender a operação |
| Espera para encerrar a sessão antes do reset | não havia | 10 s | DK travado não pode impedir o próprio reset |

**Bibliotecas e ferramentas.** Sem dependência Python nova; PySide6 6.11.1.
Externas verificadas por `--version`/`--help`, sem acessar a placa: nrfutil
8.1.1, nrfutil-device 2.17.5 (toolchain `936afb6332`, NCS v3.3.0). O
nrfutil-device avisa que foi testado com J-Link V9.24a; instalado V9.82.

**Impacto entre projetos.** Nenhum em firmware ou gateway.

**Verificações (Windows, offscreen).** Os testes novos falharam antes da
implementação e passaram depois; `unittest discover -s tests`: 204 testes, OK;
`compileall -q src tests` e `git diff --check`: código 0. Capturas em 1128×680 e
960×680 conferidas; o botão saiu da barra superior porque cortava rótulos em 960.
Uma primeira execução filtrada, antes da implementação, travou e foi
interrompida; a repetição com os mesmos testes após a implementação terminou
normalmente e a causa não foi determinada.

**Limitações e pendências.** Nenhum reset real foi executado. O formato da saída
de `device list` segue o leitor do Zephyr (`runners/nrfutil.py`) e o campo
`devkit.boardVersion` não foi conferido com uma placa. Falta o usuário validar o
botão com o DK ligado.

## 2026-11-30: gráficos selecionáveis e remoção da linha de contadores

**Objetivo.** Pedido do usuário: tirar a linha de contadores de **RECORD →
Gráficos** e escolher os gráficos exibidos por caixinhas de seleção em linha.

**Código.** `presentation/orc_screen.py`; teste novo em `tests/test_orc.py`.

| Item | Antes | Depois | Motivo |
|---|---|---|---|
| Linha Recebidos, Perdidos, Inválidos, Bitrate (kbit/s), Recording (s), Unsaved, gaps | visível | removida | Pedido do usuário |
| Seleção de gráficos | sem seleção | `Mostrar:` Microfone, sEMG, IMU, marcadas, sem persistência | Pedido do usuário |
| Aviso de fluxo parado (página Status) | `Check DK RTT and Invalid count.` | `Check DK RTT.` | O contador citado deixou de existir na tela |

A seleção só oculta o desenho; aquisição e gravação não mudam. O segundo canal
sEMG continua oculto.

**Bibliotecas.** PySide6 6.11.1 (faixa declarada >=6.8,<7). Sem dependência nova.

**Impacto entre projetos.** Nenhum em firmware ou gateway.

**Verificações (Windows, offscreen).** O teste novo falhou antes da mudança e
passou depois; `unittest discover -s tests`: 195 testes, OK; `compileall -q src
tests` e `git diff --check`: código 0. Capturas offscreen conferidas.

**Limitações.** Pacotes perdidos/inválidos, tempo de gravação, `Unsaved` e
lacunas truncadas não aparecem mais em nenhuma tela. Sem teste com hardware nem
com o app em tela real.

## 2026-11-30: aba de gráficos sem cabeçalho, título e resumo

**Objetivo.** Pedido do usuário: tirar de **RECORD → Gráficos** a barra do topo,
o título da página e a linha de resumo do perfil.

**Código.** `presentation/main_window.py` (`_select_navigation`) e
`presentation/orc_screen.py` (`show_page`). Teste novo em `tests/test_orc.py`.
Nenhuma função foi removida; os três itens continuam nas outras páginas.

| Item em Gráficos | Antes | Depois | Motivo |
|---|---|---|---|
| Cabeçalho (slider de modo e `Device Connection`) | visível | oculto | Pedido do usuário |
| Título `RECORD · Gráficos` | visível | oculto | Pedido do usuário |
| Linha de resumo (modo, taxas e bits) | visível | oculta | Pedido do usuário |

**Bibliotecas.** PySide6 6.11.1 (faixa declarada >=6.8,<7). Sem dependência nova.

**Impacto entre projetos.** Nenhum em firmware ou gateway.

**Verificações (Windows, offscreen).** O teste novo falhou antes da mudança e
passou depois; `unittest discover -s tests`: 194 testes, OK; `compileall -q src
tests` e `git diff --check`: código 0. Captura offscreen da página conferida.

**Limitações.** Em Gráficos não dá para trocar de modo nem ver o estado da
conexão no cabeçalho. Sem teste com hardware nem com o app em tela real.

## 2026-11-27: sEMG e IMU vazios nas gravações ECO (investigação)

**Objetivo.** Descobrir por que as gravações de 05/11/2026 só têm microfone.
Somente leitura: nenhum código, parâmetro ou firmware alterado.

**Evidências.** As três gravações ECO em `Documents` (11:08 a 11:24) têm zero
amostras válidas de sEMG e IMU. Pacotes ECO sintéticos passados por
`decode_orc_packet`, `OrcCapture` e `save_mat` atuais preservam 100% dos dois
sensores quando as flags estão presentes. Em `C:\orc-firmware`, o pacote só
leva essas flags se o SAADC entregar blocos e o BMI270 tiver leitura válida.

**Conclusão e limites.** Provável origem no aparelho (firmware ou hardware); a
causa não foi determinada. Não se sabe qual firmware nem qual versão do app
geraram as gravações. Sem build, flash, Bluetooth ou teste de hardware. Pendente:
ler o log RTT de inicialização e fazer nova gravação curta.

## 2026-11-26: som robótico e redesenho no play

**Objetivo.** Corrigir o áudio robótico relatado pelo usuário e o risco de
engasgo no play do Dashboard.

**Causas medidas** (gravação do usuário, ECO, 2000 Hz, 8 bits, sem tocar som):
o `PcmEncoder` repetia amostras (retenção de ordem zero), pondo 12,2% da energia
acima de 1 kHz; a linha do tempo redesenhava os sinais a cada tick, em 47 ms
(720 px) e 85 ms (1600 px) offscreen.

**Código (`presentation/`).**

| Item | Antes | Depois |
|---|---|---|
| Conversão de taxa | repetição da amostra | sinc janelada, 32 coeficientes, corte 0,95 de Nyquist, Kaiser 6 |
| Atraso da conversão | 0 | 16 amostras da origem (8 ms a 2000 Hz) |
| Energia acima de 1 kHz na gravação | 12,2% | 0,0% |
| Redesenho com o cursor (720 / 1600 px) | 46,5 / 84,8 ms | 1,2 / 2,3 ms |

Afeta o Play e o Listen ao vivo. Os últimos 16 amostras de uma reprodução não
saem do filtro. `TimelineWidget` guarda um `QPixmap` e o refaz quando muda
tamanho, zoom, seleção, rótulos, classes ou gravação.

**Testes.** Os testes de formato e saturação em `test_orc.py` e
`test_orc_audio.py` exigiam a repetição de amostras; passaram a usar um nível
constante após o atraso. Novos: ausência de agudos falsos e cursor sem redesenho.

**Bibliotecas.** numpy 2.4.6, já presente, agora importado no processo de áudio.
Sem impacto em firmware ou gateway; sincronização com
`C:\tiresias-workstation-main` não feita.

**Verificações.** `compileall` e `git diff --check` com código 0; 193 testes
offscreen OK. Importar o backend levou cerca de 0,5 s (limite de abertura: 5 s).

**Limitações.** Som não ouvido em saída real; Listen não testado com hardware.
A banda continua limitada pela gravação (1 kHz em ECO). Nada commitado.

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

## 30/11/2026 — Status de áudio, comunicação e BMI270 em uma linha

**Objetivo.** Colocar em uma única linha as três mensagens acima dos gráficos
ORC, antes empilhadas em três linhas.

**Alterações.**

| Arquivo | Alteração |
|---|---|
| `src/tiresias_workstation/presentation/orc_screen.py` | `audio_status`, `link_label` e `imu_label` passam a dividir um `QHBoxLayout` com Pitch/Roll/Yaw; `imu_label` quebra texto |
| `tests/test_orc.py` | Teste do alinhamento horizontal das mensagens |
| `docs/orc.md` | Descrição da linha de status |

**Parâmetros.**

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Linhas de status acima dos gráficos | 3 | 1 | Pedido do usuário; sobra altura para os gráficos |
| Espaçamento entre itens | padrão do Qt | 18 px | Separar as mensagens lado a lado |
| Proporção de largura áudio : comunicação : BMI270 | não se aplicava | 2 : 3 : 2 | A mensagem de comunicação é a mais longa |

**Bibliotecas e versões.** Sem dependências novas; PySide6 >=6.8,<7 (faixa
declarada).

**Impacto entre projetos.** Nenhum em firmware ou gateway.

**Verificações (Windows, Git Bash).**

- Teste novo falhou antes da alteração (diferença vertical de 44 px) e passou
  na suíte completa depois.
- `compileall -q src tests`: código 0.
- `unittest discover -s tests -v` com `QT_QPA_PLATFORM=offscreen`: 205 testes,
  sem falhas.
- Capturas da página Gráficos com transporte falso, sem exibir janela, em
  1280 px e 960 px: uma linha nas duas larguras; em 960 px as mensagens ocupam
  duas linhas de texto dentro das próprias colunas.
- `git diff --check`: apontou uma linha em branco no fim deste registro,
  removida, e passou na repetição.

**Limitações.** Não conferido com hardware, nem no modo UART com o texto mais
longo do link. `git diff --check` não cobre arquivos não rastreados.
