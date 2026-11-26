# Dashboard ML Layout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Mostrar microfone, sEMG e IMU com clareza no Dashboard ML, sem sobreposição.

**Architecture:** Mudança só na camada de apresentação. A janela oculta o cabeçalho no Dashboard; a tela ganha a aba Eventos, barras de controle de largura total e um painel de vídeo recolhível ao lado da linha do tempo.

**Tech Stack:** Python >=3.11, PySide6 (Qt Widgets), `unittest` offscreen.

**Spec:** `docs/superpowers/specs/2026-11-26-dashboard-layout-design.md`

## Global Constraints

- Na janela de 960 x 680 px nada se sobrepõe e a linha do tempo mantém altura >= 300 px, com o vídeo aberto ou fechado.
- Painel de vídeo fechado por padrão; carregar `.mat` com `.mp4` não o abre; o estado não é persistido.
- Não alterar processamento, ML, exportação nem outras páginas.
- Docstrings Google; textos da interface em português.
- Testes sem Bluetooth, câmera, hardware ou escrita nas configurações reais do usuário.
- Commit somente se o usuário pedir.
- Teste: `$env:QT_QPA_PLATFORM = 'offscreen'; .venv\Scripts\python.exe -m unittest discover -s tests -p test_orc_analysis_screen.py -v`

## Review Focus

- Nome de arquivo muito longo no resumo: a janela não alarga além de 960 px (Task 3).
- "Puxar sessão atual" sem vídeo depois de uma sessão com vídeo: o botão volta a "🎬 Vídeo" (Task 2).
- `.mp4` inexistente ou vazio: o botão não ganha ● (Task 2).
- "Trocar classe" e "Remover" na aba Revisar após clicar um rótulo na linha do tempo: agem naquele rótulo, mesmo com a tabela em outra aba (Task 3).
- Sair do Dashboard por outra página: o cabeçalho volta (Task 1).

---

### Task 1: Ocultar o cabeçalho no Dashboard

**Files:**
- Modify: `src/tiresias_workstation/presentation/main_window.py` (`_select_navigation`)
- Test: `tests/test_orc_analysis_screen.py` (novo)

**Interfaces:**
- Produces: módulo de teste com `setUpClass` (QApplication + `apply_light_theme`) e um `setUp` que substitui `orc_analysis_screen.QSettings` por um `QSettings` INI em diretório temporário. `MainWindow` é criada como em `test_orc.test_shell_navigation_guards_and_optional_preview`, com `FakeController` de `test_device_discovery_screen`, sem acionar scan.

- [ ] **Step 1: Teste que falha**

```python
def test_header_hidden_only_on_dashboard(self):
    window = self.window()
    window._orc_analysis_button.click()
    self.assertTrue(window._connection_header.isHidden())
    window._devices_button.click()
    self.assertFalse(window._connection_header.isHidden())
```

- [ ] **Step 2:** Rodar o comando de teste. Esperado: FAIL no primeiro `assertTrue`.
- [ ] **Step 3:** Em `_select_navigation`, a visibilidade passa a ser `selected is not self._orc_analysis_button`.
- [ ] **Step 4:** Rodar o teste. Esperado: PASS.

### Task 2: Estado do vídeo no player

**Files:**
- Modify: `src/tiresias_workstation/presentation/orc_webcam.py` (`OrcWebcamPlayer`)
- Test: `tests/test_orc_analysis_screen.py`

**Interfaces:**
- Produces: `OrcWebcamPlayer.video_changed = Signal(bool)`, emitido por `load_video` bem-sucedido (`True`) e por `clear_video` (`False`); `has_video() -> bool`; slot público `pause() -> None` (substitui `_pause_video`).

- [ ] **Step 1: Testes que falham** (com um player falso em `_player`, via `MagicMock`, para não iniciar multimídia)

```python
def test_player_reports_video_state(self):
    player = OrcWebcamPlayer()
    player._player = MagicMock()
    player._player.duration.return_value = 0
    seen = []
    player.video_changed.connect(seen.append)
    self.assertFalse(player.load_video(self.tmp / "missing.mp4"))
    empty = self.tmp / "empty.mp4"; empty.touch()
    self.assertFalse(player.load_video(empty))
    video = self.tmp / "take.mp4"; video.write_bytes(b"x")
    self.assertTrue(player.load_video(video))
    self.assertTrue(player.has_video())
    player.clear_video()
    self.assertFalse(player.has_video())
    self.assertEqual(seen, [True, False])

def test_player_pause_stops_playback(self):
    player = OrcWebcamPlayer()
    player._player = MagicMock()
    player.pause()
    player._player.pause.assert_called_once()
```

- [ ] **Step 2:** Rodar. Esperado: FAIL (`video_changed` não existe).
- [ ] **Step 3:** Implementar as interfaces; documentar o sinal na seção `Signals:` da classe; encurtar o título do cartão para `"🎬 Vídeo"` para o painel caber ao lado dos gráficos.
- [ ] **Step 4:** Rodar. Esperado: PASS.

### Task 3: Novo layout da tela

**Files:**
- Modify: `src/tiresias_workstation/presentation/orc_analysis_screen.py` (`_build_ui`, `_build_review_tab`, `_build_label_controls`, `_card`, `_apply_dataset`, docstring do módulo)
- Modify, só se a geometria exigir: `src/tiresias_workstation/presentation/theme.py`
- Test: `tests/test_orc_analysis_screen.py`

