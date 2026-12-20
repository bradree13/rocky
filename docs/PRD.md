# Rocky Bridge — Product Requirements Document (PRD)

**Product:** Rocky Bridge (`rocky` — Android App-to-MCP Builder, Shared Runtime & App Bridge Library)  
**Repository:** `bradree13/rocky` (`/Users/brad/dev/skullcreak/rocky`)  
**Team:** Gotabot  
**Author:** Brain (CEO & Chief Strategist)  
**Date:** December 19, 2026 *(Rev 3.0 — Rocky Bridge Monorepo Library, Shared Identity/OTP Registry & Dec 19 Android 16 Tablet Lessons)*  
**Status:** Approved — Ready for Phase 1 Implementation  
**Companion Document:** [Technical Design & Architecture](TECHNICAL_DESIGN.md)

---

## 1. Executive Summary

Between December 2 and December 19, 2026, the Gotabot team built and maintained **five custom Android MCP servers** (`dignity-health-app`, `included-health-app`, `form-health-app`, `Google-Voice`, and `amazon-pharmacy`) across **five separate GitHub repositories** totaling **20,080 lines of Python**. While this proved that ADB + UIAutomator2 unlocks closed mobile ecosystems that lack public APIs (healthcare portals, pharmacies, carrier/SMS apps), the December 19 migration to an **800×1280 Android 16 tablet** exposed two fatal scaling bottlenecks:

1. **Repo-Per-MCP Sprawl & Fleet Drift:** Moving four servers to a single new tablet resolution required **+847 lines of hand-tuned patches across 4 repositories** in one morning (`wally`, `mountain`, `flowers`, `stockton`)—while the fifth server (`boucher`) was **left behind** with stale `app_current()`, hardcoded pixel bounds, and broken tablet taskbar filtering. **35–45% of every repo is duplicated plumbing.**
2. **Configuration & Credential Duplication:** Usernames, emails, profile names (`"Brad"`), Gmail OAuth token paths (`~/.google-mcp/tokens/bradree13.json`), and Google Voice stdio launch commands are copy-pasted across multiple repositories and environment variable prefixes.

