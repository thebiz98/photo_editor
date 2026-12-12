# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Offline native Windows 11 ARM64 and Linux desktop app (PySide6-Essentials / Qt6, Pillow, NumPy, ONNX Runtime) for portrait matting, ID/passport photo retouching, physical-size cropping, perspective straightening, and 1:1 print layout on A4/Letter/photo paper. `PLAN.md` is the original spec; `README.md` documents features and presets.

## Commands

Always use the project venv interpreter (`venv/` is git-ignored, created by `install.bat`).

```bat
install.bat                                   :: create venv, install deps, download models, SAC smoke test
.\venv\Scripts\python.exe download_models.py  :: fetch ONNX weights into models/ (skips files already >10 MB)
.\venv\Scripts\python.exe main.py             :: run the app (PhotoStudio.bat runs it via pythonw, no console)

:: Tests (unittest, headless via QT_QPA_PLATFORM=offscreen set inside the test files)
.\venv\Scripts\python.exe -m unittest discover -s tests
.\venv\Scripts\python.exe -m unittest tests.test_ui_modularity
.\venv\Scripts\python.exe -m unittest tests.test_ui_modularity.TestUIModularity.test_theme_compilation_and_section_overrides
```

Linux equivalents (venv lives outside the repo at `~/venvs/photo_editor`, override with `PHOTO_STUDIO_VENV`):

```bash
./install.sh                                                  # create venv, install deps, download models, smoke test
./PhotoStudio.sh                                              # run the app
~/venvs/photo_editor/bin/python -m unittest discover -s tests # tests
```

There is no linter or build config; PyInstaller bundling (`--onedir`, `--add-data "models;models"`) is documented in README.

## Hard constraints (from PLAN.md)

- **No network at runtime.** `main.py`, `engine.py`, `rescaler.py` etc. must never make network calls; only `download_models.py` downloads. Models live in `models/{rmbg14,modnet,superres}/model.onnx` (git-ignored).
- **No web stack** (Gradio/FastAPI/uvicorn) in the native app — Smart App Control blocks unsigned C-extensions. `wsl/` is a legacy Gradio version; don't modify it unless asked.
- **No freehand brush.** Matte cleanup is only morphological Edge Choke (erosion) + Edge Feather (blur).
- Segmentation inference runs **synchronously on the main thread** wrapped in `QApplication.setOverrideCursor(Qt.WaitCursor)` / `try…finally restoreOverrideCursor()`. The only background thread is `SuperResWorker` (QThread) in `main.py` for Real-ESRGAN.
- ONNX sessions use `CPUExecutionProvider` only.

## Architecture

**Core (Qt-free, pure PIL/NumPy) modules:**
- `engine.py` — `SegmentationEngine` (lazy ONNX sessions + alpha-matte cache keyed by image hash & model, so slider changes don't re-run inference), `apply_lighting`, `refine_alpha`, `composite_backdrop`, and `process_image_pipeline(full_img, roi_box, roi_mode, params)`. `roi_mode` is `"whole"` or `"patch"` (process only inside ROI and paste back). A module-level `GLOBAL_SEGMENTATION_ENGINE` is shared.
- `transforms.py` — geometry, homography solver, perspective warp (used by Straighten/Extract).
- `rescaler.py` — Lanczos rescale with 4096 px safety ceiling, `SuperResolutionEngine` (Real-ESRGAN 2x).
- `printer.py` — `PAPER_SIZES` (portrait mm dims; landscape swaps them), `generate_sheets()` multi-page 300-DPI shelf bin-packing (returns pages, placed, too-large count; caches resized items on the queue dict as `_resized`), QPrinter 0-margin printing that draws each sheet at exact physical size, and multi-page PNG/PDF export.

**State model — `workspace.py`:** each loaded photo is a `PhotoWorkspace` with its own image layers and settings:
- `orig_initial` (pristine load) → `orig` → `baked` (committed edits, input to the pipeline) → `processed` (live pipeline output shown on canvas).
- `RetouchState` (sliders/AI settings; `to_engine_params()` builds the pipeline `params` dict) and `CropState` (roi, quad pins, preset, unit, crop_mode, rescale).
- Per-workspace undo history of `UndoSnapshot`s. Destructive geometry ops (crop, extract, rotate, rescale, commit) must `push_undo` first. `commit_retouch()` bakes `processed` into `baked` and resets retouch sliders.

**UI:**
- `main.py` — `PhotoStudioApp(QMainWindow)` is the controller. It wires panel signals to handlers, keeps the current workspace in sync (`_sync_ui_to_workspace`, `_load_workspace_to_ui` when switching photos; `_block_signals` guards against re-renders during UI loading), and `_trigger_render()` runs the pipeline on `ws.baked` and updates the canvas. Tab 2 is `print_studio.PrintStudioTab`.
- `canvas.py` (`InteractiveCanvas`, a QGraphicsView: zoom/pan, ROI box, perspective quad, keyboard nudging) uses interactive items from `canvas_items.py`.
- `ui/panels/` — self-contained panels (workspace list, canvas toolbar, crop & straighten, AI background, lighting, rescale). Panels expose Qt `Signal`s and `values()`/`load_values()`-style methods; they don't touch workspaces or the engine directly — the controller in `main.py` does.
- `ui/primitives/` — reusable widgets (`AppButton` with variants, `SectionBox`, `LabeledSlider`, `NoWheel*` inputs that ignore scroll unless focused, etc.).
- `ui/theme/` — frozen-dataclass design tokens (`tokens.py`), `STUDIO_DARK_THEME` (`themes.py`), and `build_stylesheet(theme)` which generates the full QSS. Styling is selected via dynamic properties (`variant`, `tone`, `section`, `zone`) set through `set_widget_props`, not object-name selectors; per-section overrides go in `ThemeConfig.sections` keyed by `SectionBox.section_id`. `styles.py` is only a compatibility facade.

Tests in `tests/` drive `main.PhotoStudioApp` end-to-end headlessly; `test_ui_modularity.py` also asserts theme/QSS output, so changes to stylesheet generation or panel wiring should be checked against it.
