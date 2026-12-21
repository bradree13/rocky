# Rocky Bridge v2 — Technical Design & Architecture Document

**Product:** Rocky Bridge (`rocky` — Walkthrough-First Android App-to-MCP Builder & Shared Library)  
**Repository:** `bradree13/rocky` (`/Users/brad/dev/skullcreak/rocky`)  
**Team:** Gotabot  
**Author:** Brain (CEO & Chief Strategist)  
**Date:** December 20, 2026 *(v2.1 — 100% On-Tablet 2-Stage OTP Engine)*  
**Status:** Proposed — Engineering Blueprint  
**Companion Document:** [Product Requirements Document (PRD)](PRD.md)  
**Archived Prototype:** `archive/v1-cli-prototype` (tag `v1-prototype-archive`)

---

## 1. Architecture Philosophy (What Changed in v2)

Rocky Bridge v2 replaces v1's upfront configuration wizard with a **Demonstration-Driven, Two-Tier Architecture**:

1. **Observe First, Ask Only What's Ambiguous:** Instead of asking the user to pick an auth archetype before starting, Rocky passively records the user's real sign-in on the tablet (`getevent` touch/input stream + UI hierarchy transition diffing) and synthesizes a concrete, replayable **`LoginRecipe`**.
2. **Three-Bucket Capability Model (Mapped to Two Runtime Tiers):**
   - **Tier 1A — Safe Read (`tier1_read`):** Pure read-only status/data extraction. Autonomous at runtime.
   - **Tier 1B — Safe Reversible Staging (`tier1_stage`):** Non-committal actions that do not spend money or send external communications (e.g., **adding a product to a shopping cart**, saving a draft, applying search filters). Autonomous at runtime.
   - **Tier 2 — External / Irreversible Commitment (`tier2_commit`):** Actions with real-world external or financial impact (e.g., **sending messages/SMS**, **completing checkout / placing an order**, **booking/canceling appointments**, **requesting refills**). Strictly gated server-side by either **Interactive User Intervention (`Prepare -> Approve -> Commit`)** or a **Bounded Pre-Approval Policy (`~/.config/rocky/policies.yaml`)**.
3. **Retained Production Engineering Foundations:** Every battle-tested lesson from the 5 legacy Android servers (`boucher`, `flowers`, `mountain`, `stockton`, `wally`) and the Dec 19 Android 16 tablet migration stays baked into `rocky-core` from line one (zero hardcoded pixel bounds, Android 16 launcher taskbar filter, `ACTION_VIEW` deep links, 12h/24h timestamps, Compose visual sort, `nudge_webview()`, verified detail drilldowns, per-serial re-entrant `DeviceLock`, local deterministic PHI redaction, flat MCP schemas, `CallToolResult(is_error=True)`, and `stderr`-only stdio hygiene).

---

## 2. End-to-End System Architecture

```mermaid
flowchart TD
    User["User (Interactive Tablet Walkthrough + CLI)"] --> CLI["rocky CLI (build / watch-login / explore / serve / repair)"]

    subgraph Walkthrough["Walkthrough & Discovery Engine (rocky-builder)"]
        S0["Stage 0: ADB Doctor (USB / Wi-Fi / macOS Local Network Check)"]
        S1["Stage 1: Passive Sign-In Recorder (getevent + Hierarchy Diff -> LoginRecipe)"]
        S2["Stage 2: Safe App Discovery Crawler (Read-Only Firewall + Disclosure Expansion)"]
        RED["Local Deterministic PHI/PII Redactor"]
        S3["Stage 3: Feature-by-Feature Two-Tier Approval (Tier 1 Safe vs Tier 2 Gated)"]
        S3B["Optional Show-Me-Once Recorder (for Staging / Tier 2 Flows up to Commit)"]
        S4["Stage 4: Two-Phase Codegen (Tier 1 First -> Tier 2 Gated Second) + Static AST Validator"]
    end

    subgraph Runtime["Shared Runtime & Library Monorepo (rocky)"]
        CORE["rocky-core (AndroidDevice, DevicePool, DeviceLock, ViewportMetrics, OTP, LoginPlayer)"]
        GATE["Server-Side Tier 2 Approval & Pre-Approval Engine (Prepare -> Approve -> Commit)"]
        LIB["rocky/library/ Catalog (spec.yaml + login_recipe.yaml + thin flows + redacted fixtures)"]
        CFG["Local-Only ~/.config/rocky/ (config.yaml, policies.yaml, secrets.enc)"]
    end

    LLM["Cloud LLM API (Redacted Payloads Only — No Local AI on Mini PC)"]
    TAB["Android Tablet / Phone (e.g. B-Tab 800x1280 Android 16)"]

    CLI --> S0 --> S1 --> S2 --> S3 --> S3B --> S4
    S1 --> RED
    S2 --> RED
    RED -->|"Redacted AppGraph & Screens"| LLM
    S4 --> LIB
    LIB --> CORE
    LIB --> GATE
    CORE --> CFG
    GATE --> CFG
    CORE --> TAB
```

