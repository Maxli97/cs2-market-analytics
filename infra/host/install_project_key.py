"""One-time installation from an operator terminal. No CLI key or environment values."""
import getpass
import grp
import os
from pathlib import Path
import re
import sys
import warnings


def main():
    target = Path("/etc/cs2/project-ai.key")
    if os.geteuid() or not sys.stdin.isatty() or target.exists():
        raise SystemExit("Expected a privileged private terminal and no existing project key.")
    warnings.simplefilter("error", getpass.GetPassWarning)
    secret = getpass.getpass("Private project key (hidden): ")
    if not re.fullmatch(r"sk-(?:proj|svcacct)-[A-Za-z0-9_-]{20,512}", secret):
        raise SystemExit("Invalid project key format. Nothing written.")
    gid = grp.getgrnam("cs2_dashboard").gr_gid
    os.umask(0o077)
    with target.open("x", encoding="ascii") as f:
        f.write(secret)
        f.flush()
        os.fsync(f.fileno())
        os.fchown(f.fileno(), 0, gid)
        os.fchmod(f.fileno(), 0o640)
    print("Key installed. No inference requested.")


if __name__ == "__main__":
    main()
