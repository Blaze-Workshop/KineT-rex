# KineT-rex CLI Reference (v1.0.0)

Complete guide to every outer `kinetrex` command on Windows (Tier 2 CUDA Hybrid and Tier 1 CPU-only).

> Tip: Always prefix commands with `kinetrex`. On Tier 1 CPU-only machines, CUDA-only presets (`qwen3.8-flash-next`, `deepseek-v4.1-coder`) are automatically hidden and blocked from pulling.

---

## Quick Overview

| Command | Purpose |
|---|---|
| `kinetrex` | Open the home screen & quick key menu |
| `kinetrex chat [model]` | Start interactive terminal chat (shorthand: `kinetrex <model>`) |
| `kinetrex serve [model]` | Start OpenAI & Anthropic compatible local API server (`127.0.0.1:8080`) |
| `kinetrex models [--all]` | List installed models (`--all` also shows downloadable presets) |
| `kinetrex pull <preset>` | Download a preset from Hugging Face (resumable, SHA-256 verified) |
| `kinetrex pack <preset>` | Build the `.ktpack` expert pack for fast NVMe SSD streaming |
| `kinetrex unpack <preset>` | Restore a slimmed GGUF back to its original full bytes |
| `kinetrex fit [model]` | Show RAM fit for all presets, or exact placement for one model |
| `kinetrex doctor [--disk]` | Check CPU, RAM, GPU, disk, power & model fit (`--disk` tests SSD speed) |
| `kinetrex ram [--clean]` | View RAM usage; `--clean` frees RAM from background apps (nothing closed) |

**Common flags (work on any command):**
- `--models-dir DIR` — use a custom folder for models
- `--plain` — plain ASCII output (in `chat`, automatically uses line-by-line mode)
- `--no-anim` — disable terminal animations / spinners
- `--version` — print version and exit
- `--help` / `-h` — show command summary

---

## 1. `kinetrex` (Home Screen)

Opens the compact interactive menu with the slanted `KineT-rex` wordmark, GPU/RAM summary, battery alert (`! ON BATTERY` if unplugged), and single-key actions:

- `c` — **chat** with your installed default model *(shown only when a model is installed)*
- `s` — **serve** local API server on `http://127.0.0.1:8080` *(shown only when a model is installed)*
- `m` — **models** (installed list; or `models --all` browse & pull if 0 models are installed)
- `d` — **doctor** machine health check
- `r` — **ram** (`kinetrex ram --clean`)
- `q` / `Esc` — quit

---

## 2. `kinetrex chat [model]`

Starts the interactive terminal chat (the **only** screen that shows the Pixel T-Rex mascot and tagline). Shorthand `kinetrex flint` is identical to `kinetrex chat flint`.

### Examples
```powershell
# Default chat (auto-picks an installed compatible model)
kinetrex chat

# Chat with a specific preset (shorthand works too)
kinetrex flint
kinetrex chat qwen4-35b --ctx 16384 --kv q8

# Disable vision projector (saves ~0.9 GB RAM expert pool and ~3% decode speed)
kinetrex chat flint --no-vision

# Simple line-by-line plain output (no fullscreen cursor movement)
kinetrex chat flint --plain --no-vision

# Attach to an already running `kinetrex serve` instance
kinetrex chat --attach 8080
kinetrex chat --attach 8080 --api-key YOUR_KEY
```

### Useful `chat` Flags
- `--ctx N` — context size in tokens (e.g. `4096`, `16384`, or `auto`)
- `--kv PROFILE` — KV cache format: `q8` (default), `f16` (exact reference), `lowloss` (K 8-bit / V 4-bit), `q4`
- `--vision` / `--no-vision` — load `mmproj-*.gguf` at start, or disable image input completely
- `--show-thinking` / `--hide-thinking` — show thinking tokens live, or hide the folded `Thought for N s` line
- `--offline` / `--no-search` — disable web search (`Alt+W`)
- `--no-save` — do not autosave chat history
- `--inline` — stay on normal terminal scrollback instead of fullscreen
- `--no-mouse` — disable mouse capture so terminal drag-select works normally
- `--session NAME` — restore/save KV slot state under `NAME`

### In-Chat Commands & Shortcuts
- Slash menu (`/`): `/clear`, `/rewind`, `/compact`, `/resume`, `/fork`, `/copy`, `/copy code`, `/kv`, `/model`, `/retry`, `/ram clean`, `/help`, `/exit`
- Shortcuts: `Alt+T` thinking · `Alt+W` web search · `Alt+V` or `@file.png` image · `Alt+R` RAM status · `Alt+K` context/KV · `Ctrl+O` fold/expand thinking · `Esc` stop · `Ctrl+C` quit

---

## 3. `kinetrex serve [model]`

Starts an OpenAI- and Anthropic-compatible local API server on `http://127.0.0.1:8080`. Raw `llama-server` logs are written quietly to `~/.kinetrex/logs/serve-*.log` by default (pass `--verbose` to stream them live). Press **`Ctrl+C`** to shut down cleanly.