---

## 3. Deep Dive: Stage 1 — Passive Sign-In Walkthrough Recorder

The heart of v2's UX improvement is replacing upfront auth quizzes with **live passive observation**.

### 3.1 How Rocky Watches Without Interfering

```mermaid
sequenceDiagram
    participant U as User on Tablet
    participant T as Android Tablet (ADB)
    participant EV as Touch/Key Event Listener (adb getevent)
    participant POL as Hierarchy Observer (u2 dump)
    participant REC as LoginRecipe Synthesizer
    participant RED as Local PHI Redactor

    REC->>U: "Sign into the app normally on your tablet. Press Enter when signed in."
    REC->>POL: Capture initial Screen S0 (redacted)
    par Passive Input Stream
        U->>T: Taps button / focuses EditText / types / enters OTP
        T-->>EV: Raw touch (x, y) & key events (mapped via input abs_max -> wm size)
    and Hierarchy Transition Monitor (~1.5-2 Hz or on touch-up)
        POL->>T: dump_hierarchy() + current_app()
        POL-->>REC: Screen Sk changed!
    end
    REC->>REC: Correlate touch (x, y) -> exact smallest clickable UiNode on S(k-1)
    REC->>REC: Detect focused EditText -> classify slot (email / password / otp / profile)
    REC->>RED: Mask password="true" & redact all PHI immediately
    U->>REC: Presses Enter ("I'm signed in!")
    REC->>REC: Capture Authenticated Shell Fingerprint on final screen Sn
    REC->>U: Ask ONLY 1-2 follow-up questions for observed slots (profile, vault pw, OTP source)
    REC->>REC: Emit replayable login_recipe.yaml
```

### 3.2 Touch-to-Node & Input Slot Correlation Algorithm

1. **Coordinate Calibration:** At recorder startup, Rocky reads `wm size` (`screen_w`, `screen_h`) and touchscreen `ABS_MT_POSITION_X` / `ABS_MT_POSITION_Y` min/max from `adb shell getevent -p` so every raw touch event `(raw_x, raw_y)` maps accurately to display pixels `(px, py)` regardless of tablet resolution or rotation!
2. **Fallback Diffing (If `getevent` Is Unavailable/Restricted):** Even without `getevent`, Rocky diffs consecutive UI hierarchies (`S_{k-1}` vs `S_k`) every 600ms:
   - Focused `EditText` change or text length change -> records an `input_field` step!
   - Screen signature change or foreground package/activity change -> records a `screen_transition` step (and prompts user only if the tapped node was ambiguous).
3. **Automatic Slot Classification (Zero User Guessing):**
   - `node.password == True` or `"password"` in `resource_id`/`hint` -> **`slot: password`** (raw text **immediately discarded**, bound to `vault:<slug>/<identity>`).
   - `EditText` matching `email`/`username`/`phone` OR user typed an email-shaped string -> **`slot: identity_email`** or **`slot: identity_username`** (auto-matched against `~/.config/rocky/config.yaml` identities!).
   - `EditText` receiving a 4–8 digit numeric input (or 6 separate single-char OTP boxes, or `"verification code"` / `"security code"` / `"one-time"` visible on screen) -> **`slot: otp_code`** (triggers the single follow-up question: *"Did that code come from Gmail, Google Voice/SMS, tablet notification, TOTP, or manual?"*).
   - Tapped button matching a known identity `display_name` (e.g., `"B Brad"`) -> **`slot: profile_picker`**!
   - Foreground activity launched via URL/browser/Chrome Custom Tab -> records `external_auth_handoff` or optional `entry_intent_url`!
