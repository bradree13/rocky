# Rocky Bridge — Technical Design & Architecture Document

**Product:** Rocky Bridge (`rocky` — Android App-to-MCP Builder, Shared Runtime & App Bridge Library)  
**Repository:** `bradree13/rocky` (`/Users/brad/dev/skullcreak/rocky`)  
**Team:** Gotabot  
**Author:** Brain (CEO & Chief Strategist)  
**Date:** December 19, 2026 *(Rev 3.0 — Unified Monorepo Library, Shared Identity/OTP Registry, Dec 19 Android 16 Tablet Lessons & MCP Schema/Transport Hygiene)*  
**Status:** Approved — Engineering Blueprint  
**Companion Document:** [Product Requirements Document (PRD)](PRD.md)

---

## 1. Architectural Audit of Legacy Android MCP Repositories

On December 19, 2026, four of the five standalone Android MCP repos were patched for an **800×1280 Android 16 tablet** (`wally` `0293afb`/`ae2fc12`, `mountain` `c1cd42b`, `flowers` `0d41798`, `stockton` `83b87d6`), adding **+847 LOC** (fleet total: **20,080 LOC**) while leaving `boucher` unmigrated.

### 1.1 Legacy Duplication & Consolidation Matrix

| Concern | `boucher` (`dignity-health`) | `flowers` (`included-health`) | `mountain` (`form-health`) | `stockton` (`google-voice`) | `wally` (`amazon-pharmacy`) | Unified `rocky` Home |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **ADB / Device Wrapper** | 251 LOC (**stale**) | 289 LOC (`+dumpsys`) | 298 LOC (`+dumpsys`) | 281 LOC | 318 LOC (`+open_url`) | `rocky_core.device.AndroidDevice` |
| **Taskbar / System Filter** | `systemui`-only (**BROKEN**) | `SYSTEM_PACKAGES` | `SYSTEM_PACKAGES` | pkg-equality | pkg-equality | `rocky_core.viewport.app_nodes()` |
| **Viewport Bounds** | Hardcoded (**BROKEN**) | Dynamic helpers | Dynamic helpers | Anchor-aligned | WebView dynamic | `rocky_core.viewport.ViewportMetrics` |
| **OTP & 12h/24h Time** | `gmail_otp.py` (173) | *(none)* | `gmail_otp.py` (174) | 24h Compose times | `google_voice_otp.py` (309) | `rocky_core.otp.*` + `time_utils` |
| **Identity / Auth Config** | `DIGNITY_*` env | `INCLUDED_HEALTH_*` | `FORM_HEALTH_*` | `GOOGLE_VOICE_*` | `config.json` + GV args | `~/.config/rocky/config.yaml` |
| **UI Dumper Script** | `dump_ui.py` (93) | `dump_ui.py` (95) | `dump_ui.py` (92) | `dump_ui.py` (103) | `dump_ui.py` (106) | `rocky inspect` |
| **Total Legacy LOC** | **4,056** | **4,190** | **4,766** | **2,650** | **4,418** | **20,080 -> ~8,400 LOC (1 repo)** |

### 1.2 Cumulative Field Fixes Baked Into `rocky-core` (Dec 2–19)

