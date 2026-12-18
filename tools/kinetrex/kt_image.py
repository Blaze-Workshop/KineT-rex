"""kt_image - an image for the chat (Alt+V pastes the one on the clipboard, @file.png names a file). Two readers:
  vision   the model sees the picture: make its long side at most 768 px and give it as a data URL (Pillow). Needs the vision projector, and loading that restarts the server
  ocr      Windows reads the text in it (Windows.Media.Ocr, through powershell.exe: nothing to install, no model, about half a second) and the text goes with the question. A screenshot
           of text (the usual one) costs ~300 tokens that way, and nothing is restarted

  formats  png, jpg/jpeg, webp in; png out for a picture with text or sharp edges (a screenshot: kept lossless for reading), jpeg for a photo. WebP is
           always re-encoded (llama-server's image loader does not read it)
  tokens   a vision model with 16-pixel patches merged 2x2 sees one token per 32x32 pixels: (w/32) x (h/32), each side rounded to the nearest 32 like the model's own resize (measured on Qwen3.8: 768x394 -> 288 tokens, 768x230 -> 168)
  mmproj   the vision projector is a separate file next to the model (mmproj-*.gguf); without it the model cannot see, and the chat refuses images
"""

import base64
import io
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path

FORMATS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_SIDE = 768
PATCH = 32
WINDOWS = os.name == "nt"

OCR_PS = r"""param([string]$Path)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) {
    $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $t.Wait(-1) | Out-Null
    $t.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { [Console]::Error.WriteLine('no OCR language'); exit 3 }
$res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$res.Lines | ForEach-Object { $_.Text }
"""


class ImageError(Exception):
    """an image that cannot be used; the message is one line for the user"""


def find_mmproj(model_path):
    """the vision projector of a model file: mmproj-*.gguf in the same folder whose name starts like the model's (at least 6 characters in common, so a projector of
    another model that shares the folder is not taken; the best match if several), else None"""
    folder = Path(model_path).parent
    stem = Path(model_path).name.lower()
    best, best_n = None, 0
    for p in sorted(folder.glob("mmproj*.gguf")):
        n = len(os.path.commonprefix([p.name.lower().replace("mmproj-", "", 1), stem]))
        if n > best_n:
            best, best_n = p, n
    return best if best_n >= 6 else None


def tokens_for(w, h, patch=PATCH):
    """the tokens an image costs: one per 32x32 pixels, each side rounded to the nearest multiple (at least one), as the Qwen-VL resize does"""
    return max(1, round(w / patch)) * max(1, round(h / patch))


