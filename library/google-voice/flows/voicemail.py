"""Google Voice voicemail flows: list voicemails and read transcripts."""

from __future__ import annotations

import re
from collections.abc import Sequence

from rocky_core.device import AndroidDevice, UiNode
from ..models import ReadVoicemailResult, VoicemailsListResult, VoicemailSummary
from ..selectors import (
    GOOGLE_VOICE_PACKAGE,
    RID_VM_DURATION,
    RID_VM_NAME,
    RID_VM_SNIPPET,
    RID_VM_WHEN,
    find_all_by_short_id,
)
from .common import (
    DeviceLockedError,
    SessionRequiredError,
    navigate_to_voicemail,
    page_fingerprint,
    scroll_page_down,
    wait_settled,
)

VOICEMAIL_EMPTY_PHRASES = (
    "no voicemail",
    "you have no voicemails",
    "your voicemails will appear here",
)

DURATION_SLASH_RE = re.compile(r"^\d+:\d{2}\s*/\s*(\d+:\d{2})$")


def _normalize_digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _is_empty_voicemail(nodes: Sequence[UiNode]) -> bool:
    return any(
        any(p in n.label.lower() for p in VOICEMAIL_EMPTY_PHRASES)
        for n in nodes
        if n.package == GOOGLE_VOICE_PACKAGE and n.label
    )


def parse_voicemails_from_nodes(
    nodes: Sequence[UiNode],
) -> list[tuple[VoicemailSummary, UiNode]]:
    """Parse voicemail rows from the Google Voice Voicemail tab."""
    name_nodes = find_all_by_short_id(nodes, RID_VM_NAME)
    if not name_nodes:
        return []

    when_nodes = find_all_by_short_id(nodes, RID_VM_WHEN)
    snippet_nodes = find_all_by_short_id(nodes, RID_VM_SNIPPET)
    duration_nodes = find_all_by_short_id(nodes, RID_VM_DURATION)

    row_containers = [
        n
        for n in nodes
        if n.package == GOOGLE_VOICE_PACKAGE
        and n.clickable
        and n.short_class in {"FrameLayout", "RelativeLayout", "LinearLayout", "ViewGroup", "View"}
        and (n.bounds[2] - n.bounds[0]) >= 500
        and 60 <= (n.bounds[3] - n.bounds[1]) <= 260
    ]

    name_nodes.sort(key=lambda n: n.bounds[1])

    results: list[tuple[VoicemailSummary, UiNode]] = []
    for name_node in name_nodes:
        caller = name_node.text.strip()
        if not caller:
            continue

        nx, ny = name_node.center
        row_node: UiNode | None = None
        for c in row_containers:
            if c.bounds[0] <= nx <= c.bounds[2] and c.bounds[1] <= ny <= c.bounds[3]:
                row_node = c
                break

        if row_node is not None:
            ry1, ry2 = row_node.bounds[1] - 6, row_node.bounds[3] + 6
        else:
            ry1, ry2 = name_node.bounds[1] - 30, name_node.bounds[3] + 90
            row_node = name_node

        when = next(
            (w.text.strip() for w in when_nodes if ry1 <= w.center[1] <= ry2 and w.text.strip()),
            None,
        )
        transcript = next(
            (s.text.strip() for s in snippet_nodes if ry1 <= s.center[1] <= ry2 and s.text.strip()),
            None,
        )
        duration = next(
            (d.text.strip() for d in duration_nodes if ry1 <= d.center[1] <= ry2 and d.text.strip()),
            None,
        )
        unread = name_node.content_desc.strip().lower().startswith("new voicemail")

        results.append(
            (
                VoicemailSummary(
                    index=len(results),
                    caller=caller,
                    timestamp=when,
                    duration=duration,
                    unread=unread,
                    transcript=transcript,
                ),
                row_node,
            )
        )

    return results