1. **Android 16/17 Safe `dumpsys` Focus/Lock/Wake:** `dumpsys window` (`mCurrentFocus`/`mFocusedApp`) -> `dumpsys activity activities` (`topResumedActivity`) before `u2.app_current()`, `wm size`, `dumpsys power`, `dumpsys trust`, `pm path`. Never call `u2.d.info`.
2. **Android 16 Tablet Persistent Launcher Taskbar Filter:** Exclude `com.android.systemui`, `com.android.launcher3`, `com.google.android.apps.nexuslauncher`, `com.sec.android.app.launcher`, and any `*launcher*` package.
3. **Zero-Hardcoded-Pixel `ViewportMetrics`:** Derive `top_y`, `bottom_y`, `screen_width`, and proportional thresholds dynamically from live toolbar, bottom-tab, composer, and WebView bounds.
4. **Deep-Link Tablet-Banner Bypass (`open_url`):** `am start -a android.intent.action.VIEW -d <url> <pkg>` jumps straight into target views (e.g., Amazon Pharmacy store mode) bypassing tablet-unsupported splash screens.
5. **Unified 12-Hour & 24-Hour Clock Freshness:** Parse `2:05 PM`, `14:05`, `3m ago`, midnight rollovers, and calendar dates uniformly across OTP and chat flows.
6. **Jetpack Compose Visual Ordering & Anchor Alignment:** Always sort visually by `(bounds[1], bounds[0])`; anchor headers horizontally against back/`Navigate up` buttons rather than trusting XML traversal order.
7. **WebView Lazy Accessibility Wakeup & Verified Hybrid Typing:** `nudge_webview()` 30px wake swipe + `set_field_text()` checking `node.text != node.hint`, verifying `selector.get_text()`, and falling back to `adb shell input text`.
8. **Detail Drilldown Identity Verification (`open_detail_verified`):** Verify the opened detail screen matches the tapped card before extracting fields, retrying up to 2 times on WebView scroll drift.
9. **Progressive Disclosure Expansion & Explicit Container Prefix IDs:** Tap safe read-only reveal toggles (e.g., *"Show Weight History"*) before parsing; prefer `resource_id_prefix` row containers over geometric card heuristics while excluding nested action buttons (`modify-btn`).
10. **In-Process / Re-Entrant Same-Device OTP Handoff:** Because `google-voice` and `amazon-pharmacy` live inside the same `rocky` monorepo, SMS OTP retrieval invokes `library/google-voice` directly under the active `DeviceLock` lease—eliminating brittle cross-repo subprocess paths.

---

## 2. Unified Monorepo Architecture (`bradree13/rocky`)

### 2.1 Repository & Package Structure

