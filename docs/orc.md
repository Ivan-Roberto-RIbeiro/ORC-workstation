# ORC Tiresias — Bluetooth ECO e USB Precision

A conexão usa a página **Devices** já existente na workstation. Escolha o
receptor enquanto desconectado: **Tiresias · Bluetooth**, **ORC · Bluetooth
(ECO)** ou **ORC · USB gateway (Precision)**. Faça a busca, selecione a linha
do aparelho/porta e clique **Connect**. **Disconnect** também fica em Devices.
Trocas de receptor são bloqueadas durante operações ou com conexão ativa.

A seção **ORC** do menu lateral contém:

- **Configuração**: informações do perfil e sensores, indicadores de gate/zero
  da IMU, saída e ganho do Listen, janela e escalas dos gráficos. Os botões
  físicos 4/5 continuam responsáveis pela calibração no DK.
- **Gráficos**: microfone, dois sEMGs e pitch/roll/yaw sobrepostos, **Play/Stop**,
  **Listen**, **Gravar WAV**, **Salvar WAV** e as caixinhas **Mostrar:
  Microfone / sEMG / IMU**, que escolhem os gráficos exibidos (todas marcadas ao
  abrir o app; não afetam aquisição nem gravação), **⌖ Zerar IMU** (ver
  [Zerar IMU](#zerar-imu-referência-na-workstation)). Trocar de página não
  interrompe aquisição, áudio ou gravação.

O bitrate (linha **Comunicação**) é a soma dos tamanhos dos pacotes ORC válidos
aceitos no último segundo, multiplicada por oito (exibida em kbit/s). Mede payload antes de
descomprimir, incluindo o cabeçalho ORC; não inclui enquadramento USB/BLE nem
retransmissões. Pacotes duplicados, antigos ou inválidos não entram nessa taxa.
O valor começa em zero e preenche a janela de um segundo; parado exibe zero.

Perfis por receptor:

| Recepção | Mic | sEMG por canal | IMU | Telemetria |
|---|---|---|---|---|
| Bluetooth direto do notebook | 2 kHz / PCM8 | 1,5 kHz / PCM12 | 50 Hz | ECO v4, 50 pacotes/s |
| Gateway nRF5340 DK por USB | 4 kHz / PCM8 | 2,5 kHz / PCM16 | 50 Hz | Precision v5, 100 pacotes/s |

Em Devices, escolha **ORC · USB gateway (Precision)**, clique **Listar portas USB**,
escolha a COM do **ORC Precision Gateway** e clique **Connect**. Depois abra
**ORC → Gráficos** e pressione **Play**. Use o conector nRF USB/J3 do gateway;
a COM do J-Link é outra interface. A lista não abre portas e não faz scan BLE.
Todas as portas seriais enumeradas pelo Qt são exibidas, incluindo J-Link,
sem filtro por descrição ou fabricante. São candidatas e aparecem como
**A confirmar**, sem UUIDs BLE
inventados. Só uma conexão concluída mostra **Gateway confirmado**.
Connect confirma a identidade do gateway e aguarda a conexão BLE com o Audio DK,
descoberta GATT, CCC, MTU e seleção Precision. O Audio DK precisa estar disponível
e gravado com `SB_CONFIG_ORC_MULTIMODE=y`. A conexão pode demorar até 90 s no caso
de timeouts; a GUI permanece responsiva. Uma queda exige Connect/Start novamente.

O gateway recebe BLE e entrega USB CDC, sem usar o Bluetooth integrado do PC.
Seu projeto e instruções de build/flash estão em `C:/Orc-gateway/README.md`.
O primeiro transmissor que anunciar o serviço ORC é escolhido pelo gateway;
use um ORC ligado por vez nesta versão.

A organização foi mantida: domain/orc define os dados; adapters/orc_protocol
decodifica v4/v5 e LZ4; adapters/orc_usb implementa o transporte CDC com
QtSerialPort em QThread; application/orc_controller coordena o ciclo de vida
no worker asyncio; orc_capture guarda amostras e gravações; presentation contém
widgets, gráficos e reprodução. Não há novas bibliotecas além de PySide6,
Bleak e LZ4 já utilizadas. O coordenador application/device_connections reúne o fluxo de conexão na tela
Devices; cada protocolo mantém seu worker e seus handles nativos, sem compartilhar
clientes BLE entre threads. Os controles DSP só são habilitados numa sessão DSP.

LZ4 continua independente para mic (bit4) e sEMG (bit5), com fallback raw quando
não reduz tamanho. O gateway não muda esses blocos. ECO usa 40 amostras mic e
30 pares sEMG em 20 ms, até 162 bytes. Precision usa 40 amostras mic e 25 pares
sEMG em 10 ms, até 172 bytes; versão 5 e bit6 ligado. O decoder valida versão,
flags e tamanhos antes de descomprimir. v3 continua sendo recusado.

O enquadramento USB tem magic, tipo, ID, tamanho e CRC32. Escritas parciais e
pacotes concatenados são tratados. Comandos têm resposta correlacionada e
prazo; a interface só mostra START aceito depois do retorno ATT do transmissor.
Filas de recepção são limitadas. Corrupção CRC incrementa Invalid durante
streaming; Lost é calculado pela sequência ORC, incluindo descartes do gateway.

Desde 2026-12-03 o modo teste UART lê o sEMG no LINE IN e um microfone PDM em P1.09/P1.01. No arranjo
anterior (BLE e opção em `n`): microfone, dois canais sEMG (`P0.04`/`AIN0`/`A0` e `P0.07`/`AIN3`/`A3`, SAADC 12 bits com
`ADC_GAIN_1_6` = escala interna `0–3,6 V` e limite elétrico nos pinos da Audio DK `VDD = 1,8 V` de `0..2,1 V`, `CONFIG_ORC_SEMG_SIMULATION=n` por padrão) e BMI270 são reais;
a simulação de sEMG só entra se reabilitada explicitamente no firmware do Audio DK. Pitch, roll e yaw são graus inteiros com sinal obtidos por fusão
Mahony de 6 eixos no firmware (pitch/roll estabilizados pela gravidade; yaw
relativo integrado pelo giroscópio sem magnetômetro, zerável por B5; pacotes
legados de 2 eixos continuam suportados com Yaw ausente). O filtro do mic é 200–940 Hz em ECO e passa-baixa 1,5 kHz
em Precision. Trocar a recepção requer Disconnect, evitando mudar a taxa em
uma gravação em andamento.

Gráficos limitados a 5 s; as filas de playback são limitadas por etapa:
200 ms na captura, 200 ms pendentes no supervisor e no máximo um bloco de
200 ms aguardando confirmação do processo de áudio. Nesse processo, há até
200 ms de PCM convertido, além do buffer solicitado de 100 ms do dispositivo
(o backend pode ajustar esse valor). Esses são limites, não latência fixa.
WAV de microfone:
mono, PCM8 sem sinal, 2000 Hz em ECO ou 4000 Hz em Precision. Falha de gravação preserva os dados temporários.
O nome inclui a taxa (`gravacao_mic_2000Hz_8bit_` ou `gravacao_mic_4000Hz_8bit_`).
Uma gravação retida conserva a taxa original mesmo após trocar o receptor. Gaps são NaN no gráfico
e silêncio no WAV, limitados a 5 s por salto grande.

Pitch/roll/yaw têm leituras dedicadas e **um único gráfico sobreposto**, em graus:
pitch azul, roll vermelho e yaw verde, com legenda e escala compartilhada de -180° a +180°.
O controle Window ajusta os quatro gráficos. A área de gráficos tem rolagem
em telas menores. O histórico da IMU contém até 250/500 pontos por curva, na linha
de tempo ECO/Precision. A aquisição física permanece em 50 Hz; pontos válidos consecutivos
da IMU são conectados por **linhas retas (interpolação linear)** tanto no gráfico (eliminando
degraus nos pacotes intermediários de Precision e preenchendo intervalos entre amostras válidas)
quanto ao salvar em **`.mat` (`Salvar (.mat / WAV)…`)**, onde `pitch_deg`, `roll_deg`, `yaw_deg`
e `semg_ch1`/`semg_ch2` são interpolados linearmente na mesma grade temporal `t_s` do microfone
(`data_aligned` `[N × 7]`, além dos vetores nativos por bloco). Sem leitura inicial ou enquanto
o sensor estiver ausente no fim do stream, permanecem `NaN` (nunca inventando linha zero).
Desde 01/12/2026 essas variáveis são montadas por `build_mat_payload` (`application/orc_capture.py`)
com NumPy, em vez de um laço Python por amostra; o conteúdo do arquivo é idêntico (teste
`tests/test_orc_mat_builder.py` compara com o algoritmo anterior, guardado em
`tests/helpers/orc_mat_reference.py`). Medido nesta máquina com uma tomada sintética de
20 min em Precision v5 (4 kHz): 28 s em vez de 75 s, e a maior pausa de outra thread caiu de
796 ms para 86 ms. Dos 28 s, cerca de 22 s são a compressão zlib do próprio `savemat`, que
não foi alterada. Uma tomada v6 cujos blocos não batem com o layout é recusada ao salvar em `.mat`
(continua possível salvar o WAV).
Uma nova sessão limpa as curvas; STOP mantém o histórico identificado como
último recebido. O atraso de grupo do filtro do microfone (`mic_group_delay_ms = 44`) é
registrado nos metadados do `.mat`.

Valores inválidos, mais antigos que 100 ms
ou pertencentes a uma transmissão pausada não aparecem como leitura atual.
Sem sensor, a tela solicita conferir RTT/ligação, sem inventar valores.
Ligação declarada no DK: SDA=P1.02, SCL=P1.03, INT1=P1.14, endereço I2C 0x68.

### Zerar IMU (referência na workstation)

O botão **⌖ Zerar IMU**, na página Gráficos ao lado de **↻ Reset DK**, toma a
orientação atual como referência: Pitch, Roll e Yaw passam a 0° nas leituras, no
gráfico, no Dashboard ML ao vivo e nas gravações. Vale para os três modos de
recepção e não envia comando ao DK (não depende de firmware novo).

- Exige leitura válida recebida no último 1 s e gravação parada; assim cada
  gravação tem uma única referência. Outro clique redefine a referência.
- A referência atravessa Stop/Play e é apagada em uma nova conexão, porque um DK
  reiniciado recomeça a orientação. Ao zerar, as curvas da IMU recomeçam.
- A correção é uma composição de rotações (`domain/orientation.py`), não uma
  subtração eixo a eixo. Com a placa em pé, subtrair ângulos mistura os eixos,
  pois Pitch fica perto de ±90°, onde Roll e Yaw se confundem.
- **Yaw** é o giro em torno da vertical. **Roll** é a inclinação em torno da
  frente da referência e **Pitch** em torno do eixo horizontal perpendicular. A
  frente é a normal da placa quando ela está em pé (normal a menos de 45° da
  horizontal) e o eixo X quando está deitada. Com a placa em pé na lateral do
  pescoço, Pitch e Roll trocam de lugar; com a normal voltada para trás, os
  sinais dos dois invertem. Essa correspondência ainda não foi conferida em
  hardware.
- A resolução continua de 1° e o erro de arredondamento pode chegar a cerca de
  2°. O yaw segue sem magnetômetro e deriva lentamente.
- O `.mat` grava os ângulos já referenciados e `imu_reference_deg` `[1 × 3]` com
  os ângulos do DK que valem zero (`[1 × 0]` sem referência).
- O painel de diagnóstico UART (DIAG) e o indicador **Zero IMU** continuam
  mostrando o estado do próprio DK. Se o botão 5 for pressionado depois de zerar
  no app, clique em **Zerar IMU** novamente.

No gráfico ao vivo, na interpolação do `.mat` e na velocidade angular da análise,
-180° e +180° são a mesma direção: a passagem segue o arco curto e o gráfico ao
vivo não liga os dois extremos com um traço. A linha do tempo do Dashboard e as
médias e amplitudes de ângulos por janela ainda tratam os valores como lineares.

## Escuta ao vivo

Depois de Play, use Listen na página Gráficos. Durante a abertura, o botão mostra
**Cancel audio**; somente após confirmação da saída passa a **Mute**.
O programa tenta primeiro o formato nativo
da saída Qt, incluindo Float estéreo a 48 kHz, e depois formatos alternativos.
O PCM8 recebido a 2 ou 4 kHz é convertido apenas para reprodução; 44,1 kHz também
é aceito, com fase acumulada entre blocos para não alterar a duração. A
conversão usa retenção de amostra, sem acrescentar resolução ao sinal original.
Um temporizador de 10 ms alimenta o áudio independentemente dos gráficos.
As chamadas Qt Multimedia de enumeração, abertura, escrita e descarte da saída
executam em um processo auxiliar. `orc_audio.py` supervisiona esse processo
com QProcess assíncrono; `orc_audio_worker.py` recebe comandos e
`orc_audio_backend.py` possui o QAudioSink. Não há espera pelo driver na GUI.
O auxiliar usa o mesmo Python/Qt do workstation, sem novas dependências.
O prazo de abertura/enumeração é 5 s. Durante a reprodução, ausência de resposta
ou de confirmação de um bloco por 2 s encerra somente o auxiliar. Um erro que
retorna antes disso também cancela a escuta. Mute, Cancel audio, STOP,
desconexão e fechamento da aplicação encerram a escuta sem esperar a limpeza
nativa do driver. Falhas não alteram a recepção BLE nem a gravação WAV.
O auxiliar recebe somente amostras PCM e configurações locais; não possui a
conexão BLE nem arquivos de gravação. Um único bloco aguarda confirmação,
evitando crescimento indefinido da comunicação se a escrita nativa travar.
Escritas parciais são retomadas; falhas de abertura, escrita, parada ou ausência
de progresso aparecem na linha Audio error e devolvem o botão a Listen.

Refresh outputs lista as saídas sem reproduzir som. Se necessário, escolha
Alto-falantes (Realtek(R) Audio) explicitamente antes de Listen, em vez de uma
saída virtual. A linha Listening informa o dispositivo/formato efetivamente
aberto. Listen gain (0,25× a 16×, inicial 1×) altera somente a escuta e satura
valores fora da escala; não modifica o WAV, os gráficos ou os pacotes BLE.
Ganhos altos podem causar distorção. Mute, STOP e desconexão descartam o áudio
pendente. A abertura da página não abre saída nem enumera dispositivos.

A mensagem `qt.multimedia.ffmpeg: Using Qt multimedia with FFmpeg version ...`
é informativa. Para diagnosticar falhas, use a mensagem Audio error da página.
Os retornos de estado/erro do QAudioSink são normalizados pelos valores dos
enums QtAudio: algumas versões do PySide mantêm QAudio e QtAudio como tipos
Python distintos, mesmo para `NoError`. Isso evita rejeitar uma saída aberta
por comparar constantes de namespaces diferentes. Os testes usam os enums
QtAudio nativos e verificam também a compatibilidade com QAudio.

RTT esperado: ECO v4, aproximadamente 250 pacotes/5 s, max_pacote<=162;
slab sem crescimento contínuo e sem descartes. Conferir Lost/Invalid no PC.
O guia completo de bytes, filtros e diagnóstico do IMU está no firmware:
`C:/orc-firmware/docs/semg-ble-test.md`.

## Verificação desta alteração

A sintaxe dos arquivos Python foi inspecionada por AST sem importar a aplicação.
Não foram executados testes da workstation, como solicitado, nem conexões físicas,
reprodução real, gravação real ou teste de vazão ponta a ponta. A compilação do
gateway foi tentada, mas o `dtc.exe` do SDK não conseguiu criar um pipe do Windows
no ambiente de execução (Win32 error 5), antes da compilação C.

Para conferir manualmente após gravar as placas: Precision deve mostrar cerca
de 500 pacotes em 5 s, curvas sEMG em escala PCM16, mic a 4 kHz, pitch/roll e
Lost/Invalid sem crescimento. Salve um WAV, confira 4000 Hz e a duração, use
Listen e faça STOP/START e Disconnect/Connect. Desmarque USB depois de desconectar
para conferir novamente ECO pelo Bluetooth do notebook.


## Gate e zero da IMU pelos botões do Audio DK

1. Conecte o DK na workstation e deixe o stream parado. Isso também seleciona
   Precision quando a recepção é pelo gateway USB.
2. Posicione o microfone na garganta e mantenha silêncio. Pressione **botão 4**.
   O DK mede o **máximo absoluto do áudio filtrado PCM16 por 500 ms** e usa
   **a porcentagem configurada (85% no boot)** desse pico, arredondada, como limiar. A workstation mostra amarelo durante a calibração
   e verde quando o gate está ligado. Start fica bloqueado durante a medição.
3. Outro toque em B4 **desliga o gate ou cancela a calibração**. Para recalibrar,
   deixe o stream parado e pressione novamente depois de desligá-lo.
4. Na posição desejada do pescoço, pressione **botão 5**. A orientação atual
   vira a referência 3D de pitch/roll/yaw. Outro toque redefine a referência, inclusive
   durante streaming. O indicador **Zero IMU: definido** fica verde quando há
   uma leitura recente; sem leitura válida, fica amarelo. B5 não alterna ligado/
   desligado: reiniciar o DK remove a referência.

O gate usa pico por bloco, abertura de aproximadamente 5 ms, sustentação de
100 ms e fechamento de aproximadamente 50 ms. Isso evita tratar cada passagem
da onda pelo zero como silêncio. Ele silencia trechos abaixo do limiar; não
remove ruído sobreposto à fala enquanto está aberto. Se a referência saturar
ou a captura falhar, a calibração não é ativada e o indicador pede repetir B4.
Um pico alto durante a calibração pode também bloquear fala fraca.

O processamento ocorre no firmware **antes de PCM8/LZ4**, afetando igualmente
gráfico, Listen e WAV. Não há dependência do PC para executar o gate ou o zero.
Os estados são voláteis: reiniciar apaga ambos. Trocar ECO/Precision apaga o
gate, pois muda o filtro; o zero da IMU permanece. O zero alinha a referência
3D da fusão Mahony de 6 eixos; yaw permanece relativo por giroscópio (sem magnetômetro).

Os indicadores são confirmados pela característica opcional `...def3`, de
8 bytes, lida a 4 Hz enquanto parado e 1 Hz durante streaming. Cinza com
“sem confirmação/estado indisponível” **não significa desligado**: pode indicar
desconexão, estado antigo ou firmware sem suporte. Confirmações expiram após
3 segundos. Os pacotes de amostras, suas taxas e LZ4 permanecem v4/v5.
Pelo USB, atualize também `C:/Orc-gateway` (HELLO v2, comando 06). Gateway v1
continua recebendo sinais, mas não fornece o estado dos botões.

Os GPIOs do Audio DK são B4=P0.06 (`sw3`) e B5=P0.05 (`sw4`), com debounce de
40 ms e um evento por pressão. Os dois canais sEMG físicos usam **P0.04 (`AIN0`/`A0`)**
e **P0.07 (`AIN3`/`A3`)**, preservando B4 e B5 livres de conflito; não conecte
entradas analógicas em P0.05 ou P0.06 enquanto os botões estiverem ativos.
P0.04 também é o Botão 3 da Audio DK (`sw2`, não usado pelo firmware): não o
pressione com o sEMG ligado, pois ele aterra o fio L. Firmware gravado antes da
correção de 02/12/2026 amostra P0.05 e P0.26 em vez desses pinos.


### Rejeição de 60/120/180 Hz e limiar 85% — 20/10/2026

O firmware agora aplica três notches de largura individual 6 Hz na etapa
comum de 4 kHz, antes do gate. Os FIRs de ECO/Precision permanecem.
Efeito adicional calculado acima de 300 Hz: menos de 0,009 dB em magnitude.
Gate 500 ms agora usa 85% do pico original; a verificação de saturação continua
usando o pico original. Recalibrar B4 após gravar, com captura estabilizada.
Não houve alteração de protocolo ou testes da workstation/hardware.
Detalhes, transitórios e métricas: `C:/orc-firmware/docs/mic-noise-filters.md`.


## Ajustes pela workstation — 20/10/2026

Em **ORC → Configuração**, use os cortes inferior/superior e porcentagem do gate,
**Aplicar no DK** e **Ler do DK**. Aplicar exige stream e calibração parados.
Cortes inferiores: 0/100/150/200/250/300 Hz; superiores ECO: 500/700/940 Hz;
Precision acrescenta 1200/1500 Hz. Gate 1–100%, padrão 85%, janela 500 ms.
Mudar banda exige nova calibração B4; mudar só a porcentagem recalcula o
limiar a partir do pico guardado. Valores em RAM; reset restaura padrões.
Notches 60/120/180 permanecem. Precision personalizado acrescenta 40 ms de
atraso de grupo; padrão 0–1500 mantém o caminho anterior.
Requer firmware Audio DK com UUID ...def4 e, via USB, gateway v3.
Sem suporte, os campos ficam indisponíveis; não são controles apenas visuais.
Contrato, limites, consumo e verificações: `C:/orc-firmware/docs/audio-settings.md`.

## Modo teste UART e painel de status — 07/11/2026

Receptor **"ORC · UART modo teste"** em Devices (ou a checkbox UART na tela
ORC standalone). Ele exige o firmware `C:\orc-test-mode` com `CONFIG_ORC_UART_LINK=y`
gravado na Audio DK. O link usa o **USB de debug (J-Link)** da DK: escolha a
**VCOM0**. A VCOM1 é do net core e é recusada pelo HELLO. Parâmetros: 115 200 baud
8N1, quadros `OUT1` + CRC32. O protocolo completo está em
`C:/orc-test-mode/docs/uart-test-mode.md`.

- Listar portas não abre nenhuma porta. Conectar valida `ORC-UART\x02` (protocolo
  v2), envia STOP, confere a telemetria v6 e lê a configuração dos sensores antes
  de liberar Play. Um firmware de teste antigo (`\x01`) é recusado.
- Os pacotes são **v6 autodescritivos** (20 ms, bits empacotados, LZ4 por bloco).
  Gráficos, Listen, filtro e gate funcionam igual; as escalas dos gráficos seguem os
  bits configurados. A gravação UART gera **WAV PCM16** na taxa do mic e um `.mat`
  com `mic_pcmN`, `mic_bits`, `semg_bits`, `imu_rate_hz` e `profile = "UART_V6"`.
  Mudar taxas ou bits encerra a gravação em andamento, porque uma tomada não mistura
  layouts.
- A workstation envia PING a cada 1 s. Se a porta fechar, o DK para o stream em
  3 s e mantém a configuração.
- Uma resposta perdida (PING, leitura de botões) falha só aquele pedido. A
  conexão só cai se o DK ficar 4 s sem enviar nenhum quadro válido (`LINK_TIMEOUT_S`;
  o DIAG chega a cada 250 ms) ou se a porta serial der erro.
- **Painel "Status dos sensores e canais"** (ORC → Gráficos, só no modo UART),
  atualizado pelo DIAG que o DK envia a cada 250 ms, inclusive com o stream parado:

| Linha | Fonte | Verde | Amarelo | Vermelho |
|---|---|---|---|---|
| Link UART | contadores TX/RX do DK | DIAG < 1 s | erros/descartes novos | DIAG > 1 s |
| Microfone (PDM em P1.09/P1.01) | pico/RMS PCM16 antes do gate, gate | sinal | silêncio, clipping, falhas | sem blocos PDM |
| IMU (BMI270 0x68) | flags, contadores e ângulos | 50 Hz válido | leituras inválidas | ausente/sem leitura |
| sEMG LINE IN (TIP − RING) | pico e saturações PCM16, PGA | sinal | saturação da diferença ou de um fio, diferença nula | sem amostras |
| sEMG canal 2 | — | — | — | cinza: desativado (1 canal) |

O sEMG só é enviado durante o stream e fica cinza ("Parado") antes do Play. Desde
2026-12-03 não há linhas por fio.

**Exibição (01/12/2026)** — objetivo: ganhar espaço vertical e facilitar a
leitura. Vale para as duas instâncias do painel (Gráficos e CONFIG → Status):

| Item | Antes | Depois |
|---|---|---|
| Linhas exibidas | 7, sempre | só as ativas: verde, amarelo ou vermelho; o Link UART aparece sempre |
| Linhas cinza (sem dados, parado, simulado, canal 2 desativado) | visíveis | ocultas |
| Disposição | 1 coluna (até 7 linhas) | 2 colunas, preenchidas de cima para baixo (até 3 linhas) |
| Detalhes | sempre na linha | abaixo do nome só quando não está verde; nos verdes, na dica ao passar o mouse |

Alertas e erros continuam visíveis para que uma falha não suma da tela. As regras
de severidade (`evaluate_diag`) não mudaram. Alterados:
`presentation/orc_status_panel.py` e `tests/test_orc_uart.py`. Sem mudança em
firmware, gateway, protocolo ou dependências (PySide6 na faixa já declarada). Não
testado com o DK físico.

### Área "Sensores" (ORC → Configuração, só no modo UART) — 07/11/2026

`presentation/orc_sensor_config_panel.py` tem uma área por sensor:

| Sensor | Ganho | Amostragem | Bit length |
|---|---|---|---|
| Microfone PDM (P1.09/P1.01, desde 2026-12-03) | digital −20…+20 dB | 2000 Hz (FIR ECO) ou 4000 Hz (cadeia Precision) | 8–16 |
| sEMG LINE IN (TIP − RING) | PGA analógico 0–29 dB (padrão +25) e digital ×1…×1000 (padrão ×1) | 250–2500 Hz, passos de 50 Hz | 8–16 |
| IMU BMI270 | faixas ±2/4/8/16 g e ±125…2000 °/s | 25/50/100 Hz | 16 (fixo no sensor) |

- **Aplicar sensores no DK** envia CONFIG (16 B) e exige que a leitura de volta
  confirme os mesmos valores. Ganhos podem mudar durante o stream. Taxas, bits e
  faixas da IMU só com o stream parado: os campos ficam desabilitados durante o
  stream, e o DK responde `-EBUSY` se receber essa mudança.
- A cadeia do mic (2 ou 4 kHz) define a lista de cortes do filtro e exige recalibrar
  o gate (botão 4).
- A área mostra a **carga estimada do link sem LZ4**: verde até 85 %, amarelo até
  100 %, vermelho acima disso, quando haverá descartes. A configuração padrão usa
  ~63 % de 115 200 baud.
- A configuração é volátil e o DK volta ao padrão ao reiniciar. Os botões VOL± mudam o
  PGA; use **Ler sensores do DK** para atualizar a área.

### Bit rate da comunicação (ORC → Gráficos)

Acima dos gráficos, uma única linha reúne, da esquerda para a direita, o status do
áudio, a comunicação, o estado do BMI270 e os valores de Pitch/Roll/Yaw. As três
mensagens quebram o texto dentro da própria coluna quando falta largura.

O trecho **Comunicação** dessa linha mostra:

- No modo UART: `Link UART 115200 baud · recebendo X kbit/s (Y % da linha 8N1)`.
  São todos os bytes recebidos do DK no último segundo, incluindo DIAG,
  respostas e CRC.
- Em todos os modos: `Pacotes A kbit/s (sem LZ4 B kbit/s) · LZ4 B/A×`, a taxa dos
  pacotes válidos antes e depois do LZ4.

### Diagnóstico do link UART (probe)

Com a workstation **fechada**, dê dois cliques em `scripts\orc_uart_probe.bat` ou rode no terminal:
`scripts\orc_uart_probe.bat [COMx] [baud]` (padrão: todas as portas, 115200). O .bat usa o Python do `.venv`
e chama `scripts\orc_uart_probe.py`, que escuta o DIAG e envia HELLO (espera `ORC-UART\x02`; `\x01` = firmware
de teste antigo, regravar `C:\orc-test-mode`).

Limite de quadro: a UART aceita payload de até 320 B (DK → PC, `UART_MAX_PAYLOAD` em `adapters/orc_uart.py`,
igual ao `FRAME_MAX_PAYLOAD` do firmware); o gateway USB continua com 256 B.

### Registro de travamentos e quedas — 01/12/2026

A workstation grava em `%LOCALAPPDATA%\ORC-workstation` (abra pelo Executar do
Windows com `%LOCALAPPDATA%\ORC-workstation`):

- `orc_diag.log`: horário de cada operação (Connect, Play, Stop, Reset, Save) e
  sua duração, cada queda de link com o motivo (por exemplo, UART sem quadros ou
  fila de recepção estourada), início e fim de cada gravação com o motivo do fim
  (Stop do usuário, link perdido, layout v6 alterado, erro de pacote), pacotes
  rejeitados, exceções não tratadas e coletas de lixo acima de 100 ms. Se a tela
  ou a thread asyncio do ORC ficar mais de 2 s sem responder, aparece uma linha
  `STALL` com a pilha de todas as threads, e depois `RECOVERED` com a duração.
- `orc_crash.log`: pilhas em crash nativo, ou quando a tela não volta em 3 s.

No modo UART, o log também recebe a cada 10 s uma linha `UART link` com a
qualidade do link: quadros válidos e corrompidos e respostas perdidas do lado do
PC, e quadros enviados e descartados e erros de recepção do lado do DK (vindos do
DIAG).

**DIAG v2 (01/12/2026).** O firmware de teste atual envia DIAG v2 (96 bytes): os
72 bytes do v1 sem mudança e mais seis contadores `u32` do sentido PC → DK,
acumulados desde o reset. A workstation aceita v1 e v2. Com v2, a linha `UART link`
ganha estes campos:

| Campo | Significado |
|---|---|
| `pc_tx_bytes` | bytes de pedidos que o PC escreveu desde a conexão |
| `dk_rx_bytes` | bytes que a UARTE do DK recebeu desde o reset |
| `dk_rx_overrun` | overrun da UARTE: o DK rearmou o DMA de 1 byte tarde demais (perda **no DK**) |
| `dk_rx_line` | erro de framing, paridade ou break na linha RX do DK |
| `dk_rx_crc` | quadros do host recusados pelo CRC32 |
| `dk_rx_format` | quadros com comprimento impossível ou lixo que encheu o buffer do parser |
| `dk_rx_ring` | anel RX de 512 B do DK cheio |

Como ler: compare quanto cada contador cresce entre duas linhas. Se `dk_rx_bytes`
cresce menos que `pc_tx_bytes` e `dk_rx_overrun` não muda, os bytes se perderam
antes do nRF (MCU de interface J-Link ou USB). Se `dk_rx_overrun` cresce, a ISR de
RX do DK atrasou (por exemplo, pela ISR do I2S de mesma prioridade). `dk_rx_errors`
continua sendo o total.

**START com resposta perdida (01/12/2026).** Um byte descartado na VCOM pode
perder a resposta ao START depois que o DK já começou a transmitir. Antes, a
workstation tratava isso como falha e descartava todos os pacotes, e os gráficos
pareciam travados. Agora, se a resposta não chega em 3 s, ela lê o estado do DK
(`CONTROL_READ`, 2 s): se ele já transmite, o Play segue normalmente; se não, o
START é reenviado (idempotente no firmware), até 3 tentativas. Cada caso vai para
o log. O STOP não é reenviado, porque num DK parado ele abre uma nova sessão.

Depois de reproduzir um travamento, feche o app e envie os dois arquivos.
Detalhes em `docs/architecture.md` ("Field diagnostics").

## Shell dedicado ORC Workstation e slider de modo — 08/11/2026

Em `C:\ORC-workstation`, a interface principal (`presentation/main_window.py`) foi dedicada exclusivamente ao ORC:

- **Slider de modo no cabeçalho superior (`#modeSlider`)**: controle deslizante horizontal de 3 posições com rótulos clicáveis:
  - Posição `0` — **MODO ECO** (`orc_ble`): Bluetooth direto do notebook (ECO v4).
  - Posição `1` — **MODO PRECISION** (`orc_usb`): Gateway nRF5340 DK via USB CDC (Precision v5).
  - Posição `2` — **MODO TEST UART** (`orc_uart`): VCOM0 J-Link do Audio DK (UART v2 / telemetria v6).
  O slider fica desabilitado enquanto há conexão ou operação em andamento, exigindo desconectar antes de trocar o modo.
- **Menu lateral dedicado ao ORC**:
  - **CONNECTION**: `Devices` (descoberta BLE ou listagem de portas USB/VCOM conforme o modo selecionado no slider).
  - **CONFIG**: páginas separadas para `Status` (estado da sessão, indicadores Gate/Zero IMU e painel de diagnóstico `OrcStatusPanel`), `IMU` (configuração BMI270 e indicador Zero IMU), `sEMG` (amostragem, bit length e ganho diferencial `L − R`), `MIC` (filtro passa-banda/passa-baixa, porcentagem do gate B4 e ganhos PGA/digital) e `Record` (escuta ao vivo Listen, ganho de monitoração e escalas dos gráficos).
  - **RECORD**: `Graficos` (`Play`/`Stop`, `Gravar WAV`, `Salvar (.mat / WAV)…`, `Listen`, bitrate com/sem LZ4, leituras de Pitch/Roll/Yaw, caixinhas de seleção e os gráficos em tempo real; a linha de contadores de pacotes e tempo de gravação saiu em 30/11/2026). Desde 30/11/2026 esta página não mostra o cabeçalho (slider de modo e `Device Connection`), o título nem a linha de resumo do perfil; trocar de modo ou ver o estado da conexão exige sair dela.
- Os módulos legados de aparelho auditivo (DSP, audiograma, biblioteca de prescrições) permanecem no repositório para compatibilidade de testes, mas ocultos da navegação principal.
- **Launcher `.bat` e atalho `.lnk` na Área de Trabalho (sem janela do CMD)**: `C:\Users\Ivan\Desktop\ORC-Workstation.bat` (e cópia em `C:\ORC-workstation\ORC-Workstation.bat`) inicia `pythonw.exe -m tiresias_workstation` de forma desacoplada (`start ""`) e fecha o terminal imediatamente para não deixar bloco de `cmd` na barra de tarefas; também há o atalho direto `C:\Users\Ivan\Desktop\ORC Workstation.lnk` que chama `pythonw.exe` sem abrir console. `main.py` redireciona `sys.stdout`/`sys.stderr` para `os.devnull` quando ausentes sob `pythonw.exe`.
- **Auto-conexão no MODO TEST UART**: na página `Devices`, quando o slider está em `MODO TEST UART` (`orc_uart`), há o botão **Auto-conectar DK (UART)** e a opção **Auto-conectar ao entrar em MODO TEST UART** (marcada por padrão). Ao deslizar para `MODO TEST UART` (ou clicar no botão), `DeviceConnections.auto_connect_uart()` / `OrcController.auto_connect_uart()` lista as portas seriais priorizando portas J-Link (`OrcUartTransport.scan()`), testa cada candidata com `HELLO v2` (`ORC-UART\x02`), seleciona automaticamente a `VCOM0` do Audio DK na tabela e conclui a conexão (STOP, validação wire v6 e leitura de sensores/settings).
- **Quadro Dicionário de Hardware (2 colunas)**: na página `CONFIG → Status` (`OrcScreen._build_hardware_dictionary()`), há um quadro visual em duas colunas lado a lado: a primeira coluna descreve o que cada botão do Audio DK faz (`VOL-`/`P0.02`, `VOL+`/`P0.03`, `Gate`/`P0.06` e `Zero IMU`/`P0.05`), e a segunda coluna lista o pino de cada sinal dos sensores (`sEMG L` em `A0/P0.04`, `sEMG R` em `A3/P0.07`, `GND`, `IMU BMI270` em `SDA P1.02`/`SCL P1.03`, `Microfone` em `P14 LINE IN TIP / CS47L63 IN2L` e `UART0 VCOM0` em `TX P1.05`/`RX P1.04`).
- **ANÁLISE → Dashboard (`application/orc_ml_analyzer.py`, `presentation/orc_analysis_screen.py` e `presentation/orc_analysis_widgets.py`)**: quatro abas; o cabeçalho com o slider de modos e o `Device Connection` fica oculto nesta página. **Revisar**: barras de seleção e de rótulo, linha do tempo de 3 faixas na largura toda com zoom (roda), pan (botão direito), cursor de reprodução, rotulagem por arraste, ajuste das bordas e remoção (Del), cartões de métricas da janela (sEMG 1, sEMG 2, microfone, IMU) embaixo e painel de vídeo à direita, fechado por padrão e aberto pelo botão `🎬 Vídeo` (`●` quando há vídeo carregado; fechar pausa). **Eventos**: tabela das janelas rotuladas; duplo clique volta para Revisar. **Reprodução** (presentation/orc_playback.py): o botão Play toca o microfone da gravação pelo processo auxiliar OrcAudio (PCM8 a 2000 ou 4000 Hz; outras taxas são reamostradas para 4000 Hz), no trecho selecionado ou a partir do cursor, com volume de 1 a 16 vezes; o cursor segue um relógio iniciado quando a saída abre e o vídeo aberto acompanha. Sem saída de áudio, o cursor corre mudo e o aviso mostra o motivo. Com zoom, a barra de rolagem sob os gráficos percorre a gravação. A conversão para a taxa da saída (`PcmEncoder`, usada também pelo Listen) interpola com sinc janelada (Kaiser) de 32 coeficientes, com atraso de 16 amostras da origem (8 ms a 2000 Hz, 4 ms a 4000 Hz). A linha do tempo guarda a imagem dos sinais e redesenha só o cursor. Classes editáveis; rótulos salvos automaticamente em `nome.labels.json` ao lado do `.mat`. **Machine Learning**: 25 features por janela, PCA 2D, seletor (`Centróide`, `k-NN`, `Naive Bayes`) e acurácia leave-one-out geral e por classe, com mínimo de 5 amostras por classe. **Exportar**: `.csv`, `.mat` e `.h` (C ANSI, sempre por centróide, para o nRF5340). Removidos: mapa anatômico, demo, espectrograma, ranking Fisher, matriz de confusão gráfica, auto-detecção e fatiamento em janelas.
- **Rótulos, entradas e exportações do Dashboard (01/12/2026)**: (1) o `nome.labels.json` é lido por `read_segment_labels` antes de qualquer mudança na tela; se estiver ilegível ou inválido (JSON truncado, estrutura errada, tempo não finito, `fim <= início`, nome vazio), ele é movido para `nome.labels.json.invalid-AAAAMMDD-HHMMSS`, a gravação abre sem rótulos do arquivo e um aviso explica o que houve, então o próximo autosave não o sobrescreve. Um sidecar válido sem rótulos continua valendo (rótulos apagados não voltam do `.mat`). (2) Remover e Trocar classe agem só sobre o rótulo selecionado (clique no rótulo ou na linha da tabela); ficam desabilitados sem seleção e arrastar um trecho novo desfaz a seleção, então cliques repetidos não apagam os vizinhos. (3) `Puxar sessão atual` usa bits e taxas dos pacotes recebidos (`_live_orc_snapshot` devolve um quinto item com `mic_bits`, `semg_bits` e, no UART, `imu_rate_hz`), não o estado atual do link. (4) `load_mat_dataset` recusa taxas fora de 1 a 100000 Hz e bits fora de 1 a 32 antes de processar o sinal. (5) O `.h` escapa nomes de classe (aspas, barra invertida, `?`, controles) e comentários, grava números como `float` com a precisão do `float32` (desvio de 1,16e-7 sai `1.16e-07f`, não `0.000000f`) e recusa valores não finitos. (6) Campos decimais (ganho de escuta, escala de tempo, volume do Dashboard, saída da biblioteca) usam `LenientDoubleSpinBox`: aceitam ponto ou vírgula como decimal em qualquer idioma do Windows e exibem ponto; antes, em pt_BR, `0.5` virava 5.
- **Webcam espelhada (01/12/2026)**: o preview e a reprodução no Dashboard (inclusive vídeos vinculados à mão) aparecem invertidos na horizontal, como numa selfie. A inversão é só no desenho (`_VideoFrameCanvas.paintEvent`); o `.mp4` gravado mantém a orientação da câmera.
- **Webcam Sincronizada (`presentation/orc_webcam.py`)**: botão `📷 Webcam` em `RECORD → Gráficos`. Ao ligar o preview, o app pede confirmação própria (uma vez por execução) e, em seguida, a permissão de câmera do Windows (`QCameraPermission`); a câmera só abre após as duas. Sem preview ligado, a gravação segue só com sensores. Grava `.mp4` (H.264) em `t = 0` de `Gravar WAV` e salva `nome.mp4` ao lado de `nome.mat`. Cada vídeo pertence a uma só gravação: ao iniciar `Gravar WAV` o vídeo anterior (salvo ou temporário) é descartado, mesmo sem preview ligado, e o `.mp4` temporário é consumido ao salvar, então uma gravação sem vídeo nunca recebe o vídeo da anterior. O vídeo para junto com a gravação dos sensores (Stop, Disconnect, queda de conexão ou mudança de layout, checado a cada atualização da tela). Se já existir um `nome.mp4`, o app pergunta antes de substituí-lo (padrão: não, e o vídeo temporário é mantido); se o arquivo de dados for o próprio `.mp4`, o vídeo não é copiado. Os arquivos `.wav`, `.mat`, o `.mp4` e a exportação JSON de prescrição são gravados em arquivo temporário na mesma pasta (`adapters/atomic_file.py`) e só substituem o destino quando completos, então um erro de escrita não apaga o arquivo anterior. No Dashboard, `OrcWebcamPlayer` (painel `🎬 Vídeo`) carrega o `.mp4` homônimo, toca o trecho ou o vídeo todo e move o cursor da linha do tempo.

## Reset do DK pelo J-Link — 30/11/2026

O botão **↻ Reset DK**, em **RECORD → Gráficos** (à direita das caixinhas
**Mostrar**), reinicia o nRF5340 Audio DK pela sonda J-Link embarcada. Exige o
cabo **USB de debug** ligado ao notebook, também nos modos Bluetooth e USB
gateway. Não depende do firmware, não grava nem apaga a memória.

1. `adapters/orc_jlink.py` procura o `nrfutil` no `PATH` e depois em
   `C:\ncs\toolchains\*\nrfutil` (definindo `NRFUTIL_HOME`).
2. `nrfutil --json device list` precisa mostrar **exatamente um** J-Link com
   placa `PCA10121`. O gateway (`PCA10095`) nunca é reiniciado; sem Audio DK, ou
   com dois, aparece um erro e a sessão continua como estava.
3. Se houver conexão, a workstation a encerra (espera de até 10 s) e então roda
   `nrfutil --json device reset --serial-number <S/N> --reset-kind RESET_PIN`,
   equivalente ao botão RESET da placa (os dois núcleos).
4. Cada chamada tem limite de 30 s e roda fora da thread da interface.

Gravação em andamento é encerrada (vídeo inclusive) e continua disponível para
salvar. A reconexão é manual, em **CONNECTION → Devices**. A configuração de
sensores do modo UART é volátil e volta ao padrão. Fora do Windows, o `nrfutil`
precisa estar no `PATH`.

## Auditoria de código morto e remoção do future `_closed` do USB — 21/11/2026

**Objetivo:** registrar a auditoria de código morto e pontos frágeis (19/11/2026) e a limpeza final do transporte USB.

**Alterações (auditoria de 19/11/2026):**

- Removidos imports e constantes não usados em `application/orc_capture.py`, `application/ble_controller.py` e `presentation/orc_audio.py`; em `orc_audio` o re-export `PcmEncoder, playback_bytes` é intencional.
- `adapters/orc_uart.py`: `scan` calcula `is_jlink` uma vez e ordena por `(not is_jlink, portName)`; removido o future `_closed`.
- `application/orc_ml_analyzer.py`: removidos `generate_demo_dataset`, `auto_detect_segments`, `slice_segments_into_windows` e `compute_spectrogram_db`; mínimo de 5 amostras por classe e leave-one-out com refit do Z-score por fold; rótulos em `*.labels.json` com escrita atômica (`os.replace`).
- Dashboard (`orc_analysis_screen.py`, `orc_analysis_widgets.py`) e webcam (`orc_webcam.py`) conforme descrito na seção anterior. Causa raiz do preview que não ligava: `checkPermission`/`requestPermission` são métodos de instância no PySide6 (usar `QCoreApplication.instance()`); webcam confirmada pelo usuário.
- Backup do módulo órfão `prescription_screen.py` em `_backup_audit_2026-11-19`.

**Alteração desta intervenção (21/11/2026):** `adapters/orc_usb.py` — removido o future `_closed` (criado em `open` e resolvido em `_event` para o evento `"closed"`, mas nunca aguardado). O evento `"closed"` continua emitido pelo worker e é ignorado em `_event`. Comportamento externo inalterado.

**Bibliotecas verificadas:** PySide6 6.11.1, numpy 2.4.6, scipy 1.17.1.

**Verificações:** `compileall -q src tests` passou. `unittest discover -s tests` (offscreen), 170 testes: 10 falhas e 5 erros em `test_orc`, `test_orc_audio_process`, `test_device_discovery_screen` e `test_presentation_theme`; nenhum cobre `orc_usb.py` (não há testes de USB) e as causas não foram investigadas nem comparadas com uma execução anterior à mudança. Validação de hardware (gravar com preview, `.mp4` ao lado do `.mat`, vídeo/cursor e rótulos no Dashboard) segue pendente com o usuário.

**Pendências:** investigar as 15 falhas de teste acima; sincronização com `C:\tiresias-workstation-main` **não feita** (ver abaixo).

**Impacto entre projetos:** `C:\tiresias-workstation-main` diverge de `C:\ORC-workstation` em 17 arquivos de `src/` (inclui `main_window.py`, que aqui é o shell dedicado ao ORC, e `prescription_screen.py`, que só existe lá), além de `AGENTS.md` e `docs/orc.md`, e ainda tem `resumo_agente.md`. Copiar tudo removeria funções do outro projeto; a sincronização fica registrada como pendente até o escopo ser definido.

## Filtros sEMG no DK (SEMG_FILTER, 2026-12-02)

| Comando | Código | Payload |
|---|---|---|
| `SEMG_FILTER_READ` | `0x0D` | resposta de 6 bytes |
| `SEMG_FILTER_WRITE` | `0x0E` | 6 bytes, resposta com os valores confirmados; permitido com stream ativo |

Payload v1 (little-endian): `version=1`, `flags` (bit0 passa-banda, bit1 notches da rede),
`low_hz` u16, `high_hz` u16, com `1 <= low < high <= 1249`. Padrão no boot: os dois
filtros ligados, 20-450 Hz; o valor não persiste ao resetar. Passa-banda = passa-alta
e passa-baixa Butterworth de 4ª ordem; notches IIR em 60 Hz e harmônicos até 540 Hz, cada um com 6 Hz a −3 dB (desde 2026-12-03; antes só 60 Hz). Corte em 0,49 da taxa ou acima
é omitido. Os filtros atuam em (L - R) antes do ganho e alteram o sinal transmitido.
Firmware anterior responde `-ENOTSUP`. `HELLO` continua na versão 2 e `CONFIG` v1 não mudou.

Na workstation: Configuração → sEMG → **filtros no DK** → **Aplicar filtros no DK**.
O painel mostra o que o DK confirmou e avisa quando há alterações não aplicadas (o
painel de sensores faz o mesmo com o ganho). Os filtros do gráfico, abaixo, continuam
independentes: com os do DK ligados, deixe os do gráfico desligados para não filtrar
duas vezes. O painel de status usa o ganho confirmado nos avisos de L - R.

## Notch de 60 Hz no Dashboard

Dashboard → Revisar → **Notch 60 Hz** filtra só o traçado do sEMG: passa-alta de
20 Hz e notches de 2 Hz de largura em 60 Hz e em cada harmônico abaixo da metade da
taxa do sEMG, em fase zero (transitório de décimos de segundo nas pontas). Cartões,
tabela de eventos, ML e exportação usam o sinal gravado. Trechos saturados perderam
o sEMG na captura; o filtro não os reconstrói.

## Filtro passa-banda do sEMG (gráfico)

Em **CONFIG · sEMG**, "Ativar filtro" aplica um Butterworth passa-banda causal
(protótipo de ordem 4, `scipy.signal.sosfilt`) à janela do gráfico sEMG. Padrão:
desligado, 20 a 450 Hz. Faixas dos campos: inferior 1–1200 Hz, superior
2–1249 Hz; o superior efetivo fica abaixo de metade da taxa (a 500 Hz, 249 Hz).
Banda impossível mostra o sinal bruto com aviso no título. Lacunas (NaN)
continuam vazias. A gravação `.mat` e o Dashboard usam o sinal bruto; os ajustes
não são salvos entre execuções. O filtro não desfaz saturação no DK.

Na primeira ativação o SciPy é carregado em segundo plano (cerca de 3 s) e o
título mostra `carregando o filtro (mostrando bruto)`. A banda padrão de 20–450 Hz
remove deslocamento e deriva, mas **não remove a rede de 60 Hz nem harmônicos**:
se o sinal for dominado por eles, o gráfico quase não muda.

O mesmo painel tem a opção **Notch 60 Hz**, independente do passa-banda: IIR de
2ª ordem, Q = 30 (largura de 2 Hz a −3 dB), só no gráfico. Não remove harmônicos
(120, 180 Hz) nem recupera amostras saturadas. Cada trecho contínuo é preparado com
seus primeiros 0,1 s repetidos por 1 s, para o gráfico não oscilar na borda esquerda.

## sEMG saturando (modo teste UART)

Desde 2026-12-03 o sEMG vem do LINE IN: com PGA de +25 dB, cada fio satura em ±39,8 mV. O PGA e o
ganho digital (1× no boot) estão em Configuração → sEMG. O texto abaixo é do SAADC (histórico).

O firmware mede A0 − A3 em modo diferencial (±150 mV na entrada) e multiplica pelo ganho
digital, 32× (+30 dB) por padrão desde 02/12 (antes 63×). A escala é de 16 × ganho em PCM16
(1 × ganho em PCM12) por 0,88 mV; com 32×, cerca de 56 mV filtrados já saturam. O ganho é ajustável em
Configuração → sEMG com o stream parado. O filtro do gráfico não recupera amostras
saturadas no DK.

O `orc_diag.log` registra a faixa bruta de cada fio (`semg_wire_l`, `semg_wire_r`,
códigos 0..4095, última janela DIAG), `semg_diff_peak` e `semg_diff_saturated`. Fio
encostado em 0 ou 4095 indica problema na entrada analógica (polarização, eletrodo
solto), que o ganho não resolve. Desde 02/12 o DK não lê os fios em separado: `0..0` nos
dois, com amostras, significa "não medido".

## sEMG sem amostras com stream ativo (modo teste UART)

A cada 10 s o `orc_diag.log` registra `dk_streaming`, `semg_ready`,
`semg_running`, `semg_samples`, `semg_adc_errors` e `semg_drops` da última DIAG.
Com `semg_running=1` e `semg_samples=0`, o firmware de teste escreve no RTT, no
máximo a cada 5 s, `sEMG sem amostras com timer armado: alarmes=… leituras=…
concluidas=…`: alarmes parados indicam o TIMER0; `leituras` maior que
`concluidas` e parado indica uma conversão que não retorna.

Desde 02/12 o `orc-test-mode` limita a espera por conversão a 2 ms. Uma conversão
presa gera no RTT `SAADC preso: …` (registradores), é abortada e o bloco é
descartado (sobe `semg_adc_errors`); `SAADC liberado apos …` indica recuperação e
`SAADC nao respondeu` indica captura parada até resetar o DK. A causa da conversão
presa não foi determinada e o `orc-firmware` (BLE) ainda não tem essa proteção.

RTT de 02/12, já com a recuperação: as conversões presas continuam, o aborto libera
na primeira tentativa e o stream segue, mas cada uma descarta um bloco de 20 ms
(14 e 4 falhas em janelas de 5 s com 239 e 248 blocos entregues).

**SAADC lido direto (02/12).** O firmware de teste seguinte troca `SAADC preso:` por
`SAADC sem resposta a START|SAMPLE`. Confira `semg_adc_errors` no `orc_diag.log`. Não testado em hardware.

## Gate RMS do sEMG (SEMG_GATE, 2026-12-02)

| kind | Nome | Payload |
|---|---|---|
| `0x0F` | `SEMG_GATE_READ` | resposta de 4 bytes |
| `0x10` | `SEMG_GATE_WRITE` | 4 bytes, resposta com os valores confirmados; permitido com stream ativo |

Payload v1 (little endian): `versão=1 u8 | flags u8 (b0 ligado) | limiar u16`. O limiar é o
RMS em PCM16 **depois do ganho**, 1..32767. No boot: desligado, 3520 (220 em PCM12); o
valor não persiste ao resetar. Janela causal de 100 ms (amostras anteriores ao início da
sessão contam como zero) e retenção de 100 ms. Fechado, o DK envia zeros: o sinal
transmitido e gravado perde o trecho, e contrações fracas e o início de cada contração
são cortados. Os campos `diff_*` do DIAG continuam antes do gate. Firmware sem estes
comandos responde `-ENOTSUP`.

Na workstation: Configuração → sEMG → **gate por RMS no DK** → **Aplicar gate no DK**.
Há também um **Gate por RMS** só no gráfico (filtros do gráfico), com limiar nas contagens
exibidas (padrão 220), desligado por padrão; ele roda depois do passa-banda e do notch e
não altera a gravação. Como vale sobre a janela visível, os primeiros 100 ms à esquerda
do gráfico podem aparecer zerados. Firmware não compilado nem testado.

## LINE IN como segundo sEMG (2026-12-02)

**Substituída em 2026-12-03**: `CONFIG_ORC_LINE_IN_SEMG=y` agora põe o sEMG do LINE IN no canal sEMG
(PGA +25 dB) e o microfone PDM em P1.09/P1.01; ver `docs/pdm-microphone.md` do `orc-test-mode`.
O texto abaixo é histórico (o RING é o pino 4 do P14, não o 3).

`CONFIG_ORC_LINE_IN_SEMG=y` troca o microfone por um sEMG no LINE IN, como
referência para comparar com A0/A3. Não compilado, gravado nem testado.

| Item | A0/A3 (SAADC) | LINE IN (codec CS47L63) |
|---|---|---|
| Eletrodos | A0 e A3 | TIP (P14 pino 5, E1) e RING (P14 pino 4, E2); referência no SLEEVE/GND (pino 6) |
| Subtração | L − R | TIP − RING (IN2L − IN2R), saturada em PCM16 |
| Polarização | nenhuma; referência no GND | nenhuma; acoplamento AC da placa |
| Passa-banda e notch do sEMG | sim | sim, mesma configuração, estado próprio |
| Ganho | digital 1..1000× | PGA 0..29 dB (padrão 20) e digital -20..+31 dB (padrão 0), iguais nos dois lados |
| Gate RMS | sim | sim, mesma configuração; o limiar não é ajustável em separado |
| Canal no pacote | sEMG | microfone (2000 Hz ECO, 4000 Hz Precision; 8 bits no boot, usar 12) |

No ECO o filtro do codec passa de 100-600 Hz para 0-940 Hz (só anti-alias) e os notches
do microfone (60/120/180 Hz) são ignorados. O gate por botão (B4) continua existindo e
deve ficar desligado na comparação. `n` restaura o microfone.

Com eletrodos no corpo, use o notebook só na bateria e sem outros equipamentos ligados à
rede conectados a ele ou à DK. A pinagem do P14 vem de `docs/analog-microphone.md` e deve
ser conferida na placa; a impedância de entrada do LINE IN e o corte do acoplamento não
foram verificados para eletrodos.
