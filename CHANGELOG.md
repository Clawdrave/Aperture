# Changelog

Notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Automatic setup for any supported GGUF. Aperture reads the file and picks context size, placement, cache and applicable options.
- Expert cache, Stream, Echo, Edit, Relay, Replay, Live and Microscope for models without a built-in preset
- Processed prompts saved to disk for long chats and restored after a restart or model switch
- A clear error for split models with missing files, and for draft or add-on GGUFs

### Changed

- Thread counts follow the CPU's performance cores instead of a fixed 8
- Built-in presets keep their measured placement on a single 16 GB GPU and are fitted automatically on other cards, or when loading fails
- Up to 24 tool rounds per turn, raised from 6
- File reads return more text when the model's context is larger

### Fixed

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