```text
rocky/                                      # Single uv workspace monorepo (1 .venv)
├── pyproject.toml                          # Workspace root + CLI entrypoints ("rocky")
├── README.md
├── docs/
│   ├── PRD.md
│   └── TECHNICAL_DESIGN.md
├── packages/
│   ├── rocky-core/                         # Pillar 1: Shared Android Runtime & MCP Hygiene SDK
│   │   └── src/rocky_core/
│   │       ├── device.py                   # AndroidDevice (A16/17 dumpsys, wm size, open_url, nudge_webview)
│   │       ├── pool.py                     # Multi-tablet DevicePool & package-aware auto-routing
│   │       ├── lock.py                     # Per-serial POSIX DeviceLock + re-entrant lease tokens
│   │       ├── viewport.py                 # SYSTEM_PACKAGES taskbar filter, app_nodes(), ViewportMetrics, sort_visual()
│   │       ├── time_utils.py               # Unified 12h/24h/relative/date parser & OTP freshness check
│   │       ├── profiles.py                 # Loads ~/.config/rocky/config.yaml (identities, otp_channels, devices, apps)
│   │       ├── secrets.py                  # Cross-platform secret resolver (Linux encrypted vault / macOS Keychain / env)
│   │       ├── selectors.py                # Ranked SelectorChain + drift warning telemetry
│   │       ├── navigation.py               # wait_for_screens, ensure_shell, deep-link fallback, disclosure toggles
│   │       ├── pagination.py               # scroll_and_collect, page_fingerprint, open_detail_verified()
│   │       ├── auth.py                     # Declarative AuthEngine + HITL pause handling
│   │       ├── manifest_runner.py          # Manifest-first interpreter for pure-spec.yaml library bridges
│   │       ├── otp/
│   │       │   ├── base.py                 # OtpProvider protocol, OtpCode, regex extraction
│   │       │   ├── gmail.py                # Unified Gmail OAuth OTP poller
│   │       │   ├── google_voice.py         # Direct/in-process or stdio bridge into library/google-voice
│   │       │   ├── notification.py         # ADB dumpsys notification --noredact reader (zero app-switch!)
│   │       │   └── totp.py                 # RFC 6238 TOTP generator from secret vault
│   │       ├── mcp_app.py                  # RockyMcpApp: FastMCP wrapper, flat schema guard, CallToolResult(isError),
│   │       │                               # server-side confirm/auth gates, stderr-only logs, hard timeouts, HTTP security
│   │       └── gateway.py                  # "rocky serve <app>" and consolidated "rocky serve --apps a,b,c"
│   ├── rocky-patterns/                     # Pillar 2: Reusable UI & Vendor Archetype Modules
│   │   └── src/rocky_patterns/
│   │       ├── cerner_portal.py            # Tile-based portal + date filter (Dignity Health & other Cerner apps)
│   │       ├── react_native_shell.py       # testID bottom tabs + prefix rows (Form Health & RN apps)
│   │       ├── webview_catalog.py          # Lazy WebView card list + verified detail drilldown (Amazon Pharmacy)
│   │       ├── compose_messaging.py        # Visually-sorted Compose inbox & thread reader (Google Voice, etc.)
│   │       └── pdf_document_viewer.py      # Toolbar-bounded multi-page viewer (Included Health, etc.)
│   └── rocky-builder/                      # Pillar 3: Interactive CLI & Gotabot Studio Pipeline
│       └── src/rocky_builder/
│           ├── cli.py                      # rocky init | list | enable | new | inspect | explore | repair | serve
│           ├── profiler.py                 # Stage 1: multi-tablet & UI stack profiler
│           ├── auth_interview.py           # Stage 2: 2-keypress identity/OTP interview & live trace recorder
│           ├── explorer/
│           │   ├── crawler.py              # Bounded priority-BFS crawler + safe disclosure toggle expansion
│           │   ├── firewall.py             # Two-layer Destructive-Action Firewall
│           │   ├── redactor.py             # Local deterministic PHI/PII format-preserving redactor
│           │   └── graph.py                # Structural screen hashing & AppGraph builder
│           ├── planner/
│           │   ├── proposer.py             # Workflow-oriented feature proposer + rocky-patterns matcher
│           │   ├── selector_ui.py          # Interactive checklist + Record-by-Demonstration mode
│           │   └── spec.py                 # AppBridgeSpec Pydantic schema & spec.yaml compiler
│           ├── codegen/
│           │   ├── scaffold.py             # Deterministic Jinja2 bridge generator + index.yaml updater
│           │   ├── synthesizer.py          # XML-grounded cloud LLM flow synthesizer (when plugin needed)
│           │   ├── validator.py            # Static AST + schema + no-hardcoded-pixels + no-stdout validator
│           │   └── templates/
│           ├── verifier/
│           │   ├── fixtures.py             # Multi-resolution + 12h/24h + taskbar-noise pytest generator
│           │   ├── smoke.py                # Live read-only smoke runner
│           │   └── repair.py               # Bounded 3-iteration self-repair loop
│           └── registry.py                 # Atomic mcp_config.json + Gotabot registry writer
├── library/                                # Shared App Bridge Catalog (ZERO personal data in git!)
│   ├── index.yaml                          # Auto-maintained machine & human catalog
│   ├── amazon-pharmacy/
│   │   ├── spec.yaml                       # Declarative manifest (auth, deep link, screens, tools)
│   │   ├── flows/                          # Optional thin Python plugins (medications.py, orders.py)
│   │   └── tests/fixtures/*.xml            # Redacted golden XML captures (tablet + phone)
│   ├── dignity-health/
│   ├── form-health/
│   ├── google-voice/
│   └── included-health/
└── tests/                                  # Workspace-level core, firewall, redactor & schema tests
```