def load(path, max_side=MAX_SIDE):
    """the image as the model gets it: {"name", "path", "w0", "h0", "w", "h", "tokens", "mime", "url", "kib"}; ImageError when it cannot be used"""
    p = Path(str(path).strip().strip('"')).expanduser()
    if p.suffix.lower() not in FORMATS:
        raise ImageError(f"{p.name}: only png, jpg and webp images can be sent")
    if not p.is_file():
        raise ImageError(f"no image at {p}")
    try:
        from PIL import Image
    except ImportError:
        raise ImageError("images could not be decoded (Pillow is unavailable)") from None
    try:
        im = Image.open(p)
        im.load()
    except Exception as e:
        raise ImageError(f"{p.name} could not be read as an image ({type(e).__name__})") from None
    w0, h0 = im.size
    if max(w0, h0) > max_side:
        k = max_side / max(w0, h0)
        im = im.resize((max(1, round(w0 * k)), max(1, round(h0 * k))), Image.LANCZOS)
    photo = p.suffix.lower() in (".jpg", ".jpeg")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    buf = io.BytesIO()
    if photo:
        im.save(buf, "JPEG", quality=90)
        mime = "image/jpeg"
    else:
        im.save(buf, "PNG", optimize=True)
        mime = "image/png"
    data = buf.getvalue()
    w, h = im.size
    return {"name": p.name, "path": str(p), "w0": w0, "h0": h0, "w": w, "h": h, "tokens": tokens_for(w, h), "mime": mime,
            "url": f"data:{mime};base64," + base64.b64encode(data).decode("ascii"), "kib": len(data) // 1024}


def find_refs(text):
    """the @file.png references in a message: (text without them, [paths]). A path with spaces is written @"my pics/a.png" (in quotes); punctuation right after an
    unquoted path (a question mark, a comma) stays in the text; a word that is not an image file name (an e-mail address, @someone) stays text"""
    import re
    paths = []

    def take(m):
        quoted, bare = m.group(1), m.group(2)
        if quoted is not None:
            path, trail = quoted, ""
        else:
            path = bare.rstrip("?!,;:.)]}'\"")
            trail = bare[len(path):]
        if Path(path).suffix.lower() in FORMATS:
            paths.append(path)
            return trail
        return m.group(0)
    rest = re.sub(r'(?<![\w.])@(?:"([^"]+)"|(\S+))', take, text)
    return " ".join(rest.split()) if paths else text, paths


def ocr_tokens(text):
    """about what a text costs the model (a screenshot of a terminal: ~3.2 characters a token)"""
    return max(1, round(len(text) / 3.2))


def ocr(path, timeout=60):
    """the text in a picture, read by Windows' own OCR engine: {"name", "path", "kind": "ocr", "text", "lines", "tokens", "seconds"}. ImageError when it cannot (not Windows, no OCR
    language installed, a picture Windows cannot decode)"""
    p = Path(str(path).strip().strip('"')).expanduser()
    if p.suffix.lower() not in FORMATS:
        raise ImageError(f"{p.name}: only png, jpg and webp images can be sent")
    if not p.is_file():
        raise ImageError(f"no image at {p}")
    if not WINDOWS:
        raise ImageError("reading the text of a picture is for Windows (Windows.Media.Ocr)")
    script = Path(tempfile.gettempdir()) / "kinetrex_ocr.ps1"
    try:
        if not script.exists() or script.read_text(encoding="utf-8") != OCR_PS:
            script.write_text(OCR_PS, encoding="utf-8")
    except OSError as e:
        raise ImageError(f"could not write the reader of pictures ({e})") from None
    t0 = time.perf_counter()
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Path", str(p)], capture_output=True, timeout=timeout,
                           creationflags=0x08000000)  # (no window)
    except FileNotFoundError:
        raise ImageError("powershell.exe was not found: Windows' OCR is reached through it") from None
    except subprocess.TimeoutExpired:
        raise ImageError(f"reading {p.name} took more than {timeout} s") from None
    if r.returncode == 3:
        raise ImageError("Windows has no OCR language installed (Settings, Time & language, Language & region: add a language with 'optical character recognition')")
    if r.returncode != 0:
        err = (r.stderr.decode("utf-8", errors="replace").strip().splitlines() or ["no message"])[0][:140]
        raise ImageError(f"{p.name}: Windows could not read it ({err})")
    lines = [ln.rstrip() for ln in r.stdout.decode("utf-8-sig", errors="replace").splitlines() if ln.strip()]
    text = "\n".join(lines)
    return {"name": p.name, "path": str(p), "kind": "ocr", "text": text, "lines": len(lines), "tokens": ocr_tokens(text), "seconds": round(time.perf_counter() - t0, 1)}


def describe(img, prefill_tps=None):
    """one line about an attached image: name, size (and what it was), the tokens it costs, how long reading it takes at the measured prompt speed"""
    if img.get("kind") == "ocr":
        return f"image {img['name']}: text read in {img['seconds']} s, {img['lines']} lines, ~{img['tokens']} tokens"  # (the cost of reading ~100 tokens is not worth a number)
    size = f"{img['w']}x{img['h']}" + (f" (from {img['w0']}x{img['h0']})" if (img["w"], img["h"]) != (img["w0"], img["h0"]) else "")
    eta = f", ~{img['tokens'] / prefill_tps:.0f} s to read at {prefill_tps:.0f} t/s" if prefill_tps else ""
    return f"image {img['name']}: {size}, ~{img['tokens']} tokens{eta}"


def message(text, images):
    """the user message with images, as the OpenAI chat API (and llama-server) takes it"""
    if not images:
        return text
    read = [im for im in images if im.get("kind") == "ocr"]
    seen = [im for im in images if im.get("kind") != "ocr"]
    for im in read:  # (the text of a picture goes in the text of the question)
        text += (f"\n\n[Text read from the picture '{im['name']}' by OCR. You are not shown the picture itself, and the text can have small mistakes:\n"
                 f"{im['text'] or '(no text found)'}\n]")
    if not seen:
        return text
    return [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": im["url"]}} for im in seen]


def env_max_side(cfg=None):
    try:
        return int((cfg or {}).get("max_side") or os.environ.get("KT_IMAGE_MAX_SIDE") or MAX_SIDE)
    except ValueError:
        return MAX_SIDE
