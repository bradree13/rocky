"""Structured Pydantic response models for the amazon-pharmacy MCP server."""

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
    signed_in_user: str | None = None
    configured_user: str | None = None
    config_path: str | None = None


class NavigationResult(BaseModel):
    status: Literal["ok", "device_locked", "error"]
    message: str
    detected_screen: str = "unknown"
    signed_in_user: str | None = None
    available_tabs: list[str] = Field(default_factory=list)


class LoginResult(BaseModel):
    status: Literal[
        "logged_in",
        "already_logged_in",
        "awaiting_verification_code",
        "wrong_user_signed_in",
        "device_locked",
        "error",
    ]
    message: str
    detected_screen: str = "unknown"
    user: str | None = None
    signed_in_user: str | None = None
    otp_source: Literal["google_voice_mcp", "manual", "not_required"] | None = None
    available_profiles: list[str] = Field(default_factory=list)
    available_tabs: list[str] = Field(default_factory=list)


class ActiveMedication(BaseModel):
    name: str
    full_title: str | None = None
    generic_for: str | None = None
    dosage_form: str | None = None
    strength: str | None = None
    days_supply: str | None = None
    prescription_supply: str | None = None
    supply_details: str | None = None
    rx_number: str | None = None
    fills_remaining: int | None = None
    fills_status: str | None = None
    active_until: str | None = None
    automatic_refill: bool | None = None
    next_delivery: str | None = None
    payment_preference: str | None = None
    insurance_price: str | None = None
    cash_price: str | None = None
    retail_price: str | None = None
    estimated_delivery: str | None = None
    directions: str | None = None
    prescriber_name: str | None = None
    prescriber_phone: str | None = None
    about_medication: str | None = None
    fsa_hsa_eligible: bool | None = None
    included_with_rx_pass: bool | None = None
    prescription_required: bool | None = None
    card_summary: str | None = None
    details_loaded: bool = False


class ActiveMedicationsResult(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    signed_in_user: str | None = None
    medications: list[ActiveMedication] = Field(default_factory=list)


class OrderItem(BaseModel):
    medication_name: str
    dosage_form: str | None = None
    strength: str | None = None
    days_supply: str | None = None
    is_automatic_refill: bool = False
    raw_description: str | None = None


class OrderTrackingEvent(BaseModel):
    stage: str
    timestamp: str | None = None


class PharmacyOrder(BaseModel):
    category: Literal["upcoming", "past"]
    status_label: str
    date_label: str | None = None
    items: list[OrderItem] = Field(default_factory=list)
    carrier: str | None = None
    tracking_id: str | None = None
    status_detail: str | None = None
    tracking_events: list[OrderTrackingEvent] = Field(default_factory=list)
    details_loaded: bool = False


class OrdersResult(BaseModel):
    status: Literal["ok", "not_logged_in", "device_locked", "error"]
    message: str
    filter: Literal["all", "upcoming", "past"] = "all"
    signed_in_user: str | None = None
    upcoming_orders: list[PharmacyOrder] = Field(default_factory=list)
    past_orders: list[PharmacyOrder] = Field(default_factory=list)