### 2.2 Local User Overlay (`~/.config/rocky/`)

Personal runtime config, secrets, and optional private/unshared app bridges live strictly outside git:

```text
~/.config/rocky/                            # Local-only (0700) — NEVER committed to git
├── config.yaml                             # otp_channels, identities, devices, app bindings
├── secrets.enc                             # Encrypted local secret vault (Linux mini PC)
└── library/                                # Optional private app bridge overlay (same format as rocky/library/)
    └── my-private-hoa-app/
        └── spec.yaml
```

### 2.3 System Architecture (Dedicated Mini PC Multi-Tablet Topology)

```mermaid
flowchart TD
    subgraph MiniPC["Dedicated Mini PC (Gotabot + Home Assistant — No Local AI)"]
        GA["Gotabot Orchestrator & Agents"]
        CFG["Local Config & Vault (~/.config/rocky/config.yaml + secrets.enc)"]
        RB["rocky-builder (new / explore / repair / list)"]
        RED["Local Deterministic PHI/PII Redactor"]

        subgraph Monorepo["Single rocky uv Workspace (bradree13/rocky)"]
            GW["rocky serve (Per-App or Multi-App Gateway)"]
            LIB["library/ Catalog (spec.yaml + optional thin plugins)"]
            PAT["rocky-patterns (Reusable UI & Vendor Modules)"]
            CORE["rocky-core (DevicePool, DeviceLock, ViewportMetrics, OTP, MCP Hygiene)"]
        end
    end

    LLM["Cloud LLM API (Gemini / Claude — Redacted Payloads Only)"]
    T1["Android 16 Tablet #1 (USB/ADB)"]
    T2["Android Tablet/Phone #2 (USB/ADB)"]

    GA -->|"stdio (stderr-only) or secured Streamable HTTP"| GW
    GW --> LIB
    GW --> CFG
    LIB --> PAT
    LIB --> CORE
    RB --> RED
    RED -->|"Redacted XML & AppGraph"| LLM
    RB --> CORE
    RB -->|"Writes Bridge & Updates index.yaml"| LIB
    CORE --> T1
    CORE --> T2
```

---

## 3. Shared Identity, Auth Code Channel & App Binding Design (`profiles.py`)

Eliminates repeating emails, OAuth paths, profile names, and OTP plumbing across apps while keeping `rocky/library/` 100% free of personal data.

### 3.1 `~/.config/rocky/config.yaml` Schema

```yaml
schema_version: "1.0"

otp_channels:
  gmail_brad:
    type: "gmail_oauth"
    email: "bradree13@gmail.com"
    token_path: "~/.google-mcp/tokens/bradree13.json"

  sms_google_voice:
    type: "rocky_bridge_sms"              # Calls library/google-voice directly under active DeviceLock!
    bridge: "google-voice"
    supports_24h_clock: true

  sms_tablet_notif:
    type: "android_notification"          # Reads SMS/email OTP via dumpsys notification (zero app switch)

  totp_vault:
    type: "totp"

identities:
  brad:
    display_name: "Brad"                  # Used for profile pickers (e.g., Amazon Pharmacy)
    full_name: "Brad Ree"
    username: "bradree13@gmail.com"
    email: "bradree13@gmail.com"
    phone: "+1XXXXXXXXXX"
    default_email_otp: "gmail_brad"
    default_sms_otp: "sms_google_voice"

devices:
  tablet_primary:
    serial: "3731105H8087JV"
    role: "default"

apps:
  dignity-health:
    identity: "brad"                      # Inherits username, email, and gmail_brad OTP channel
    password_ref: "vault:dignity-health/brad"
    defaults:
      doctor_name: "Joan Novacek"
      doctor_office: "FNP - Family Medical Center - Arnold, CA"

  form-health:
    identity: "brad"                      # Passwordless: inherits email + gmail_brad automatically

  amazon-pharmacy:
    identity: "brad"                      # Inherits display_name ("Brad") + sms_google_voice automatically

  included-health:
    identity: "brad"
    password_ref: "vault:included-health/brad"

  google-voice:
    identity: "brad"
```