def parse_voicemail_detail_from_nodes(
    nodes: Sequence[UiNode],
) -> dict[str, str | None]:
    """Parse caller, full transcript, duration, call type, and timestamp from an opened voicemail screen."""
    gv_nodes = [n for n in nodes if n.package == GOOGLE_VOICE_PACKAGE]

    hdr_candidates = sorted(
        (
            n
            for n in gv_nodes
            if "TextView" in n.class_name and n.text.strip() and 24 <= n.bounds[1] <= 145
        ),
        key=lambda n: (n.bounds[1], n.bounds[0]),
    )
    caller: str | None = hdr_candidates[0].text.strip() if hdr_candidates else None
    header_bottom = hdr_candidates[0].bounds[3] if hdr_candidates else 145

    # Find SeekBar / Play controls vertical position to bound the transcript section above it
    player_y = 9999
    for n in gv_nodes:
        if "SeekBar" in n.class_name or n.content_desc.strip().lower() in {"play", "pause", "speaker on", "speaker off"}:
            player_y = min(player_y, n.bounds[1])

    # Find "Voicemail" section header y
    vm_header_y = 145
    for n in gv_nodes:
        if "TextView" in n.class_name and n.text.strip().lower() == "voicemail":
            vm_header_y = n.bounds[3]
            break

    # Collect transcript text blocks between "Voicemail" header and SeekBar/player
    transcript_parts: list[str] = []
    duration: str | None = None
    call_type: str | None = None
    timestamp: str | None = None

    text_nodes = sorted(
        [n for n in gv_nodes if "TextView" in n.class_name and n.text.strip()],
        key=lambda n: (n.bounds[1], n.bounds[0]),
    )

    for tn in text_nodes:
        txt = tn.text.strip()
        y1 = tn.bounds[1]
        if y1 <= max(header_bottom + 4, 76):
            continue
        if txt.lower() == "voicemail":
            continue

        m_dur = DURATION_SLASH_RE.match(txt)
        if m_dur:
            duration = m_dur.group(1)
            continue

        if vm_header_y - 4 <= y1 < player_y:
            transcript_parts.append(txt)
        elif y1 > player_y:
            if call_type is None and any(
                k in txt.lower() for k in ("missed call", "incoming call", "call", "voicemail")
            ):
                call_type = txt
            elif timestamp is None:
                timestamp = txt

    transcript = "\n".join(transcript_parts).strip() or None
    return {
        "caller": caller,
        "transcript": transcript,
        "duration": duration,
        "call_type": call_type,
        "timestamp": timestamp,
    }


def _matches_voicemail(vm: VoicemailSummary, query: str) -> bool:
    q = query.strip().lower()
    if not q:
        return False
    haystack = " ".join(filter(None, [vm.caller, vm.timestamp, vm.transcript, vm.duration])).lower()
    if q in haystack:
        return True
    q_digits = _normalize_digits(q)
    if len(q_digits) >= 4 and q_digits in _normalize_digits(vm.caller):
        return True
    return False


def list_voicemails_flow(
    device: AndroidDevice,
    *,
    limit: int = 20,
    unread_only: bool = False,
    include_transcript: bool = True,
    max_scrolls: int = 8,
) -> VoicemailsListResult:
    """List voicemails and their transcripts from the Google Voice Voicemail tab."""
    try:
        nodes = navigate_to_voicemail(device)
    except DeviceLockedError as exc:
        return VoicemailsListResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return VoicemailsListResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return VoicemailsListResult(status="error", message=f"Failed to open Voicemail: {exc}")

    collected: list[VoicemailSummary] = []
    seen_keys: set[tuple[str, str | None, str | None]] = set()
    seen_total = 0
    prev_fp: tuple[str, ...] | None = None

    for _ in range(max_scrolls):
        if _is_empty_voicemail(nodes) and not parse_voicemails_from_nodes(nodes):
            break
        for vm, _ in parse_voicemails_from_nodes(nodes):
            key = (vm.caller, vm.timestamp, vm.duration)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            idx = seen_total
            seen_total += 1
            if unread_only and not vm.unread:
                continue
            item = vm.model_copy(
                update={
                    "index": idx,
                    "transcript": vm.transcript if include_transcript else None,
                }
            )
            collected.append(item)
            if len(collected) >= limit:
                break
        if len(collected) >= limit:
            break
        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        scroll_page_down(device)
        nodes = device.dump_nodes()

    return VoicemailsListResult(
        status="ok",
        message=(
            f"Found {len(collected)} {'unread ' if unread_only else ''}voicemail(s)."
            if collected
            else f"No {'unread ' if unread_only else ''}voicemails found."
        ),
        voicemails=collected,
    )