4. **Compiled `login_recipe.yaml` (Executable by `rocky_core.login_player`):**

```yaml
schema_version: "2.0"
package_name: "org.dignityhealth.healthelife.chw_ca.play"
authenticated_shell:
  any_of:
    - {resource_id: "main_menu_tile"}
    - {text: "Medications"}
    - {text: "Appointments"}
steps:
  - step: 1
    when_screen_has: [{resource_id: "login_button_id"}]
    action: "tap"
    selector_chain:
      - {resource_id: "login_button_id"}
      - {text: "Sign in to your account", clickable_only: true}
  - step: 2
    when_screen_has: [{resource_id: "txtEmailID"}]
    action: "fill_and_submit"
    fields:
      - {slot: "identity.username", selector_chain: [{resource_id: "txtEmailID"}]}
      - {slot: "secret.password", selector_chain: [{resource_id: "password"}]}
    submit_selector_chain:
      - {resource_id: "signIn"}
  - step: 3
    when_screen_has: [{resource_id: "otpInput"}]
    action: "otp_verify"
    otp_kind: "tablet_app"
    otp_helper_package: "com.google.android.gm"   # Auto-detected from user's walkthrough!
    otp_sender_hint: "commonspirit.org"
    selector_chain:
      - {resource_id: "otpInput"}
      - {class_name: "EditText"}
    submit_selector_chain:
      - {text: "Verify", clickable_only: true}
```

### 3.3 100% On-Tablet 2-Stage OTP Engine (`rocky_core.otp.tablet_app.OnTabletOtpProvider`)

Keeping OTP retrieval entirely on the tablet eliminates desktop OAuth setup and supports **any** email, SMS, messaging, or authenticator app installed on the tablet (`Gmail`, `Google Voice`, `Outlook`, `Google Messages`, `Samsung Messages`, `Authenticator`, etc.):

1. **Auto-Detection During `watch-login`:** When the user switches away from the target app during login to read a verification code, Rocky ignores Android Recents/Launcher clutter (`com.android.launcher3`, `task_view_single`) and captures the real helper app package (`observed_otp_helper_package`, e.g., `com.google.android.gm`) onto the session.
2. **Stage A — Notification Shade First (Zero App-Switch, `< 1s`):** Polls `adb shell dumpsys notification --noredact`, parsing each `NotificationRecord` block (`pkg=...`, `mUpdateTimeMs=...`, `android.title|text|bigText=(?:SpannableString|SpannableStringBuilder|String) (...)`). Matches strictly on `pkg == otp_helper_package` and `mUpdateTimeMs >= requested_at_ms - 15_000`. If the 6-digit code is present, Rocky types it immediately **without ever backgrounding the target app**.
3. **Stage B — Direct Helper App Reader (Automatic Fallback):** If Stage A does not find the code within the grace window (e.g., muted notifications, truncated email body, or authenticator app), Rocky launches `otp_helper_package` directly via `device.launch_app(otp_helper_package, stop_first=False)` (never via fragile Recents positions):
   - Checks visible inbox/list preview nodes first (Google Voice, Messages, and Gmail often show the 6-digit code directly in the top preview line).
   - If not in the preview, taps the newest matching fresh row (matching `otp_sender_hint` / `app_label` or the top clickable list row), reads the opened message body (excluding Android 16 taskbar nodes via `app_nodes()`), extracts the 6-digit code, presses Back once cleanly, and immediately returns to `target_package` via `device.launch_app(target_package, stop_first=False)`.
4. **Stage C — Optional Power-User Overrides:** Desktop Gmail OAuth (`gmail_oauth`), RFC 6238 TOTP (`totp`), and manual `submit_verification_code` remain supported as optional overrides—never required.

- **HITL Fallback Built In:** If `LoginPlayer` encounters an unexpected CAPTCHA, biometric gate, or unrecognized screen at runtime, it halts cleanly and returns `LoginResult(status="manual_action_required", recovery_hint=...)`—never attempting bypass!

---



> **APK-Keyed Configuration & User-Defined MCP Name:** Rocky stores all per-app configuration (`~/.config/rocky/config.yaml`), encrypted secrets (`vault:<apk_package>/<identity>`), and workspace artifacts (`.rocky-work/<apk_package>/`) keyed by the canonical **Android APK package name** (e.g., `com.grandroundshealth.m`). At the start of `watch-login`, Rocky displays the detected APK package name and asks the user to choose a friendly **MCP server name** (`mcp_name`, e.g., `included-health`).

