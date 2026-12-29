# Changelog

Notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Automatic setup for any supported GGUF. Aperture reads the file and picks context size, placement, cache and applicable options.
- Expert cache, Stream, Echo, Edit, Relay, Replay, Live and Microscope for models without a built-in preset
- Processed prompts saved to disk for long chats and restored after a restart or model switch
- Processed prompts are also saved after 20 quiet seconds, so a crash loses little
- A context size setting for models you open
- A clear error for split models with missing files, and for draft or add-on GGUFs

### Changed

- Thread counts follow the CPU's performance cores instead of a fixed 8
- Built-in presets keep their measured placement on a single 16 GB GPU and are fitted automatically on other cards, or when loading fails
- Up to 24 tool rounds per turn, raised from 6
- Automatic context size accounts for layers that only see a recent window, so models such as Inkling get far more context
- Expert cache and Stream store context memory in 8 bits to leave the GPU more room
- Shell commands may run for up to 30 minutes when the model asks, with a default of two minutes instead of a fixed 60 seconds. Long output keeps its beginning and end.
- File reads return more text when the model's context is larger

### Fixed

- A model could overwrite a file it had only partly read. It must now read all of it first.
- Command warnings missed short forms such as `ri -r -fo`. Recursive deletes of a drive, home or system folder are now refused in every form Aperture recognizes.
- Stop now ends a running shell command and everything it started
- File reads reported no remaining lines after cutting text off. They now stop at a whole line and say where to continue.
- Reaching the tool limit no longer changes the start of the prompt, so the conversation is not read again

## [1.4.2-preview] - 2026-12-28

First public source layout.

### Added

- Recall grid with nine lookups across three depths and three input lengths
- ARC-Challenge import in Bench
- Benchmarks for any local text GGUF in Ambient mode
- Compaction of completed tool exchanges within a long turn
- Detection of repeated tool output

### Changed

- Original Aperture work is now licensed under Apache 2.0 instead of CC BY-SA 4.0

### Known limits

- Windows x64 only, with no installer for this version
- CPU-only use and clean-machine setup have not been validated
- Inspector views and speed profiles support specific models
