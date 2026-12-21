# Rocky Bridge v2 — Product Requirements Document (PRD)

**Product:** Rocky Bridge (`rocky` — Walkthrough-First Android App-to-MCP Builder & Shared Library)  
**Repository:** `bradree13/rocky` (`/Users/brad/dev/skullcreak/rocky`)  
**Team:** Gotabot  
**Author:** Brain (CEO & Chief Strategist)  
**Date:** December 20, 2026 *(v2.2 — Markdown Playbooks, Antigravity Direct Replay & SHA-Pinned Fast-Path Lockfiles)*  
**Status:** Approved & In Active Implementation (Phase 0, Phase 1, Phase 2 & Phase 3 Complete)  
**Companion Document:** [Technical Design & Architecture](TECHNICAL_DESIGN.md)  
**Archived Prototype:** `archive/v1-cli-prototype` (tag `v1-prototype-archive`)

---

## 1. Executive Summary & Why We Reset

The v1 prototype of Rocky Bridge proved the shared runtime (`rocky-core`), Android 16 tablet adaptability, and unified monorepo library—but its **user experience was inverted**: it forced users through a developer-style questionnaire about auth archetypes, OTP internals, and deep links *before* touching the app, and it split capabilities into a crude binary ("Read" vs. "Write") that didn't match how people actually trust an AI assistant with real apps.

**Rocky Bridge v2 flips the experience completely to "Show Me Once, Then Let Me Discover, Then Ask Me What to Build":**

1. **Walkthrough-First Sign-In Recording:** Instead of answering technical questions about how an app logs in, the user simply opens the app on their Android tablet/phone and **signs in normally while Rocky watches**. Rocky captures every screen, tap, input field, profile selection, and 2FA/OTP step automatically—then asks only 1–2 plain-English confirmation questions strictly about what it *actually saw* (e.g., *"I saw a 6-digit verification code screen—did it come from Email or Text?"*).
2. **Autonomous App Feature Discovery:** Once inside the authenticated app, Rocky walks through the application safely in read-only mode to map every screen, workflow, and action the app provides.
3. **Feature-by-Feature Approval Split Into Two Clear Safety Tiers:**
   - **Phase A — Tier 1 (Safe Autonomous Features):** Actions an AI agent can perform freely without human interruption—including **reading status/data** (order status, medications, appointments, messages, prices, balances) **AND safe, reversible staging actions** (such as **adding products to a shopping cart**, saving drafts, or applying search filters).
   - **Phase B — Tier 2 (Human-Gated / Pre-Approved Commitments):** External or irreversible actions—such as **sending messages**, **completing checkout / placing an order**, **booking/canceling appointments**, or **requesting prescription refills**. Every Tier 2 feature requires either **live user intervention** (agent prepares everything up to the final button, pauses for approval) or an **explicit server-side pre-approval policy** (e.g., pre-approved recipient or spending limit).
4. **Unified Library & Shared Profiles:** Every generated bridge lives cleanly inside the single `rocky/library/` monorepo, shares one hardened runtime and reusable pattern library, and inherits personal identities & email/SMS auth-code sources defined once in `~/.config/rocky/config.yaml`.

> **Core Product Principle:** Never make a user explain in a form what they can show you on their tablet in 15 seconds—and never let an AI commit money or external messages without explicit human approval or pre-approval.

---

## 2. Target User & Deployment Context

- **Primary User:** Gotabot owner operating **Gotabot + Home Assistant + 1–N Android tablets (e.g., B-Tab, 800×1280 Android 16)** on a dedicated mini PC (without hosting local AI models on the mini PC; cloud LLM calls receive strictly locally PHI-redacted data).
- **Hardware Reality Learned from Production Fleet (`boucher`, `flowers`, `mountain`, `stockton`, `wally`):**
  - Bridges must work seamlessly across arbitrary resolutions (phones and 800×1280 tablets) with **zero hardcoded pixel coordinates**.
  - Must strip Android 16 persistent launcher taskbars (`launcher3`, `nexuslauncher`, `sec.android.app.launcher`).
  - Must handle **12-hour and 24-hour** system clocks, Jetpack Compose XML reordering, Chromium WebView lazy trees, tablet-unsupported splash banners (`ACTION_VIEW` deep links), and multiple tablets sharing ADB safely (`DeviceLock`).