> **Upfront General Login Direction (`watch-login` Step 0):** Before passively recording, Rocky asks 1 plain-English multiple-choice question about the general sign-in pattern *(1. Username + password; 2. Email + Gmail code; 3. Phone + Google Voice SMS; 4. Username + Google Voice SMS; 5. Manual/already signed in — no login needed; 6. Custom)*. Rocky then monitors the live walkthrough to capture every extra detail (mode toggles like *Use Email*, popups, exact anchors, or unexpected 2FA) and feeds both the declared direction and redacted trace into `login.md` synthesis. Option 5 skips login recording and captures the authenticated shell immediately.

### 3.4 Option B Hybrid Playbook Architecture (`login.md` + `rocky driver` + `login.lock.json`)

```mermaid
flowchart LR
    W["rocky watch-login<br/>(Redacted XML + Touch Trace)"] --> S["Antigravity Synthesizer<br/>(or offline fallback)"]
    S --> MD["login.md<br/>(Human-Editable Source of Truth)"]
    U["User Review / Plain-English Edit"] -.-> MD
    MD --> CHK{"login.lock.json<br/>exists & sha256 matches?"}
    CHK -->|"Yes (Production Fast-Path)"| FAST["Deterministic LoginPlayer<br/>(2-4s, 0 LLM tokens, local mini PC)"]
    FAST -->|"Success"| DONE["Authenticated Shell Ready"]
    FAST -->|"UI Drift Failure"| AGY["Antigravity Direct Replay (`agy -p`)<br/>via secret-safe `rocky driver`"]
    CHK -->|"Missing or login.md Edited"| AGY
    AGY -->|"Verified Trace JSONL"| LOCK["Write / Refresh login.lock.json<br/>(pinned to sha256(login.md))"]
    LOCK --> DONE
```

**Key Modules Implemented in v2.2:**
- **`rocky_core.playbook`** (`LoginPlaybook`, `LoginLockfile`, `DriverTraceEvent`): Parses YAML-frontmatter `login.md`, computes `sha256(login.md)` freshness checks, and compiles verified `rocky driver` JSONL trace events into a spotless, zero-noise `LoginRecipe` stored in `login.lock.json`.
- **`rocky_core.driver`** (`RockyTabletDriver` / `rocky driver` CLI): Secret-safe atomic ADB primitives invoked by Antigravity:
  - `inspect` — compact JSON element tree with `[PASSWORD]` masking and generic Android ID / UUID filtering.
  - `launch` / `tap` / `back` / `wait` — semantic selector resolution + pre-action `when_screen_has` fingerprinting.
  - `fill-slot` — resolves `identity.email`, `identity.phone`, `identity.username`, or `secret.password` locally from `~/.config/rocky/config.yaml` and `SecretStore` without ever exposing raw values to Antigravity's stdout or prompt context.
  - `fetch-otp` — invokes the 100% On-Tablet 2-Stage OTP Engine (`OnTabletOtpProvider`: Notification Shade → Direct Helper App → Return), enters the code, and taps Verify.
  - `verify-logged-in` — confirms foreground package and records stable `authenticated_shell` selectors (`tab-*` / nav chrome).
- **`rocky_core.antigravity`** (`find_agy_binary`, `run_agy_prompt`, `run_playbook_with_agy`, `replay_playbook_hybrid`): Orchestrates `agy -p ... --dangerously-skip-permissions --output-format stream-json` with concurrent stderr draining, live progress streaming, automatic Fast-Path → Antigravity self-healing, and explicit `--agent`/`--heal` and `--fast-only` modes.
- **`rocky_builder.recorder.playbook_synthesizer`**: Converts `WalkthroughSession` into PHI-redacted `walkthrough_trace.json` and synthesizes clean `login.md` via Antigravity (or improved offline deterministic fallback when `--no-agent` is passed).


