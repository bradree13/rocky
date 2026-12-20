# Rocky Bridge (`rocky`)

**Rocky Bridge** turns any Android app on a connected phone or tablet into a hardened, reusable **Model Context Protocol (MCP)** server—using a **Show-Me-Once Walkthrough** instead of tedious configuration quizzes.

1. **Show Rocky how to sign in:** Open the app on your tablet and log in normally while Rocky watches each screen transition and compiles a replayable login recipe.
2. **Watch Rocky discover the app:** Rocky safely walks through the authenticated app to map every capability it offers.
3. **Approve features by safety tier:** Review each discovered feature one by one across **Tier 1 (Safe Autonomous: reading status, adding items to cart)** and **Tier 2 (Human-Gated / Pre-Approved: sending messages, completing orders)**.
4. **Generate, test & serve from one library:** Rocky builds a compact, form-factor-independent MCP bridge inside `rocky/library/`, backed by shared identities, OTP channels, and a single hardened runtime.

## Design Documents (v2 — Walkthrough-First Architecture)

- [Product Requirements Document (PRD)](docs/PRD.md)
- [Technical Design & Architecture](docs/TECHNICAL_DESIGN.md)

> **Archive Notice:** The earlier v1 CLI-interview prototype is preserved intact on branch `archive/v1-cli-prototype` and tag `v1-prototype-archive`.