---

## 3. Product Goals & Non-Goals

### 3.1 Goals (v2)

1. **Zero-Jargon Sign-In Capture:** A user can teach Rocky how to log into *any* Android app simply by signing in on the device once while Rocky observes every screen transition and synthesizes a replayable `LoginRecipe`.
2. **Autonomous App Capability Discovery:** Rocky walks through the signed-in app safely (never committing destructive/external actions during discovery) and builds a clear, human-readable catalog of everything the app can do.
3. **Interactive Feature-by-Feature Approval (Tier 1 vs. Tier 2):** Rocky walks through each discovered feature and asks the user whether to implement it—cleanly separating:
   - **Tier 1 (Safe Autonomous):** Reading status/records + safe reversible staging (e.g., adding items to cart).
   - **Tier 2 (Intervention / Pre-Approved):** Sending messages, completing orders, booking/canceling appointments, submitting refills—each bound to a server-side approval or pre-approval policy.
4. **Two-Phase Implementation Delivery:**
   - **Build Phase 1 (Safe Tier 1 First):** Immediately generates, tests, and verifies all approved **Tier 1** safe features so the user gets immediate value with zero risk.
   - **Build Phase 2 (Gated Tier 2 Second):** Implements approved **Tier 2** features—using optional Show-Me-Once demonstration right up to (without tapping) the final Send/Order button—and enforces server-side HITL approval / pre-approval gates.
5. **Single Monorepo Library & Shared Identity/OTP Registry:** All generated and migrated bridges live in `rocky/library/` (with zero personal data in git), running from one `uv` workspace (`rocky serve <app>`), while identities (`brad`) and on-tablet OTP helper channels (on-tablet Gmail, Google Voice, Messages, Outlook, or optional API overrides) live once in `~/.config/rocky/config.yaml`.
6. **Zero-Friction Connection Preflight:** Built-in ADB doctor automatically checks USB and Wi-Fi ADB connectivity (including diagnosing macOS Local Network `No route to host` daemon locks cleanly with exact fix instructions).

### 3.2 Non-Goals

- **iOS / XCUITest automation** (Android ADB + UIAutomator2 only).
- **Rooted device / Frida / MITM TLS interception** (standard Accessibility + `ACTION_VIEW` intents only).
- **Automated CAPTCHA solving or anti-bot/biometric bypass** (clean Human-in-the-Loop pause only).
- **Local LLM inference on the mini PC** (cloud LLM synthesis paired with strict local deterministic PHI/PII redaction).

---

## 4. End-to-End User Experience (The 4-Stage Walkthrough)

### Stage 0 — Automatic Device Connection & ADB Health Check
1. User runs `rocky build` (or `rocky`).
2. Rocky checks connected USB/Wi-Fi tablets (`adb devices -l`), verifies screen awake/unlocked, and detects the foreground app automatically.
3. If a known Wi-Fi tablet (e.g., B-Tab `192.168.1.251:5555`) is reachable on TCP `5555` but `adb` returns `No route to host`, Rocky immediately diagnoses the macOS Local Network daemon issue and offers/guides a one-line fix.

### Stage 1 — "Show Me How to Sign In" (Live Walkthrough Recorder)
1. User opens the target app on the tablet (signed out, or on its entry screen).
2. Rocky enters **Passive Watch Mode**:
   > *"Watching **Dignity Health** on B-Tab. Please sign into the app on your tablet normally. Press **Enter** here once you're logged in and on the main screen."*