**Hardened Runtime Details (Verified Live on B-Tab):**
- **Low-Latency Antigravity Execution (`rocky_core.antigravity`):** Runs a `<1s` `agy login --status` preflight (diagnosing macOS SSH Keychain `exit status 36` immediately with `security unlock-keychain` / `agy login --no-browser` instructions), launches `agy` with `--effort low --disable-slash-commands`, and passes `--since-epoch <tablet_epoch>` captured from `AndroidDevice.tablet_epoch_seconds()` before step 1.
- **Zero-Wasted-Turn `rocky driver` (`rocky_core.driver`):** Every mutating command (`launch`, `tap`, `fill-slot`, `fill-form`, `back`, `wait`) auto-returns the compact post-action `screen` JSON (eliminating redundant `inspect` turns), and compound `fill-form` resolves username/email + encrypted password + dismisses Chrome autofill sheets + taps Submit in one ADB session.
- **Strict Post-Login-Start OTP Engine (`rocky_core.otp.tablet_app`, `time_utils.py`, `gmail.py`, `google_voice.py`, `notification.py`):**
  - Stage A strictly enforces `rec.updated_ms >= login_started_ms` (zero backwards grace slop, undated notifications rejected).
  - Stage B taps `"New messages"` / `"Show"` / `"Refresh"` banners (`_tap_new_messages_banner`), backs out of previously opened old threads (`_ensure_inbox_list`), pulls-to-refresh using true `screen_size()` (`_display_dims`), rejects stale rows via `has_fresh_ui_timestamp(..., skew_seconds=0)`, scrolls multi-message threads to the bottom, and extracts the **bottom-most (newest)** code.
- **APK-Keyed Config & Explicit Credential Capture (`profiles.py`, `recipe_compiler.py`, `playbook_synthesizer.py`):** All bindings in `~/.config/rocky/config.yaml`, encrypted entries in `~/.config/rocky/secrets.enc` (`vault:<apk_package>/<identity>`), and `.rocky-work/<apk_package>/` workspaces are keyed by canonical APK package name while recording the user's chosen `mcp_name`. Option 1/4 always prompts for & saves both per-app username and encrypted password; Option 5 captures the open authenticated shell immediately.

## 4. Deep Dive: Stage 2 & Stage 3 — App Discovery & Two-Tier Feature Taxonomy

### 4.1 Three Capability Buckets -> Two Runtime Safety Tiers

| Runtime Tier | Bucket | Examples | Autonomous at Discovery? | Autonomous at Runtime? |
| :--- | :--- | :--- | :---: | :---: |
| **Tier 1 (Safe Autonomous)** | `tier1_read` — Reading Status & Data | Check order delivery status, list medications, read lab results, view appointments, read messages/voicemails, search products & compare prices, check vitals | **YES** (explored freely) | **YES** (no human prompt needed) |
| **Tier 1 (Safe Autonomous)** | `tier1_stage` — Reversible Staging | **Add product to shopping cart**, save draft message, bookmark item, apply search/date filter, add to wishlist | **NO** (recorded as boundary during discovery; optional Show-Me-Once if user approves) | **YES** (reversible; does not spend money or send external comms) |
| **Tier 2 (Human-Gated / Pre-Approved)** | `tier2_commit` — External / Irreversible Commitment | **Send message / SMS / email**, **complete checkout / place order**, **book / reschedule / cancel appointment**, **submit prescription refill**, **transfer Rx**, **pay bill**, **delete record** | **NEVER** (hard-blocked by Discovery Firewall) | **NO** — requires live **Human Intervention (`Prepare -> Approve -> Commit`)** OR an explicit server-side **Pre-Approval Policy** |

### 4.2 Discovery Crawler & Capability Classifier


> **Initial User Guidance Step (Before Stage 2 Scanning):** Before scanning the app, Rocky asks two quick plain-English questions—*(1) What is this app?* and *(2) What features or tasks would you like supported?*—saved to `discovery/guidance.md` and `AppGraph.user_guidance`. The safe explorer prioritizes matching UI paths first during the read-only scan, and the feature cataloger grounds the user's stated goals directly in the discovered screens before entering the missing-feature rescan loop and 3-state permission review.

> **Missing-Feature Guided Rescan

