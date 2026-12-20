"""Stage 1: Passive live sign-in walkthrough recorder & Markdown Playbook synthesizer."""

from .playbook_synthesizer import summarize_walkthrough_trace, synthesize_login_playbook
from .recipe_compiler import compile_login_recipe, prompt_observed_slots
from .touch_stream import (
    TouchCalibration,
    TouchEvent,
    TouchStream,
    correlate_touch_to_node,
    parse_getevent_calibration,
)
from .walkthrough import (
    ObservedAction,
    PassiveWalkthroughRecorder,
    RecordedFrame,
    WalkthroughSession,
)

__all__ = [
    "ObservedAction",
    "PassiveWalkthroughRecorder",
    "RecordedFrame",
    "TouchCalibration",
    "TouchEvent",
    "TouchStream",
    "WalkthroughSession",
    "compile_login_recipe",
    "correlate_touch_to_node",
    "parse_getevent_calibration",
    "prompt_observed_slots",
    "summarize_walkthrough_trace",
    "synthesize_login_playbook",
]
