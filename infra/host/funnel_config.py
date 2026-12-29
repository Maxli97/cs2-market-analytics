"""Render host-specific public proxy and Streamlit configuration off-repository."""
import argparse
from pathlib import Path
import re
import tomllib


ROOT = Path(__file__).resolve().parents[2]


def render(hostname):
    host = hostname.lower().removesuffix(".")
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if not re.fullmatch(rf"{label}\.{label}\.ts\.net", host):
        raise ValueError("Expected an exact node name under the tailnet's ts.net domain")
    nginx = (ROOT / "infra/host/public-nginx.conf").read_text(encoding="utf-8")
    base = (ROOT / ".streamlit/config.toml").read_text(encoding="utf-8")
    origin = f"https://{host}"
    settings = base.replace("[server]\n", "[server]\n"
                            f'allowedHosts = ["localhost", "127.0.0.1", "{host}"]\n'
                            f'corsAllowedOrigins = ["{origin}"]\n', 1)
    parsed = tomllib.loads(settings)["server"]
    if not (parsed["enableXsrfProtection"] and parsed["enableCORS"]
            and parsed["corsAllowedOrigins"] == [origin]):
        raise ValueError("Invalid browser security settings")
    return nginx.replace("@HOST@", host), settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    proxy, streamlit = render(args.host)
    args.output.mkdir(mode=0o700, exist_ok=False)
    (args.output / "public-nginx.conf").write_text(proxy, encoding="utf-8")
    (args.output / "config.toml").write_text(streamlit, encoding="utf-8")


if __name__ == "__main__":
    main()