### Supported Endpoints
- `GET  /v1/health` — public health check (`{"status":"ok"}`)
- `GET  /v1/models` — loaded model info
- `POST /v1/chat/completions` — OpenAI Chat Completions API (tool calling & reasoning via `--jinja`)
- `POST /v1/completions` — OpenAI legacy completions
- `POST /v1/responses` — OpenAI Responses API
- `POST /v1/messages` — Anthropic Messages API (`ANTHROPIC_BASE_URL=http://127.0.0.1:8080`)
- `POST /v1/messages/count_tokens` — Anthropic token counting
- `POST /v1/embeddings` / `/v1/rerank` — embeddings & rerank

> Note: `http://127.0.0.1:8080/v1` is an **API base URL**, not a browser web page (opening `/v1` directly returns `404` without `--auth` or `401` with `--auth`).

### Examples
```powershell
# Local API server without API key (open on 127.0.0.1 only)
kinetrex serve flint --ctx 16384 --no-vision

# Enable Bearer API key (auto-generated once, saved in ~/.kinetrex/serve.key, highlighted at start)
kinetrex serve flint --ctx 16384 --auth --no-vision

# Custom port and custom API key
kinetrex serve qwen4-35b --port 9000 --api-key my-local-key

# Stream raw engine logs to terminal for debugging
kinetrex serve flint --ctx 16384 --auth --no-vision --verbose
```

### Connecting Harnesses & Clients
- **OpenAI-compatible** (Cline, Roo Code, Continue, OpenCode, Aider, Cursor, Open WebUI, OpenAI SDK):
  - Base URL: `http://127.0.0.1:8080/v1`
  - API Key: value printed under `key` if using `--auth`, otherwise any dummy string (e.g. `sk-local`)
- **Anthropic-compatible** (Claude Code, Anthropic SDK):
  - `ANTHROPIC_BASE_URL=http://127.0.0.1:8080`
  - `ANTHROPIC_API_KEY=<your-key-or-dummy>`

> Note: Runs `--parallel 1` (single slot) to preserve VRAM/RAM headroom, so parallel subagent requests queue sequentially.

---

## 4. `kinetrex models [--all]`

Shows models installed in your models folder (searches up to 2 directory levels deep, so nested shards like `IQ3_XXS/` are detected automatically).

```powershell
# Installed compatible models only
kinetrex models

# Installed models + downloadable presets for your hardware tier
kinetrex models --all
```

In **Tier 1 CPU-only mode**, CUDA-only presets are hidden even if files exist on disk, and compact CPU variants (such as `inkling-2-mini` `9.8 GB`) are shown instead.

---

## 5. `kinetrex pull <preset>`

Downloads a model preset from Hugging Face with parallel resumable chunks and SHA-256 verification.

```powershell
kinetrex pull flint
kinetrex pull inkling-2-mini
kinetrex pull flint --no-verify   # skip SHA-256 check after download
```

---

## 6. `kinetrex pack <preset>` & `kinetrex unpack <preset>`

Converts MoE expert weights into a lossless `.ktpack` file for fast unbuffered NVMe SSD streaming.

```powershell
# Build .ktpack (keeps original GGUF)
kinetrex pack flint

# Build .ktpack and slim GGUF for ~1x disk usage (lossless, reversible)
kinetrex pack flint --slim

# Restore a slimmed GGUF back to its original full bytes
kinetrex unpack flint
kinetrex unpack flint --keep-pack
```

---

## 7. `kinetrex fit [model]`

Previews memory placement **without loading the model**.

```powershell
# Overview of RAM fit across all presets compatible with your hardware
kinetrex fit

# Detailed placement card for one specific model
kinetrex fit flint
kinetrex fit qwen4-35b --ctx 16384 --kv q8
```

---

## 8. `kinetrex doctor [--disk] [-v]`

Runs a compact machine readiness check: CPU (`AVX2`/`AVX-512`), RAM & expert pool estimate, GPU (or CPU-only tier), disk space & NVMe tier, power/battery status, power plan, and model fit bars.

```powershell
# Fast compact check
kinetrex doctor

# Also benchmark random 2 MiB unbuffered SSD reads (prefers .ktpack)
kinetrex doctor --disk

# Extra diagnostics (apps using RAM/VRAM, FlashAttention kernels, engine check)
kinetrex doctor --disk -v
```

---

## 9. `kinetrex ram [--clean]` *(Windows-only)*

Inspects Windows memory lists (`in use`, `modified`, `standby`, `free`) and biggest RAM consumers. `--clean` trims background apps' working sets and flushes the modified list so your expert pool has more room. **Nothing is closed or killed.**

```powershell
# View RAM breakdown and top processes
kinetrex ram

# Reclaim RAM from background apps (prompts once for admin rights; falls back to user apps if declined)
kinetrex ram --clean

# Protect specific programs from trimming
kinetrex ram --clean --protect chrome.exe,Code.exe

# Tuning options
kinetrex ram --top 12 --min-mib 128
```

> Note: `chat` and `serve` already run a silent safe RAM clean at launch (pass `--no-free-ram` to skip once).

---

## Extra Engine Flags (after `--`)

Any flags after `--` are passed straight to the underlying engine:

```powershell
kinetrex serve flint --ctx 16384 -- --temp 0.2
```
