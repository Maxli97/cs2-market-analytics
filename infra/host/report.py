"""Emit short host diagnostics without sending raw payloads or environment variables."""

import os
from pathlib import Path
import re
import shutil
import sys
import time


def report(stage):
    import boto3
    client = boto3.client("logs")
    target = {"logGroupName": os.environ["CS2_HOST_LOG"], "logStreamName": "analytics"}
    free = shutil.disk_usage("/").free // (1024 ** 2)
    summary = [f"CS2-{stage} free_mib={free}"]
    if free < 12288:
        summary.append("CS2-LOW-DISK")
    if stage in {"FINISHED", "FAILED"}:
        path = Path("/var/log/cs2-bootstrap.log")
        if path.exists():
            for line in path.read_text(errors="replace").splitlines():
                if line.startswith("# CS2-") or re.search(r"ERROR:|Error:|Completed with|Done\. PASS=", line):
                    summary.append(re.sub(r"\S+://\S+", "[URL]", line[:256]))
    client.put_log_events(**target, logEvents=[
        {"timestamp": int(time.time() * 1000), "message": " | ".join(summary[:1] + summary[1:][-15:])}])


if __name__ == "__main__":
    report(sys.argv[1])
