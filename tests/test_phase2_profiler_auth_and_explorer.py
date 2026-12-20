"""Integration tests for Stage 1 profiler, Stage 2 auth interview, Stage 3 SafeAppExplorer & rocky-patterns."""

from __future__ import annotations

from pathlib import Path

from rocky_builder.auth_interview import capture_auth_trace, run_auth_interview
from rocky_builder.explorer import AppGraph, ExplorerConfig, LocalPhiRedactor, SafeAppExplorer
from rocky_builder.profiler import classify_ui_stack, profile_foreground_app
from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.profiles import IdentityConfig, OtpChannelConfig, RockyUserConfig
from rocky_core.secrets import LocalEncryptedVault, SecretStore
from rocky_patterns.matcher import match_patterns
from rocky_patterns.pdf_document_viewer import extract_document_body_lines
from rocky_patterns.react_native_shell import find_prefix_row_containers

PKG = "co.formhealth"


def _xml_doc(nodes_xml: str) -> str:
    return f'<hierarchy rotation="0">{nodes_xml}</hierarchy>'


def _xnode(
    *,
    pkg: str = PKG,
    cls: str = "android.widget.TextView",
    rid: str = "",
    text: str = "",
    desc: str = "",
    clickable: bool = False,
    selected: bool = False,
    bounds: str = "[20,120][780,180]",
) -> str:
    full_rid = f"{pkg}:id/{rid}" if rid and ":" not in rid else rid
    return (
        f'<node package="{pkg}" class="{cls}" resource-id="{full_rid}" '
        f'text="{text}" content-desc="{desc}" hint="" '
        f'clickable="{"true" if clickable else "false"}" '
        f'focusable="{"true" if clickable else "false"}" focused="false" enabled="true" '
        f'selected="{"true" if selected else "false"}" password="false" scrollable="false" '
        f'bounds="{bounds}" />'
    )


