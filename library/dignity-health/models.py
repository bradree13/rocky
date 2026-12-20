"""Pydantic response models for the Dignity Health MCP server."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DeviceStatus(BaseModel):
    serial: str
    model: str
    android_version: str
    screen_on: bool
    is_locked: bool
    current_package: str | None = None
    current_activity: str | None = None
    app_installed: bool = False
    detected_screen: str = "unknown"


class LoginResult(BaseModel):
    status: Literal[
        "logged_in",
        "already_logged_in",
        "awaiting_verification_code",
        "device_locked",
        "error",
    ]
    message: str
    detected_screen: str = "unknown"
    otp_source: Literal["gmail", "manual", "not_required"] | None = None
    available_menu_items: list[str] = Field(default_factory=list)


class Medication(BaseModel):
    name: str
    date_started: str | None = None
    ordered_by: str | None = None
    dose: str | None = None
    frequency: str | None = None
    route: str | None = None
    extra_details: dict[str, str] = Field(default_factory=dict)


class MedicationsResult(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    patient_name: str | None = None
    medications: list[Medication] = Field(default_factory=list)


class LabResult(BaseModel):
    name: str
    category: str | None = None
    value: str | None = None
    date: str | None = None
    reference_range: str | None = None


class ResultsResponse(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    patient_name: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    results: list[LabResult] = Field(default_factory=list)


class VisitSummaryItem(BaseModel):
    title: str
    visit_date: str | None = None
    details: list[str] = Field(default_factory=list)


class VisitSummariesResponse(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    patient_name: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    visit_summaries: list[VisitSummaryItem] = Field(default_factory=list)


class MessageSummary(BaseModel):
    subject: str
    sender_or_recipient: str | None = None
    date: str | None = None
    snippet: str | None = None
    unread: bool = False


class MessagesListResult(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    folder: Literal["inbox", "sent", "trash"] = "inbox"
    messages: list[MessageSummary] = Field(default_factory=list)


class MessageDetail(BaseModel):
    subject: str
    sender: str | None = None
    recipient: str | None = None
    date: str | None = None
    body: str = ""


class ReadMessageResult(BaseModel):
    status: Literal["ok", "not_found", "not_logged_in", "device_locked", "error"]
    message: str
    folder: Literal["inbox", "sent", "trash"] = "inbox"
    detail: MessageDetail | None = None


class SendMessageResult(BaseModel):
    status: Literal["sent", "ready_to_send", "not_logged_in", "device_locked", "error"]
    message: str
    recipient_query: str | None = None
    recipient_selected: str | None = None
    subject: str = ""
    body: str = ""
    sent: bool = False


class Appointment(BaseModel):
    title: str
    date: str | None = None
    time: str | None = None
    provider: str | None = None
    location: str | None = None
    appointment_status: str | None = None
    details: list[str] = Field(default_factory=list)


class AppointmentsResult(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    start_date: str | None = None
    end_date: str | None = None
    appointments: list[Appointment] = Field(default_factory=list)


class AppointmentRequestResult(BaseModel):
    status: Literal["sent", "ready_to_send", "not_logged_in", "device_locked", "error"]
    message: str
    doctor_name: str
    recipient_selected: str | None = None
    first_available: bool = True
    start_date: str | None = None
    end_date: str | None = None
    preferred_days: list[str] = Field(default_factory=list)
    preferred_time: str | None = None
    reason: str = ""
    follow_up_method: Literal["message", "phone"] = "message"
    sent: bool = False
