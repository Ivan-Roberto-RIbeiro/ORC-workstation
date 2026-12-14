# Registro de intervenções de IA

## 2026-12-04 — Script MATLAB de ruído em standby (Claude Sonnet 5.5)

- Solicitação: código MATLAB para analisar o ruído em standby do MIC e do sEMG, com uma
  figura no tempo e outra com o espectro.
- Criado `scripts/matlab/analise_ruido_standby.m`; alterado só este registro além dele.
- Entrada: `.mat` da workstation (`mic_pcm<bits>`, `semg_raw(:,1)`, taxas, bits, `block_ms`).
  Blocos perdidos (NaN no sEMG) também são mascarados no MIC. Saída em LSB, sem conversão a volts.
- Parâmetros novos do script (não havia antes): descarte inicial 0,5 s; segmento do Welch
  1,0 s (resolução 1 Hz), Hann, 50 % de sobreposição; rede 60 Hz, faixa de ±2 Hz por harmônica.
- Bibliotecas: MATLAB R2018b ou mais novo (`yline`, `xline`, `sgtitle`), sem toolbox. Nenhuma
  versão de MATLAB verificada. Sem impacto em firmware, gateway ou no app.
- Verificações: leitura de `build_mat_payload`; a conta (RMS, pico a pico, fração na rede)
  reproduzida em Python com SciPy nas gravações de `Documents`; `git diff --check`.
  O `.m` **não foi executado** (sem MATLAB/Octave na máquina).
- Observado: em `sessao_orc_2000Hz_20261203_143112_869098.mat` (não confirmado como standby),
  após 0,5 s o MIC de 8 bits é constante e o sEMG tem RMS de 215 LSB, ~100 % na faixa da rede,
  com pico em 180 Hz. Pendente: gravar standby, de preferência com MIC em 16 bits, e rodar o script.

## 2026-12-03 — Microfone PDM DMM-3526-B-R no P15 (Claude Opus 5.5)

- Solicitação: configurar a DK para um microfone MEMS PDM "DMM 3256 BR" (assumido DMM-3526-B-R)
  na entrada digital de áudio.
- `orc-test-mode`: `src/drivers/cs47l63_reg_conf.h`, `src/modules/board_audio.c/.h`,
  `src/modules/orc_controls.c` (log), `src/modules/Kconfig.uart_link`, `prj.conf`, `app.overlay`
  (comentário), `docs/pdm-microphone.md` (novo), `docs/analog-microphone.md`,
  `docs/uart-test-mode.md`, `docs/contexto-tecnico.md`, `context_prompt.md`.
  `ORC-workstation`: só `docs/orc.md` e este registro.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| `CONFIG_ORC_PDM_MIC` | não existia | y no `prj.conf` (padrão n) | pedido |
| `CONFIG_ORC_PDM_MIC_LR_VDD` | não existia | n | L/R em GND = IN2R |
| Entrada do codec | IN2L analógica (P14) | IN2R PDM (P15) | P15 é ligado ao IN2 |
| INPUT2_CONTROL1 | 0x00050000 | 0x00030021 (2,048 MHz) | faixa e ciclo do microfone |
| MICBIAS_CTRL5 | não escrito | 0x00000722 (1C = VDD_A, 1,8 V) | alimentação no P15 pino 1 |
| Ganho | PGA 20 dB, digital 0 dB | digital 0 dB | PGA não atua em PDM |
| VOL−/VOL+ | PGA ±1 dB | digital ±1 dB | idem |

- Sem mudança em filtros, taxas, gate, protocolo e sEMG A0/A3. NCS v3.3.0, sem biblioteca nova.
  `orc-firmware` (BLE) e gateway não alterados: sincronização pendente se quiser PDM neles.
- Verificações: datasheets, esquema PCA10121 1.0.0 em imagem, leitura do código, `git diff --check`.
  Não compilado, gravado nem testado. Pendente: compilar, gravar, conferir RTT e sinal no P15.

## 2026-12-03 — ASP1 e PDM externo (P15) com LINE IN (Claude Opus 5.5)

- Perguntas: o que é e onde vai ligado o ASP1; se P15/PDM2 e LINE IN podem operar juntos.
- Fontes: PCA10121 1.0.0, folhas 1, 2, 4, 6 e 8 (em imagem); CS47L63 DS1249F2, p. 24-36;
  driver Cirrus do NCS v3.3.0; `cs47l63_reg_conf.h` e `board_audio.c` do firmware.
- Respostas: ASP1 é o I2S do codec, ligado ao I2S0 do nRF. P15 é PDM2/IN2 e LINE IN é IN2
  analógico; `IN2_MODE` vale para o par L/R, logo não operam simultaneamente.
  PDM1/IN1 com LINE IN/IN2 é compatível.
- Esclarece pendência de 2026-12-02: PDM2 vai ao P15 e PDM1 ao microfone da placa (folha 1).
- Alterada só esta entrada. Código, parâmetros, bibliotecas e outros projetos inalterados.
  Nada compilado, medido ou testado em hardware.

## 2026-12-03 — Datasheet do CS47L63 (Claude Opus 5.5)

