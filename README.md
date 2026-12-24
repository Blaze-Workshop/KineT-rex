# KineT-rex (Public Open-Core Layer)

**Run 26B–280B Mixture-of-Experts models locally on ordinary Windows laptops (4 GB GPU or CPU-only).**

- **Website & Benchmarks:** https://kinet-rex.pages.dev/
- **Open-Core Source (this repo):** https://github.com/Blaze-Workshop/KineT-rex
- **Compiled Windows Installers & Releases:** https://github.com/Blaze-Workshop/KineT-rex/releases
- **Documentation, Benchmarks & Issue Tracker:** https://github.com/Blaze-Workshop/KineT-rex-Docs
- **Instagram (Demos & Updates):** https://www.instagram.com/blaze_workshop/
- **CLI Commands Guide:** [CLI_REFERENCE.md](./CLI_REFERENCE.md)
- **Model Weights & CDN Mirror (Hugging Face):** https://huggingface.co/Blaze-Workshop

## Open-Core Architecture

KineT-rex follows a clean open-core split so every user-facing terminal surface, chat interaction, configuration parser, RAM cleaner, and web-search adapter can be independently audited, while the proprietary native inference runtime and planner ship as standalone compiled Windows binaries:

### Included in this repository (Apache-2.0 License)

- **`tools/kinetrex/kt_*.py` (14 UI & Shell Modules):**
  - `kt_chat.py` — Interactive full-screen & inline streaming terminal chat client (`/kv`, `/ram clean`, `/rewind`, `/compact`, `/copy`, `Alt+W` web search, `Alt+T` thinking, `Alt+V` / `@file.png` images, slash autocomplete)
  - `kt_screen.py` & `kt_vt.py` — Virtual terminal screen model, pinned composer/status regions, and scrollback/resize renderer
  - `kt_ui.py` & `kt_console.py` — ANSI theme/glyph engine and Windows console input/mouse handling
  - `kt_md.py`, `kt_code.py`, `kt_smooth.py` — Streaming Markdown renderer, multi-language syntax highlighter, and frame-paced token smoother
  - `kt_image.py` — Local image & clipboard attachment helper
  - `kt_search.py` — Explicit opt-in web search (`Alt+W`) with zero background network traffic
  - `kt_ram.py` — Safe idle-app memory inspection and working-set trimming
  - `kt_job.py`, `kt_config.py`, `kt_reload.py` — Windows Job Object lifecycle cleanup, `config.toml` schema validation, and dev live-reload watcher
- **`tools/kinetrex/tests/`:** Standalone `pytest` suite covering chat layout, Markdown/code lexing, VT100 screen rendering, session state, search parsing, config validation, and the real Windows ConPTY (`conpty.py`) test harness.
- **`packaging/`:** Third-party open-source attributions (`THIRD_PARTY_NOTICES.md`) and the binary distribution EULA (`LICENSE-BINARY.txt`).

### Distributed as Precompiled Binaries (Releases)

- The native x86_64 CPU (`AVX2 / AVX-512`) and NVIDIA CUDA inference runtime, hardware planner, and out-of-core `.ktpack` packing format are closed-source binaries bundled inside the free standalone Windows installers (`KineT-rex-v1.0.2-Setup-CUDA.exe`, `KineT-rex-v1.0.2-Setup-Legacy.exe`, and `KineT-rex-v1.0.1-Setup-CPU.exe`).
- Download verified installers, SHA-256 checksums, and VirusTotal report links from [GitHub Releases](https://github.com/Blaze-Workshop/KineT-rex/releases/tag/v1.0.2).

### Latest Release (`v1.0.2` CUDA & Legacy Beta · `v1.0.1` CPU-Only)

| Edition | Installer | Size | SHA-256 | VirusTotal |
| --- | --- | --- | --- | --- |
| **CUDA (13.5)** | `KineT-rex-v1.0.2-Setup-CUDA.exe` | `559.38 MiB` (`586,551,972` B) | `af2d343e90d7c99f0520bc81cb1833be2bce3de9fae77119cea88067b8638966` | [Report](https://www.virustotal.com/gui/file/af2d343e90d7c99f0520bc81cb1833be2bce3de9fae77119cea88067b8638966) |
| **Legacy Beta (CUDA 12.8)** | `KineT-rex-v1.0.2-Setup-Legacy.exe` | `527.97 MiB` (`553,613,080` B) | `6d61a742b5e246c4134e308559d69efe7155dc55f89317d1db25425de57eebe6` | [Report](https://www.virustotal.com/gui/file/6d61a742b5e246c4134e308559d69efe7155dc55f89317d1db25425de57eebe6) |
| **CPU-Only** | `KineT-rex-v1.0.1-Setup-CPU.exe` | `48.77 MiB` (`51,138,232` B) | `2d83d19f01631ba00429a7e6a9a338d84f461e041d88562addeb8b8011c665b2` | [Report](https://www.virustotal.com/gui/file/2d83d19f01631ba00429a7e6a9a338d84f461e041d88562addeb8b8011c665b2) |

## Running the Standalone Test Suite

Requires Python 3.11+ on Windows:

```powershell
python -m pip install -r tools/kinetrex/tests/requirements.txt
python -X utf8 -m pytest tools/kinetrex/tests
```

## Licensing

- Source code in this repository (`tools/kinetrex/`) is licensed under the **Apache License 2.0** — see [LICENSE](./LICENSE).
- Precompiled KineT-rex Windows installers and native engine binaries are governed by [packaging/LICENSE-BINARY.txt](./packaging/LICENSE-BINARY.txt) and [packaging/THIRD_PARTY_NOTICES.md](./packaging/THIRD_PARTY_NOTICES.md).