**Interfaces:**
- Consumes: `video_changed`, `has_video`, `pause` (Task 2).
- Produces: abas `"Revisar"`, `"Eventos"`, `"Machine Learning"`, `"Exportar"`; `self.video_toggle_button` (checável, texto `"🎬 Vídeo"` ou `"🎬 Vídeo ●"`); `self.review_split` (`QSplitter` horizontal, não recolhível: linha do tempo | `video_player`).

Estrutura:
- Linha de título: `title`, `open_mat_button`, `pull_live_button`, `dataset_info_label` (política horizontal `Ignored`, quebra de linha, tooltip com o texto completo). Subtítulo removido.
- Aba Revisar, de cima para baixo: barra de seleção (`selection_label`, `metrics_caption`, `reset_zoom_button`, `video_toggle_button`); barra de rótulo em uma linha (`class_combo`, editar, rotular, trocar, remover); `review_split`; os quatro cartões em uma única linha, com valores separados por `" · "` e quebra de linha.
- A dica de roda/botão direito/Del vira tooltip de `timeline`.
- Aba Eventos: `feature_table`.

- [ ] **Step 1: Testes que falham** (`self.dataset()` monta um `OrcAnalysisDataset` sintético de 10 s com arrays NumPy; `self.screen()` cria a tela)

```python
def test_tabs_and_events_table(self):
    screen = self.screen()
    self.assertEqual([screen.tabs.tabText(i) for i in range(screen.tabs.count())],
                     ["Revisar", "Eventos", "Machine Learning", "Exportar"])
    self.assertTrue(screen.tabs.widget(1).isAncestorOf(screen.feature_table))

def test_double_click_on_event_returns_to_review(self):
    screen = self.screen()
    screen._apply_dataset(self.dataset(segments=[OrcLabeledSegment(1.0, 2.0, "Repouso")]), None)
    screen.tabs.setCurrentIndex(1)
    screen.feature_table.cellDoubleClicked.emit(0, 0)
    self.assertEqual(screen.tabs.currentIndex(), 0)
    self.assertEqual(screen.timeline.current_selection(), (1.0, 2.0))

def test_remove_acts_on_label_clicked_in_timeline(self):
    screen = self.screen()
    screen._apply_dataset(self.dataset(segments=[
        OrcLabeledSegment(1.0, 2.0, "Repouso"), OrcLabeledSegment(3.0, 4.0, "Repouso")]), None)
    screen.timeline.segment_selected.emit(1)
    screen.delete_label_button.click()
    self.assertEqual([s.start_s for s in screen._dataset.segments], [1.0])

def test_video_panel_closed_by_default_and_toggles(self):
    screen = self.screen()
    self.assertTrue(screen.video_player.isHidden())
    self.assertEqual(screen.video_toggle_button.text(), "🎬 Vídeo")
    screen.video_player.video_changed.emit(True)
    self.assertTrue(screen.video_player.isHidden())
    self.assertEqual(screen.video_toggle_button.text(), "🎬 Vídeo ●")
    screen.video_toggle_button.click()
    self.assertFalse(screen.video_player.isHidden())
    with patch.object(screen.video_player, "pause") as pause:
        screen.video_toggle_button.click()
    pause.assert_called_once()
    self.assertTrue(screen.video_player.isHidden())
    screen.video_player.video_changed.emit(False)
    self.assertEqual(screen.video_toggle_button.text(), "🎬 Vídeo")

def test_minimum_window_geometry(self):
    window = self.window()
    window._orc_analysis_button.click()
    screen = window.orc_analysis_screen
    screen._apply_dataset(self.dataset(name="gravacao_" * 20 + ".mat"), None)
    window.resize(960, 680)
    window.show()
    for opened in (False, True):
        screen.video_toggle_button.setChecked(opened)
        self.app.processEvents()
        self.assertEqual((window.width(), window.height()), (960, 680))
        self.assertGreaterEqual(screen.timeline.height(), 300)
        self.assert_no_overlap(screen.tabs.widget(0))
```

`assert_no_overlap(page)` percorre os widgets visíveis de cada layout dentro de `page` e verifica que os retângulos de irmãos não se intersectam e que `height() >= minimumSizeHint().height()`. Com `TIRESIAS_UI_PREVIEW_DIR` definido, o teste de geometria salva `dashboard-closed.png` e `dashboard-video.png`.

- [ ] **Step 2:** Rodar. Esperado: FAIL nos nomes das abas e em `video_toggle_button`.
- [ ] **Step 3:** Implementar a estrutura acima. Ligações: `video_toggle_button.toggled` mostra o player ou chama `pause()` e o oculta; `video_player.video_changed` atualiza o texto; `feature_table.cellDoubleClicked` vai para a aba 0 e chama `_on_table_row_changed` para a linha.
- [ ] **Step 4:** Rodar. Esperado: PASS.

### Task 4: Verificação, prévia e documentação

**Files:**
- Modify: `docs/orc.md`, `docs/ai-log.md`, `context_prompt.md` (apenas a pendência de sobreposição, se afetada)

- [ ] **Step 1:** Rodar o teste novo com `TIRESIAS_UI_PREVIEW_DIR` apontando para o scratchpad e inspecionar as duas imagens: três faixas visíveis, nada cortado.
- [ ] **Step 2:** Rodar `/verificar`. Esperado: compileall e testes com código 0; `git diff --check` limpo.
- [ ] **Step 3:** Atualizar a seção do Dashboard em `docs/orc.md` e registrar em `docs/ai-log.md`: objetivo, arquivos, parâmetros antes/depois (abas, visibilidade do vídeo e do cabeçalho), PySide6 na versão instalada, impacto em firmware/gateway (nenhum), verificações executadas, validação com gravação real pendente.
