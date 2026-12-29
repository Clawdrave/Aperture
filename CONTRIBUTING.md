# Contributing to Aperture

Thanks for helping. Small, focused changes are the easiest to review.

## Before you start

- Search the existing issues first.
- Open an issue before a large change, a new dependency or a new decoder patch.
- Report security problems through the [security policy](SECURITY.md), not a public issue.

## Set up

Install the [build requirements](README.md#requirements), then fork and clone the repository.

```powershell
git clone https://github.com/your-username/Aperture.git
cd Aperture
powershell -ExecutionPolicy Bypass -File build.ps1
```

The build ends by starting the packaged worker and every decoder. Remove `dist` or pass a new `-Destination` to build again.

## Make a change

| Area | Where to work | What to check |
|:--|:--|:--|
| Interface | `src/desktop` | Keyboard use, resizing and long text |
| Engine | `src/engine` | Existing chats still open and tools still ask for approval |
| Decoder | `src/decoder` | The patch applies to the pinned llama.cpp revision and stock output is compared |
| Build | `build` | A build from an empty `.work` folder succeeds |

- Follow the style of the file you are editing.
- Update the README or changelog when behavior changes.
- Pin new downloads by version and SHA-256.
- For performance claims, include the hardware, model, settings, number of runs and a stock comparison.

## Keep private data out

Don't commit model weights, chats, logs, tokens or local paths. Check screenshots for names and private conversations.

## Open a pull request

Explain what changed, why, and how you tested it. By contributing, you agree to license your work under the [Apache License 2.0](LICENSE). Changes derived from llama.cpp keep its MIT license.