### 3.2 Resolution Precedence

At runtime, `RockyConfig.resolve_app(slug)` merges in deterministic order:
1. App manifest defaults (`library/<slug>/spec.yaml`)
2. Local user identity (`identities[app.identity]`) & OTP channel (`otp_channels[channel_id]`)
3. Per-app overrides in `~/.config/rocky/config.yaml` (`apps.<slug>`)
4. Environment variable overrides (`ROCKY_<APP>_*` / `ANDROID_SERIAL`)
5. Secret dereferencing (`vault:...` -> Linux encrypted vault / `keychain:...` -> macOS Keychain / `env:...`), **never logged or serialized back to MCP responses**.

---

## 4. `rocky-core` Runtime SDK & MCP Hygiene Layer

### 4.1 Dynamic Viewport & Android 16 Taskbar Filter (`viewport.py`)

```python
SYSTEM_PACKAGES = frozenset({
    "com.android.systemui",
    "com.android.launcher3",
    "com.google.android.apps.nexuslauncher",
    "com.sec.android.app.launcher",
})

def is_system_node(node: UiNode) -> bool:
    pkg = (node.package or "").strip()
    return bool(pkg) and (pkg in SYSTEM_PACKAGES or "launcher" in pkg.lower())

def app_nodes(nodes: Sequence[UiNode], package_name: str | None = None) -> list[UiNode]:
    if package_name:
        exact = [n for n in nodes if n.package == package_name]
        if exact:
            return exact
    return [n for n in nodes if not is_system_node(n)]
```

`ViewportMetrics` computes `screen_width`, `screen_height`, `top_y`, and `bottom_y` live from the active toolbar, WebView, bottom tabs, or composer bar—exposing `min_card_width`, `x_ratio(frac)`, and `sort_visual(nodes)` so bridges never hardcode pixel bounds or depend on Compose XML ordering.

### 4.2 Multi-Tablet `DevicePool` & Re-Entrant `DeviceLock`

