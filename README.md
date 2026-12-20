# Rocky Bridge (`rocky`)

**Rocky Bridge** is Gotabot's Android App-to-MCP Builder, Shared Runtime SDK, and Reusable App Bridge Library.

Connect an Android phone or tablet over USB/ADB, open any Android application, answer a few questions about authentication and identity, let Rocky Bridge safely explore the app in read-only mode, select which workflow-oriented features you want exposed, and generate a form-factor-independent, tested MCP server inside the unified `rocky` monorepo.

## Design Documents

- [Product Requirements Document (PRD)](docs/PRD.md)
- [Technical Design & Architecture](docs/TECHNICAL_DESIGN.md)

## Planned Monorepo Layout

- `packages/rocky-core/` — Shared Android runtime SDK (`AndroidDevice`, `DevicePool`, re-entrant `DeviceLock`, `ViewportMetrics`, Android 16 taskbar filter, unified OTP channels & identities, MCP hygiene base)
- `packages/rocky-patterns/` — Reusable UI & vendor pattern modules (Cerner/WebView portals, React Native tabs/chats, Material inboxes, order feeds)
- `packages/rocky-builder/` — Interactive CLI & Gotabot Studio pipeline (`rocky new`, `rocky explore`, `rocky repair`, `rocky list`, `rocky serve`)
- `library/` — Shared catalog of Android app bridges (`dignity-health`, `included-health`, `form-health`, `google-voice`, `amazon-pharmacy`, and future generated apps — zero personal data in git)