- Solicitação: obter o datasheet usado na análise das entradas do codec.
- Adicionado `hardware/datasheets/CS47L63_DS1249F2.pdf` (DS1249F2, 207 páginas, Cirrus Logic:
  https://statics.cirrus.com/pubs/proDatasheet/CS47L63_DS1249F2.pdf).
- Seção 5.1.1 (p. 170): entradas analógicas polarizadas em VREF, capacitor de bloqueio DC em
  cada pino usado (1 µF) e 10,5 kΩ de impedância no exemplo. P. 31-32: `INnx_SRC` 00 = diferencial.
- Código, parâmetros, bibliotecas e protocolos inalterados; firmware e gateway sem mudança.
- Verificação: leitura do texto do PDF (PySide6.QtPdf). Nada compilado ou testado.

## 2026-12-03 — Localização física de TP1 a TP6 e do P14

- Pergunta: onde os pontos de teste foram encontrados.
- Fonte: `PCA10121_Schematic_And_PCB.pdf` 1.0.0, folha 4 (ligações) e páginas 19 e 24 do
  PDF (layout), vistas em imagem (PySide6.QtPdf da `.venv`).
- TP1 a TP6: face de baixo, duas fileiras (TP6/TP4/TP2 e TP5/TP3/TP1), junto ao furo do
  canto onde, na face de cima, está o codec. P14: face de cima, entre os jacks, com
  serigrafia LINE RING, LINE TIP e GND; o pino 1 fica do lado da borda da placa.
- Alterada só esta entrada; código e parâmetros inalterados. Placa física não conferida.

## 2026-12-03 — LINE IN volta ao microfone (Claude Opus 5.5)

- Solicitação: voltar o line in para o microfone, para testá-lo sem o sEMG.
- `orc-test-mode`: `prj.conf`, `src/modules/Kconfig.uart_link`, `docs/uart-test-mode.md`,
  `docs/analog-microphone.md`, `context_prompt.md`. `ORC-workstation`: só `docs/orc.md`,
  `docs/semg-front-end.md` e este registro.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| `CONFIG_ORC_LINE_IN_SEMG` | y | n (`prj.conf` e padrão) | pedido; no `prj.conf` para o `.config` do build antigo não manter y |
| Entradas do codec | IN2L − IN2R | IN2L (TIP) nos dois slots I2S | microfone mono |
| FIR padrão ECO | 0-940 Hz | 100-600 Hz | banda do microfone |
| Notches 60/120/180 Hz | ignorados | ativos | microfone |
| Filtros e gate do sEMG no canal | ativos | não aplicados | microfone |
| PGA / digital | 20 / 0 dB | inalterados | |

- O código do sEMG no line in foi mantido. sEMG por A0/A3, protocolo, bibliotecas (NCS v3.3.0)
  e código da workstation inalterados. `orc-firmware` (BLE) e gateway não afetados.
- Verificações: leitura dos trechos condicionais e `git diff --check`. Não compilado, gravado
  nem testado em hardware. Pendente: compilar, gravar e testar o microfone em P14 pino 5 (TIP).

## 2026-12-02 — Número de canais do codec

- Pergunta: se o codec só recebe sinal estéreo. Resposta: não; são quatro entradas (IN1L/R e
  IN2L/R), mas o LINE IN da DK expõe duas e o I2S usado hoje transporta dois canais.
- Fontes: folha 4 do PCA10121 e registradores do driver CS47L63 (NCS v3.3.0). Quatro canais
  no mesmo I2S (dois de 16 bits por palavra de 32) é hipótese, não verificada.
- Alterada só esta entrada; parâmetros e outros projetos inalterados. Nada testado.

## 2026-12-02 — Headers ligados ao codec de áudio

- Pergunta: se o codec está em algum header e se só tem LINE IN e microfone embutido.
- Fonte: folhas 2, 4, 6 e 8 do PCA10121 1.0.0, vistas em imagem (PySide6.QtPdf da `.venv`).
- Resposta: P14 (analógico: fone e LINE IN), P15 (PDM externo), P11 (I2S/I2C auxiliares)
  e P5 (I2S/SPI/controle, depuração), todos digitais salvo o P14. P10 é para codec externo.
  IN1L/IN1R analógicas existem só em TP1 a TP4; IN2LN/IN2RN, em TP5/TP6.
- Limitação: a folha 1 (ligação de PDM1/PDM2 ao P15 e ao microfone) não foi vista em imagem.
- Alterada só esta entrada; parâmetros e bibliotecas inalterados. Nada medido ou compilado.

## 2026-12-02 — Entradas do codec para os eletrodos

- Pergunta: em quais portas ligar eletrodos para o sinal ir ao CS47L63.
- Fonte: folhas 4 e 8 do PCA10121 1.0.0, vistas em imagem (PySide6.QtPdf da `.venv`),
  e fonte e `.config` do `orc-test-mode`.
- Resposta: LINE IN, P14 pino 5 (TIP/IN2LP), pino 4 (RING/IN2RP) e pino 6 (GND), ou J7.
  TP1 a TP4 (IN1) só com solda, componentes externos e firmware novo. A0 a A5 não vão ao codec.
- Corrige resposta anterior: o IN2R não está livre no `orc-test-mode`
  (`CONFIG_ORC_LINE_IN_SEMG=y` no build existente). O microfone não é usado nesse modo.
- Pendência: `orc-test-mode` ainda cita RING no pino 3, que é OUTN do fone; o certo é o 4.
- Alterada só esta entrada; parâmetros e bibliotecas inalterados. Nada medido ou compilado.

## 2026-12-02 — sEMG: ganho 4, média de 16 e sem leitura por fio (Claude Opus 5.5)

- Solicitação: usuário aprovou as três mudanças para baixar o piso de ruído (pico ~1 mV estável
  no `orc_diag.log`, 23:00-23:07); manter A0/A3 sem peça externa.
- `orc-test-mode`: `semg_adc.c/.h`, `docs/uart-test-mode.md`. `ORC-workstation`:
  `orc_status_panel.py`, `tests/test_orc_uart.py`, `docs/orc.md`.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Ganho do SAADC | 2 (±300 mV) | 4 (±150 mV) | ruído do ADC menor na entrada |
| Média por amostra | 8 | 16 até 1500 Hz; 8 acima | reduzir ruído |
| Leitura de cada fio | toda amostra | removida; DIAG envia 0 | perturbava as amostras |
| Espera por etapa | 300 µs | 400 µs | conversão de ~200 µs |
| Escala da amostra | 2/3 | 1/3 PCM16 por código | manter a escala por mV |

- Painel: fios todos em 0 com amostras = "Não medido". Firmware antigo com os dois fios
  exatamente em 0 mostraria o mesmo texto.
- Protocolo, filtros, ganho digital e bibliotecas (NCS v3.3.0) inalterados. BLE pendente.
- Teste 1 (A0, A3 e GND unidos) informado como aprovado pelo usuário.
- Firmware não compilado, gravado nem testado; redução de ruído não medida.

## 2026-12-02 — sEMG sem músculo após remover a polarização: leitura do log (Claude Opus 5.5)

- Pedido: ruído quase zerou, mas a contração não aparece; e se o LED em A3 atrapalha.
- Medido no `orc_diag.log` (22:57:17-22:59:20, 20-450 Hz): L 0..~105 e R 0..~100 códigos (fios
  encostando em 0 V), 0 falhas de ADC, 0 saturação. Pico de L - R/ganho: cerca de 1 mV,
  salvo 1,56 mV às 22:57:48 (ganho 70x). Notch desligado às 22:58:39: ~3,7 mV.
  Até 22:57:07 (antes) os fios iam de 0 a >2000 códigos e saturavam.
- A3: gate de MOSFET do LED e R30 de 1 MOhm para GND; A0: botão PLAY/PAUSE (esquemático).
- Nenhum código, parâmetro ou biblioteca alterado; nada testado em hardware. Não há `.mat`
  desse período, então contração e repouso não foram comparados.

## 2026-12-02 — sEMG: polarização interna removida, referência no GND (Claude Opus 5.5)

- Solicitação: tirar a polarização; o GND passa a ser só o do eletrodo (o usuário atribui a ela
  a ausência de sinal; não confirmado).
- `orc-test-mode`: `src/modules/semg_adc.c` (removida `semg_bias_inputs_at_half_vdd()`),
  `app.overlay` (comentário), `docs/uart-test-mode.md`, `context_prompt.md`.
  `ORC-workstation`: texto do aviso "≈ 0 V" em `orc_status_panel.py`, `docs/orc.md`.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| `CH[0].CONFIG.RESP/RESN` | VDD1_2 (0,9 V) | Bypass (sem resistor) | pedido do usuário |
| Referência do eletrodo | nenhuma | GND da DK | define o nível da entrada |

- Diferencial, ganho 2, média 8×, filtros (Q = 10), ganho 32× e protocolo inalterados.
- Risco: o pino não é especificado abaixo de 0 V; a parte negativa pode ser distorcida.
- `orc-firmware` (BLE) já não tem polarização. Bibliotecas inalteradas (NCS v3.3.0).
- Não compilado, gravado nem testado em hardware.

## 2026-12-02 — Terceiro eletrodo (referência) do sEMG

- Pergunta: se o terceiro eletrodo pode ser usado. Resposta: sim, em 0,9 V e não no GND,
  por causa da polarização interna (VDD/2) do `orc-test-mode`.
- Sugestão: 1,8 V -- 1 kΩ -- REF09 -- 1 kΩ -- GND, 10 µF de REF09 a GND e 10 kΩ em série
  com o eletrodo. Com GND, o sinal pode ficar perto de 0 V e os fios desbalancear (inferência).
- Esclarece a resposta anterior, que dizia só "fora do GND".
- Alterada só esta entrada; código, parâmetros e bibliotecas inalterados. Nada montado,
  medido, compilado ou testado.

## 2026-12-02 — Pinos indicados para os dois fios do sEMG, fora o LINE IN

- Pedido: indicar o melhor par de pinos para o sEMG, sem usar o LINE IN.
- Indicação: A4 (P0.25/AIN4, P2.5) e A5 (P0.26/AIN5, P2.6). Os dois têm o mesmo tipo de
  carga (gate de LED RGB1 e 1 MΩ para GND) e nenhum botão; em A0/A3 só A3 tem essa carga.
- Alternativa: A0/A1 (sem LED nem 1 MΩ), mas perde o Botão 5 (Zero IMU) e exige firmware.
- Hoje o `orc-test-mode` lê A0/A3; usar A4/A5 exige mudar overlay e `semg_adc.c` (pendente,
  também em `orc-firmware`). O ganho da simetria é hipótese, não medida.
- Alterada só esta entrada; parâmetros e bibliotecas inalterados. Nada compilado ou testado.

## 2026-12-02 — Confirmação do gate do DK confundida com telemetria (Claude Opus 5.5)

- Pedido: "quando eu contraio não acontece nada".
- Causa confirmada do timeout do gate: a resposta de `SEMG_GATE_WRITE` (0x10 | 0x80 = 0x90)
  tem o mesmo código da telemetria; a workstation a tratava como pacote e a operação "falhava"
  com o gate já aplicado no DK (`packet rejected (6 bytes)` a cada tentativa de 22:14:31).
- `ORC-workstation`: `adapters/orc_uart.py` (telemetria e DIAG só com pedido 0),
  `tests/test_orc_semg_gate.py`. Firmware inalterado; não é preciso gravar por isso.
- Parâmetros e bibliotecas inalterados. `orc-firmware` e `Orc-gateway` não têm esse comando.
- Hipótese para a tela parada: gate do DK ligado com limiar 3520 RMS; o pico nas janelas do
  DIAG foi 1192..3374 (PCM16), logo o gate ficaria fechado. Valor enviado não está no log.
- Observado: filtro 120-450 Hz aplicado às 22:14:29; sessão sem reconexão desde 22:02, então
  o build de 22:14 (pente e Q = 10) aparentemente ainda não foi gravado.

## 2026-12-02 — P0.31 e vizinhos: ligação ao codec

- Pedido: saber se P0.31 e as portas próximas estão ligadas ao codec.
- Fontes: devicetree `nrf5340_audio_dk` do NCS v3.3.0 e texto extraído do esquemático
  PCA10121 1.0.0 (folhas não conferidas visualmente).
- P0.31 (D2), P1.00 (D3) e P1.01 (D4) são dos LEDs mono; P0.25, P0.26 e P0.28 a P0.30,
  dos LEDs RGB. Nenhum é do CS47L63, que usa P0.08 a P0.10 e P0.12 a P0.21.
- Alterada só esta entrada; sem mudança de código, parâmetros ou outros projetos.
  Nada compilado, gravado ou testado. Pendência: nenhuma.

## 2026-12-02 — Correção: o "vazio" de 22:08 era com eletrodos na pele (Claude Opus 5.5)

- Informado pelo usuário. Os 0,55 mV RMS medidos incluem contato, tônus muscular e captação do
  corpo; não são o piso só da DK. Terceiro eletrodo no GND: não informado.
- Sem alteração de código, parâmetros ou bibliotecas; nada testado.

## 2026-12-02 — Notch do sEMG no DK: Q 30 -> 10 (Claude Opus 5.5)

- Solicitação: usuário aprovou Q = 10; a rede medida (média ~59,7 Hz) passava pelo notch.
- `orc-test-mode`: `src/modules/semg_filter.h`, `docs/uart-test-mode.md`; `ORC-workstation`:
  `docs/orc.md`. `SEMG_FILTER_NOTCH_Q` 30 (2 Hz a -3 dB) -> 10 (6 Hz); centro 60 Hz igual.
  Vale também para o LINE IN, que usa o mesmo filtro.
- Verificado por cálculo: ganho em 59,7 Hz ~0,29 -> ~0,10. Notch do gráfico (Q = 30) inalterado.
- Protocolo e bibliotecas inalterados; `orc-firmware` (BLE) pendente.
- Não compilado, gravado nem testado em hardware; harmônicos continuam passando.

## 2026-12-02 — sEMG em vazio: ruído medido e correção do pente de 50 Hz (Claude Opus 5.5)

- Solicitação: analisar `sessao_orc_2000Hz_20261202_220814_645654.mat` ("vazio"), 5,4 s,
  ganho 40× confirmado no `orc_diag.log`; build de 22:01 com o SAADC diferencial (a imagem
  contém a mensagem nova; que foi a gravada é inferência).
- Medido (PCM12): RMS 25,2 (0,63 código de 0,88 mV, ~0,55 mV), contra 6,7 códigos às 17:41
  (condições podem diferir). Rede ~60 Hz: cerca de 50 % da potência. Componente síncrona
  ao bloco de 20 ms: cerca de 31 %, linhas a cada 50 Hz (100..600 Hz).
- Causa do pente: regressão da mudança anterior, `semg_read_wire()` nas amostras 0 e 1 de
  cada bloco. O erro aparece só nas posições 1 a 8 do bloco.
- Correção em `orc-test-mode/src/modules/semg_adc.c`: leitura dos dois fios após **toda**
  amostra (antes: 1 de cada por bloco); perturbação constante em vez de periódica.
  Custo: espera ativa ~100 -> ~150 µs/amostra (estimado).
- Protocolo, bibliotecas e workstation inalterados. `orc-firmware` pendente.
- Corrige as entradas anteriores: CPU estimada passa a ~23 % (1500 Hz) e ~38 % (2500 Hz).
- Verificações: `git diff --check`. Não compilado, gravado nem testado em hardware.

## 2026-12-02 — sEMG: SAADC diferencial com média e ganho padrão 30 dB (Claude Opus 5.5)

- Solicitação: ruído de banda larga no sEMG; o usuário mandou pular o teste do jumper. A
  causa (SAADC/polarização) segue **hipótese não confirmada**.
- `orc-test-mode`: `semg_adc.c/.h`, `sensor_hub.c`, `orc_profile.h`, `docs/uart-test-mode.md`.
- `ORC-workstation`: `domain/orc.py`, `presentation/orc_status_panel.py`,
  `tests/test_orc_semg_dk_filter.py`, `docs/orc.md`.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Entrada | A0 e A3 single-ended | A0 − A3 diferencial | amostra simultânea |
| Ganho do SAADC | 1/6 (0..3,6 V) | 2 (±300 mV) | ruído do ADC menor na entrada |
| Resolução / média | 12 bits / 1 | 14 bits / 8 conversões | reduzir ruído |
| TACQ | 20 µs | 10 µs (fios: 20 µs) | caber em 2500 Hz |
| Espera por etapa | 200 µs | 300 µs | conversão de ~100 µs |
| Leitura por fio (DIAG) | por amostra | por bloco de 20 ms | só diagnóstico |
| Ganho digital padrão | 63× (36 dB) | 32× (30,1 dB) | pedido do usuário |

- Filtros (20-450 Hz, notch 60 Hz), protocolo e escala por mV inalterados. O overlay mantém
  os dois canais para a calibração do driver; depois só o canal 0 é usado.
- Bibliotecas: HAL `nrf_saadc.h` do NCS v3.3.0, símbolos conferidos no código.
- `orc-firmware` (BLE): sincronização pendente.
- Limitações: |A0 − A3| ≥ 300 mV satura (o log já mostrou ~600 mV com mau contato); a
  calibração de offset foi feita em single-ended (o passa-banda remove o resto).
- Aviso "Diferença nula" do painel: pico < 16 × ganho -> pico < ganho (PCM16), pois o ruído menor o dispararia.
- Não compilado, gravado nem testado em hardware.

## 2026-12-02: análise do ruído do sEMG nas gravações (Claude Opus 5.5)

**Objetivo.** Usuário relatou ruído. Só leitura: três `.mat` (15:24, 16:04, 17:41) e
`orc_diag.log`; nenhum código, parâmetro ou biblioteca alterado.
**Medido (Welch, 1024 pontos, `semg_raw` canal 1, PCM12).** 15:24: RMS 246,8, 18,9 % da
potência em 57-63 Hz e picos em 120/180 Hz, com fios cortando em 0. 16:04 (polarização,
30x): RMS 146,5. 17:41 (ganho de boot 63x, inferido): RMS 421,3. Nas duas últimas, 57-63 Hz
tem 1,0 % e o espectro é plano em 20-450 Hz. Referido à entrada: 4,9 e 6,7 códigos RMS
(cerca de 4,3 e 5,9 mV).
**Hipótese não confirmada.** Ruído do SAADC/polarização, não da rede. Teste pendente: A0 e A3
unidos por jumper, sem eletrodos. Se confirmar: SAADC diferencial com ganho e sobreamostragem.
**Não executado.** Build, flash, teste com o DK.

## 2026-12-02 — RTT com "SAADC preso" (análise, sem mudança de código)

- Pedido: explicar as linhas `SAADC preso` / `SAADC liberado apos 1 aborto(s)`.
- Achado: essas mensagens são do firmware anterior à leitura direta do SAADC. O fonte
  atual do `orc-test-mode` e o `zephyr.elf` de 17:00 não as contêm (contêm
  `SAADC sem resposta`). O log veio de um build antigo gravado na DK ou foi capturado antes.
- Causa da conversão presa no build antigo: não confirmada (hipótese: o driver Zephyr
  refaz modo e START a cada amostra e o SAMPLE se perde).
- Nada alterado em código ou parâmetros; nada compilado, gravado ou testado na DK.
- Pendente: gravar o build atual e conferir o RTT.
- Divergência vista: `docs/orc.md` (e `uart-test-mode.md`, `analog-microphone.md` e
  `context_prompt.md` do `orc-test-mode`) dão o RING do LINE IN como P14 pino 3. No
  esquemático (folha 8) o RING é o **pino 4**; o pino 3 é do fone (OUTN). Ainda não
  corrigido.

## 2026-12-02 — Entradas analógicas livres nos headers e no codec

- Pedido: quais headers com entrada analógica não têm nada ligado, de preferência indo ao codec.
- Fontes: esquemático PCA10121 1.0.0 (folhas 3, 4, 7, 8), `nrf5340_audio_dk_nrf5340_shared.dtsi`
  (NCS v3.3.0) e leitura do `orc-test-mode`.
- SAADC: nenhum pino analógico de header está livre na placa. Sem uso no firmware:
  A4/P0.25 (P2.5), A5/P0.26 (P2.6) e AREF/P0.28 (P4.8), todos com gate de LED RGB e 1 MΩ.
- Codec CS47L63: livre e em header só o IN2R (P14 pino 4, GND no pino 6; também J7 RING e
  TP69). IN1L (TP1/TP2) e IN1R (TP3/TP4) estão livres só em pontos de teste.
  `cs47l63_reg_conf.h` habilita apenas IN2L.
- Alterado só `docs/` (esta entrada e `docs/semg-front-end.md`). Nada compilado, gravado
  ou testado; protocolo e gateway sem mudança. Usar o IN2R exigiria firmware (pendente).

## 2026-12-02 — Mapa dos pinos A0, A1 e A3 no esquemático da DK

- Pedido: mapear para onde vão os pinos "A01 e A03" no esquemático PCA10121 1.0.0.
- Fonte: `PCA10121_Schematic_And_PCB.pdf` (esquemático de 16/02/2022), folhas 3, 7 e 8
  renderizadas com `PySide6.QtPdf` da `.venv` (PySide6 >=6.8,<7, faixa declarada).
- A0: P0.04/AIN0 (ball V2), P2 pino 1, botão SW3 PLAY/PAUSE para GND, TP12.
- A1: P0.05/AIN1 (ball Y2), P2 pino 2, botão SW5 BTN5 para GND.
- A3: P0.07/AIN3 (ball AD2), P2 pino 4, gate de Q3A (DMN26D0UDJ, LED vermelho de LD4 e
  LD5), **R30 de 1 MΩ para GND**, TP9.
- Inferência, não medida: com a polarização interna do `orc-test-mode`, R30 deve deixar
  A3 abaixo de A0 em repouso.
- Alterado só `docs/` (esta entrada e `docs/semg-front-end.md`). Nenhum código,
  parâmetro, firmware, protocolo ou gateway mudou; nada compilado, gravado ou testado.
- Pendente: medir A0 e A3 em repouso com multímetro.

## 2026-12-02 — sEMG: sugestão de front-end (usuário sem amplificador)

- Usuário informou não ter amplificador de instrumentação nem módulo sEMG.
- Criado `docs/semg-front-end.md`: circuito sugerido com INA333 em 1,8 V, ganho ~101, entradas
  acopladas em AC (~1,6 Hz) e polarizadas em 0,9 V. Corrige a menção anterior ao AD8226
  (alimentação mínima de 2,2 V). Nenhum código alterado; circuito não montado nem testado.

## 2026-12-02 — Rascunho mecânico do colar do ORC (FreeCAD)

- Solicitação do usuário: colar funcional (rascunho) com formato anatômico,
  "estetoscópio" na ponta e caixa na nuca; autorizado usar caixa estimada.
- Arquivos novos em `hardware/colar_orc/`: `colar_orc.py` (modelo paramétrico),
  `colar_orc.FCStd`, `Corpo.stl`, `TampaCaixa.stl`, `TampaMicrofone.stl`.
- Referência: ELSA-Brasil, circunferência do pescoço média de 39,5 cm (homens)
  e 34,0 cm (mulheres), adultos de 35 a 74 anos
  (<https://pmc.ncbi.nlm.nih.gov/articles/PMC8452203/>; valores lidos no resumo
  da busca).
- Parâmetros (mm, novos): aro elíptico interno 125 × 115 (perímetro ~377),
  seção 5 × 15; abertura entre 220° e 270°; campânula Ø32 × 13 com concha
  Ø26 × 5 e porta Ø2; alojamento do microfone 14 × 10 × 5; caixa com interior
  110 × 32 × 75 e paredes de 2; folga das tampas 0,3.
- Estimativas não medidas: elipse, tamanho da caixa (nRF5340 Audio DK
  PCA10121) e da plaquinha do microfone AMM-3738.
- Ambiente: FreeCAD 1.1.4, MCP `freecad-mcp` 0.1.33 (instalado nesta sessão em
  `~/.local/freecad-mcp-venv`, Python 3.14; configuração global do Claude).
- Impacto entre projetos: nenhum em firmware, gateway ou código Python do app.
- Verificações no FreeCAD: três peças válidas, um sólido cada; interferência
  zero do corpo com as tampas e com o volume do pescoço; pontos amostrados no
  caminho do fio estão vazios. Testes do app não executados (código inalterado).
- Pendências: medir placa, bateria e microfone; imprimir e provar; avaliar
  conforto, peso na nuca, flexão do aro, retenção das tampas (só encaixe),
  acesso a USB e botões.

## 2026-12-02 — Notch de 60 Hz com harmônicos no Dashboard

- Pedido: "Faça um filtro notch para este ruido", com captura do Dashboard (sEMG
  saturado em torno de ±2047, MDF 60 Hz, RMS 1034).
- Arquivos: `application/orc_semg_filter.py` (`remove_mains`),
  `presentation/orc_analysis_widgets.py` (`set_semg_display`),
  `presentation/orc_analysis_screen.py` (caixa Notch 60 Hz),
  `tests/test_orc_mains_dashboard.py`, `docs/orc.md`.
- Parâmetros novos (antes o Dashboard não filtrava): passa-alta 20 Hz ordem 4, notches
  de 2 Hz em k x 60 Hz abaixo de metade da taxa do sEMG, fase zero. SciPy 1.17.1.
- Só visualização; dados, cartões, ML e exportação inalterados. Firmware sem mudança
  (o notch do DK adicionado hoje cobre só 60 Hz e ainda não foi compilado).
- Limitação: não recupera amostras saturadas. Não testado com a gravação do usuário
  (buffer não salvo em disco) nem conferido visualmente.

## 2026-12-02 — sEMG: eletrodos ligados direto nos pinos (orientação)

- Informado pelo usuário: eletrodos ligados direto em A0 e A3, sem amplificador.
- Conclusão: sem polarização, a meia onda negativa é cortada em 0 V; além disso um
  código do SAADC vale cerca de 0,88 mV, da ordem do próprio sEMG. Os filtros e o ganho
  digitais não resolvem isso. É preciso um front-end analógico (amplificador de
  instrumentação com saída centrada em cerca de 0,9 V e limitada a 1,8 V).
- Segurança: com eletrodos no corpo, usar o computador na bateria, sem nada ligado à rede.
- Nenhum código alterado; circuito não montado nem verificado.

## 2026-12-02 — Filtros sEMG no DK e ajuste de ganho que parecia não mudar

- Pedido: "Ele ta saturando, tenho a impressão que não esta mudando o ganho conforme eu
  adicione e coloque tambem o notche e o band pass no próprio dk".
- Evidência (`orc_diag.log`, 13:55-14:00): `semg_wire_l=0..436`, `semg_wire_r=0..33`
  códigos, `semg_diff_peak=32767` e 154-191 amostras saturadas por janela de ~378, sem
  queda após os `apply_config` registrados. Os fios encostam em 0 V: a meia onda negativa
  é perdida na entrada do ADC, o que **nenhum filtro digital recupera**. Isso indica falta
  de polarização no circuito (não verificado no hardware).
- Achados na workstation: recusa de `apply_config` tinha a mensagem apagada pela releitura;
  editar o ganho sem clicar em Aplicar não era sinalizado; o painel de status mostrava
  `100×` fixo. Os três foram corrigidos. Se o ganho chegou ao DK nos testes do usuário
  **não pode ser confirmado** pelo log antigo (DIAG não traz o ganho); agora o log
  registra `DK confirmed sensor config: sEMG gain xN`.
- Arquivos: `domain/orc.py` (`OrcSemgDkFilter`), `adapters/orc_protocol.py`,
  `adapters/orc_uart.py` (comandos 0x0D/0x0E), `application/orc_controller.py`,
  `presentation/orc_semg_filter_panel.py` (`OrcSemgDkFilterPanel`),
  `orc_sensor_config_panel.py`, `orc_status_panel.py`, `orc_screen.py`,
  `tests/test_orc_semg_dk_filter.py`, `docs/orc.md`.
- Parâmetros novos no DK (antes não havia filtro): passa-banda 20-450 Hz e notch
  60 Hz Q=30, ligados no boot. Limiar de saturação do painel: fixo de 100× -> ganho
  confirmado.
- Outros projetos: `orc-test-mode` alterado em conjunto; `orc-firmware` (BLE) e gateway
  sem mudança (pendente).
- Não executado: build, flash, teste com o DK, conferência visual.

## 2026-12-02 — Notch de 60 Hz no gráfico do sEMG

- Pedido: "Faça um notch em 60 Hz".
- Arquivos: `application/orc_semg_filter.py` (`filter_samples`; `bandpass_samples`
  mantida), `presentation/orc_semg_filter_panel.py` (caixa Notch 60 Hz; a outra passa
  a se chamar Ativar passa-banda), `tests/test_orc_semg_filter.py`, `docs/orc.md`.
- Parâmetros novos: `NOTCH_HZ` = 60 Hz, `NOTCH_Q` = 30, `PRIME_REPEATS` = 10 (de 0,1 s).
  Antes não havia notch. Desligado por padrão. Banda e ordem do passa-banda inalteradas.
- Aplicado só na exibição; gravação `.mat`, firmware, protocolo e gateway sem mudança.
- SciPy 1.17.1, NumPy 2.4.6.
- Limitações: harmônicos passam; não corrige saturação; não testado com o DK.

## 2026-12-02 — sEMG saturando e instável (diagnóstico)

- Relato do usuário: "Ele ta saturando e fica instável". Pediu para não ver a tela.
- Análise de código (`orc-test-mode/src/modules/semg_adc.c`): `(código − 2048) × 16`,
  depois `(L − R) × 100` com limite int16. Em PCM12, 100 unidades por código; satura
  com |L − R| de cerca de 20 códigos (18 mV).
- **Não confirmado no hardware** se a saturação vem só do ganho ou também de fio nos
  limites do ADC.
- Arquivos: `adapters/orc_uart.py` (linha de log com `semg_wire_l`, `semg_wire_r` em
  códigos, `semg_diff_peak` em PCM16, `semg_diff_saturated`), `tests/test_orc_uart.py`,
  `docs/orc.md`. Intervalo do log (10 s), firmware, protocolo e ganho inalterados.
- Pendente: reiniciar a workstation, transmitir com o ganho atual e com ganho 1, e ler
  o log. Depois decidir sobre remoção de offset no firmware ou ajuste do circuito.

## 2026-12-02 — Verificação do passa-banda do sEMG

- Pedido: o filtro "não parece estar funcionando".
- Medido offscreen com seno sintético a 1500 Hz (entrada 353,6 rms): 20–450 Hz zera
  deslocamento e 0,5 Hz, deixa passar 60, 150 e 180 Hz sem atenuação e reduz 600 Hz
  para 12,8; 100–450 Hz reduz 60 Hz para 28,1.
- Defeito achado: `orc_diag.log` mostra a interface parada por 2,8 s às 13:36 durante
  o primeiro `import scipy.signal` dentro do filtro (3,15 s medidos nesta máquina).
- Arquivos: `application/orc_semg_filter.py` (`LibraryLoader`, `SCIPY_LOADER`),
  `presentation/orc_semg_filter_panel.py`, `tests/test_orc_semg_filter.py`, `docs/orc.md`.
- Comportamento (antes -> novo): importação na thread da interface -> em segundo plano,
  gráfico bruto com aviso até terminar. Banda padrão 20–450 Hz e ordem 4 inalteradas.
- Bibliotecas: SciPy 1.17.1, NumPy 2.4.6. Firmware e gateway sem mudança.
- **Não confirmado:** o motivo de o usuário não ver efeito. Hipótese: sinal dominado
  por 60 Hz. Falta uma gravação `.mat` do sEMG atual para analisar o espectro.
- Não executado: teste com o DK e conferência visual (janela estava minimizada).

## 2026-12-02 — sEMG travado: conversão do SAADC (mudança em `orc-test-mode`)

- Evidência (RTT do usuário, firmware com diagnóstico): `alarmes=1108 leituras=724
  concluidas=723` e, cerca de 5 s depois, `alarmes=8672` com as mesmas leituras. O TIMER0
  segue disparando; uma conversão do SAADC não termina e `adc_read` espera para sempre.
- **Causa de a conversão não terminar: não determinada.** A mudança contorna o travamento.
- Em `orc-test-mode/src/modules/semg_adc.c` a espera passou a ter limite de 2000 us, com
  aborto e registro no RTT. Workstation e protocolo sem mudança; `orc-firmware` pendente.
- Não compilado, gravado nem testado.

## 2026-12-02 — Passa-banda do sEMG e diagnóstico da captura que para

- Pedido: o sEMG passa dados só no início da primeira transmissão após ligar o DK
  e depois para; adicionar um passa-banda regulável na área sEMG.
- Evidência: `orc_diag.log` (build do `orc-test-mode` de 02/12 13:05, entradas 0 e 3
  no `zephyr.dts`) mostra o link sem perdas; a tela mostrava link, microfone e IMU
  ativos e sEMG "sem amostras com stream ativo" (visto por captura de tela autorizada).
- **Causa não determinada.** Hipótese por leitura: `adc_read` não retorna (o driver
  SAADC do NCS v3.3.0 espera com `K_FOREVER`), pois um novo Play rearmaria o TIMER0.
  Nenhuma correção do travamento foi aplicada; só diagnóstico.
- Arquivos: `application/orc_semg_filter.py` e `presentation/orc_semg_filter_panel.py`
  (novos); `presentation/orc_screen.py` (painel e filtro no gráfico);
  `presentation/orc_status_panel.py` (mensagem distingue timer não iniciado de
  captura parada); `adapters/orc_uart.py` (estado do sEMG no log);
  `tests/test_orc_semg_filter.py` (novo), `tests/test_orc_uart.py`; `docs/orc.md`.
  Em `orc-test-mode`: `src/modules/semg_adc.c`.
- Parâmetros (antes: não existiam): filtro desligado; corte inferior 20 Hz;
  superior 450 Hz; ordem 4 (faixa usual de sEMG de superfície; só visualização).
  Log de captura parada no firmware: intervalo mínimo 5000 ms.
- Bibliotecas: NumPy 2.4.6 e SciPy 1.17.1 verificadas na `.venv` (vêm via pyclarity;
  importadas só ao ativar o filtro). PySide6 >=6.8,<7 (faixa declarada).
- Impacto: protocolo, gravação, firmware BLE e gateway inalterados.

**Complemento (evidência do usuário).** RTT enviado pelo usuário (build anterior ao diagnóstico): START ECO aos 15,85 s; primeira
  janela de TX com `blocos 12610 B -> 4156 B`, ou seja 10000 B de microfone mais 2610 B =
  58 blocos sEMG de 45 B (cerca de 1,2 s, além do primeiro pacote); janelas seguintes com
  10000 B (sEMG ausente) e nenhuma linha periódica da thread `sEMG_SAADC`. A captura para
  no DK; microfone, IMU e UART seguem normais.

**Verificações em 02/12 (Windows):** testes novos falharam antes da implementação;
`compileall -q src tests` código 0; `unittest discover -s tests -v` offscreen, 320 testes
sem falhas; `git diff --check` código 0 na workstation e em `orc-test-mode`.
**Não executado:** build, flash, teste físico e conferência visual do painel novo.
**Pendente:** gravar o firmware de teste e obter a linha de captura parada.

## 2026-12-02 — Correção dos pinos do sEMG (AIN0/AIN3)

- Solicitação do usuário: corrigir os pinos do sEMG após a revisão do mesmo dia.
- Causa: o overlay usava a numeração antiga das entradas. No NCS v3.3.0
  `NRF_SAADC_AINn` vale n, e no nRF5340 AIN0 = P0.04 e AIN3 = P0.07
  (`boards/nordic/nrf5340dk/nrf5340_cpuapp_common.dtsi`; driver
  `adc_nrfx_saadc.c` e tabela de entradas do nrfx).
- Parâmetros (`app.overlay`, nó `&adc`, sem unidade):
  `channel@0 zephyr,input-positive`: `NRF_SAADC_AIN1` (P0.05) -> `NRF_SAADC_AIN0` (P0.04);
  `channel@1 zephyr,input-positive`: `NRF_SAADC_AIN5` (P0.26) -> `NRF_SAADC_AIN3` (P0.07).
  Ganho 1/6, referência 0,6 V, 12 bits e taxas inalterados.
- Arquivos aqui: `presentation/orc_screen.py` (dois rótulos de pino) e `docs/orc.md`.
- Impacto entre projetos: `app.overlay`, textos e documentação corrigidos em
  `orc-firmware` e `orc-test-mode`; gateway sem mudança. Protocolo inalterado.
  PySide6 >=6.8,<7 (faixa declarada); sem dependências novas.
- Verificações: ver o fim desta entrada.
- Não executado: build, flash e teste físico. Os `zephyr.dts` em `build/` são
  anteriores à mudança. Pendente na bancada: recompilar, conferir entradas 0 e 3
  no `zephyr.dts` e verificar no painel os fios L (`A0`) e R (`A3`).
- Observado e não alterado: o canal 2 do sEMG segue sempre zero (o firmware envia
  L−R no canal 1); P0.04 também é o Botão 3 (`sw2`, não usado pelo firmware).

**Resultados em 02/12 (Windows):** `compileall -q src tests` código 0;
`unittest discover -s tests -v` offscreen, 309 testes sem falhas;
`git diff --check` código 0 na workstation e em `orc-test-mode`. Em
`orc-firmware` ele aponta espaços no fim de linha em `resumo_agente.md`, que já
está com CRLF na worktree (o HEAD usa LF); o restante passa.

## 2026-12-02 — Revisão dos pinos do sEMG (sem mudança de código)

- Pedido: conferir se as portas do sEMG estão corretas.
- Achado: `app.overlay` de `orc-firmware` e `orc-test-mode` usa `NRF_SAADC_AIN1` e
  `NRF_SAADC_AIN5`. No nRF5340 (NCS v3.3.0: `nrf5340dk/nrf5340_cpuapp_common.dtsi`
  e tabela de entradas do nrfx) isso é **P0.05** (Botão 5 / Zero IMU, `A1`) e
  **P0.26** (`A5`, LED RGB1 azul), não P0.04/P0.07. Para `A0`/P0.04 e `A3`/P0.07 os
  valores seriam `NRF_SAADC_AIN0` e `NRF_SAADC_AIN3`. Os `zephyr.dts` gerados em
  05/11 (`orc-firmware`) e 01/12 (`orc-test-mode`) confirmam entradas 1 e 5.
- Observado também: P0.04 é o Botão 3 (`sw2`, não configurado por `orc_controls.c`);
  `semg_adc.c` envia só a diferença L−R no canal 1 e zero no canal 2.
- Textos incorretos enquanto o overlay não mudar: comentários e logs do firmware,
  `docs/orc.md`, `presentation/orc_screen.py`, `presentation/orc_status_panel.py`
  e `domain/orc.py`.
- Nenhum código, parâmetro ou biblioteca alterado; nada compilado, gravado ou
  testado. Pendente: decidir a correção e confirmar na bancada.

## 2026-12-02 — IMU não reconhecida (investigação, sem mudança de código)

- Pedido: após a correção da UART, a IMU deixou de ser reconhecida.
- Evidência: `orc_diag.log` de 02/12 mostra UART sem erros (`dk_rx_errors=0`,
  `corrupt=0`); o log não grava as flags da IMU. `zephyr.dts` de 01/12 22:08: uart0
  IRQ 8 prioridade 0; i2c1 IRQ 9 prioridade 1, 100 kHz (a mudança da uart0 não altera o i2c1).
  `.config`: `BMI270=y`, `TRIGGER_NONE=y`.
- Por leitura: o driver BMI270 (NCS v3.3.0) inicializa uma vez no boot; se falhar,
  `sensor_hub_init()` não tenta de novo até o próximo reset.
- Causa não determinada. Pendente: texto da linha "IMU BMI270" do painel de status,
  CHIP_ID no RTT e teste com religamento completo da alimentação.
- Nenhum código, parâmetro ou biblioteca alterado; nada compilado, gravado ou testado.

## 2026-12-01: DIAG v2 da UART e bytes enviados pelo PC

**Objetivo.** Instrumentar o link para descobrir onde se perdem os bytes PC → DK
(ver a investigação logo abaixo): overrun da UARTE no DK ou perda antes do nRF.

| Arquivo | Alteração |
|---|---|
| `adapters/orc_protocol.py` | `decode_orc_diag` aceita v1 (72 B) e v2 (96 B); `DIAG_V2_LINK`, `DIAG_V2_SIZE` |
| `domain/orc.py` | `OrcDiag` ganha `rx_overrun`, `rx_line_other`, `rx_crc_errors`, `rx_format_errors`, `rx_ring_overflow`, `rx_bytes` (`None` em v1); orçamento do link usa DIAG de 96 B |
| `adapters/orc_uart.py` | `tx_bytes` (bytes de pedidos escritos desde a conexão); linha `UART link` com `pc_tx_bytes` e, em v2, os contadores do DK |
| `scripts/orc_uart_probe.py` | Aceita DIAG v2 e mostra os contadores de RX do DK |
| `tests/test_orc_uart.py` | 5 testes novos (v1 sem divisão, v2, rejeições, linha do log, contagem de bytes) |
| `docs/orc.md` | Tabela dos campos e como interpretá-los |

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| DIAG aceito | só v1, 72 B | v1 72 B ou v2 96 B | firmware novo sem perder compatibilidade |
| DIAG no orçamento do link | 4 × (13 + 72) B/s | 4 × (13 + 96) B/s | +96 B/s; estimativa continua conservadora |

**Impacto entre projetos.** Firmware `C:\orc-test-mode` alterado na mesma data
(`uart_link.c/.h`, DIAG v2). Firmware BLE e gateway não afetados.

**Verificações.** `compileall`, testes offscreen e `git diff --check` (resultados
na entrega). Nada em hardware; o firmware não foi compilado.

## 2026-12-01: investigação da instabilidade do modo UART (sem mudança de código)

**Objetivo.** O usuário relatou que o modo teste UART trava e volta sozinho, e
que ao dar Play a workstation "trava"; no BLE isso não acontece. Pergunta: o
erro pode vir do DK?

**Evidência (`%LOCALAPPDATA%\ORC-workstation\orc_diag.log`, sessão 21:57–21:59).**

- DK → PC sem perda: `corrupt=0` em todas as linhas, `dk_tx_dropped=0`, e
  `frames_ok` acompanha `dk_tx_frames` com diferença constante (148–149 quadros
  enviados antes da conexão).
- PC → DK com perda: `dk_rx_errors` cresce junto com `responses_missed`
  (37 e 35 no fim). Parado, ~15–20 % dos quadros do host se perdem; durante o
  stream (21:57:31–41) o DK aceitou só 4 quadros do host em 10 s.
- O DK parou a telemetria ~8 s após o Play (21:57:33): a taxa cai para ~340 B/s
  (só DIAG) com `dk_tx_dropped=0`, ou seja, o DK deixou de produzir pacotes, não
  de enviá-los. Compatível com o watchdog do firmware
  (`CONFIG_ORC_UART_LINK_WATCHDOG_MS` = 3000 ms sem quadro válido do host → STOP).
  A workstation não reage a esse STOP: parece travada.

**Conclusão.** O defeito está no sentido PC → DK (recepção do DK ou VCOM do
J-Link antes dele), não na workstation nem no envio do DK. No BLE não ocorre
porque a camada de enlace retransmite e não existe esse watchdog.

**Hipóteses ainda não separadas.** (a) Overrun da UARTE: no modo por interrupção
o driver do NCS 3.3.0 recebe 1 byte por DMA e rearma o RX na ISR; a ISR do I2S
(mesma prioridade 1) roda o FIR de 385 taps e o ECO de 321 taps a cada 1,33 ms.
(b) Perda no MCU de interface J-Link/USB. A razão ~1 erro por quadro perdido
sugere (b) ou um firmware gravado anterior à revisão de 27/11 (que passou a
contar erros de linha); o build em `C:\orc-test-mode\build` é de 07/11.

**Arquivos alterados.** Só este registro. Nenhum código, parâmetro ou
biblioteca alterado. Verificações: leitura do log, do código e do DTS/.config
compilados. Nada executado em hardware, nenhum teste rodado.

**Pendências.** Confirmar no log RTT a mensagem `sem quadros do host
(watchdog); STOP`; confirmar qual build está gravado; separar no DIAG erros de
linha (overrun) de erros de CRC; decidir a correção (watchdog, PING mais
frequente, re-START ao ver DIAG parado, RX assíncrono da UARTE). Registro
espelhado em `C:\orc-test-mode\docs\ai-log.md`.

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

## 2026-12-02: ganho padrão do sEMG em 36 dB e análise do RTT

**Objetivo.** Pedido do usuário: notch de 60 Hz no DK (P0.04/P0.07), ganho de
36 dB, ajustáveis pela workstation. O notch e o ajuste pelo painel já existiam
(entradas anteriores desta data); mudou o ganho padrão.

**Arquivos.** `domain/orc.py`, `presentation/orc_status_panel.py`,
`presentation/orc_screen.py`, `tests/test_orc_semg_dk_filter.py`, `docs/orc.md`.
No firmware `C:/orc-test-mode`: `semg_adc.c/.h`, `sensor_hub.c`,
`orc_profile.h`, `docs/uart-test-mode.md`.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Ganho digital de (L − R), padrão no DK e na workstation | 100× (+40,0 dB) | 63× (+36,0 dB) | Pedido do usuário |

Faixa (1 a 1000×), protocolo e bibliotecas: sem mudança. Em PCM12, a saturação
passa de cerca de 20 para cerca de 32 códigos de diferença (18 para 29 mV).

**Erro cometido e corrigido.** A primeira edição de `orc_screen.py` usou
`OrcSensorConfig` sem importar (`NameError` sempre que o DK ainda não confirmou a
configuração). A primeira suíte mostrou 3 falhas e 21 erros em 346 testes. Quem
abriu o app entre essa edição e a correção precisa reiniciá-lo.

**Verificações (Windows).** `unittest discover` offscreen: 346 testes OK.
`compileall`: 0. `git diff --check`: 0 (não cobre arquivos não rastreados).

**RTT enviado pelo usuário (DK gravado por ele).** Confirma filtros no DK ligados
(20–450 Hz e notch) e ganho aplicado pela workstation (63× e depois 40×, que é
+32 dB). Há conversões do SAADC presas, recuperadas por aborto: nas janelas de
5 s mostradas, 14 e 4 falhas contra 239 e 248 blocos entregues. Cada falha
descarta um bloco de 20 ms. Causa não confirmada e não corrigida; ver o
`docs/ai-log.md` do `orc-test-mode`.

**Limitações.** O agente não compilou nem gravou firmware. A qualidade do sEMG com
o notch não foi avaliada. `C:/orc-firmware` (BLE) continua com 100× fixo e sem
filtros no DK.

## 2026-12-02: polarização interna do sEMG (firmware de teste)

**Objetivo.** sEMG direto no DK por A0/A3. **Alteração** em `C:/orc-test-mode`:
resistor interno VDD/2 e aquisição 10 → 20 µs; eletrodo de referência deixa de ir
ao GND. Parâmetros e motivos no `docs/ai-log.md` daquele projeto. Na workstation só
mudaram este registro e `docs/semg-front-end.md`. Sem mudança de código,
protocolo ou bibliotecas. `C:/orc-firmware` pendente. Verificado apenas com
`git diff --check`; sem build, flash ou teste de hardware.

## 2026-12-02: leitura direta do SAADC (firmware de teste)

**Objetivo.** Eliminar as conversões presas e os picos falsos do sEMG. Alteração só em
`C:/orc-test-mode/src/modules/semg_adc.c`; parâmetros, evidências e limites no
`docs/ai-log.md` daquele projeto. Nesta workstation só mudaram este registro e
`docs/orc.md`. Sem mudança de código, protocolo ou bibliotecas. Verificado apenas com
`git diff --check`; sem build, flash ou teste de hardware.

## 2026-12-02: análise espectral de uma gravação de sEMG

**Objetivo.** Calcular o espectro do ruído em
`sessao_orc_2000Hz_20261202_160451_857197.mat` (arquivo do usuário, fora do
repositório) e avaliar qual filtro o removeria. Só análise; nenhum código,
parâmetro, protocolo ou firmware mudou. Bibliotecas usadas: NumPy 2.4.6 e SciPy 1.17.1.

**Dados.** sEMG 1 a 1500 Hz, PCM12, 4,38 s; 30 amostras ausentes (um bloco de
20 ms em ~4,04 s). Canal 2 e microfone zerados. O arquivo não registra o ganho.

**Método.** Welch (1024 pontos, 50 % de sobreposição) em `semg_raw`; filtros
Butterworth de ordem 4 em fase zero e notches Q=30 no maior trecho contínuo
(4,04 s), descartando os primeiros 0,5 s.

**Resultado.** RMS 146,6 contagens, pico 585, curtose 3,07, estacionário
(135 a 154 RMS em janelas de 0,5 s). Espectro contínuo de 20 a 450 Hz, sem pico
tonal acima de 5x a mediana local; o formato e a autocorrelação são compatíveis
com ruído branco passado pelo passa-banda 20-450 Hz e notch de 60 Hz (inferido,
não registrado no arquivo). RMS residual com filtro adicional: 20-250 Hz 105,4;
20-150 Hz 79,6; 50-150 Hz 70,2; notches 60-480 Hz 125,8. Nenhum filtro linear
zera o ruído sem remover a banda do sEMG.

**Limitações e pendências.** Condição da gravação (repouso, eletrodos, ganho) não
informada; sem trecho de contração, a relação sinal-ruído não foi medida. Teste
sugerido: gravar com A0 e A3 em curto, com ganho anotado.

## 2026-12-02: gate RMS do sEMG (gráfico e DK)

**Objetivo.** A pedido do usuário, implementar o gate proposto na análise espectral, no
gráfico e no firmware de teste.

**Alterado.** `application/orc_semg_filter.py` (`rms_gate`), `domain/orc.py`
(`OrcSemgDkGate`), `adapters/orc_protocol.py` e `orc_uart.py` (comandos 0x0F/0x10),
`application/orc_controller.py` (leitura na conexão, `read_semg_gate`,
`apply_semg_gate`), `presentation/orc_semg_filter_panel.py` e `orc_screen.py`;
novo `tests/test_orc_semg_gate.py`. No `orc-test-mode`: `semg_filter.c/.h`,
`semg_adc.c/.h`, `uart_link.c/.h` e docs.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Gate no gráfico | não havia | desligado, 220 contagens exibidas | pouco acima do RMS de 100 ms da gravação (máx. 180 em PCM12) |
| Gate no DK | não havia | desligado, 3520 PCM16 RMS | equivale a 220 em PCM12 |
| Janela / retenção | não havia | 100 ms / 100 ms | mesma janela da análise; evitar abre-fecha |

**Impactos.** Protocolo UART ganhou dois comandos, compatível com firmware antigo
(aparece como indisponível). `C:/orc-firmware` (BLE) e `C:/Orc-gateway` não mudaram.
Sem bibliotecas novas (NumPy 2.4.6 e SciPy 1.17.1 já presentes).

**Limitações.** O limiar vem de uma única gravação de 4,38 s, de condição e ganho não
informados, e depende do ganho. Firmware não compilado, gravado nem testado.

## 2026-12-02: LINE IN como segundo sEMG (firmware de teste)

**Objetivo.** A pedido do usuário, usar o LINE IN no lugar do microfone com o mesmo
esquema de A0/A3. Detalhes e parâmetros no `docs/ai-log.md` do `orc-test-mode` e em
`docs/orc.md`. Na workstation mudaram só os textos de dois painéis e a documentação;
o protocolo e as bibliotecas não mudaram. Os nomes na tela e no `.mat` continuam
"microfone". `C:/orc-firmware` não mudou. Firmware não compilado nem testado.

## 2026-12-02: conferência do travamento do SAADC

Só análise do `orc_diag.log`; sem mudança de código. Números e limites no `docs/ai-log.md` do `orc-test-mode`.

## 2026-12-03: sEMG no LINE IN e microfone PDM no nRF5340

**Objetivo.** A pedido do usuário: microfone PDM externo, um único sEMG no jack LINE IN
(esquerdo − direito), PGA de +25 dB, ajustes na interface e IMU igual. PDM2 (P15) e LINE IN
dividem o IN2 do codec; o microfone passou para o PDM0 do nRF5340 (D9/D10).

**Alterado (`orc-test-mode`).** Novo `semg_line.c`; `board_audio.c/.h`, `cs47l63_reg_conf.h`,
`sensor_hub.c`, `orc_profile.c/.h`, `semg_filter.c/.h`, `semg_adc.h`, `orc_controls.c`,
`board_audio_bandpass_presets.h`, `Kconfig.uart_link`, `CMakeLists.txt`, `prj.conf`,
`app.overlay` (comentário). `CONFIG_ORC_LINE_IN_SEMG` tem novo significado;
`CONFIG_ORC_PDM_MIC` (P15) foi removida. O `semg_adc.c` fica fora do build com a opção em `y`.
**Workstation.** `domain/orc.py` (`line_pga_db`, `line_full_scale_mv`), `orc_protocol.py`,
painéis de sensores, status e filtro, dicionário de hardware, dois arquivos de teste e docs.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Entrada do sEMG | SAADC A0 − A3 | LINE IN, TIP − RING | pedido |
| PGA | +20 dB (microfone) | +25 dB (sEMG) | pedido |
| Ganho digital do sEMG | 32× | 1× | o PGA já amplifica; cerca de 823 PCM16/mV contra 582 |
| Microfone | P15, 2,048 MHz | PDM0, 1,536 MHz | conflito do IN2 |
| Ganho digital do microfone | até +31 dB | até +20 dB | limite do PDM0 |
| Espera pelo bloco sEMG | 4 ms | 10 ms | bloco termina depois do microfone |

**Protocolo.** Mesmo formato: o byte do PGA na CONFIG e no DIAG agora é o do LINE IN (sEMG);
`wire_*` e `semg_adc_errors` ficam em 0. Firmware anterior com ganho de microfone acima de
+20 dB é recusado pela workstation. `C:/orc-firmware` (BLE) e `C:/Orc-gateway` não mudaram.

**Bibliotecas.** NCS v3.3.0 local; passa a usar `nrfx_pdm` (`CONFIG_NRFX_PDM`). Nenhuma nova
na workstation.

**Verificações.** Workstation: `compileall` e 359 testes offscreen, OK. Firmware: revisão
estática e `git diff --check`; simulação em Python do reamostrador (erro até 0,5 % em 450 Hz)
e do FIR a 24 kHz (rejeição de 90 dB acima de 2,5 kHz). **Não** compilado, gravado nem
testado em hardware.

**Pendências.** Compilar, gravar, conferir RTT, borda do PDM, carga das ISRs e pilha de
`sEMG_LINE`. Limitações elétricas em `docs/pdm-microphone.md` do `orc-test-mode`.

## 2026-12-03: pinos do microfone PDM para P1.09/P1.14

**Objetivo.** P1.12 e P1.13 estão inacessíveis na bancada do usuário.

| Sinal | Antes | Depois |
|---|---|---|
| PDM CLK (1,536 MHz, 1,8 V) | P1.13 (P4 pino 2) | P1.09 (P3 pino 1) |
| PDM DATA | P1.12 (P4 pino 3) | P1.14 (P3 pino 6) |

**Alterado.** `orc-test-mode`: `board_audio.c`, `app.overlay` (P1.09 fora do `gpio_fwd`), `prj.conf` e
`Kconfig.uart_link` (textos), `context_prompt.md` e docs. Workstation: textos dos painéis de status,
sensores e dicionário de hardware, e `docs/orc.md`. Protocolo, ganhos e filtros iguais. `orc-firmware`
(BLE) e `Orc-gateway` não mudaram. Sem bibliotecas novas (NCS v3.3.0).

**Verificações.** Esquemático PCA10121 1.0.0, folha 3 (P1.14 só no D5; P1.09 no D0 e na UART2 do MCU de
interface), `git diff --check` e testes offscreen da workstation. Firmware **não** compilado, gravado nem
testado em hardware.

**Pendências e limitações.** Conferir no `zephyr.dts` o `gpio_fwd` após o build; INT1 do BMI270 deve
ficar desconectado; efeito do clock na VCOM1 não verificado.

## 2026-12-03: dado do microfone PDM de P1.14 para P1.01 (Claude Sonnet 5.5)

**Objetivo.** O usuário ligou o dado no P1.14 e não houve sinal; no P4 só consegue usar os pinos
do IMU (P1.02/P1.03). Pino escolhido pelo usuário: P1.01.

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| `PDM_DIN_PIN` (entrada, 1,8 V) | P1.14 (D5, P3 pino 6) | P1.01 (D4, P3 pino 5) | pedido |
| `PDM_CLK_PIN` (1,536 MHz) | P1.09 (P3 pino 1) | igual | |

**Alterado.** `orc-test-mode`: `board_audio.c` (pino, comentário, log), `Kconfig.uart_link`,
`prj.conf` e `app.overlay` (textos), `docs/pdm-microphone.md`, `docs/contexto-tecnico.md`,
`docs/uart-test-mode.md`, `docs/analog-microphone.md`, `context_prompt.md`. `ORC-workstation`:
textos de `orc_screen.py`, `orc_sensor_config_panel.py`, `orc_status_panel.py` e `docs/orc.md`.
Protocolo, ganhos, filtros e taxas iguais. `orc-firmware` (BLE) e `Orc-gateway` não mudaram.
NCS v3.3.0 e driver `nrfx_pdm`, sem biblioteca nova.

**Evidências.** PCA10121 1.0.0, folha 3 (P1.01 = D4 e LED3) e folha 7 (LED3 só no gate do Q7A,
DMN26D0UDJ, com R38 1 MΩ para GND). A `build/` do `orc-test-mode` em disco (`.config` de
2026-12-03 09:13) tem `CONFIG_ORC_LINE_IN_SEMG` e `CONFIG_NRFX_PDM` desligados: um firmware
gravado dessa pasta não gera clock PDM. Não se sabe qual imagem está na DK.

**Verificações.** `git diff --check` nos dois repositórios; workstation: `compileall` e testes
offscreen, 357 de 359 passaram; 2 falhas por tempo esgotado em `test_orc_audio_process.py`
(repetindo só esse arquivo: 1 falha em 21). Firmware **não** compilado, gravado nem testado.

**Limitações e pendências.** A causa da falta de sinal no P1.14 não foi confirmada. Compilar do
zero (pristine), gravar e conferir no RTT `CLK P1.09 ... DATA P1.01`; efeito do LED3 no dado e
do clock na VCOM1 não verificados.

## 2026-12-03: análise do ruído em repouso e cópia sem rede (Claude Sonnet 5.5)

**Objetivo.** Analisar o espectro de `sessao_orc_2000Hz_20261203_143112_869098.mat` (5,74 s, repouso)
e retirar o ruído.

**Resultado.** `semg_raw` canal 1 (1500 Hz): 215,3 contagens RMS, dominado por harmônicos da rede:
180 Hz 201, 300 Hz 67, 420 Hz 34, 120 Hz 13, 60 Hz 6 contagens RMS (fundamental ajustada
59,974 Hz). `mic_pcm8` é zero em 99,9 % das amostras (valores −1, 0 e 1). Canal 2 do sEMG é zero.

**Feito.** Criada, fora do repositório, a cópia `..._sem_rede.mat` na mesma pasta; original intacto.
Mudam só `semg_ch1`, `semg_raw` e `data_aligned`. Processo: `remove_mains` (passa-altas de 20 Hz,
ordem 4, e notches de 2 Hz de largura a cada 60 Hz até 750 Hz, fase zero), com 2 s de extensão de
harmônicos ajustados por mínimos quadrados em cada ponta (só no script temporário, não na
aplicação). SciPy da `.venv`, sem biblioteca nova. Nenhum código, firmware ou protocolo alterado.

**Verificações.** Sem 0,5 s em cada ponta: `semg_raw` 215,3 → 5,2 contagens RMS (−32,3 dB);
`semg_ch1` (reamostrado a 2000 Hz) 203,8 → 10,0 (−26,2 dB). A cópia abre com `load_mat_dataset`.
Testes automatizados não executados (sem mudança de código).

**Limitações e pendências.** Os notches também retiram sEMG em ±1 Hz de cada harmônico; o ganho do
sEMG na captura não foi convertido para mV. A origem física da captação não foi medida. Filtro
em tempo real na DK dos harmônicos de 120 a 540 Hz: não implementado. Microfone: confirmar com
som alto.

## 2026-12-03: notches de 60 a 540 Hz no sEMG da DK (Claude Sonnet 5.5)

**Objetivo.** Retirar na DK o ruído de rede medido em repouso (180, 300 e 420 Hz dominantes).

| Parâmetro | Antes | Depois | Motivo |
|---|---|---|---|
| Notches do sEMG | 1 (60 Hz) | 9 (60, 120 … 540 Hz) | pedido |
| Largura a −3 dB | 6 Hz (`SEMG_FILTER_NOTCH_Q` 10) | 6 Hz em todos (`SEMG_FILTER_NOTCH_WIDTH_HZ`) | rede entre ~59,7 e 60 Hz |
| `SEMG_FILTER_MAX_STAGES` | 5 | 13 | 4 do passa-banda + 9 |
| `SEMG_ADC_STACK_SIZE` (modo SAADC) | 2048 B | 2560 B | estrutura do filtro fica na pilha |

**Alterado.** `orc-test-mode`: `semg_filter.c/.h`, `semg_line.c` e `semg_adc.c` (log, pilha),
`docs/uart-test-mode.md`, `context_prompt.md`. `ORC-workstation`: textos de
`orc_semg_filter_panel.py` e `docs/orc.md`. Mesma flag e payload de `SEMG_FILTER` (protocolo igual);
a flag agora liga os nove notches, ligada no boot. Notches em 0,49 da taxa ou acima são omitidos.
NCS v3.3.0, `CONFIG_FPU=y`, sem biblioteca nova. `orc-firmware` (BLE): sincronização pendente.
`Orc-gateway` não mudou.

**Verificações.** Simulação em Python (float32) sobre `semg_raw` da sessão de repouso de
2026-12-03 (1500 Hz, sem os primeiros 0,5 s): 215,2 → 9,3 contagens RMS, p99 25. Larguras de 2 e
3 Hz deixavam 23,9 e 16,6. Com 6 Hz, ruído branco perde 12 % da potência entre 20 e 450 Hz.
Rede a 59,7 Hz seria atenuada só 10, 5 e 2 dB em 180, 300 e 420 Hz.
Workstation: `compileall` e testes offscreen `test_orc_semg*` (44), `test_orc_mains*` (4) e
`test_orc_uart.py` (35), OK; suíte completa não repetida. `git diff --check` nos dois repositórios.
Firmware **não** compilado, gravado nem testado.

**Limitações e pendências.** Compilar, gravar e validar na placa; carga da thread `sEMG_LINE` não
medida; o limiar do gate precisa ser reajustado. Os notches alteram o sinal transmitido e gravado.
