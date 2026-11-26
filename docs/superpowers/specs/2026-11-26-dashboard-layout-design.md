# Dashboard ML: novo layout

## Intenção

Ver com clareza o microfone, os dois sEMG e o IMU na aba Dashboard ML. Hoje o
cartão de vídeo, os cartões de métricas, os botões, a linha do tempo e a tabela
não cabem na altura da janela e se sobrepõem.

## Abordagens

| Abordagem | Troca |
|---|---|
| **A. Aba "Eventos" (escolhida)** | Sinais com quase toda a tela; a tabela fica a um clique |
| B. Tabela recolhível sob os sinais | Rótulos e sinais juntos; gráficos menores em telas baixas |
| C. Apenas rolagem | Mudança mínima; nunca se vê tudo de uma vez |

O usuário escolheu a A.

## Layout

```
ANÁLISE · Dashboard  [Abrir .MAT] [Puxar sessão]  arquivo · 42 s
Revisar | Eventos | Machine Learning | Exportar
Seleção: 1,23 s a 1,48 s                     [Ver tudo] [🎬 Vídeo]
[Classe ▾] [Editar classes] [Rotular] [Trocar classe] [Remover]
 Microfone ─────────────────────────────┐ painel de vídeo
 sEMG 1 e 2 ────────────────────────────┤ (só quando aberto)
 IMU ───────────────────────────────────┘
 [sEMG 1] [sEMG 2] [Microfone] [IMU]
```

## O que muda

1. **Cabeçalho da janela** (slider ECO/PRECISION/TEST UART e "Device
   Connection") fica oculto só no Dashboard ML. Volta ao sair da aba.
2. **Topo da tela:** os botões "Abrir .MAT" e "Puxar sessão" e o resumo do
   arquivo vão para a linha do título. O subtítulo sai.
3. **Aba Revisar:** a linha do tempo ocupa a área principal. Os quatro cartões
   viram uma faixa baixa abaixo dela. Os controles de rótulo viram uma barra
   acima.
4. **Aba Eventos:** recebe a tabela. A linha escolhida continua selecionada na
   linha do tempo; duplo clique volta para Revisar.
5. **Vídeo:** painel lateral à direita, fechado por padrão, aberto e fechado
   pelo botão "🎬 Vídeo", com divisória arrastável. Quando há vídeo carregado,
   o botão mostra "🎬 Vídeo ●". Carregar um .mat com .mp4 não abre o painel.
   Fechar o painel pausa a reprodução. "Vincular .MP4" fica dentro do painel.

## Decisões minhas (corrija se discordar)

- A dica "Roda: zoom · botão direito: mover…" vira tooltip da linha do tempo.
- Os dois sEMG continuam na mesma faixa (verde e roxo), como hoje.
- O app não grava o estado aberto/fechado do painel entre execuções.

## Restrições

- Na janela mínima de 960 x 680 px nada se sobrepõe, e a linha do tempo mantém
  pelo menos 300 px de altura, com o painel de vídeo aberto ou fechado.
- Só camada de apresentação (PySide6). Testes offscreen, sem Bluetooth, câmera
  ou hardware.

## Fora do escopo

Processamento de sinais, ML, exportação, outras páginas e a sincronização de
vídeo de celular com a gravação (pendência separada).

## Verificação

Testes para: cabeçalho oculto só no Dashboard; painel de vídeo fechado por
padrão e alternado pelo botão; tabela na aba Eventos; geometria em 960 x 680.
Depois, `/verificar` e uma prévia offscreen. Atualizar `docs/orc.md` e
`docs/ai-log.md`.

## Livre para quem implementar

Nomes de widgets, larguras iniciais do painel e estilo dos cartões.
