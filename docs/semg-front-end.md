# Front-end sugerido para o sEMG (1 canal, INA333)

Sugestão de IA de 2026-12-02. **Não montado, simulado nem testado.** Confirme a
pinagem e os valores no datasheet do INA333 e no esquema do módulo comprado.

## Por que é necessário

Com os eletrodos direto em A0/A3 não há polarização (a parte negativa é cortada em
0 V), um código do SAADC vale cerca de 0,88 mV (a ordem de grandeza do próprio sEMG)
e a rede de 60 Hz domina o sinal. Filtro digital não resolve.

## Peças

| Qtde | Peça | Função |
|---|---|---|
| 1 | INA333 (chip ou módulo) | amplificador de instrumentação que funciona em 1,8 V |
| 2 | resistor 10 kΩ | série nos eletrodos E1 e E2 |
| 2 | capacitor 100 nF | acoplamento AC das entradas |
| 2 | resistor 1 MΩ | polarização das entradas em 0,9 V (passa-alta de ~1,6 Hz) |
| 1 | resistor 1 kΩ (1 %) | RG: ganho = 1 + 100 kΩ / RG = 101 |
| 2 | resistor 1 kΩ | divisor 1,8 V -> 0,9 V |
| 1 | capacitor 10 µF | estabiliza o 0,9 V |
| 1 | capacitor 100 nF | desacoplamento na alimentação do INA333 |
| 3 | eletrodos com cabos | E1, E2 e referência |

O AD8226, citado antes na conversa, exige pelo menos 2,2 V e **não serve** em 1,8 V.

## Ligações

```text
1,8 V ──1k──┬──1k── GND
            ├── 10 µF ── GND
            └── REF09 (0,9 V)

E1 ──10k──100n──┬── IN+ (INA333)
                └──1M── REF09
E2 ──10k──100n──┬── IN− (INA333)
                └──1M── REF09

INA333: V+ = 1,8 V (100 nF para GND), V− = GND, RG = 1 kΩ, REF = REF09
INA333 OUT ── A0 (P0.04)
REF09      ── A3 (P0.07)
Eletrodo de referência ── GND
```

O ponto de 1,8 V deve ser o da própria DK, confirmado com multímetro. A0, A3 e OUT
nunca podem passar de 1,8 V; não alimente o módulo com 3,3 V ou 5 V. Módulos prontos
podem ter potenciômetro e referência próprios: confira o esquema antes de ligar.

## Configuração e conferência

1. Antes de ligar os eletrodos: A3 e OUT devem medir cerca de 0,9 V.
2. Ganho digital 1× (suba a 2× se necessário); o ganho analógico já é ~101×.
3. No painel de status, os fios L e R devem ficar longe de 0 e de 2047 códigos
   (0,9 V é cerca de 1024; o máximo físico em 1,8 V é cerca de 2048).

## Segurança

Com eletrodos no corpo, use o notebook somente na bateria, sem carregador, monitor
externo ou qualquer outro equipamento ligado à rede conectado ao computador ou à DK.
Este circuito não tem isolação e não é um equipamento médico.

## Cargas já presentes em A0 e A3 (esquemático PCA10121 1.0.0)

| Pino | nRF5340 | Conector | Também ligado a |
|---|---|---|---|
| A0 | P0.04/AIN0 | P2 pino 1 | SW3 PLAY/PAUSE para GND, TP12 |
| A3 | P0.07/AIN3 | P2 pino 4 | gate de Q3A (LED vermelho LD4/LD5), R30 1 MΩ para GND, TP9 |

R30 só existe em A3, portanto as duas entradas não são simétricas. Com fonte de baixa
impedância (REF09 deste circuito) o efeito é desprezível; com eletrodo direto ou apenas
a polarização interna, A3 tende a ficar abaixo de A0 (inferência, não medida). Apertar
PLAY/PAUSE leva A0 a 0 V.

## Entrada livre do codec: IN2R

P14 pino 4 (sinal) e pino 6 (GND); o mesmo nó de J7 RING e TP69. Na placa há 100 kΩ para
GND, 100 Ω em série, 1 µF de acoplamento AC e 1,8 nF para GND antes do IN2RP. Em
02/12/2026 o fonte do `orc-test-mode` passou a habilitar o IN2R (`ORC_LINE_IN_SEMG`,
sEMG como TIP − RING no canal do microfone); ver o `docs/ai-log.md` daquele projeto.
Não testado com sEMG. Em
03/12/2026 o LINE IN passou a ser a entrada do sEMG (TIP − RING, PGA +25 dB); IN2R está em uso.

## Alternativa sem peças em teste (02/12/2026)

O `orc-test-mode` passou a polarizar A0 e A3 em 0,9 V pelo resistor interno do
SAADC, com o eletrodo de referência fora do GND. Ainda não compilado nem testado.
Não substitui o ganho analógico deste circuito: a resolução segue em 0,88 mV por código.