def read_voicemail_flow(
    device: AndroidDevice,
    *,
    query: str | None = None,
    index: int | None = None,
    open_detail: bool = False,
    max_scrolls: int = 8,
) -> ReadVoicemailResult:
    """Read a voicemail's transcript from Google Voice by query or 0-based index.

    By default (`open_detail=False`), extracts the complete transcript directly from the
    Voicemail list without marking unread voicemails as read. If `open_detail=True` (or if
    the list transcript is empty/truncated), opens the voicemail detail screen to read the
    full expanded transcript and call metadata.
    """
    try:
        nodes = navigate_to_voicemail(device)
    except DeviceLockedError as exc:
        return ReadVoicemailResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return ReadVoicemailResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return ReadVoicemailResult(status="error", message=f"Failed to open Voicemail: {exc}")

    seen_keys: set[tuple[str, str | None, str | None]] = set()
    seen_count = 0
    prev_fp: tuple[str, ...] | None = None

    matched_vm: VoicemailSummary | None = None
    matched_row: UiNode | None = None

    for _ in range(max_scrolls):
        for vm, row_node in parse_voicemails_from_nodes(nodes):
            key = (vm.caller, vm.timestamp, vm.duration)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            cur_idx = seen_count
            seen_count += 1

            is_match = False
            if index is not None and cur_idx == index:
                is_match = True
            elif query is not None and _matches_voicemail(vm, query):
                is_match = True

            if is_match:
                matched_vm = vm.model_copy(update={"index": cur_idx})
                matched_row = row_node
                break

        if matched_vm is not None:
            break
        if _is_empty_voicemail(nodes):
            break
        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        scroll_page_down(device)
        nodes = device.dump_nodes()

    if matched_vm is None or matched_row is None:
        return ReadVoicemailResult(
            status="not_found",
            message=f"No voicemail matched query={query!r}, index={index!r}.",
        )

    snippet = matched_vm.transcript or ""
    snippet_looks_incomplete = (not snippet) or snippet.endswith("...") or snippet.endswith("…")

    if not open_detail and not snippet_looks_incomplete:
        return ReadVoicemailResult(
            status="ok",
            message=f"Read voicemail transcript from {matched_vm.caller!r} ({matched_vm.timestamp}).",
            caller=matched_vm.caller,
            timestamp=matched_vm.timestamp,
            duration=matched_vm.duration,
            unread=matched_vm.unread,
            transcript=snippet,
        )

    # Open voicemail detail screen to read full expanded transcript and metadata
    device.tap_node(matched_row, pause=1.5)
    detail_nodes = wait_settled(device, timeout=8.0)
    detail = parse_voicemail_detail_from_nodes(detail_nodes)

    # Return to Voicemail list cleanly
    device.press_back(pause=0.8)

    final_transcript = detail["transcript"] or matched_vm.transcript
    return ReadVoicemailResult(
        status="ok",
        message=(
            f"Read expanded voicemail transcript from "
            f"{detail['caller'] or matched_vm.caller!r} ({detail['timestamp'] or matched_vm.timestamp})."
        ),
        caller=detail["caller"] or matched_vm.caller,
        timestamp=detail["timestamp"] or matched_vm.timestamp,
        duration=detail["duration"] or matched_vm.duration,
        unread=matched_vm.unread,
        transcript=final_transcript,
        call_type=detail["call_type"],
    )