class _FakeTabletDevice:
    """Deterministic in-memory Android 16 800x1280 tablet simulator (with launcher taskbar)."""

    def __init__(self) -> None:
        self.package_name = PKG
        self.serial = "FAKE_TAB_800"
        self.current_state = "home"
        self.tapped_labels: list[str] = []
        self.history: list[str] = []

        taskbar = _xnode(pkg="com.android.launcher3", text="Chrome", clickable=True, bounds="[40,1210][120,1280]")
        tabs = (
            _xnode(rid="tab-home", text="Home", clickable=True, selected=True, bounds="[0,1120][260,1200]")
            + _xnode(rid="tab-vitals", text="Vitals", clickable=True, bounds="[270,1120][530,1200]")
            + _xnode(rid="tab-support", text="Support", clickable=True, bounds="[540,1120][800,1200]")
        )
        self.screens: dict[str, tuple[str, str]] = {
            "home": (
                PKG,
                _xml_doc(
                    taskbar
                    + _xnode(rid="header-title", text="Home", bounds="[20,40][300,90]")
                    + _xnode(
                        rid="home-appointment-section-row-123",
                        text="Brad Ree Visit",
                        clickable=True,
                        bounds="[20,160][780,260]",
                    )
                    + _xnode(
                        rid="home-schedule-unbooked-banner-medical-btn",
                        text="Schedule medical visit",
                        clickable=True,
                        bounds="[20,300][780,380]",
                    )
                    + tabs
                ),
            ),
            "vitals": (
                PKG,
                _xml_doc(
                    taskbar
                    + _xnode(rid="vitals-screen", text="Vitals", bounds="[20,40][300,90]")
                    + _xnode(
                        rid="show-weight-btn",
                        text="Show Weight History",
                        clickable=True,
                        bounds="[20,180][400,240]",
                    )
                    + _xnode(rid="tab-home", text="Home", clickable=True, bounds="[0,1120][260,1200]")
                    + _xnode(rid="tab-vitals", text="Vitals", clickable=True, selected=True, bounds="[270,1120][530,1200]")
                    + _xnode(rid="tab-support", text="Support", clickable=True, bounds="[540,1120][800,1200]")
                ),
            ),
            "vitals_expanded": (
                PKG,
                _xml_doc(
                    taskbar
                    + _xnode(rid="vitals-screen", text="Vitals", bounds="[20,40][300,90]")
                    + _xnode(rid="vitals-weight-section", text="185.2 lbs on 12/19/2026", bounds="[20,260][780,320]")
                    + _xnode(rid="tab-home", text="Home", clickable=True, bounds="[0,1120][260,1200]")
                    + _xnode(rid="tab-vitals", text="Vitals", clickable=True, selected=True, bounds="[270,1120][530,1200]")
                    + _xnode(rid="tab-support", text="Support", clickable=True, bounds="[540,1120][800,1200]")
                ),
            ),
            "support": (
                PKG,
                _xml_doc(
                    taskbar
                    + _xnode(rid="chat-section", text="Support", bounds="[20,40][300,90]")
                    + _xnode(cls="android.widget.EditText", rid="chat-message-input", text="", clickable=True, bounds="[20,1020][620,1090]")
                    + _xnode(rid="chat-send-message-button", text="Send", clickable=True, bounds="[640,1020][780,1090]")
                    + _xnode(rid="tab-home", text="Home", clickable=True, bounds="[0,1120][260,1200]")
                    + _xnode(rid="tab-vitals", text="Vitals", clickable=True, bounds="[270,1120][530,1200]")
                    + _xnode(rid="tab-support", text="Support", clickable=True, selected=True, bounds="[540,1120][800,1200]")
                ),
            ),
            "appointment_detail": (
                PKG,
                _xml_doc(
                    taskbar
                    + _xnode(rid="header-title", text="Appointment Details", bounds="[20,40][400,90]")
                    + _xnode(rid="provider-name", text="Dr. Jane Smith | bradree13@gmail.com", bounds="[20,160][780,220]")
                    + _xnode(rid="cancel-appt-btn", text="Cancel Appointment", clickable=True, bounds="[20,300][780,380]")
                ),
            ),
        }

    def resolved_serial(self) -> str:
        return self.serial

    def get_prop(self, prop: str) -> str:
        return {"ro.product.model": "P35_ROW", "ro.build.version.release": "16"}.get(prop, "unknown")

    def screen_size(self) -> tuple[int, int]:
        return (800, 1280)

    def clock_format(self) -> str:
        return "24h"

    def is_screen_on(self) -> bool:
        return True

    def is_locked(self) -> bool:
        return False

    def current_app(self) -> tuple[str | None, str | None]:
        pkg, _ = self.screens[self.current_state]
        return pkg, ".MainActivity"

    def shell(self, cmd: str) -> str:
        if cmd.startswith("dumpsys package"):
            return "versionCode=418 minSdk=26\nversionName=4.18.2\napplication-label:'Form Health'"
        return ""

    def dump_xml(self) -> str:
        return self.screens[self.current_state][1]

    def dump_nodes(self) -> list[UiNode]:
        return parse_hierarchy(self.dump_xml())

    def dismiss_autofill_dialog(self) -> bool:
        return False

    def nudge_webview(self) -> None:
        return None

    def launch_app(self, package_name: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
        del package_name, stop_first, wait
        self.current_state = "home"

    def open_url(self, url: str, package_name: str | None = None, *, wait: float = 0.0) -> None:
        del url, package_name, wait
        self.current_state = "home"

    def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
        del pause
        self.tapped_labels.append(node.label or node.short_id)
        self.history.append(self.current_state)
        if node.short_id == "tab-vitals":
            self.current_state = "vitals"
        elif node.short_id == "show-weight-btn":
            self.current_state = "vitals_expanded"
        elif node.short_id == "tab-support":
            self.current_state = "support"
        elif node.short_id == "tab-home":
            self.current_state = "home"
        elif node.short_id == "home-appointment-section-row-123":
            self.current_state = "appointment_detail"

    def press_back(self, pause: float = 0.0) -> None:
        del pause
        if self.history:
            self.current_state = self.history.pop()
        else:
            self.current_state = "home"


def test_stage1_profiler_stage2_auth_and_stage3_safe_explorer(tmp_path: Path) -> None:
    dev = _FakeTabletDevice()

    # Stage 1: Profile foreground app on 800x1280 Android 16 tablet
    profile = profile_foreground_app(dev)  # type: ignore[arg-type]
    assert profile.ui_stack == "react_native"
    assert profile.screen_width == 800 and profile.screen_height == 1280
    assert profile.clock_format == "24h"
    assert profile.version_name == "4.18.2"
    assert "com.android.launcher3" in profile.taskbar_packages
    assert profile.initial_screen_kind == "authenticated_shell"

    # Stage 2: 2-keypress auth interview inherits shared identity & OTP channel cleanly
    user_cfg = RockyUserConfig(
        otp_channels={
            "gmail_brad": OtpChannelConfig(
                type="gmail_oauth",
                email="bradree13@gmail.com",
                token_path="~/.google-mcp/tokens/bradree13.json",
            )
        },
        identities={
            "brad": IdentityConfig(
                display_name="Brad",
                full_name="Brad Ree",
                email="bradree13@gmail.com",
                default_email_otp="gmail_brad",
            )
        },
    )
    vault = SecretStore(
        vault=LocalEncryptedVault(vault_path=tmp_path / "secrets.enc", key_path=tmp_path / ".key")
    )
    auth_spec = run_auth_interview(
        profile,
        slug="form-health",
        user_config=user_cfg,
        secret_store=vault,
        non_interactive=True,
        auth_archetype="passwordless_otp",
    )
    assert auth_spec.identity_name == "brad"
    assert auth_spec.otp_channel_name == "gmail_brad"
    assert auth_spec.otp_kind == "email"

    redactor = LocalPhiRedactor(known_names=["Brad Ree", "Brad"])
    traced = capture_auth_trace(dev, auth_spec, redactor=redactor)  # type: ignore[arg-type]
    assert traced.authenticated_shell_selectors
    assert len(traced.trace_steps) == 1
    assert "Brad Ree" not in traced.trace_steps[0].redacted_xml

    # Stage 3: Safe Read-Only Crawl
    explorer = SafeAppExplorer(
        dev,  # type: ignore[arg-type]
        profile,
        redactor=redactor,
        config=ExplorerConfig(max_screens=10, max_seconds=30.0, tap_pause_seconds=0.0),
    )
    out_dir = tmp_path / "explore_out"
    graph = explorer.explore(out_dir=out_dir, acquire_lock=False)

    # Verify ZERO destructive buttons were tapped!
    for forbidden in ("Schedule medical visit", "Send", "Cancel Appointment", "Chrome"):
        assert forbidden not in dev.tapped_labels

    # Verify safe disclosure toggle WAS expanded!
    assert "Show Weight History" in dev.tapped_labels

    # Verify write boundaries were recorded safely
    all_wbs = [wb.label for s in graph.screens for wb in s.write_boundaries]
    assert "Schedule medical visit" in all_wbs
    assert "Send" in all_wbs

    # Verify PHI redaction in saved XML fixtures
    saved_xmls = list((out_dir / "fixtures").glob("*.xml"))
    assert len(saved_xmls) >= 3
    for xf in saved_xmls:
        raw = xf.read_text(encoding="utf-8")
        assert "Brad Ree" not in raw
        assert "bradree13@gmail.com" not in raw

    # Verify AppGraph persistence & rocky-patterns matching
    reloaded = AppGraph.load(out_dir / "app_graph.json")
    assert "react_native_shell" in reloaded.matched_patterns
    assert len(reloaded.screens) >= 4
    assert len(reloaded.edges) >= 3


def test_rocky_patterns_rn_pdf_and_matcher() -> None:
    # React Native prefix rows exclude modify-btn
    rn_nodes = parse_hierarchy(
        _xml_doc(
            _xnode(rid="home-appointment-section-row-1", text="Visit 1", clickable=True, bounds="[20,160][780,260]")
            + _xnode(rid="home-appointment-modify-btn", text="Modify", clickable=True, bounds="[600,180][760,240]")
        )
    )
    rows = find_prefix_row_containers(
        rn_nodes,
        package_name=PKG,
        row_id_prefixes=("home-appointment-section-row-",),
    )
    assert len(rows) == 1 and rows[0].short_id == "home-appointment-section-row-1"

    # PDF document viewer strips toolbar & taskbar
    pdf_pkg = "com.grandroundshealth.m"
    pdf_nodes = parse_hierarchy(
        _xml_doc(
            _xnode(pkg="com.android.launcher3", text="Dock", bounds="[0,1220][800,1280]")
            + _xnode(pkg=pdf_pkg, rid="pdf_toolbar", text="Close", bounds="[0,40][800,110]")
            + _xnode(pkg=pdf_pkg, text="After Visit Summary", bounds="[20,150][780,200]")
            + _xnode(pkg=pdf_pkg, text="Follow up in 6 months.", bounds="[20,220][780,270]")
        )
    )
    lines = extract_document_body_lines(pdf_nodes, package_name=pdf_pkg)
    assert lines == ["After Visit Summary", "Follow up in 6 months."]

    # UI Stack classifier checks
    flutter_nodes = parse_hierarchy(
        _xml_doc(
            "".join(
                _xnode(cls="io.flutter.embedding.android.FlutterView", text=f"Item {i}", bounds=f"[20,{100+i*60}][780,{150+i*60}]")
                for i in range(5)
            )
        )
    )
    stack, density = classify_ui_stack(flutter_nodes, package_name=PKG)
    assert stack == "flutter" and density > 0.5

    assert "cerner_portal" in match_patterns(
        ui_stack="webview_hybrid",
        package_name="org.dignityhealth.healthelife.chw_ca.play",
    )