3. While the user taps, selects profiles, enters credentials, and completes 2FA on the tablet:
   - Rocky records every distinct screen transition (UI hierarchy snapshot + inferred user action: which button was tapped, which input field was filled, whether a password field or 6-digit OTP box appeared, whether an external browser/WebView or deep link opened).
   - Password fields (`password="true"`) are immediately masked as `[PASSWORD]` in memory and never stored in logs or XML.
4. User hits **Enter** once logged in.
5. **Targeted Post-Walkthrough Questions (ONLY for what Rocky actually observed):**
   - *Saw username/email input or profile picker?* -> *"Use your shared Rocky profile `brad` (`bradree13@gmail.com` / display name `Brad`) for this field? [Y/n]"*
   - *Saw password input?* -> *"Enter the password once to store encrypted in Rocky's local vault (never saved in code)."*
   - *Saw 2FA / OTP screen (and saw which app you opened on the tablet to read it)?* -> *"I saw you open **Gmail** (`com.google.android.gm`) on the tablet to grab the verification code. Use on-tablet Gmail for future logins (notification shade first, opening the app only if needed)? [Y/n]"* — **100% on-tablet, zero desktop OAuth setup required!** (Desktop Gmail OAuth / TOTP / manual remain optional overrides.)
   - *Already signed in (0 login steps recorded)?* -> *"Looks like this app stays signed in on the tablet—skipping login automation!"*
6. Rocky compiles a deterministic **`LoginRecipe`** (`login_recipe.yaml`) capturing the exact observed screen-to-screen login state machine and authenticated-shell fingerprint.



> **APK-Keyed Configuration & User-Defined MCP Name:** Rocky stores all per-app configuration (`~/.config/rocky/config.yaml`), encrypted secrets (`vault:<apk_package>/<identity>`), and workspace artifacts (`.rocky-work/<apk_package>/`) keyed by the canonical **Android APK package name** (e.g., `com.grandroundshealth.m`). At the start of `watch-login`, Rocky displays the detected APK package name and asks the user to choose a friendly **MCP server name** (`mcp_name`, e.g., `included-health`).

> **Upfront General Login Direction (`watch-login` Step 0):** Before passively recording, Rocky asks 1 plain-English multiple-choice question about the general sign-in pattern *(1. Username + password; 2. Email + Gmail code; 3. Phone + Google Voice SMS; 4. Username + Google Voice SMS; 5. Manual/already signed in — no login needed; 6. Custom)*. Rocky then monitors the live walkthrough to capture every extra detail (mode toggles like *Use Email*, popups, exact anchors, or unexpected 2FA) and feeds both the declared direction and redacted trace into `login.md` synthesis. Option 5 skips login recording and captures the authenticated shell immediately.

#### v2.2 Upgrade — Human-Editable Markdown Playbook (`login.md`) + Option B Hybrid Execution
Heuristic XML-diff compilers occasionally mis-infer edge cases (such as toggling *"Use Email"* vs. *"Use Phone"* before typing an address) and emit opaque YAML selector trees that are hard for a user to inspect or fix. Rocky Bridge v2.2 upgrades Stage 1 to **Option B — Markdown Source of Truth + Antigravity Direct Replay/Heal + Locked Deterministic Fast-Path**:

1. **Record (`rocky watch-login`):** Passively captures PHI-redacted UI snapshots, touch coordinates, and the observed on-tablet OTP helper app (e.g., `com.google.android.gm`, `com.google.android.apps.googlevoice`).
2. **Synthesize (`login.md`):** Antigravity (`agy`) reads the redacted trace and produces a concise, plain-English **Markdown Playbook (`login.md`)** with YAML frontmatter, `## Logged-In Check`, and 2–5 clear numbered steps referencing UI anchors and credential slots (`{{identity.email}}`, `{{secret.password}}`).
3. **Human Edit:** The user reviews or edits `login.md` directly in plain English if any step needs adjustment (e.g., *"If the phone login screen is shown, tap **Use Email** (`login-use-email-link`) first"*).
4. **Antigravity Direct Replay & Trace Locking (`rocky replay-login login.md`):**
   - On first run, after any user edit to `login.md`, or whenever `--agent`/`--heal` is requested, **Antigravity (`agy`)** reads `login.md` and drives the tablet directly via Rocky's secret-safe `rocky driver` primitives (`inspect`, `tap`, `fill-slot`, `fetch-otp`, `verify-logged-in`)—never seeing raw passwords or secrets.
   - As soon as Antigravity verifies sign-in, Rocky locks the exact verified steps into **`login.lock.json`** pinned to `sha256(login.md)`.
