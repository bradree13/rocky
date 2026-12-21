"""Stage 1: Guided general login direction + passive walkthrough recorder & Markdown Playbook synthesizer."""

from .patterns import (
    LOGIN_PATTERNS,
    LoginPatternId,
    LoginPatternSpec,
    get_login_pattern,
    prompt_login_pattern,
)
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
    "LOGIN_PATTERNS",
    "LoginPatternId",
    "LoginPatternSpec",
    "ObservedAction",
    "PassiveWalkthroughRecorder",
    "RecordedFrame",
    "TouchCalibration",
    "TouchEvent",
    "TouchStream",
    "WalkthroughSession",
    "compile_login_recipe",
    "correlate_touch_to_node",
    "get_login_pattern",
    "parse_getevent_calibration",
    "prompt_login_pattern",
    "prompt_observed_slots",
    "summarize_walkthrough_trace",
    "synthesize_login_playbook",
]