**Rocky Bridge** replaces bespoke repo-per-app craftsmanship with a **single unified monorepo (`rocky`)** containing:
1. A hardened shared runtime (**`rocky-core`**) and reusable UI pattern library (**`rocky-patterns`**),
2. A browsable, manifest-first **`library/`** of Android app bridges (with zero personal data committed to git),
3. A shared local **Identity & Auth Channel Registry** (`~/.config/rocky/config.yaml`) where users define their profiles and email/SMS/TOTP code sources **once** and reuse them across every app, and
4. An interactive builder (**`rocky-builder`**) where a user plugs an Android phone or tablet into the computer (or Gotabot's dedicated mini PC), opens any app, answers 2–4 questions, lets Rocky Bridge safely explore the UI in read-only mode, checks off desired workflow-oriented features, and receives a **form-factor-independent, tested, Gotabot-registered MCP bridge** in under 20 minutes.

> **Strategic Thesis:** Every closed consumer, healthcare, financial, and IoT ecosystem ships an Android app even when it refuses to offer a public API. By unifying all Android bridges inside **`rocky`** on Gotabot's dedicated mini PC + tablet host, **any Android app becomes a reliable, reusable, AI-controllable MCP server in minutes.**

---

## 2. Audit of Existing Android MCP Servers (Baseline — Dec 19, 2026)

A full source-level audit of `/Users/brad/dev/skullcreak/` covers all **five legacy Android UIAutomator2 MCP repositories**, including the four Android 16 tablet migration commits shipped on December 19, 2026 (`0293afb`, `ae2fc12`, `c1cd42b`, `0d41798`, `83b87d6`).

### 2.1 Comparative Inventory

| Legacy Repo | MCP Server | Android Package | UI Rendering Stack | Auth / Entry Archetype | OTP Channel | Android 16 Tablet Status (Dec 19) | Tools | Total LOC |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| `boucher` | `dignity-health-app` | `org.dignityhealth.healthelife.chw_ca.play` | Hybrid Native + Cerner WebView | Email + Password + Gmail 2FA | Gmail OAuth (`gmail_otp.py`) | **Unmigrated** (stale `app_current()`, `systemui`-only filter, hardcoded `y<=2460`/`x<1200`) | 12 | 4,056 |
| `flowers` | `included-health-app` | `com.grandroundshealth.m` | Hybrid Native Tabs + WebView | Email + Password + Unlock CTA | None | **Migrated** (`0d41798`: launcher filter, dynamic toolbar/bottom bounds, `dumpsys` focus) | 13 | 4,190 |
| `mountain` | `form-health-app` | `co.formhealth` | React Native (`testID` -> `resource-id`) | Passwordless Email OTP | Gmail OAuth (`gmail_otp.py`) | **Migrated** (`c1cd42b`: launcher filter, prefix row IDs, collapsed vitals toggle, `dumpsys` focus) | 13 | 4,766 |
| `stockton` | `Google-Voice` | `com.google.android.apps.googlevoice` | Native Material + Jetpack Compose | Pre-authenticated OS Google Account | None (serves *as* OTP provider) | **Migrated** (`83b87d6`: Compose visual sort, back-anchored header, 24h timestamps) | 7 | 2,650 |
| `wally` | `amazon-pharmacy` | `com.amazon.mShop.android.shopping` | Super-App + Lazy Chromium WebView + Profile Picker | Deep Link (`pharmacy.amazon.com/dashboard`) -> Profile -> SMS OTP | MCP-to-MCP `Google-Voice` stdio client | **Migrated** (`0293afb` + `ae2fc12`: tablet deep-link bypass, dynamic WebView bounds, detail-match retry, 24h OTP freshness) | 7 | 4,418 |
| **Total** | **5 Servers** | **5 Packages** | **Native / Compose / RN / WebView / Super-App** | **5 Distinct Flows + Deep Link** | **Gmail + Google Voice MCP** | **4 Migrated / 1 Drifted (`boucher`)** | **52** | **20,080** |

### 2.2 Ten Critical Lessons Learned (Dec 2–19, 2026)

1. **Hardcoded Pixel Coordinates Break Across Form Factors (Phone/HiDPI -> 800×1280 Tablet):** Fixed pixel bounds (`bounds[1] >= 200`, `<= 1810`, `<= 2360`, `width >= 600`, `x >= 350`) broke immediately on the 800×1280 tablet. All layout filtering must derive bounds dynamically from viewport/toolbar/nav-bar geometry and proportional ratios.
2. **Android 16 Tablet Taskbar Breaks `com.android.systemui`-Only Filtering:** Android 16 tablets inject persistent launcher taskbar nodes (`com.android.launcher3`, `nexuslauncher`, `sec.android.app.launcher`) into every XML hierarchy dump, breaking loading detection and screen parsing in `flowers`, `mountain`, and `boucher`.
3. **Tablet Form-Factor Gates Can Be Bypassed via Android Deep Links (`ACTION_VIEW`):** Amazon's main app displays *"Pharmacy is not yet supported on tablet"*, yet `am start -a android.intent.action.VIEW -d https://pharmacy.amazon.com/dashboard <pkg>` opens full Pharmacy store mode directly.
4. **24-Hour vs. 12-Hour Device Clocks Break OTP Freshness & Chat Parsers:** The new Android 16 tablet defaulted to 24-hour time (`14:05` instead of `2:05 PM`), breaking both `stockton` chat timestamp parsing and `wally` OTP freshness checks.
5. **Jetpack Compose XML Node Order Changes Across Screen Sizes:** Compose reordered XML headers on 800×1280 (`stockton`), requiring visual `(y, x)` sorting and horizontal alignment to anchor landmarks (like the `Navigate up` button).
6. **Progressive Disclosure Toggles Hide Key Datasets:** Form Health collapsed Weight History behind a *"Show Weight History"* toggle (`mountain c1cd42b`). Explorers and flows must safely expand read-only disclosure toggles.
7. **Detail Drilldowns Need Identity Verification & Retry:** Tapping scrolled WebView cards in `wally` occasionally opened the wrong item; adding `_detail_matches_medication` with return-and-retry prevented silent wrong-record reads.
8. **Explicit Container Prefix IDs Beat Geometric Card Heuristics:** Switching `mountain` appointments to `home-appointment-section-row-*` (while excluding `modify-btn`) improved cross-resolution reliability dramatically.
9. **Repo-Per-MCP Creates Unsustainable Drift & Identity Sprawl:** Five repos meant five virtualenvs, five copies of `device.py`, duplicated Gmail/Google-Voice credentials, and `boucher` falling behind on tablet fixes.
10. **Dedicated Mini PC Multi-Tablet Topology & MCP Hygiene:** Gotabot runs on a dedicated mini PC hosting Gotabot + Home Assistant + multiple connected Android tablets **without local AI inference**. Multiple bridges sharing tablets require per-serial **ADB `DeviceLock`** (with re-entrant lease handoff), **package-aware multi-tablet routing**, **local deterministic PHI redaction** prior to cloud LLM calls, **OS-portable secret storage**, and strict **MCP schema & transport hygiene** (simple flat schemas, `CallToolResult(isError=True)`, `stderr`-only stdio logging, server-side enforced approval gates).

---

## 3. Target Users & Deployment Context

| Persona / Environment | Context | Primary Need |
| :--- | :--- | :--- |
| **Gotabot Owner on Dedicated Mini PC (Primary)** | Runs Gotabot + Home Assistant + 1–N connected Android tablets (e.g., 800×1280 Android 16 tablets) on a dedicated mini PC using cloud LLMs (no local AI on mini PC). | Define personal identities & OTP channels **once**, browse already-built bridges in `rocky/library/`, or plug in a tablet and forge a new app bridge in minutes—all running cleanly from one `rocky` workspace without ADB collisions. |
| **Gotabot Engineer / Contributor** | Maintains existing bridges and adds reusable UI patterns (`rocky-patterns`) or new app specs (`library/`). | Single monorepo, one virtualenv, shared runtime fixes that immediately upgrade all apps, zero personal credentials in git, and fast `rocky repair` when Play Store updates ship. |

---

## 4. Product Goals & Non-Goals

### 4.1 Goals (v1)

1. **Single Monorepo & Browsable App Library (`rocky/library/`):** Eliminate repo-per-MCP sprawl. Store all official and newly created Android app bridges in `rocky/library/` (with an optional `~/.config/rocky/library/` local overlay for private apps) indexed by `library/index.yaml` (`rocky list`), sharing one `uv` workspace and reusable `rocky-patterns`.
2. **Define Identities & Auth Code Sources Once:** Provide a clean local `~/.config/rocky/config.yaml` schema separating **OTP Channels** (Gmail OAuth, Google Voice bridge, Android notification shade, TOTP), **User Identities** (`display_name`, `email`, `username`, `phone`, default OTP channels), **Connected Tablets**, and minimal 3–5 line **App Bindings**—with zero personal data committed to git.
3. **10x Faster Android Bridge Creation:** Reduce time-to-working MCP bridge (auth + 3–5 workflow-oriented tools + multi-resolution golden tests + MCP registration) from **1–2 days** to **under 20 minutes**, with manifest-first `spec.yaml` apps requiring minimal or zero custom Python.
4. **Form-Factor Independence by Construction:** Every bridge in `library/` must run across phones and 800×1280 Android 16 tablets with **zero hardcoded pixel bounds**, **automatic launcher taskbar filtering**, and **12h/24h clock support**.
5. **Zero-Destructive-Side-Effects Exploration:** Guarantee autonomous UI exploration strictly navigates read-only surfaces (including safe read-only disclosure toggles) and **never** submits forms, sends messages, places orders, deletes data, or logs out.
6. **Strict MCP Standards & Cloud-LLM Privacy:** Enforce Gotabot's Dec 17 MCP standards (workflow-oriented tools, simple flat tool schemas without recursive `$ref`/complex `oneOf`/`anyOf`, `CallToolResult(isError=True)` domain errors with actionable recovery hints, server-side enforced auth/approval gates, pagination, least-privilege read-only default, `stderr`-only stdio transport) and deterministic local PHI/PII redaction before any cloud LLM prompt.
7. **Full Legacy Consolidation:** Migrate all five legacy repos (`boucher`, `flowers`, `mountain`, `stockton`, `wally`) into `rocky/library/` (starting with `dignity-health`, `amazon-pharmacy`, and `google-voice` in Phase 1 to immediately close `boucher`'s Android 16 tablet gap).

### 4.2 Non-Goals (Deferred Beyond v1)

- **iOS / XCUITest support** (Android ADB + UIAutomator2 only in v1).
- **Rooted device / Frida / MITM TLS interception** (standard non-root Android Accessibility / UIAutomator2 + `ACTION_VIEW` deep links only).
- **Automated CAPTCHA solving or anti-bot bypass** (pause cleanly for Human-in-the-Loop completion).
- **Local GPU/LLM hosting on the mini PC** (cloud LLM synthesis paired with strict local deterministic PHI redaction is primary; local OpenAI-compatible endpoints remain optional).
- **Canvas-only game / DRM `FLAG_SECURE` automation** (detected in Stage 1 preflight and flagged as unsupported/limited).

---

## 5. Core User Journeys

### Journey 1: One-Time Identity & Auth Channel Setup (`rocky init`)

1. User runs `rocky init` once on their Mac or dedicated mini PC.
2. Rocky Bridge creates `~/.config/rocky/config.yaml` and initializes the encrypted local secret vault (or macOS Keychain).
3. User defines one or more **OTP Channels** (e.g., `gmail_brad` -> `~/.google-mcp/tokens/bradree13.json`, `sms_google_voice` -> built-in `google-voice` bridge, `sms_tablet_notif` -> tablet notification shade) and **Identities** (e.g., `brad` with display name, email, phone, and default email/SMS OTP channels).
4. Every existing bridge in `rocky/library/` and every newly forged bridge automatically inherits these identities and OTP channels without re-entering emails, token paths, or Google Voice launch commands.

### Journey 2: Connect Tablet & Forge a New Bridge (`rocky new`)

1. **Connect & Open:** User connects an Android tablet/phone via USB/ADB, unlocks it, opens the target Android app, and runs `rocky new`.
2. **Auto-Detect & Library Check:** Rocky Bridge profiles the device (serial, Android API, `wm size`, 12h/24h clock, taskbar presence) and foreground app (`package`, `activity`, UI stack). If `library/index.yaml` already has a bridge for that package, Rocky Bridge offers to **bind & run it immediately** (or repair/extend it) instead of duplicating work!
3. **2-Keypress Identity & Auth Interview:**
   - *Which identity?* -> `[1] brad (bradree13@gmail.com)`
   - *How do you enter & log in?* -> Pre-authenticated / Email+Password / Email+Password+2FA / Passwordless OTP / Deep-Link or Sub-App + Profile + OTP / Manual HITL
   - *(Optional)* *Deep-link URL to jump straight in or bypass tablet banners?*
   - *Which OTP channel?* -> Auto-defaults to `brad`'s configured `gmail_brad` or `sms_google_voice`!
4. **Live Auth Verification:** Captures redacted auth/OTP/error screens and the **Authenticated Shell Fingerprint** (pausing for HITL on CAPTCHA/biometrics).
5. **Safe Autonomous Read-Only Exploration:** Crawls tabs, drawers, lists, safe read-only disclosure toggles (*"Show Weight History"*), and representative detail screens—strictly blocked from any destructive or form-submit action by the Two-Layer Firewall.
6. **Workflow Feature Selection:** Displays discovered **workflow-oriented** capabilities (`READ` defaults vs. `WRITE` opt-in, confidence score, reusable `rocky-patterns` match). User selects desired tools and confirms server-side `confirm=True` safety gates for writes.
7. **Grounded Generation, Validation & Registration:** Compiles `library/<app>/spec.yaml` (plus thin `flows/*.py` only when manifest primitives aren't sufficient), updates `library/index.yaml`, validates zero hallucinated selectors / zero hardcoded pixels / simple MCP schemas / zero `stdout` writes, runs multi-resolution + 12h/24h + taskbar-noise `pytest`, optionally runs live read-only smoke verification (max 3 repair iterations), and registers `rocky serve <app>` in `mcp_config.json` / Gotabot.

### Journey 3: Browse & Activate Existing Bridges (`rocky list` / `rocky enable <app>`)

1. User runs `rocky list` to view every bridge in `library/` (e.g., `dignity-health`, `included-health`, `form-health`, `google-voice`, `amazon-pharmacy`).
2. User runs `rocky enable amazon-pharmacy --identity brad` to bind the app in `~/.config/rocky/config.yaml` and register `rocky serve amazon-pharmacy` into Gotabot—ready in seconds with zero code generation.

### Journey 4: Guided Repair After App Update or Tablet Swap (`rocky repair <app>`)

1. User runs `rocky repair dignity-health` with the tablet connected.
2. Rocky Bridge runs live read-only smoke tests, identifies broken screens/selectors, captures fresh redacted XML fixtures for the new layout/version, updates `library/dignity-health/spec.yaml` and fixtures, re-runs `pytest`, and produces a clean git diff.

---

## 6. Functional Requirements

### FR-1: Unified Monorepo Library & Catalog (`library/`)
- **FR-1.1:** Store all built-in and newly created app bridges inside `rocky/library/<slug>/`, indexed by `library/index.yaml` and discoverable via `rocky list`.
- **FR-1.2:** Support an optional local user overlay directory (`~/.config/rocky/library/<slug>/`) for private/experimental bridges without polluting git.
- **FR-1.3:** Support **manifest-first bridges** (`spec.yaml` + fixtures, 0 Python required for standard list/detail/dashboard apps) with an optional Python plugin escape hatch (`flows/*.py`) for complex apps.
- **FR-1.4:** Provide reusable UI & vendor pattern modules in `packages/rocky-patterns/` (e.g., Cerner/WebView portals, React Native tabs/chats, Material inboxes, order feeds) that both legacy migrations and newly forged apps inherit.
- **FR-1.5:** Serve any bridge via one command (`rocky serve <app>`) or multiple bridges via a consolidated multi-app gateway (`rocky serve --apps a,b,c`) from the single `rocky` virtualenv.

### FR-2: Shared Identity, Credential & OTP Channel Registry
- **FR-2.1:** Maintain personal runtime configuration strictly outside git in `~/.config/rocky/config.yaml` with four top-level registries: `otp_channels`, `identities`, `devices`, and `apps`.
- **FR-2.2:** Define reusable **OTP Channels** once: `gmail_oauth`, `rocky_bridge_sms` (calling `library/google-voice` directly under re-entrant `DeviceLock`), `android_notification` (`dumpsys notification`), `totp`, and `manual_hitl`.
- **FR-2.3:** Define reusable **User Identities** (`display_name`, `full_name`, `username`, `email`, `phone`, `default_email_otp`, `default_sms_otp`) supporting multi-user households.
- **FR-2.4:** Store secrets exclusively in the OS-portable secret backend (encrypted local vault on Linux mini PC, macOS Keychain on Mac, env var fallback)—never in `library/`, `spec.yaml`, or git.

### FR-3: Multi-Tablet Discovery, Preflight & App Profiling
- **FR-3.1:** Support 1-to-N connected Android devices (`adb devices -l`), with explicit device binding in `config.yaml` and **package-aware auto-routing** (`DevicePool`) across attached tablets.
- **FR-3.2:** Use Android 16/17 safe `dumpsys` inspection exclusively (`dumpsys window`, `dumpsys activity activities`, `dumpsys power`, `dumpsys trust`, `wm size`, `pm path`); never invoke `u2.d.info` or trust stale `u2.app_current()`.
- **FR-3.3:** Profile display resolution, density, API level, 12h/24h clock setting, launcher taskbar packages, foreground app/version, and UI stack (`native`, `compose`, `react_native`, `webview_hybrid`, `flutter`, `opaque_canvas`).

### FR-4: Guided Auth, Entry Intent & Live Trace Capture
- **FR-4.1:** Support all 6 authentication & entry archetypes: `pre_authenticated`, `email_password`, `email_password_otp`, `passwordless_otp`, `subapp_or_deeplink_profile_otp`, and `sso_or_manual_hitl`.
- **FR-4.2:** Support optional **Deep-Link / `ACTION_VIEW` Intent Entry** (`entry_intent_url`) to jump directly into sub-apps and bypass tablet-unsupported splash banners.
- **FR-4.3:** Handle both **12-hour and 24-hour timestamps** uniformly across all OTP freshness checks and chat parsers.

### FR-5: Safe Autonomous Read-Only Exploration
- **FR-5.1:** Explore authenticated apps under a bounded crawl budget (default: 25 screens / 3 minutes, instant `Ctrl+C` pause/resume).
- **FR-5.2:** Enforce the **Two-Layer Destructive-Action Firewall** (deterministic denylist + form-boundary stop + LLM safety veto) guaranteeing 0% unintended write actions.
- **FR-5.3:** Automatically filter Android 16 launcher taskbar packages (`SYSTEM_PACKAGES` + `*launcher*`), dismiss benign autofill/GMS/Chrome overlays, and expand safe read-only progressive-disclosure toggles (*"Show Weight History"*, *"Upcoming"* / *"Past"*).

### FR-6: Workflow Feature Proposal, Grounded Codegen & Static Validation
- **FR-6.1:** Propose **workflow-oriented MCP tools** (not 1:1 UI tap wrappers) defaulting to least-privilege read-only access, with server-side enforced `confirm=True` gates on any opt-in write tool.
- **FR-6.2:** Run a mandatory **Static AST & Schema Validator** before tests that hard-rejects:
  - Hallucinated `resource_id` / `screen_id` references absent from captured XML / `spec.yaml`.
  - Hardcoded pixel viewport bounds (`bounds[1] <= 1810`, `width >= 600`, etc.) or `com.android.systemui`-only checks.
  - Complex/recursive MCP JSON schemas (`$ref` recursion, deeply nested `oneOf`/`anyOf`).
  - Any `print()` / `stdout` logging calls.
  - List-to-detail flows missing detail identity verification (`open_detail_verified`) or write tools missing server-side `confirm` enforcement.

### FR-7: Automated Multi-Condition Testing & Bounded Self-Repair
- **FR-7.1:** Auto-generate redacted XML golden fixtures and `pytest` suites covering: screen detection with injected Android 16 launcher taskbar noise, cross-resolution scaling (800×1280 tablet + 1200×1920 phone), and 12h/24h timestamp fuzzing.
- **FR-7.2:** Support optional live read-only smoke verification with a bounded 3-iteration self-repair loop and `rocky repair <app>` for Play Store update healing.

---

## 7. Non-Functional Requirements

| Category | Requirement |
| :--- | :--- |
| **Security & PHI/PII Privacy** | Local deterministic PHI/PII redaction scrubs passwords, SSNs, DOBs, emails, phone numbers, Rx numbers, patient names, and clinical notes into format-preserving synthetic placeholders before *any* cloud LLM call or git-tracked fixture save. Zero personal config enters `rocky/library/`. |
| **MCP Schema & Transport Hygiene** | Flat, simple tool input schemas (no recursive `$ref` or complex `oneOf`/`anyOf`); domain failures returned via `CallToolResult(isError=True)` with actionable recovery hints; server-side enforced auth & write-approval gates (never relying solely on advisory tool annotations); zero `stdout` log pollution (`stderr`-only); hard per-tool timeouts with guaranteed `DeviceLock` release; Origin validation + OAuth 2.1 when Streamable HTTP is enabled. |
| **Form-Factor Portability** | Bridges must run cleanly across 800×1280 Android 16 tablets and phone resolutions in both 12h and 24h locales with zero hardcoded pixel bounds. |
| **Multi-Tablet Concurrency** | Per-serial cross-process `DeviceLock` prevents screen-stealing collisions while supporting re-entrant lease handoff (e.g., `amazon-pharmacy` -> `google-voice`). |
| **Performance** | `rocky init` < 1 min; Preflight < 5s; Auth trace < 30s; 25-screen read-only crawl < 3 min; Codegen + `pytest` < 90s. |

---

## 8. Acceptance Criteria (v1 Definition of Done)

1. **Core + Shared Registry Ready:** `rocky-core` passes unit tests covering Android 16/17 `dumpsys`, taskbar filtering, `ViewportMetrics`, `open_url()`, 12h/24h `time_utils`, re-entrant `DeviceLock`, `~/.config/rocky/config.yaml` identity/OTP resolution, and MCP schema/transport hygiene.
2. **Legacy Consolidation & `boucher` Fix:** `dignity-health` (`boucher`), `amazon-pharmacy` (`wally`), and `google-voice` (`stockton`) live inside `rocky/library/`, run from the single `rocky` workspace via `rocky serve <app>`, pass live tests on the **800×1280 Android 16 tablet**, and reduce combined app-specific LOC by `> 60%`.
3. **End-to-End Forging Proof:** Running `rocky new` against a net-new Android app on the 800×1280 tablet uses an existing identity/OTP channel from `~/.config/rocky/config.yaml`, produces a bridge in `library/` (`< 850 LOC`) passing static validation + multi-resolution/12h-24h/taskbar-noise `pytest` + live read-only smoke verification in `< 20 minutes`.
4. **Safety & Privacy Audit:** Destructive-Action Firewall achieves **0% unintended write taps** on a 100-screen adversarial suite; PHI redactor leaks **0 raw personal identifiers** into `library/` or cloud LLM payloads.

---

## 9. Phased Delivery Roadmap

| Phase | Scope | Key Outcome |
| :--- | :--- | :--- |
| **Phase 1: `rocky-core`, Shared Identity Registry & First 3 Library Bridges** | Scaffold `rocky` `uv` workspace; build `rocky-core` + `rocky init` (`~/.config/rocky/config.yaml` identities/OTP channels/vault) + `rocky serve` / `rocky list`. Migrate **`dignity-health` (`boucher`)**, **`amazon-pharmacy` (`wally`)**, and **`google-voice` (`stockton`)** into `rocky/library/`. | Single monorepo live on Android 16 tablet; `boucher` tablet drift fixed; shared `brad` identity + `gmail_brad` / `sms_google_voice` channels eliminate credential duplication; `DeviceLock` handoff verified. |
| **Phase 2: Explorer, Firewall, PHI Redactor & `rocky-patterns`** | Build `rocky-builder` Stages 1–3 (`profiler`, `auth_interview`, read-only `explorer` with Two-Layer Firewall & safe disclosure toggles, local PHI `redactor`, `app_graph.json`) and extract initial `rocky-patterns` modules. | Safe, private, tablet-aware UI discovery on any connected Android app. |
| **Phase 3: Manifest-First Codegen, Static Guards & `rocky repair`** | Build Stages 4–5 (workflow feature proposer, manifest-first `spec.yaml` interpreter + XML-grounded flow synthesizer, AST validator rejecting hardcoded pixels / `systemui`-only / complex schemas / `stdout`, multi-resolution & 12h/24h golden `pytest`, live smoke + 3-iter repair, `rocky repair`, atomic registration). | End-to-end 15-minute Android App -> library bridge assembly line. |
| **Phase 4: Complete Migration & Gotabot Web UI** | Migrate `included-health` (`flowers`) and `form-health` (`mountain`) into `rocky/library/`; integrate Rocky Bridge onboarding, catalog browser, and repair wizard into Gotabot's Web UI on the dedicated mini PC. | 100% of Android bridges unified in `rocky/library/`; legacy per-app repos archived; self-service onboarding live in Gotabot. |