5. **Zero-Token Deterministic Fast-Path & Self-Heal (Mini-PC Production):**
   - Whenever `login.lock.json` matches `sha256(login.md)`, Rocky runs the deterministic `LoginPlayer` in **2–4 seconds with 0 LLM tokens** (100% local on the mini PC).
   - If the app updates its UI and a locked step breaks, Rocky automatically escalates back to Antigravity with `login.md` to self-heal and refresh `login.lock.json`.


#### Hardened Stage 1 Guarantees (Verified Live on B-Tab)
- **Strict Post-Login-Start OTP Freshness (Email & SMS):** Every OTP provider records the tablet's own Unix clock (`adb shell date +%s`) right when login begins and strictly rejects any email, text message, or Android notification older than that timestamp (`mUpdateTimeMs >= login_started_ms`, zero backwards skew).
- **Resilient On-Tablet Inbox Recovery (Gmail / Google Voice / Messages):** When falling back from the Android Notification Shade to the helper app UI, Rocky automatically taps `"New messages"` / `"Show"` / `"Refresh"` popups, backs out of previously opened old threads to the main inbox list, pulls-to-refresh using the real tablet viewport dimensions, scrolls stacked conversation threads to the bottom, and extracts the **newest (bottom-most)** verification code.
- **Explicit Per-App Username + Encrypted Password Capture:** When the user selects Username + Password (or Username + Google Voice), `watch-login` explicitly prompts for both the app-specific username (`apps.<apk_package>.username` in `~/.config/rocky/config.yaml`) and hidden password encrypted into `~/.config/rocky/secrets.enc` (`vault:<apk_package>/<identity>`). Raw secrets never appear in `login.md`, `login.lock.json`, XML fixtures, or Antigravity prompts.
- **Instant Pre-Authenticated Capture:** Selecting Option 5 (*user logs in manually — no automated login needed*) snapshots the open app's authenticated shell immediately with zero extra prompts.
- **Fast Antigravity Verification & Zero-Token Fast-Path:** Antigravity runs with `--effort low --disable-slash-commands`, auto-returned post-action `screen` snapshots, and compound `rocky driver fill-form` (username + password + submit in one call) to verify & lock `login.lock.json` in ~15–20s; subsequent replays execute deterministically in ~3–5s with 0 LLM tokens.

### Stage 2 — Autonomous App Feature Discovery
1. Now inside the authenticated app, Rocky asks: *"Ready for me to explore the app safely (read-only) to find its features? [Y/n]"*
2. Rocky autonomously walks through the app's screens (bottom tabs, navigation drawers, search bars, list screens, safe read-only disclosure toggles like *"Show Weight History"* or *"Upcoming / Past"*, and representative detail screens).
3. During discovery, Rocky is strictly guarded by a **Read-Only Exploration Firewall**—it **never** clicks Send, Place Order, Pay, Delete, Cancel, Schedule, Log Out, or even Add to Cart during discovery; instead, it records every discovered staging button (`Add to Cart`, `Save Draft`) and commitment button (`Send`, `Checkout`, `Place Order`, `Request Refill`, `Book Appointment`) as mapped capability nodes.
4. All captured XML is scrubbed by the **Local Deterministic PHI/PII Redactor** before being analyzed to generate a clean, plain-English **Discovered Feature List**.