> **Markdown-First Implementation Blueprint (`mcp_spec.md`):** Instead of opaque YAML plans, Stage 3 outputs a single human-readable, human-editable **`mcp_spec.md`** file (alongside `login.md` and `discovery/guidance.md`). Users can freely review or edit tool descriptions, agent permissions (`Auto-Approved`, `Requires Human Approval`, `Forbidden`), and implementation notes in plain English, and the Phase 3/4 builder agent reads `mcp_spec.md` directly to generate the MCP server.
 & 3-State Agent Permissions (Stage 2 & Stage 3):** After initial safe discovery, Rocky asks if any expected features are missing and runs a targeted safe rescan (`rescan_for_features` — prioritizing keyword matches, More/Menu drawers, and below-the-fold scrolling under the Discovery Firewall) to add them to the catalog. During review, the user assigns **every** discovered feature one of 3 explicit agent permission states persisted to `~/.config/rocky/policies.yaml` and `mcp_spec.md`: **(1) Auto-approved for agent control**, **(2) Requires human approval** (*prior* with limits or *during* live operation), or **(3) Forbidden for any agent to use** (never generated & hard-denied server-side).


1. **Read-Only Discovery Firewall:** Identical zero-false-allow deterministic denylist + form-context gate, upgraded to distinguish **Staging Boundaries** (`add to cart`, `add to bag`, `save draft`, `save for later`, `add to list`) from **Commitment Boundaries** (`checkout`, `place order`, `buy now`, `pay`, `send`, `reply`, `book`, `schedule`, `cancel`, `request refill`, `delete`, `sign out`)—blocking BOTH during autonomous discovery so exploration changes zero app state!
2. **Local PHI Redactor:** Scrubs all personal/medical text into format-preserving placeholders locally before passing screen summaries to the Cloud LLM Capability Classifier (compatible with the dedicated mini PC with zero local AI!).
3. **Feature-by-Feature Approval Loop:**
   - Walks through **Tier 1** features first (grouped into *Read Status* and *Safe Staging*), asking `[Y/n]` (plus optional rename/custom defaults) for each.
   - Then walks through **Tier 2** features (*Human-Gated / Pre-Approved*), asking for each:
     - `[1] Implement — Require live user approval before final tap (Interactive HITL)`
     - `[2] Implement — Allow under explicit pre-approval policy (configure rule now)`
     - `[3] Skip`
   - For any selected `tier1_stage` (like `add_to_cart`) or `tier2_commit` (like `send_message`, `complete_order`) whose screen flow lies behind a boundary that discovery didn't cross, Rocky launches a **10-second Show-Me-Once Walkthrough** recording the exact screens up to—and stopping strictly before—the final commit button!

---

## 5. Deep Dive: Server-Side Tier 2 Approval & Pre-Approval Engine

Because MCP tool annotations (`destructiveHint`, `readOnlyHint`) are advisory only, **all Tier 2 safety enforcement lives server-side in `rocky_core.approval`**.

### 5.1 Two-Step Interactive Intervention (`Prepare -> Approve -> Commit`)

```mermaid
sequenceDiagram
    participant Agent as Gotabot Agent
    participant MCP as Rocky Bridge MCP Server (Server-Side Gate)
    participant Tab as Android Tablet
    participant Human as User (Gotabot / Signal)

    Agent->>MCP: complete_order(cart_summary="...", max_expected_total=45.00)
    MCP->>MCP: Evaluate ~/.config/rocky/policies.yaml
    alt Policy Matches Pre-Approval Rule (e.g. total <= $35)
        MCP->>Tab: Navigate -> verify live total <= $35 -> tap "Place Order"
        MCP-->>Agent: {status: "executed", pre_approved_by: "amazon_small_reorders"}
    else Requires Human Intervention (Default)
        MCP->>Tab: Navigate to Checkout screen (DO NOT tap "Place Order")
        MCP->>Tab: Extract live items, total price ($62.40), shipping address
        MCP->>MCP: Create signed ApprovalToken (TTL 5m, screen_digest=sha256)
        MCP-->>Agent: {status: "awaiting_user_approval", approval_id: "apr_9f2a", preview: {...}}
        Agent->>Human: "Amazon cart ready ($62.40, 2 items). Approve placing order?"
        Human-->>Agent: "Yes, place it."
        Agent->>MCP: approve_pending_action(approval_id="apr_9f2a")
        MCP->>MCP: Verify token valid, unexpired, single-use
        MCP->>Tab: Re-check live screen matches preview & total ($62.40)
        MCP->>Tab: Tap "Place Order"
        MCP-->>Agent: {status: "executed", confirmation: "Order #..."}
    end
```

### 5.2 Local Pre-Approval Policy Schema (`~/.config/rocky/policies.yaml`)

Stored locally outside git (never committed to `rocky/library/`):

