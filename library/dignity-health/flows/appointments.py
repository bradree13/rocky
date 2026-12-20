"""Appointments flows: view appointments by date range and request a new appointment."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from datetime import date
from typing import Literal

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..models import Appointment, AppointmentRequestResult, AppointmentsResult
from ..selectors import find_by_label, find_by_resource_id
from .common import (
    DATE_END_IDS,
    DATE_START_IDS,
    DeviceLockedError,
    SessionRequiredError,
    _set_web_input_value,
    format_portal_date,
    navigate_to_tile,
    page_fingerprint,
    parse_portal_date,
    parse_user_date,
    scroll_page_down,
    wait_not_loading,
)
from .messaging import select_recipient

TIME_FIELD_IDS = ("id_time",)
REASON_FIELD_IDS = ("id_reason",)
PHONE_FIELD_IDS = ("id_phone",)

# Standard 7-day checkbox order on Cerner HealtheLife Request Appointment form
DAY_ORDER = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
DAY_ALIASES = {
    "sun": 0, "sunday": 0,
    "mon": 1, "monday": 1,
    "tue": 2, "tues": 2, "tuesday": 2,
    "wed": 3, "wednesday": 3,
    "thu": 4, "thur": 4, "thurs": 4, "thursday": 4,
    "fri": 5, "friday": 5,
    "sat": 6, "saturday": 6,
}

TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\s*(?:a\.?m\.?|p\.?m\.?|AM|PM)?\b")
PHONE_RE = re.compile(r"\(\d{3}\)\s*\d{3}-\d{4}")


def _wait_for_appointments_mount(device: AndroidDevice, timeout: float = 15.0) -> list[UiNode]:
    """Wait for the Appointments React micro-frontend to render past the header."""
    deadline = time.monotonic() + timeout
    nodes = device.dump_nodes()
    while time.monotonic() < deadline:
        if any(
            n.bounds[1] > ViewportMetrics.from_nodes(nodes).top_y
            and (
                "Spinner" in n.class_name
                or "filter" in n.label.lower()
                or "appointment" in n.label.lower()
                or "reschedule" in n.label.lower()
            )
            for n in nodes
        ):
            return nodes
        time.sleep(0.8)
        nodes = device.dump_nodes()
    return nodes


def parse_appointments_from_nodes(nodes: Sequence[UiNode]) -> list[Appointment]:
    """Parse appointment cards visible in a single UI hierarchy snapshot."""
    content = [
        n
        for n in filter_non_system_nodes(nodes)
        if n.bounds[1] >= ViewportMetrics.from_nodes(nodes).top_y
    ]

    # Each appointment card has a provider avatar Image (desc='<Provider Name>') or a
    # 'Reschedule' / 'More details' action block. Group nodes by provider card anchors.
    card_anchors = [
        i
        for i, n in enumerate(content)
        if (
            n.short_class == "Image"
            and n.content_desc.strip()
            and "filter" not in n.content_desc.lower()
            and "more details" not in n.content_desc.lower()
            and "logo" not in n.content_desc.lower()
        )
    ]

    appointments: list[Appointment] = []
    if card_anchors:
        for pos, a_idx in enumerate(card_anchors):
            start = max(0, a_idx - 6) if pos == 0 else max(card_anchors[pos - 1] + 1, a_idx - 4)
            end = card_anchors[pos + 1] - 3 if pos + 1 < len(card_anchors) else len(content)
            card_nodes = content[start:end]

            provider = content[a_idx].content_desc.strip()
            appt_date: str | None = None
            appt_time: str | None = None
            location_parts: list[str] = []
            details: list[str] = []
            title = f"Appointment with {provider}"

            for n in card_nodes:
                txt = n.text.strip()
                if not txt:
                    continue
                low = txt.lower()
                if low in {"call", "more details", "filter (1)"} or low.startswith("you don't have"):
                    continue
                if re.fullmatch(r"20\d{2}|past \d+ months?", low):
                    continue
                if appt_date is None and parse_portal_date(txt) is not None:
                    appt_date = txt
                elif appt_time is None and TIME_RE.search(txt):
                    appt_time = txt
                elif PHONE_RE.search(txt):
                    if f"Phone: {txt}" not in details:
                        details.append(f"Phone: {txt}")
                elif any(tok in low for tok in ("highway", "hwy", "st,", "ave", "blvd", "rd,", "dr,", "ca ", "az ", "suite", "ste ")):
                    if txt not in location_parts:
                        location_parts.append(txt)
                elif txt != provider and txt not in details:
                    details.append(txt)

            location = " ".join(p.strip() for p in location_parts).replace(" ,", ",") or None
            appointments.append(
                Appointment(
                    title=title,
                    date=appt_date,
                    time=appt_time,
                    provider=provider,
                    location=location,
                    details=details,
                )
            )
    return appointments


def _timeframe_options_for_range(start: date | None, end: date | None) -> list[str]:
    """Choose which Spinner timeframe options ('2026', '2025', etc.) to query."""
    today = date.today()
    if start is None and end is None:
        return [str(today.year)]

    start_year = start.year if start else (end.year if end else today.year)
    end_year = end.year if end else today.year
    years = [str(y) for y in range(min(end_year, today.year), max(start_year, 2021) - 1, -1)]
    return years or [str(today.year)]


def _select_spinner_option(device: AndroidDevice, label: str) -> list[UiNode]:
    nodes = device.dump_nodes()
    sp = next((n for n in nodes if "Spinner" in n.class_name), None)
    if sp is None:
        return nodes
    if sp.text.strip().lower() == label.lower():
        return nodes
    device.tap_node(sp, pause=1.2)
    opt = find_by_label(device.dump_nodes(), (label,), clickable_only=False, exact=True)
    if opt is not None:
        device.tap_node(opt, pause=3.5)
        return wait_not_loading(device, timeout=10.0)
    device.press_back(pause=0.6)
    return device.dump_nodes()


def get_appointments_flow(
    device: AndroidDevice,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    max_scrolls: int = 8,
) -> AppointmentsResult:
    """Navigate to Appointments and collect appointments for the requested date range."""
    parsed_start: date | None = None
    parsed_end: date | None = None
    try:
        if start_date:
            parsed_start = parse_user_date(start_date)
        if end_date:
            parsed_end = parse_user_date(end_date)
    except ValueError as exc:
        return AppointmentsResult(status="error", message=str(exc))

    try:
        navigate_to_tile(device, "Appointments", "appointments")
        nodes = _wait_for_appointments_mount(device, timeout=15.0)
    except DeviceLockedError as exc:
        return AppointmentsResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return AppointmentsResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return AppointmentsResult(status="error", message=f"Failed to open Appointments: {exc}")

    collected: dict[tuple[str, str | None, str | None, str | None], Appointment] = {}
    order: list[tuple[str, str | None, str | None, str | None]] = []

    for option_label in _timeframe_options_for_range(parsed_start, parsed_end):
        nodes = _select_spinner_option(device, option_label)
        prev_fp: tuple[str, ...] | None = None
        stagnant = 0

        for _ in range(max_scrolls + 1):
            for appt in parse_appointments_from_nodes(nodes):
                appt_dt = parse_portal_date(appt.date)
                if parsed_start and appt_dt and appt_dt < parsed_start:
                    continue
                if parsed_end and appt_dt and appt_dt > parsed_end:
                    continue
                if appt.date is None and option_label.isdigit():
                    appt = appt.model_copy(update={"appointment_status": f"Year {option_label}"})

                key = (
                    (appt.provider or appt.title).lower(),
                    appt.date,
                    appt.time,
                    appt.location,
                )
                if key not in collected:
                    collected[key] = appt
                    order.append(key)

            fp = page_fingerprint(nodes)
            if fp == prev_fp:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0
            prev_fp = fp

            scroll_page_down(device, scale=0.65, pause=0.9)
            nodes = device.dump_nodes()

    appointments = [collected[k] for k in order]
    return AppointmentsResult(
        status="ok",
        message=f"Found {len(appointments)} appointment(s).",
        start_date=format_portal_date(parsed_start) if parsed_start else None,
        end_date=format_portal_date(parsed_end) if parsed_end else None,
        appointments=appointments,
    )


def _open_request_appointment_form(device: AndroidDevice) -> list[UiNode]:
    """Navigate via Messaging -> Toggle Menu -> Request Appointment."""
    nodes = navigate_to_tile(device, "Messaging", "messaging")
    toggle = find_by_label(nodes, ("Toggle Menu",), clickable_only=True, exact=True)
    if toggle is None:
        raise RuntimeError("Could not find 'Toggle Menu' button in Messaging.")
    device.tap_node(toggle, pause=1.2)

    menu_nodes = device.dump_nodes()
    req_item = find_by_label(menu_nodes, ("Request Appointment",), clickable_only=True, exact=True)
    if req_item is None:
        raise RuntimeError("Could not find 'Request Appointment' in Messaging sidebar.")
    device.tap_node(req_item, pause=2.5)
    return wait_not_loading(device, timeout=12.0)


def request_appointment_flow(
    device: AndroidDevice,
    *,
    reason: str,
    doctor_name: str | None = None,
    doctor_office: str | None = None,
    first_available: bool = True,
    start_date: str | None = None,
    end_date: str | None = None,
    preferred_days: list[str] | None = None,
    preferred_time: str | None = None,
    follow_up_method: Literal["message", "phone"] = "message",
    phone_number: str | None = None,
    auto_send: bool = False,
    config: AppConfig | None = None,
) -> AppointmentRequestResult:
    """Fill out the Dignity Health 'Request an Appointment' form.

    Supports either first_available=True OR a date range (start_date / end_date),
    plus preferred days, preferred time, and reason.

    When auto_send is False (default), fills out the entire form and stops with
    'Send request' visible so the user can press Send directly on the tablet.
    When auto_send is True, taps 'Send request' automatically.
    """
    cfg = config or AppConfig.from_env()
    target_doctor = (doctor_name or cfg.default_doctor_name).strip()
    target_office = doctor_office if doctor_office is not None else (
        cfg.default_doctor_office if doctor_name is None else None
    )

    # If a date range was provided, switch to date-range mode automatically
    use_first_available = first_available and not (start_date or end_date)
    parsed_start: date | None = None
    parsed_end: date | None = None
    try:
        if start_date:
            parsed_start = parse_user_date(start_date)
        if end_date:
            parsed_end = parse_user_date(end_date)
    except ValueError as exc:
        return AppointmentRequestResult(
            status="error",
            message=str(exc),
            doctor_name=target_doctor,
            first_available=use_first_available,
            reason=reason,
            preferred_time=preferred_time,
        )

    if not reason.strip():
        return AppointmentRequestResult(
            status="error",
            message="Appointment reason is required.",
            doctor_name=target_doctor,
            first_available=use_first_available,
        )
    if len(reason) > 500:
        return AppointmentRequestResult(
            status="error",
            message=f"Reason is {len(reason)} characters; Dignity Health allows a maximum of 500 characters.",
            doctor_name=target_doctor,
            first_available=use_first_available,
            reason=reason,
        )
    if follow_up_method == "phone" and not (phone_number and phone_number.strip()):
        return AppointmentRequestResult(
            status="error",
            message="phone_number is required when follow_up_method='phone'.",
            doctor_name=target_doctor,
            first_available=use_first_available,
            reason=reason,
            follow_up_method=follow_up_method,
        )

    try:
        _open_request_appointment_form(device)
    except DeviceLockedError as exc:
        return AppointmentRequestResult(status="device_locked", message=str(exc), doctor_name=target_doctor, reason=reason)
    except SessionRequiredError as exc:
        return AppointmentRequestResult(status="not_logged_in", message=str(exc), doctor_name=target_doctor, reason=reason)
    except Exception as exc:
        return AppointmentRequestResult(
            status="error",
            message=f"Failed to open Request Appointment form: {exc}",
            doctor_name=target_doctor,
            reason=reason,
        )

    # 1. Select doctor / recipient via Terra Select autocomplete
    try:
        selected_recipient = select_recipient(device, target_doctor, target_office)
    except Exception as exc:
        return AppointmentRequestResult(
            status="error",
            message=f"Failed to select doctor {target_doctor!r}: {exc}",
            doctor_name=target_doctor,
            first_available=use_first_available,
            reason=reason,
        )

    # 2. Select 'First available' (Radio #1) or 'Date range' (Radio #2)
    nodes = device.dump_nodes()
    when_radios = sorted(
        [n for n in nodes if "RadioButton" in n.class_name and n.bounds[1] < ViewportMetrics.from_nodes(nodes).y_ratio(0.68)],
        key=lambda n: n.bounds[1],
    )
    if len(when_radios) >= 2:
        if use_first_available:
            device.tap_node(when_radios[0], pause=0.6)
        else:
            device.tap_node(when_radios[1], pause=0.8)
            nodes = device.dump_nodes()
            start_field = find_by_resource_id(nodes, DATE_START_IDS, class_contains="EditText")
            if parsed_start and start_field:
                _set_web_input_value(device, start_field, format_portal_date(parsed_start))
            nodes = device.dump_nodes()
            end_field = find_by_resource_id(nodes, DATE_END_IDS, class_contains="EditText")
            if parsed_end and end_field:
                _set_web_input_value(device, end_field, format_portal_date(parsed_end))
            device.press_back(pause=0.4)

    # 3. Check any preferred days of week
    normalized_days: list[str] = []
    if preferred_days:
        nodes = device.dump_nodes()
        day_boxes = sorted(
            [n for n in nodes if "CheckBox" in n.class_name],
            key=lambda n: n.bounds[0],
        )
        for day_name in preferred_days:
            idx = DAY_ALIASES.get(day_name.strip().lower())
            if idx is not None and idx < len(day_boxes):
                device.tap_node(day_boxes[idx], pause=0.25)
                normalized_days.append(DAY_ORDER[idx].title())

    # 4. Preferred time (id_time)
    if preferred_time and preferred_time.strip():
        nodes = device.dump_nodes()
        time_field = find_by_resource_id(nodes, TIME_FIELD_IDS, class_contains="EditText")
        if time_field is None:
            scroll_page_down(device, scale=0.4, pause=0.6)
            nodes = device.dump_nodes()
            time_field = find_by_resource_id(nodes, TIME_FIELD_IDS, class_contains="EditText")
        if time_field is not None:
            device.set_field_text(time_field, preferred_time.strip(), clear_first=True)
            device.press_back(pause=0.4)

    # 5. Reason for appointment (id_reason)
    nodes = device.dump_nodes()
    reason_field = find_by_resource_id(nodes, REASON_FIELD_IDS, class_contains="EditText")
    if reason_field is None:
        scroll_page_down(device, scale=0.45, pause=0.6)
        nodes = device.dump_nodes()
        reason_field = find_by_resource_id(nodes, REASON_FIELD_IDS, class_contains="EditText")
    if reason_field is None:
        return AppointmentRequestResult(
            status="error",
            message="Could not locate the appointment reason field (id_reason).",
            doctor_name=target_doctor,
            recipient_selected=selected_recipient,
            first_available=use_first_available,
            start_date=format_portal_date(parsed_start) if parsed_start else None,
            end_date=format_portal_date(parsed_end) if parsed_end else None,
            preferred_days=normalized_days,
            preferred_time=preferred_time,
            reason=reason,
            follow_up_method=follow_up_method,
        )
    device.set_field_text(reason_field, reason.strip(), clear_first=True)
    device.press_back(pause=0.4)

    # 6. Scroll down to reveal follow-up radio buttons and 'Send request' button
    scroll_page_down(device, scale=0.5, pause=0.7)
    nodes = device.dump_nodes()

    # Locate follow-up contact radio buttons below the "If follow-up is needed..." text
    followup_label = find_by_label(nodes, ("if follow-up is needed",))
    followup_min_y = followup_label.bounds[3] if followup_label else ViewportMetrics.from_nodes(nodes).y_ratio(0.55)
    followup_radios = sorted(
        [n for n in nodes if "RadioButton" in n.class_name and n.bounds[1] >= followup_min_y],
        key=lambda n: n.bounds[1],
    )
    if len(followup_radios) >= 2:
        if follow_up_method == "message":
            device.tap_node(followup_radios[0], pause=0.5)
        else:
            device.tap_node(followup_radios[1], pause=0.6)
            nodes = device.dump_nodes()
            phone_field = find_by_resource_id(nodes, PHONE_FIELD_IDS, class_contains="EditText")
            if phone_field is not None and phone_number:
                device.set_field_text(phone_field, phone_number.strip(), clear_first=True)
                device.press_back(pause=0.4)

    # Ensure 'Send request' button is scrolled into view
    nodes = device.dump_nodes()
    send_btn = find_by_label(nodes, ("Send request",), clickable_only=True, exact=True)
    if send_btn is None:
        scroll_page_down(device, scale=0.4, pause=0.6)
        nodes = device.dump_nodes()
        send_btn = find_by_label(nodes, ("Send request",), clickable_only=True, exact=True)

    result_base = dict(
        doctor_name=target_doctor,
        recipient_selected=selected_recipient,
        first_available=use_first_available,
        start_date=format_portal_date(parsed_start) if parsed_start else None,
        end_date=format_portal_date(parsed_end) if parsed_end else None,
        preferred_days=normalized_days,
        preferred_time=preferred_time,
        reason=reason,
        follow_up_method=follow_up_method,
    )

    if not auto_send:
        return AppointmentRequestResult(
            status="ready_to_send",
            message=(
                f"Appointment request drafted on the tablet for '{selected_recipient}'. "
                "Review the form on the tablet and tap 'Send request' when ready, "
                "or call request_appointment with auto_send=True."
            ),
            sent=False,
            **result_base,
        )

    if send_btn is None:
        return AppointmentRequestResult(
            status="error",
            message="Form filled out, but could not locate the 'Send request' button.",
            sent=False,
            **result_base,
        )

    device.tap_node(send_btn, pause=2.5)
    wait_not_loading(device, timeout=12.0)
    return AppointmentRequestResult(
        status="sent",
        message=f"Appointment request submitted for '{selected_recipient}'.",
        sent=True,
        **result_base,
    )