### Stage 3 — Feature-by-Feature Review


> **Initial User Guidance Step (Before Stage 2 Scanning):** Before scanning the app, Rocky asks two quick plain-English questions—*(1) What is this app?* and *(2) What features or tasks would you like supported?*—saved to `discovery/guidance.md` and `AppGraph.user_guidance`. The safe explorer prioritizes matching UI paths first during the read-only scan, and the feature cataloger grounds the user's stated goals directly in the discovered screens before entering the missing-feature rescan loop and 3-state permission review.

> **Missing-Feature Guided Rescan

> **Markdown-First Implementation Blueprint (`mcp_spec.md`):** Instead of opaque YAML plans, Stage 3 outputs a single human-readable, human-editable **`mcp_spec.md`** file (alongside `login.md` and `discovery/guidance.md`). Users can freely review or edit tool descriptions, agent permissions (`Auto-Approved`, `Requires Human Approval`, `Forbidden`), and implementation notes in plain English, and the Phase 3/4 builder agent reads `mcp_spec.md` directly to generate the MCP server.
 & 3-State Agent Permissions (Stage 2 & Stage 3):** After initial safe discovery, Rocky asks if any expected features are missing and runs a targeted safe rescan (`rescan_for_features` — prioritizing keyword matches, More/Menu drawers, and below-the-fold scrolling under the Discovery Firewall) to add them to the catalog. During review, the user assigns **every** discovered feature one of 3 explicit agent permission states persisted to `~/.config/rocky/policies.yaml` and `mcp_spec.md`: **(1) Auto-approved for agent control**, **(2) Requires human approval** (*prior* with limits or *during* live operation), or **(3) Forbidden for any agent to use** (never generated & hard-denied server-side).
 & Two-Tier Approval
Rocky presents every discovered feature to the user clearly, grouped into **Tier 1 (Safe Autonomous)** and **Tier 2 (Human-Gated / Pre-Approved)**, and asks whether to implement each one:

```text
Discovered 6 capabilities in Amazon Shopping / Pharmacy:

── TIER 1: SAFE AUTONOMOUS (No runtime approval needed) ────────────────────
  1. [Read Status]  Check active medications & refill status
     -> Implement this feature? [Y/n]: y
  2. [Read Status]  Check upcoming & past order delivery status
     -> Implement this feature? [Y/n]: y
  3. [Safe Staging] Search products & add items to shopping cart (does NOT checkout)
     -> Implement this feature? [Y/n]: y

── TIER 2: HUMAN-GATED / PRE-APPROVED (External or irreversible) ───────────
  4. [Commitment]   Complete checkout & place order
     -> Implement? [1] Yes — ask me before final tap  [2] Yes — with pre-approval rule  [3] Skip: 1
  5. [Commitment]   Request prescription transfer / refill submission
     -> Implement? [1] Yes — ask me before final tap  [2] Yes — with pre-approval rule  [3] Skip: 3
  6. [Commitment]   Send message to pharmacy support
     -> Implement? [1] Yes — ask me before final tap  [2] Yes — with pre-approval rule  [3] Skip: 1
```

- **Optional Show-Me-Once for Selected Staging / Tier 2 Flows:** For any approved Tier 1 Staging action (e.g., `add_to_cart`) or Tier 2 Commitment action (e.g., `send_message`, `complete_order`) whose screen sequence wasn't traversed during read-only discovery, Rocky prompts:
  > *"Show me once how you add a product to the cart (or reach the final Checkout button — don't tap Place Order!). Press Enter when done."*
  Rocky records the exact screen transitions and stops safely before the final commit!