```yaml
schema_version: "1.0"
default_tier2_mode: "require_intervention"    # Fail-closed default!

apps:
  amazon-shopping:
    complete_order:
      mode: "pre_approved_with_limits"
      max_order_total_usd: 35.00
      max_executions_per_day: 1
      require_intervention_if_exceeded: true

  dignity-health:
    send_message:
      mode: "require_intervention"            # Always show recipient + body & wait for approval

  google-voice:
    send_message:
      mode: "pre_approved_with_limits"
      allowed_recipients:
        - "+16784858013"                      # Example: pre-approved family contact
      max_executions_per_day: 5
```

---

## 6. Monorepo Structure, Shared Identity Config & Runtime Core

### 6.1 Clean `rocky` Monorepo Layout (`bradree13/rocky`)

```text
rocky/                                      # Single uv workspace monorepo (1 .venv)
├── pyproject.toml
├── README.md
├── docs/
│   ├── PRD.md
│   └── TECHNICAL_DESIGN.md
├── packages/
│   ├── rocky-core/                         # Shared runtime + Approval Engine + LoginPlayer
│   │   └── src/rocky_core/
│   │       ├── adb_doctor.py               # Auto-diagnoses USB/Wi-Fi ADB & macOS Local Network locks
│   │       ├── device.py                   # Android 16/17 dumpsys, wm size, open_url, nudge_webview, set_field_text
│   │       ├── pool.py                     # Multi-tablet DevicePool & package-aware auto-routing
│   │       ├── lock.py                     # Per-serial POSIX DeviceLock + re-entrant token handoff
│   │       ├── viewport.py                 # Android 16 taskbar filter, app_nodes(), ViewportMetrics, sort_visual()
│   │       ├── time_utils.py               # Unified 12h/24h timestamps & midnight rollover
│   │       ├── profiles.py                 # ~/.config/rocky/config.yaml (identities, otp_channels, devices, apps)
│   │       ├── secrets.py                  # Encrypted local vault (Linux mini PC) / macOS Keychain / env
│   │       ├── selectors.py                # Ranked SelectorChain + drift warnings
│   │       ├── navigation.py               # wait_for_screens, scroll_down/up, disclosure expansion
│   │       ├── pagination.py               # scroll_and_collect, open_detail_verified()
│   │       ├── otp/                        # OnTabletOtpProvider (Notif->App), Gmail OAuth (opt), Google Voice, TOTP
│   │       ├── login_player.py             # Executes compiled login_recipe.yaml + HITL pause on CAPTCHA
│   │       ├── approval.py                 # Server-side Tier 2 Prepare->Approve->Commit + policies.yaml evaluator
│   │       ├── mcp_app.py                  # MCP 2.x wrapper: flat schemas, is_error=True, stderr-only, timeouts
│   │       ├── library_loader.py           # Discovers rocky/library/ + ~/.config/rocky/library/ overlay
│   │       └── gateway.py                  # `rocky serve <app>` and multi-app gateway
│   └── rocky-builder/                      # Walkthrough-first Studio CLI
│       └── src/rocky_builder/
│           ├── cli.py                      # rocky init | doctor | build | watch-login | list | serve | repair
│           ├── recorder/
│           │   ├── touch_stream.py         # ADB getevent calibrator + touch-to-UiNode correlator
│           │   ├── walkthrough.py          # Passive live sign-in & flow demonstration recorder
│           │   └── recipe_compiler.py      # Converts observed transitions -> login_recipe.yaml / flow_recipe.yaml
│           ├── discovery/
│           │   ├── redactor.py             # Local deterministic PHI/PII format-preserving redactor
│           │   ├── firewall.py             # Discovery Firewall (Read vs Staging vs Commitment boundaries)
│           │   ├── explorer.py             # Safe read-only app discovery crawler
│           │   └── cataloger.py            # Plain-English Tier 1 & Tier 2 feature catalog generator
│           ├── interview/
│           │   └── feature_review.py       # Feature-by-feature Tier 1 & Tier 2 approval + policy prompt
│           ├── codegen/
│           │   ├── scaffold.py             # Two-phase codegen (Phase A: Tier 1 Safe, Phase B: Tier 2 Gated)
│           │   ├── validator.py            # Static AST + selector grounding + no-hardcoded-pixels + flat schema
│           │   └── templates/
│           └── verifier/
│               ├── golden_tests.py         # Multi-resolution + taskbar-noise + 12h/24h + Tier 2 gate pytest
│               ├── smoke.py                # Live read-only smoke verification
│               └── repair.py               # Bounded 3-iteration self-repair
├── library/                                # Shared App Bridge Catalog (ZERO personal data in git!)
│   ├── index.yaml
│   └── <app-slug>/
│       ├── spec.yaml
│       ├── login_recipe.yaml
│       ├── bridge.py
│       ├── selectors.py
│       ├── flows/
│       │   ├── tier1_safe.py               # Phase A: Read status + safe staging (e.g. add_to_cart)
│       │   └── tier2_gated.py              # Phase B: Human-gated / pre-approved commitments
│       └── tests/fixtures/*.xml            # PHI-redacted golden XML captures
└── tests/
```

