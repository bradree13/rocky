"""Pydantic response models for the Google Voice Rocky Bridge."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MessageThreadSummary(BaseModel):
    index: int
    name: str
    preview: str | None = None
    timestamp: str | None = None
    unread: bool = False
    is_group: bool = False


class MessagesListResult(BaseModel):
    status: Literal["ok", "device_locked", "not_logged_in", "error"]
    message: str
    threads: list[MessageThreadSummary] = Field(default_factory=list)


class ChatMessage(BaseModel):
    sender: str | None = None
    direction: Literal["incoming", "outgoing", "unknown"] = "unknown"
    timestamp: str | None = None
    body: str


class ReadMessageResult(BaseModel):
    status: Literal["ok", "not_found", "device_locked", "not_logged_in", "error"]
    message: str
    thread_title: str | None = None
    messages: list[ChatMessage] = Field(default_factory=list)


class SendMessageResult(BaseModel):
    status: Literal["ready_to_send", "sent", "not_found", "device_locked", "not_logged_in", "error"]
    message: str
    recipient_or_thread: str | None = None
    body: str | None = None
    sent: bool = False


class VoicemailSummary(BaseModel):
    index: int
    caller: str
    timestamp: str | None = None
    duration: str | None = None
    unread: bool = False
    transcript: str | None = None


class VoicemailsListResult(BaseModel):
    status: Literal["ok", "device_locked", "not_logged_in", "error"]
    message: str
    voicemails: list[VoicemailSummary] = Field(default_factory=list)


class ReadVoicemailResult(BaseModel):
    status: Literal["ok", "not_found", "device_locked", "not_logged_in", "error"]
    message: str
    caller: str | None = None
    timestamp: str | None = None
    duration: str | None = None
    unread: bool = False
    transcript: str | None = None
    call_type: str | None = None
