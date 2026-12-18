# Third-Party Notices for KineT-rex v1.0.0

KineT-rex bundles or incorporates the following third-party software components.
All trademarks are the property of their respective owners.

---

## 1. llama.cpp & ggml

- License: MIT License
- Copyright (c) 2023-2026 The ggml authors
- Repository: https://github.com/ggml-org/llama.cpp

```text
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. gguf / gguf-py

- License: MIT License
- Copyright (c) 2023 Georgi Gerganov

```text
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 3. Bundled Python Runtime & Libraries

The standalone `kinetrex.exe` executable is compiled with Nuitka and bundles
runtime components from:

- **CPython 3.11** -- Python Software Foundation License Version 2 (PSF-2.0)
- **NumPy** -- BSD 3-Clause License (Copyright (c) 2005-2026, NumPy Developers)
- **PyYAML** -- MIT License (Copyright (c) 2017-2021 Ingy dot Net, Copyright (c) 2006-2016 Kirill Simonov)
- **tqdm** -- Mozilla Public License 2.0 (MPL-2.0) / MIT License
- **psutil** -- BSD 3-Clause License (Copyright (c) 2009, Giampaolo Rodola)
- **Pillow** -- MIT-CMU / HPND License (Copyright (c) 1997-2011 by Secret Labs AB, Copyright (c) 1995-2011 by Fredrik Lundh, Copyright (c) 2010-2026 by Jeffrey A. Clark and contributors)
- **Nuitka** -- Apache License 2.0 (Copyright (c) 2026 Kay Hayen and Nuitka Contributors)

---

## 4. Windows Installer & System Runtimes

- **Inno Setup 6** -- Inno Setup License (Copyright (c) 1997-2026 Jordan Russell; Portions Copyright (c) 2000-2026 Martijn Laan)
- **Microsoft Visual C++ 2015-2022 Redistributable (x64)** -- Microsoft Software License Terms (Copyright (c) Microsoft Corporation)
- **NVIDIA CUDA Toolkit Redistributables (CUDA Edition only)**:
  `cudart64_13.dll`, `cublas64_13.dll`, `cublasLt64_13.dll` -- NVIDIA CUDA Toolkit EULA (Attachment A Redistributable Software; Copyright (c) NVIDIA Corporation)
