"""Bound reruns inside an established Streamlit WebSocket before any SQL."""
from time import monotonic


def allow_rerun(state, *, now=None):
    """Allow short bursts of UI changes, keeping only bounded timing data."""
    now = monotonic() if now is None else now
    recent = [t for t in state.get("_recent_reruns", ()) if now - 10 < t <= now]
    if len(recent) >= 20:
        return False
    state["_recent_reruns"] = recent + [now]
    return True
