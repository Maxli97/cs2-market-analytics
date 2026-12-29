"""Private browser sessions approved by an operator on the host.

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


def reset_session(st):
    """Keep only the language preference when dropping a browser grant."""
    preference = st.session_state.get("ui_language")
    st.session_state.clear()
    if preference in ("简体中文", "English"):
        st.session_state["_preferred_language"] = preference
    st.rerun()


def require_access(st, lang="en"):
    chinese = lang == "zh"
    if "access_request" not in st.session_state:
        st.session_state.access_request = new_request()
    code = st.session_state.access_request
    if active(code):
        if st.sidebar.button("结束本次会话" if chinese else "End this session"):
            reset_session(st)
        return code
    st.title("私有工作区" if chinese else "Private workspace")
    if 0 <= time.time() - _issued(code) < REQUEST_SECONDS:
        st.write("请将下方申请码交给管理员。获得授权后才能查看数据。" if chinese else
                 "Ask the owner to approve this browser session. Access is required before any data is loaded.")
        st.code(code)
        st.caption("申请码 10 分钟内有效。请保持当前标签页打开，授权后点击下方按钮。" if chinese else
                   "This request is valid for 10 minutes. Keep this tab open and check approval here.")
        st.button("检查授权" if chinese else "Check approval", type="primary")
    else:
        st.info("本次申请或会话已过期，请重新申请。" if chinese else
                "This request or session has expired. Request a new code.")
    if st.button("申请新代码" if chinese else "Request a new code"):
        reset_session(st)
    st.stop()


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