### 6.2 Local-Only Personal Config (`~/.config/rocky/`)

Zero personal credentials, identities, or spending policies are ever committed to git:
- `~/.config/rocky/config.yaml` — Shared `identities` (e.g., `brad`), `otp_channels` (`gmail_brad`, `sms_google_voice`, `sms_tablet_notif`, `totp`), `devices` (`b_tab: 192.168.1.251:5555`), and per-app bindings.
- `~/.config/rocky/policies.yaml` — Server-side Tier 2 pre-approval rules (`default_tier2_mode: require_intervention`).
- `~/.config/rocky/secrets.enc` — Encrypted local secret vault (`0600`, works identically on Linux mini PC and macOS).

---

## 7. Phased Engineering Plan (v2)

| Phase | Scope | Key Deliverables & Exit Gate |
| :--- | :--- | :--- |
| **Phase 1: Core Runtime, ADB Doctor & Show-Me-Once Sign-In Recorder** | Build `rocky-core` (reusing the proven Android 16 tablet/viewport/lock/OTP/MCP foundations cleanly from the archive) + `adb_doctor.py` + **`recorder/` (`touch_stream.py`, `walkthrough.py`, `recipe_compiler.py`)** + `login_player.py` + `rocky init` / `rocky doctor` / `rocky watch-login`. | **Exit Gate:** You run `rocky watch-login` on B-Tab, sign into a real app normally on the tablet, answer 1–2 plain-English questions, and Rocky compiles & replays `login_recipe.yaml` cleanly (100% unit + mock-walkthrough tests green). |
| **Phase 2: Autonomous Discovery & Feature-by-Feature Two-Tier Approval** | Build `discovery/` (`redactor.py`, 3-bucket `firewall.py` distinguishing Read vs. Staging vs. Commitment, `explorer.py`, `cataloger.py`) + `interview/feature_review.py` + optional Show-Me-Once flow recording for approved staging/Tier 2 flows. | **Exit Gate:** 0% staging/commitment taps during discovery on 100+ adversarial cases; 0 PHI leaks; feature-by-feature Tier 1 vs. Tier 2 review CLI cleanly produces approved feature plan + recorded flow recipes. |
| **Phase 3: Build Phase A — Tier 1 Safe Codegen & Verification** | Build `codegen/` & `verifier/` for **Tier 1 Safe features** (read status + reversible staging like `add_to_cart`), Static AST Validator (zero hardcoded pixels, zero `systemui`-only, zero `stdout`, flat MCP schemas), golden `pytest` generator (taskbar noise + cross-resolution + 12h/24h), live smoke test & `rocky repair`. | **Exit Gate:** End-to-end `rocky build` creates a working, tested Tier 1 MCP bridge in `rocky/library/<app>/` (`< 850 LOC`) in `< 15 min` with passing tests. |
| **Phase 4: Build Phase B — Tier 2 Approval/Pre-Approval Engine, Fleet Migration & Gotabot Integration** | Build server-side `rocky_core.approval` (`Prepare -> Approve -> Commit` + `policies.yaml` evaluator), Tier 2 codegen, migrate all 5 existing Android servers (`dignity-health`, `amazon-pharmacy`, `google-voice`, `included-health`, `form-health`) into `rocky/library/`, and add Gotabot Web UI integration on the dedicated mini PC. | **Exit Gate:** Tier 2 server-side gate blocks 100% of unapproved/over-limit calls; all 5 legacy apps unified in `rocky/library/`; Gotabot live approval flow verified. |
