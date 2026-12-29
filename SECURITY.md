# Security policy

## Supported versions

Only the latest release and the default branch receive security fixes.

## Report a vulnerability

[Report it privately on GitHub](../../security/advisories/new). Please don't open a public issue.

Include the version, the steps to reproduce it and what an attacker could do. Remove personal data, private chats and access tokens first.

We'll work with you on a fix and agree on when to publish the details. You'll be credited unless you prefer otherwise.

## What to report

- Tools reading or writing outside the chosen workspace
- Commands or file changes that run without the required approval
- Code execution from an imported chat, document or model file
- Local data exposed to another user or over the network
- A build dependency that bypasses its checksum

Wrong or offensive model output is not a security issue by itself. Report problems in unmodified llama.cpp to [its maintainers](https://github.com/ggml-org/llama.cpp/security).

## Stay safe

Use models and documents from sources you trust. Tool approvals reduce accidents, but they are not a sandbox.