### Stage 4 — Two-Phase Code Generation, Testing & Registration
1. **Build Phase A (Tier 1 Safe Features + Login Recipe):** Generates the bridge in `rocky/library/<app>/` containing `spec.yaml`, `login_recipe.yaml`, Tier 1 tools, and multi-condition golden `pytest` tests (taskbar noise, 800×1280 vs. 1200×1920 scaling, 12h/24h clocks). Validates with the Static AST/Schema Gate and runs live read-only smoke verification.
2. **Build Phase B (Tier 2 Gated Features):** Generates approved Tier 2 tools wrapped with Rocky's **Server-Side Approval & Pre-Approval Engine** (`ApprovalGate`):
   - **Interactive Intervention Mode:** Tool navigates and stages the exact message or checkout screen, extracts the live summary (recipient + message text, OR cart items + total price + shipping address), halts **before** tapping Send/Place Order, and returns a structured `pending_approval` token with the exact preview. Calling `approve_action(approval_id)` (triggered by user confirmation in Gotabot / Signal) verifies screen integrity and taps the final button!
   - **Pre-Approval Policy Mode:** Evaluates user-defined server-side rules in `~/.config/rocky/policies.yaml` (e.g., `max_order_total_usd: 35.00`, `allowed_recipients: ["Joan Novacek"]`, `max_actions_per_day: 2`); if ANY rule is exceeded or unmatched, automatically downgrades to **Interactive Intervention Mode**!
3. **Register & Ready:** Binds the bridge in `~/.config/rocky/config.yaml` and offers one-click registration into `~/.gemini/config/mcp_config.json` / Gotabot.

---

## 5. Functional Requirements

### FR-1: Passive Live Sign-In Walkthrough Recorder
- **FR-1.1:** Observe a human signing into any Android app on a connected device without requiring upfront auth-archetype questions.
- **FR-1.2:** Capture screen transitions by combining UI hierarchy snapshots (`dump_hierarchy()`), foreground package/activity monitoring (`dumpsys window`), and touch/input event correlation (`adb shell getevent` / focus-change detection) so Rocky identifies *which exact node* the user tapped or typed into on each screen.
- **FR-1.3:** Immediately redact `password="true"` values to `[PASSWORD]` and scrub PHI/PII locally before storing any trace artifact.
- **FR-1.4:** Automatically detect which helper app package the user opened on the tablet to retrieve an OTP code (`com.google.android.gm`, `com.google.android.apps.googlevoice`, `com.microsoft.office.outlook`, `com.google.android.apps.messaging`, Authenticator, etc.) while keeping Recents/Launcher taps out of `login_recipe.yaml`, and ask post-walkthrough questions **only** for observed slots.
- **FR-1.4b (100% On-Tablet 2-Stage OTP Retrieval):** Execute OTP retrieval entirely on the tablet with zero cloud OAuth setup by default:
  1. **Stage A (Notification Shade First — Zero App-Switch):** Poll `dumpsys notification --noredact` filtered to `otp_helper_package` and fresh `mUpdateTimeMs >= requested_at` (supporting `String`, `SpannableString`, and `SpannableStringBuilder`).
  2. **Stage B (Direct On-Tablet Helper App Fallback):** If the notification is muted/truncated (or the helper is an authenticator app), launch `otp_helper_package` directly via `launch_app()` (never via fragile Recents), extract the fresh 6-digit code from the visible preview or top matching message, and switch immediately back to the target app.
- **FR-1.5:** Compile a structured, replayable `LoginRecipe` (`login_recipe.yaml`) capable of re-authenticating the app automatically when a session expires (or pausing cleanly for HITL on CAPTCHAs/biometrics).

### FR-2: Autonomous Safe App Discovery Crawler
- **FR-2.1:** Walk through the authenticated app using a bounded crawl budget while strictly filtering Android 16 launcher taskbar packages (`SYSTEM_PACKAGES` + `*launcher*`).
- **FR-2.2:** Enforce a **Read-Only Discovery Firewall** that never taps staging (`Add to Cart`) or commitment (`Send`, `Place Order`, `Delete`, `Pay`, `Cancel`, `Log Out`) buttons during autonomous exploration—recording them as labeled capability boundaries instead.
- **FR-2.3:** Automatically expand safe read-only disclosure toggles (`Show Weight History`, `Upcoming`, `Past`, `All Time`, `Last 30 Days`) and handle lazy Chromium WebViews (`nudge_webview()`).
- **FR-2.4:** Produce a PHI-redacted `AppCapabilityMap` feeding plain-English feature proposals.

