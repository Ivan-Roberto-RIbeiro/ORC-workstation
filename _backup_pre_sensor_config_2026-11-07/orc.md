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
  pacotes recebidos/perdidos/inválidos, bitrate, **Listen**, **Gravar WAV** e
  **Salvar WAV**. Trocar de página não interrompe aquisição, áudio ou gravação.

O bitrate é a soma dos tamanhos dos pacotes ORC válidos aceitos no último
segundo, multiplicada por oito (exibida em kbit/s). Mede payload antes de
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

Microfone, dois canais sEMG (`P0.04`/`AIN1`/`A0` e `P0.07`/`AIN5`/`A3`, SAADC 12 bits com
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
Uma nova sessão limpa as curvas; STOP mantém o histórico identificado como
último recebido. O atraso de grupo do filtro do microfone (`mic_group_delay_ms = 44`) é
registrado nos metadados do `.mat`.

Valores inválidos, mais antigos que 100 ms
ou pertencentes a uma transmissão pausada não aparecem como leitura atual.
Sem sensor, a tela solicita conferir RTT/ligação, sem inventar valores.
Ligação declarada no DK: SDA=P1.02, SCL=P1.03, INT1=P1.14, endereço I2C 0x68.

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
40 ms e um evento por pressão. Os dois canais sEMG físicos usam **P0.04 (`AIN1`/`A0`)**
e **P0.07 (`AIN5`/`A3`)**, preservando B4 e B5 livres de conflito; não conecte
entradas analógicas em P0.05 ou P0.06 enquanto os botões estiverem ativos.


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

Receptor **"ORC · UART modo teste (ECO)"** em Devices (ou a checkbox UART na tela
ORC standalone). Ele exige o firmware `C:\orc-test-mode` com `CONFIG_ORC_UART_LINK=y`
gravado na Audio DK. O link usa o **USB de debug (J-Link)** da DK: escolha a
**VCOM0**. A VCOM1 é do net core e é recusada pelo HELLO. Parâmetros: 115 200 baud
8N1, quadros `OUT1` + CRC32. O protocolo completo está em
`C:/orc-test-mode/docs/uart-test-mode.md`.

- Listar portas não abre nenhuma porta. Conectar valida `ORC-UART\x01`, envia STOP,
  força ECO e confere o layout ECO v4 antes de liberar Play.
- Os pacotes são os mesmos v4 do BLE (blocos raw), então gráficos, WAV/.mat,
  Listen, filtro e gate funcionam igual.
- A workstation envia PING a cada 1 s. Se a porta fechar, o DK para o stream em
  3 s e volta ao ECO.
- Uma resposta perdida (PING, leitura de botões) falha só aquele pedido. A
  conexão só cai se o DK ficar 4 s sem enviar nenhum quadro válido (`LINK_TIMEOUT_S`;
  o DIAG chega a cada 250 ms) ou se a porta serial der erro.
- **Painel "Status dos sensores e canais"** (ORC → Gráficos, só no modo UART),
  atualizado pelo DIAG que o DK envia a cada 250 ms, inclusive com o stream parado:

| Linha | Fonte | Verde | Amarelo | Vermelho |
|---|---|---|---|---|
| Link UART | contadores TX/RX do DK | DIAG < 1 s | erros/descartes novos | DIAG > 1 s |
| Microfone (CS47L63 IN2L, P14 TIP) | pico/RMS PCM16 antes do gate, PGA, gate | sinal | silêncio, clipping, falhas | codec/I2S sem blocos |
| IMU (BMI270 0x68) | flags, contadores e ângulos | 50 Hz válido | leituras inválidas | ausente/sem leitura |
| sEMG fio L (A0/P0.04) e fio R (A3/P0.07) | códigos SAADC atual/mín/máx → V = código×3,6/4096 | variação presente | ≈ 0 V, sem variação, ≥ 1,7 V | ≥ 1,8 V (VDD), falha do SAADC |
| sEMG canal 1 (L−R)×100 | pico e saturações PCM16 | sinal | saturação (\|L−R\| > ~18 mV), diferença nula | — |
| sEMG canal 2 | — | — | — | cinza: desativado (1 canal) |

O SAADC só amostra durante o stream, então os fios L/R ficam cinza ("Parado")
antes do Play. Neste modo a UART usa só ECO; Precision pela UART está pendente.
