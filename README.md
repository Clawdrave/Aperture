<div align="center">

<img src="docs/images/banner.png" alt="Aperture. Local inference for Windows. Run GGUF models, inspect tokens and compare results." width="100%">

<h1>Aperture</h1>

**Run language models on your own PC, and see how they choose every word.**

[![Version](https://img.shields.io/badge/version-1.4.2--preview-FF8A5B?style=flat-square)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-Apache%202.0-8CEFD0?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-2D6CDF?style=flat-square)](#requirements)
[![.NET](https://img.shields.io/badge/.NET-10-512BD4?style=flat-square&logo=dotnet&logoColor=white)](src/desktop)
[![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white)](src/engine)
[![llama.cpp](https://img.shields.io/badge/llama.cpp-b13145-30363D?style=flat-square)](https://github.com/ggml-org/llama.cpp/releases/tag/b13145)

[Quick start](#quick-start) · [Features](#features) · [Benchmarks](#benchmarks) · [How it works](#how-it-works) · [Contributing](CONTRIBUTING.md)

</div>

---

Aperture is a native Windows app for chatting with local GGUF models. Open the Inspector beside any chat to see token probabilities, attention, expert routing and timing. Your chats stay on your machine, and the app needs no account.

<div align="center">
<img src="docs/images/attention-arcs.png" alt="Aperture chat beside the Inspector. Arcs connect the current token to the earlier words it attended to, with alternative next tokens listed below." width="860">
<br>
<sub>Attention arcs for one token, with other likely words you can branch from.</sub>
</div>

<details>
<summary><b>Table of contents</b></summary>

- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Usage](#usage)
- [Benchmarks](#benchmarks)
- [How it works](#how-it-works)
- [Project layout](#project-layout)
- [Privacy](#privacy)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Acknowledgments](#acknowledgments)
- [License](#license)

</details>

## Features

| | |
|:--|:--|
| ![Inspector](https://img.shields.io/badge/Inspector-FF8A5B?style=flat-square&logo=target&logoColor=white) | Step through a reply token by token. See probabilities, attention arcs and the alternatives the model considered. |
| ![Branching](https://img.shields.io/badge/Branching-FF8A5B?style=flat-square&logo=git&logoColor=white) | Pick a different word and continue from there. Compare the two replies side by side. |
| ![Expert routes](https://img.shields.io/badge/Expert%20routes-2A9D8F?style=flat-square&logo=nvidia&logoColor=white) | Watch which experts a mixture-of-experts model uses, and find the slowest cache lookups. |
| ![Automatic setup](https://img.shields.io/badge/Automatic%20setup-2A9D8F?style=flat-square&logo=windows&logoColor=white) | Open a GGUF and Aperture picks its context size, GPU placement and cache from the file and your PC. |
| ![Edit](https://img.shields.io/badge/Edit-2A9D8F?style=flat-square&logo=speedtest&logoColor=white) | Save checkpoints inside long prompts so that revising a file reprocesses less of it. |
| ![Bench](https://img.shields.io/badge/Bench-2D6CDF?style=flat-square&logo=databricks&logoColor=white) | Run code, editing, recall and math tests locally, then export the results. |
| ![Tools](https://img.shields.io/badge/Tools-2D6CDF?style=flat-square&logo=powershell&logoColor=white) | Let a model work in a folder you choose. Tools are off by default, and shell commands always ask first. |

<details>
<summary><b>See expert routing</b></summary>
<br>
<div align="center">
<img src="docs/images/expert-routes.png" alt="Expert constellation in the Inspector. Each ring is a model layer and each dot is an expert selected for the current token." width="860">
</div>
</details>

> [!NOTE]
> Aperture is a preview. Chat works with any text GGUF that llama.cpp b13145 supports. Attention views need an NVIDIA GPU and a model with ordinary attention layers. They have been tested on Llama, Qwen3, Gemma 3 and Inkling.

## Requirements

**To run**

- Windows 10 or 11, x64
- An NVIDIA GPU with a driver that supports CUDA 12.4. CPU-only chat works but has only been tested by turning the GPU off on one PC.
- A GGUF model, or about 18 GB of free space for the one Aperture can download

**To build**

- [Visual Studio Build Tools](https://visualstudio.microsoft.com/downloads/) with **Desktop development with C++**, including CMake
- [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0)
- [Python](https://www.python.org/downloads/) 3.11 or later
- About 8 GB of free disk space

## Quick start

**1. Get the source**

```powershell
git clone https://github.com/Clawdrave/Aperture.git
cd Aperture
```

**2. Build the app**

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

**3. Launch it and open a GGUF**

```powershell
.\dist\Aperture\Aperture.exe
```

The first build downloads its pinned dependencies and checks each one by SHA-256. The finished folder is portable, so you can move it anywhere as long as its files stay together.

## Usage

### Choose how a model runs

Aperture reads each GGUF you open and offers only the options that suit it. Switch between them in the model menu.

| Option | Offered for | What it does |
|:--|:--|:--|
| **Auto** | Every model | Places as much as fits on the GPU. Use it as your reference. |
| **Expert cache** | Mixture-of-experts models larger than your VRAM | Keeps busy experts on the GPU |
| **Stream** | Mixture-of-experts models that also exceed most of your RAM | Reads experts directly from the SSD |
| **Echo** | Every model | Drafts from repeated text, such as code edits |
| **Edit** | Models that can't rewind their state token by token | Keeps checkpoints inside long prompts |

Set a context size in Settings if the automatic one is too small or uses too much memory.

Expert cache or Stream becomes the default when it applies. Every option except Auto can change the wording of a reply.

### Inspect a reply

1. Open the Inspector with <kbd>Ctrl</kbd>+<kbd>I</kbd> and choose **Lens → Replay**.
2. Send a short message and wait for the reply.
3. Pick a token, then choose **Inspect selection**.

Replay recomputes attention after the reply finishes, so generation itself runs without that work.

### Compare two setups

1. Open **Inspector → Lab → Bench** and run a suite.
2. Change one setting, then run the same suite again.
3. Check speed, accuracy and matching replies together before you export.

### Build to another folder

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 -Destination dist\Aperture-dev
```

<details>
<summary><b>Keyboard shortcuts</b></summary>

| Shortcut | Action |
|:--|:--|
| <kbd>Enter</kbd> | Send |
| <kbd>Shift</kbd>+<kbd>Enter</kbd> | New line |
| <kbd>Ctrl</kbd>+<kbd>N</kbd> | New chat |
| <kbd>Ctrl</kbd>+<kbd>K</kbd> | Search chats |
| <kbd>Ctrl</kbd>+<kbd>I</kbd> | Open the Inspector |
| <kbd>Ctrl</kbd>+<kbd>O</kbd> | Attach files |
| <kbd>Ctrl</kbd>+<kbd>,</kbd> | Settings |
| <kbd>Esc</kbd> | Stop generating, or close the panel |

</details>

<details>
<summary><b>Tool permissions</b></summary>

| Mode | File reads | File edits | Shell commands |
|:--|:--|:--|:--|
| **Off** (default) | Unavailable | Unavailable | Unavailable |
| **Supervised** | Automatic | Ask first | Ask first |
| **Auto-edits** | Automatic | Automatic | Ask first |

File tools stay inside the workspace folder you choose. An approved shell command can reach anything your Windows account can. Aperture refuses a short list of destructive commands, such as formatting a drive or deleting your home folder, even if you approve them.

A model must read all of an existing file before it can overwrite it. Commands stop after two minutes unless the model asks for longer, up to 30 minutes, and **Stop** ends a running command.

These checks reduce accidents. They are not a sandbox, so review each command before you allow it.

</details>

## Benchmarks

Measured on one RTX 4070 Ti SUPER with 16 GB of VRAM, one request at a time.

<div align="center">
<img src="docs/images/comparison.png" alt="On selected workloads, Aperture Edit took 24.6% less total request time and Relay decoded 4.99% faster than stock llama.cpp." width="760">
</div>

| Feature | Workload | llama.cpp b13145 | Aperture | Change |
|:--|:--|--:|--:|--:|
| **Edit** | Revising a 5,840-token prompt, Qwen3.8 27B | 97.39 s | **73.41 s** | **24.6% less time** |
| **Relay** | Coding questions with token scores on, Inkling 2 Mini | 65.47 tok/s | **68.73 tok/s** | **4.99% faster** |

These results cover repeated, selected workloads. They don't predict a general speedup for ordinary chat. Edit used about 1.3 GiB more memory at its peak.

<details>
<summary><b>Generation speed on five models</b></summary>
<br>

These runs use the stock llama.cpp backend that ships with Aperture, with Q4_K_M weights. Each speed is the median of five runs that generated 128 tokens.

<div align="center">
<img src="docs/images/speed.png" alt="Decode speed for five models with 1,024 and 8,192 input tokens. Gemma 3 4B is fastest at 167.8 tokens per second." width="760">
</div>

| Model | 1K input | 8K input | Peak VRAM |
|:--|--:|--:|--:|
| Gemma 3 4B | 167.8 tok/s | 159.8 tok/s | 3.9 GiB |
| Mistral 7B v0.3 | 123.1 tok/s | 104.0 tok/s | 7.2 GiB |
| Llama 3.1 8B | 115.1 tok/s | 98.3 tok/s | 7.5 GiB |
| Qwen3 8B | 111.3 tok/s | 93.8 tok/s | 7.7 GiB |
| Gemma 3 12B | 69.0 tok/s | 65.1 tok/s | 9.4 GiB |

Peak VRAM includes what Windows was using.

</details>

## How it works

```mermaid
flowchart LR
    UI["Desktop app<br/>C# and WPF"]
    Engine["Engine<br/>Python worker"]
    Store[("Chats, notes<br/>and settings")]
    Tools["Workspace tools"]
    Decoder["llama.cpp decoder<br/>stock or patched"]
    Model[/"Your GGUF model"/]

    UI <-->|"JSON over stdin and stdout"| Engine
    Engine <-->|"Local socket file"| Decoder
    Engine --- Store
    Engine -->|"Asks before writing"| Tools
    Model --> Decoder
    Decoder -.->|"Scores, attention, routes"| Engine
```

The app starts a private Python worker, and the worker starts the decoder that suits the selected model and view. Ordinary chat uses stock llama.cpp. The patched decoders are built from the same pinned revision and load only for the features that need them. The worker checks a patched library's hash before it loads it.

## Project layout

```text
Aperture/
├── build.ps1          Builds the portable app
├── build/             Dependency pins, native build and packaging
├── docs/images/       README artwork
└── src/
    ├── benchmarks/    GSM8K sample and its license
    ├── decoder/       Patches for llama.cpp b13145
    ├── desktop/       WPF app
    └── engine/        Chat, tools, storage and benchmarks
```

## Privacy

- Inference runs on your PC. The engine reaches the decoder through a local socket file.
- Aperture downloads a model only when you choose **Download** on the first screen.
- If you allow shell commands, those commands can use the network.
- Long chats keep their processed prompt on disk so they reopen without being read again. These files are unencrypted, can reach several gigabytes, and are deleted with the chat. Turn this off in Settings.
- Chat exports, recordings and backups are unencrypted. Look through them before you share them.

## Roadmap

- [x] Token probabilities, attention arcs and branching
- [x] Expert routing and cache timing
- [x] Local benchmarks with exportable results
- [x] In-prompt checkpoints for faster revisions
- [x] Automatic settings for any supported GGUF
- [x] Saved prompts between loads
- [ ] Installer and clean-machine testing for this version
- [ ] Wider CPU-only testing
- [ ] More model families in the Inspector
- [ ] Per-hunk approval for file edits
- [ ] Longer context tests

Have an idea? [Open a feature request](../../issues/new/choose).

## Contributing

Bug reports, model compatibility notes and focused pull requests are welcome. Start with the [contributing guide](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Report security problems [privately](SECURITY.md).

## Star history

<div align="center">
<a href="https://star-history.com/#Clawdrave/Aperture&Date">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=Clawdrave/Aperture&type=Date&theme=dark">
<img src="https://api.star-history.com/svg?repos=Clawdrave/Aperture&type=Date" alt="Star history for Aperture" width="640">
</picture>
</a>
</div>

## Acknowledgments

Aperture builds on [llama.cpp and ggml](https://github.com/ggml-org/llama.cpp), [Python](https://www.python.org/), [NumPy](https://numpy.org/), [pypdf](https://github.com/py-pdf/pypdf) and [.NET](https://dotnet.microsoft.com/). The bundled math sample comes from [GSM8K](https://github.com/openai/grade-school-math).

## License

Original Aperture work is licensed under the [Apache License 2.0](LICENSE). llama.cpp and the GSM8K sample keep their [MIT](src/decoder/LICENSE-llama.cpp) [licenses](src/benchmarks/GSM8K-LICENSE.txt). Each build includes a `THIRD-PARTY-NOTICES.txt` file for the components it bundles.

---

<div align="center">
<sub>Aperture © 2026 <a href="https://github.com/Clawdrave">@Clawdrave</a> · <a href="CHANGELOG.md">Changelog</a> · <a href="SECURITY.md">Security</a> · <a href="#aperture">Back to top</a></sub>
</div>