### FR-3: Feature-by-Feature Two-Tier Approval UX
- **FR-3.1:** Categorize every discovered feature into:
  - **Tier 1 — Safe Autonomous (`tier1_read` and `tier1_stage`):** Reading status/records and reversible staging actions (adding products to cart, drafting, filtering).
  - **Tier 2 — Human-Gated / Pre-Approved (`tier2_commit`):** External communications (sending messages/emails/SMS), financial/order commitments (completing checkout/placing orders), scheduling mutations, prescription refills, and deletions.
- **FR-3.2:** Prompt the user feature-by-feature to approve/skip each Tier 1 and Tier 2 feature and choose the Tier 2 runtime policy (`require_intervention` vs. `pre_approved_policy`).
- **FR-3.3:** Support **Show-Me-Once Recording** for any approved Tier 1 staging or Tier 2 commitment flow whose intermediate screens were not traversed during read-only discovery (stopping strictly before the final commit button).

### FR-4: Server-Side Tier 2 Intervention & Pre-Approval Engine
- **FR-4.1:** Enforce all Tier 2 approval and pre-approval checks **server-side** inside `rocky-core` (never relying on advisory MCP tool annotations alone).
- **FR-4.2:** Implement a two-step **Prepare -> Approve -> Commit** protocol for Interactive Intervention:
  - Step 1 (`prepare_*` or calling a Tier 2 tool without approval): stages the action on screen, captures a live verified summary (e.g., exact recipient + body, or cart items + live total price), creates a short-lived signed `approval_id` (default TTL 5 minutes), and returns `status: "awaiting_user_approval"` with the preview—**without tapping the final button**.
  - Step 2 (`approve_pending_action(approval_id)`): verifies TTL, re-verifies the tablet is still on the expected confirmation screen with matching preview digest, executes the final commit tap, and returns confirmation.
- **FR-4.3:** Implement declarative **Pre-Approval Policies** in `~/.config/rocky/policies.yaml` (e.g., max dollar amount, allowed recipients, daily rate limit, allowed hours). Any call outside policy bounds automatically falls back to Interactive Intervention.

### FR-5: Unified Monorepo Library, Shared Identity/OTP Config & Runtime Core
- **FR-5.1:** Store all generated and migrated bridges inside `rocky/library/<slug>/` (indexed in `library/index.yaml`, zero personal data in git) with an optional private overlay (`~/.config/rocky/library/`).
- **FR-5.2:** Maintain shared user identities, OTP channels (Gmail OAuth, Google Voice bridge, Android notification shade, TOTP), device serials, and Tier 2 pre-approval policies locally in `~/.config/rocky/`.
- **FR-5.3:** Enforce all hardened runtime guarantees in `rocky-core`: Android 16/17 `dumpsys`, taskbar filter, zero-hardcoded-pixel `ViewportMetrics`, `open_url()` deep links, 12h/24h timestamps, Compose visual sort, verified detail drilldowns, per-serial re-entrant `DeviceLock`, multi-tablet `DevicePool`, flat MCP tool schemas, `CallToolResult(is_error=True)` actionable errors, `stderr`-only stdio hygiene, and hard per-tool timeouts.

### FR-6: Grounded Codegen, Static Validation, Golden Tests & Self-Repair
- **FR-6.1:** Generate clean, readable bridge code (`< 850 LOC`) in two clean milestones (Tier 1 Safe first, Tier 2 Gated second) backed by `rocky-core`.
- **FR-6.2:** Enforce static AST + MCP flat-schema validation (zero hallucinated selectors, zero hardcoded pixel bounds `>= 150`, zero `systemui`-only filters, zero `stdout`/`print` leaks, mandatory server-side Tier 2 gate on every `tier2_commit` tool).
- **FR-6.3:** Auto-generate multi-condition `pytest` suites (redacted XML fixtures, Android 16 taskbar noise, 800×1280 vs. 1200×1920 scaling, 12h/24h timestamps, and Tier 2 approval-gate enforcement tests) plus `rocky repair <slug>`.

