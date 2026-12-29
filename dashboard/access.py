"""Optional authorization to spend project AI credits in one browser session.

The browser cannot submit or select a session identifier. Streamlit keeps it
in server-side session state. The displayed code only identifies a request.
"""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time


GRANTS = Path("/etc/cs2/dashboard-access")
REQUEST_SECONDS = 600
MAX_SECONDS = 12 * 3600


def new_request():
    return f"{int(time.time())}-{secrets.token_hex(16)}"


def _issued(code):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{10}-[a-f0-9]{32}", code):
        raise ValueError("Invalid browser request")
    return int(code.split("-")[0])


def active(code, directory=GRANTS):
    """Re-read the host approval on every check. Never cache an allow decision."""
    try:
        issued = _issued(code)
        now = time.time()
        if not issued <= now < issued + REQUEST_SECONDS + MAX_SECONDS:
            return False
        grant = json.loads((directory / code).read_text(encoding="utf-8"))
        start, end = grant["approved"], grant["expires"]
        return (type(start) is int and type(end) is int and grant["request"] == code
                and issued <= start < issued + REQUEST_SECONDS
                and start <= now < end <= start + MAX_SECONDS)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def approve(code, hours, directory=GRANTS):
    issued = _issued(code)
    now = int(time.time())
    if not issued <= now < issued + REQUEST_SECONDS:
        raise ValueError("Request expired. Ask for a new browser code.")
    if type(hours) is not int or not 1 <= hours <= 12:
        raise ValueError("Duration must be between 1 and 12 hours")
    grant = {"request": code, "approved": now, "expires": now + hours * 3600}
    # The pre-provisioned directory is root-owned and group-readable.
    fd, temporary = tempfile.mkstemp(dir=directory)
    path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(grant, f)
        path.chmod(0o640)
        os.replace(path, directory / code)
    finally:
        path.unlink(missing_ok=True)
    return grant["expires"]


def revoke(code, directory=GRANTS):
    _issued(code)
    (directory / code).unlink(missing_ok=True)


def ai_access(st, lang="en"):
    """Show the optional approval workflow without gating free dashboard reads."""
    chinese = lang == "zh"
    state = st.session_state
    code = state.get("access_request")
    if code and active(code):
        state["_had_ai"] = True
        st.caption("本次会话已获 AI 权限。仅勾选并提交问题时使用额度。" if chinese else
                   "AI approved for this session. Only opted-in questions use the project budget.")
        if st.button("退出 AI 授权" if chinese else "End AI access", key="end_ai"):
            state.pop("access_request", None)
            state.pop("_had_ai", None)
            state["use_project_ai"] = False
            st.rerun()
        return code
    state["use_project_ai"] = False
    if state.pop("_had_ai", False):
        state.pop("access_request", None)
        code = None
        st.info("AI 授权已结束，仍可使用本地查询。" if chinese else
                "AI access ended. Local queries remain available.")
    if code and 0 <= time.time() - _issued(code) < REQUEST_SECONDS:
        st.code(code)
        st.caption("将申请码发给管理员，10 分钟内有效。请保留此标签页，获批后点击检查授权。" if chinese else
                   "Share this code with the owner within ten minutes. Keep this tab open and check after approval.")
        st.button("检查 AI 授权" if chinese else "Check AI approval", key="check_ai")
    else:
        if code:
            st.caption("申请码已过期，请重新申请。" if chinese else "Request expired. Request a new code.")
        if st.button("申请 AI 权限" if chinese else "Request AI access", key="request_ai"):
            state["access_request"] = new_request()
            st.rerun()
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("approve")
    create.add_argument("request")
    create.add_argument("--hours", type=int, default=2)
    commands.add_parser("revoke").add_argument("request")
    commands.add_parser("list")
    args = parser.parse_args()
    if args.command == "approve":
        end = approve(args.request, args.hours)
        print("Approved until", time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(end)))
    elif args.command == "revoke":
        revoke(args.request)
        print("Approval removed")
    else:
        for path in GRANTS.iterdir():
            if active(path.name):
                print(path.name)


if __name__ == "__main__":
    main()