- **`DevicePool` (`pool.py`):** Maps an app's `package_name` to its configured `device` in `config.yaml`, or auto-discovers which USB/ADB-attached tablet has `pm path <package_name>` installed (60s cache).
- **Per-Serial `DeviceLock` (`lock.py`):** POSIX file lock (`~/.gotabot/locks/adb-<serial>.lock`) + JSON lease sidecar (`lease_id`, `owner`, `pid`, `expires_at`).
  - Supports **in-process re-entrancy** (when `amazon-pharmacy` calls `library/google-voice`'s SMS flow directly inside `rocky`) **and** **cross-process token re-entrancy** (`GOTABOT_ADB_LEASE_TOKEN=<lease_id>`) if invoked across separate stdio MCP processes.
  - Guarantees `finally:` release on timeout/cancellation and reclaims stale dead-PID locks automatically.

### 4.3 Manifest-First Execution + Optional Python Plugin (`manifest_runner.py`)

Every directory in `library/<slug>/` requires **only `spec.yaml`** to be runnable:
- **Tier 1 (Pure Manifest Bridge — 0 LOC Python):** Standard auth, tab navigation, progressive-disclosure toggle clicks, paginated list extraction, and key-value detail extraction are executed directly by `ManifestRunner` using `rocky-core` + `rocky-patterns`.
- **Tier 2 (Hybrid Bridge — `spec.yaml` + Thin `flows/*.py`):** When an app has intricate custom parsing (e.g., Amazon Pharmacy WebView prescription details or Google Voice Compose chat bubbles), `spec.yaml` declares `handler: "flows.medications:get_active_medications"` while still delegating auth, locking, viewport metrics, and MCP registration to `rocky-core`.

### 4.4 MCP Schema, Security & Transport Hygiene (`mcp_app.py`)

Codifies every Gotabot Dec 17 MCP standard into the shared server base:

1. **Simple Flat Tool Schemas:** Enforces primitive/flat argument signatures (`str`, `int`, `bool`, `Literal[...]`, optional flat dicts) — avoiding recursive `$ref` and complex nested `oneOf`/`anyOf` that trip MCP clients.
2. **Domain Failures via `CallToolResult(isError=True)`:** Domain errors (`DEVICE_LOCKED`, `SESSION_EXPIRED`, `TABLET_UNSUPPORTED_BANNER`, `OTP_REQUIRED`, `CONFIRMATION_REQUIRED`, `SELECTOR_DRIFT`) return structured `CallToolResult(isError=True)` payloads containing `error_code`, `message`, and an explicit `recovery_hint` (never crashing the transport or returning opaque stack traces).
3. **Server-Side Enforced Auth & Approval Gates:** Because MCP tool annotations (`readOnlyHint`, `destructiveHint`) are advisory, `RockyMcpApp` enforces **server-side** session authentication checks and **server-side `confirm: bool = False` dry-run guards** on every write tool before any mutating tap executes.
4. **Workflow-Oriented + Paginated Payloads:** Tools expose cohesive user workflows (`get_active_medications`, `get_orders`, `list_messages`) with `limit` / `cursor` pagination rather than raw UI-tap primitives.
5. **Transport Hygiene:**
   - **Stdio:** Redirects all Python logging strictly to `sys.stderr` (or MCP protocol logging), guarding `sys.stdout` exclusively for JSON-RPC frames.
   - **Hard Timeouts & Cancellation:** Every tool executes inside an enforced `asyncio.wait_for(..., timeout=tool_timeout)` with clean `DeviceLock` release on cancellation.
   - **Streamable HTTP (Optional Mini PC LAN Mode):** Validates `Origin` headers against an explicit allowlist and enforces OAuth 2.1 bearer token verification before dispatching any tool call.

### 4.5 Single-Bridge & Multi-App Gateway (`gateway.py`)

```bash
# Serve a single bridge (standard per-app MCP entry in mcp_config.json)
uv --directory /Users/brad/dev/skullcreak/rocky run rocky serve amazon-pharmacy

# Serve multiple bridges through one consolidated namespaced MCP server
uv --directory /Users/brad/dev/skullcreak/rocky run rocky serve --apps dignity-health,form-health,amazon-pharmacy
```

---

## 5. `rocky-builder` 5-Stage Forging Pipeline

```mermaid
sequenceDiagram
    participant U as User
    participant RB as rocky-builder CLI
    participant CFG as ~/.config/rocky/config.yaml
    participant L as DeviceLock
    participant D as AndroidDevice
    participant R as Local PHI Redactor
    participant LLM as Cloud LLM
    participant V as AST/Schema Validator & Verifier

    U->>RB: Connect tablet, open app, run "rocky new"
    RB->>L: Acquire exclusive build lease
    RB->>D: Profile API, wm size, 12h/24h clock, taskbar, pkg, UI stack
    RB->>RB: Check library/index.yaml (reuse if already implemented!)
    RB->>CFG: Load configured identities & OTP channels
    RB->>U: 2-keypress interview (identity, auth mode, optional deep link, OTP channel)
    opt Signed Out or Tablet Banner
        RB->>D: Run open_url() / guided login trace (HITL on CAPTCHA)
    end
    loop Safe Read-Only Crawl (max 25 screens)
        RB->>D: dump_xml() -> app_nodes() taskbar filter -> ViewportMetrics
        RB->>R: Local deterministic PHI/PII redaction
        RB->>RB: Two-Layer Destructive-Action Firewall + Safe Disclosure Check
        RB->>D: Tap SAFE nav node or safe read-only disclosure toggle
    end
    RB->>LLM: Send redacted AppGraph -> match rocky-patterns & propose workflow tools
    RB->>U: Interactive checklist (READ defaults + WRITE opt-in)
    RB->>RB: Compile library/<slug>/spec.yaml (+ optional thin flows/*.py)
    RB->>V: Static AST & Schema Validator (IDs, no hardcoded pixels, flat schemas, no stdout)
    RB->>V: Run golden pytest (800x1280 + 1200x1920 scaling, 12h/24h, taskbar noise)
    opt Live Read-Only Smoke Test
        RB->>V: Run READ tools live on tablet (max 3 repair iterations)
    end
    RB->>RB: Update library/index.yaml + bind app in ~/.config/rocky/config.yaml
    RB->>U: Register "rocky serve <slug>" in mcp_config.json / Gotabot
    RB->>L: Release build lease
```

### 5.1 Two-Layer Destructive-Action Firewall & Local PHI Redactor

- **Layer 1 (Deterministic Fail-Closed):** Blocks mutating verbs (`send`, `submit`, `delete`, `cancel`, `pay`, `buy`, `order`, `refill`, `transfer`, `book`, `schedule`, `call`, `sign out`, `log out`, `turn off automatic refill`), stops at any `EditText` form boundary (recording fields without submitting), and catches external package exits.
- **Layer 2 (Context-Aware Safe Disclosure Classifier):** Permits read-only reveal toggles (`Show Weight History`, `View all`, `Upcoming`/`Past`, `Last 30 Days`/`All Time`) while blocking ambiguous or mutating controls.
- **Local PHI Redactor:** Scrubs `password="true"`, emails, phones, DOBs, SSNs, Rx numbers, patient/provider names, and clinical notes into **format-preserving synthetic placeholders** locally on the mini PC / Mac before any cloud LLM prompt or saving into `library/<slug>/tests/fixtures/*.xml`.

### 5.2 Static AST, Form-Factor & MCP Schema Validator (`validator.py`)

Hard pre-test gate that rejects generated bridges before `pytest` runs if ANY rule fails:
1. **Selector Grounding:** Every `resource_id` / `resource_id_prefix` / `screen_id` exists in `spec.yaml` or captured XML fixtures.
2. **Zero Hardcoded Pixels:** No raw numeric bounds `>= 150` compared directly to `bounds[0..3]` outside `ViewportMetrics`.
3. **No `systemui`-Only Filters:** Rejects `!= "com.android.systemui"` in favor of `app_nodes()`.
4. **Simple Flat MCP Schemas:** Inspects generated FastMCP tool JSON schemas and rejects recursive `$ref` or deeply nested `oneOf`/`anyOf`.
5. **Server-Side Safety & Hygiene:** Rejects `device.d.info`, `print()`/`stdout` handlers, `list_with_detail` flows missing `open_detail_verified()`, and `WRITE` tools missing server-side `confirm` validation.

### 5.3 Auto-Generated Multi-Condition Test Suite (`verifier/fixtures.py`)

Every forged bridge automatically ships with offline `pytest` coverage testing:
- Real redacted XML fixtures (`library/<slug>/tests/fixtures/*.xml`),
- **Android 16 Launcher Taskbar Noise Injection** (appends `com.android.launcher3` nodes and asserts identical parsing),
- **Cross-Resolution Bound Scaling** (scales fixture coordinates between 800×1280 tablet and 1200×1920 phone and asserts identical output),
- **12h + 24h Clock Fuzzing** (validates both `2:05 PM` and `14:05` timestamps),
- **MCP Tool Schema & `isError` Contract Checks**.

---

## 6. Legacy Fleet Consolidation Plan (5 Repos -> `rocky/library/`)

| Legacy Repo | Destination in `rocky` | Current LOC | Projected `library/` LOC | Phase | Key Upgrades Gained |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `boucher` (`dignity-health-app`) | `library/dignity-health/` | 4,056 | ~1,200 (uses `cerner_portal`) | **Phase 1** | **Immediate Android 16 tablet fix**, `DeviceLock`, shared `brad` + `gmail_brad` |
| `wally` (`amazon-pharmacy`) | `library/amazon-pharmacy/` | 4,418 | ~950 (uses `webview_catalog`) | **Phase 1** | Shared `open_url`, `open_detail_verified`, in-process `google-voice` OTP |
| `stockton` (`Google-Voice`) | `library/google-voice/` | 2,650 | ~800 (uses `compose_messaging`) | **Phase 1** | Re-entrant `DeviceLock`, shared 12h/24h `time_utils` |
| `flowers` (`included-health-app`) | `library/included-health/` | 4,190 | ~1,100 (uses `pdf_document_viewer`) | **Phase 4** | Unified `ViewportMetrics`, taskbar filter, shared `brad` identity |
| `mountain` (`form-health-app`) | `library/form-health/` | 4,766 | ~1,200 (uses `react_native_shell`) | **Phase 4** | Unified `ViewportMetrics`, disclosure helpers, shared `gmail_brad` |
| **Total (+ Core & Patterns ~2,600 LOC)** | **Single `bradree13/rocky` repo** | **20,080 (5 repos)** | **~7,850 (1 repo)** | — | **-61% net LOC, 1 virtualenv, 1-place bugfixes** |

---

## 7. Phased Implementation Plan

| Phase | Target Window | Concrete Deliverables | Exit Gate |
| :--- | :---: | :--- | :--- |
| **Phase 1: `rocky-core`, Identity Registry & First 3 Library Bridges** | Week 1 | Scaffold `rocky` `uv` workspace; build `rocky-core` (`device`+`open_url`, `pool`, `lock`, `viewport`+taskbar, `time_utils` 12h/24h, `profiles`, `secrets`, `selectors`, `pagination`+`open_detail_verified`, `otp/*`, `mcp_app`, `gateway`) + `rocky init`/`list`/`serve`. Migrate `dignity-health` (`boucher`), `amazon-pharmacy` (`wally`), and `google-voice` (`stockton`) into `library/`. | Core `pytest` green; `dignity-health` works cleanly on 800×1280 Android 16 tablet; `amazon-pharmacy` -> `google-voice` OTP succeeds under `DeviceLock` using `~/.config/rocky/config.yaml`. |
| **Phase 2: Explorer, Firewall, PHI Redactor & `rocky-patterns`** | Week 2 | Build `rocky-builder` Stages 1–3 (`profiler`, `auth_interview`, read-only `explorer` with Two-Layer Firewall & safe disclosure toggles, local PHI `redactor`, `app_graph.json`) and extract `rocky-patterns`. | 0% destructive taps on 100-screen adversarial suite; 0 PHI leaks; maps live apps cleanly on 800×1280 tablet. |
| **Phase 3: Manifest-First Codegen, Static Validator & `rocky repair`** | Week 3 | Build Stages 4–5 (`proposer`, `manifest_runner`, `spec.yaml` compiler, XML-grounded synthesizer, AST + flat-schema + no-hardcoded-pixels + no-stdout validator, multi-resolution/12h-24h/taskbar-noise `pytest` generator, live smoke + 3-iter repair, `rocky repair`, atomic registration). | Net-new Android app forged into `library/` on Android 16 tablet in `< 20 min`, `< 850 LOC`, passing all automated & live read-only checks. |
| **Phase 4: Complete Migration & Gotabot Studio UI** | Week 4 | Migrate `included-health` (`flowers`) & `form-health` (`mountain`) into `library/`; integrate Rocky Bridge library browser, onboarding wizard, and repair dashboard into Gotabot's Web UI on the dedicated mini PC. | 5/5 legacy bridges running from `rocky/library/`; legacy repos archived; self-service onboarding live in Gotabot. |