---

## 6. Non-Functional Requirements

| Category | Requirement |
| :--- | :--- |
| **Security & Privacy (PHI/PII)** | Passwords are never logged or written to traces; local deterministic PHI/PII redaction scrubs emails, phones, SSNs, DOBs, Rx/member IDs, names, addresses, and clinical notes before any cloud LLM call or git-tracked fixture save. |
| **Zero Unintended Commitments** | 0% destructive/commitment taps during autonomous discovery; 0% unapproved Tier 2 executions at runtime (server-side enforced). |
| **Form-Factor Portability** | Zero hardcoded pixel bounds; automatic Android 16 taskbar filtering; 12h + 24h clock parity across phones and 800×1280 tablets. |
| **MCP Standards Compliance** | Workflow-oriented tools, flat JSON schemas (no recursive `$ref`/complex `oneOf`), `CallToolResult(is_error=True)` recovery errors, `stderr`-only stdio, hard timeouts with guaranteed `DeviceLock` release. |
| **Mini PC Readiness** | Runs cleanly on headless Linux mini PC + macOS workstation with multiple attached USB/Wi-Fi tablets and zero local AI requirement. |

---

## 7. Phased Delivery Roadmap (v2)

| Phase | Scope | Concrete User-Testable Outcome |
| :--- | :--- | :--- |
| **Phase 1: Core Runtime, ADB Doctor & Show-Me-Once Sign-In Recorder** | Build `rocky-core` (device, ADB Wi-Fi/macOS doctor, `DeviceLock`, `ViewportMetrics`, taskbar filter, 12h/24h time, shared `config.yaml` identities/OTP channels, encrypted vault, `LoginRecipe` player) + **Stage 1 Live Walkthrough Recorder** (`rocky watch-login`). | Connect B-Tab, open any app, sign in normally while Rocky watches, answer 1–2 plain-English follow-up questions, and watch Rocky replay login automatically. |
| **Phase 2: Autonomous App Discovery & Two-Tier Feature Approval** | Build **Stage 2 Safe App Explorer** (read-only firewall, local PHI redactor, disclosure expansion, capability classifier) + **Stage 3 Feature-by-Feature Approval CLI** (Tier 1 Safe Read/Staging vs. Tier 2 Human-Gated/Pre-Approved + optional Show-Me-Once flow recording). | Rocky walks through an open app on B-Tab, lists everything the app can do in plain English, and walks you feature-by-feature through approving Tier 1 and Tier 2 tools. |
| **Phase 3: Tier 1 Safe Codegen & Verification (`rocky build` Phase A)** | Build grounded codegen, static AST/schema validator, multi-condition golden `pytest` generator, live read-only smoke verifier, and `rocky repair` for **all approved Tier 1 features** (reading status + safe staging like adding to cart). | End-to-end working MCP server in `rocky/library/<app>/` for all safe Tier 1 features in `< 15 min`, tested & registered in Gotabot. |
| **Phase 4: Tier 2 Approval/Pre-Approval Engine, Fleet Migration & Web UI (`rocky build` Phase B)** | Implement server-side **Prepare -> Approve -> Commit** HITL engine + `~/.config/rocky/policies.yaml` pre-approval evaluator for Tier 2 features (sending messages, completing orders); migrate all 5 legacy apps (`dignity-health`, `amazon-pharmacy`, `google-voice`, `included-health`, `form-health`) into `rocky/library/`; add Gotabot Web UI integration. | Full two-tier autonomous + human-gated Android MCP fleet running on the dedicated mini PC. |
