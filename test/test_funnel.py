from pathlib import Path
import tomllib
import unittest

from dashboard.traffic import allow_rerun
from infra.host.funnel_config import render


ROOT = Path(__file__).resolve().parents[1]


class PublicAccessTests(unittest.TestCase):
    def test_only_an_exact_public_hostname_can_be_rendered(self):
        proxy, config = render("cs2-prices.example.ts.net.")
        self.assertNotIn("@HOST@", proxy)
        server = tomllib.loads(config)["server"]
        self.assertEqual(server["corsAllowedOrigins"], ["https://cs2-prices.example.ts.net"])
        self.assertEqual(server["allowedHosts"], ["localhost", "127.0.0.1", "cs2-prices.example.ts.net"])
        for host in ("*.example.ts.net", "other.net", "host.ts.net", "a.b.ts.net/x",
                     "host.example.ts.net; return 200", "host.example.ts.net\n"):
            with self.assertRaises(ValueError):
                render(host)

    def test_repeated_reruns_cannot_bypass_the_websocket_limit(self):
        first, second = {}, {}
        for _ in range(20):
            self.assertTrue(allow_rerun(first, now=10))
        for _ in range(50):
            self.assertFalse(allow_rerun(first, now=19.9))
        self.assertEqual(len(first["_recent_reruns"]), 20)
        self.assertTrue(allow_rerun(second, now=15))
        self.assertTrue(allow_rerun(first, now=20))

    def test_proxy_and_dashboard_are_loopback_only(self):
        conf = (ROOT / "infra/host/public-nginx.conf").read_text(encoding="utf-8")
        self.assertEqual([line.strip() for line in conf.splitlines() if line.strip().startswith("listen ")],
                         ["listen 127.0.0.1:18051 proxy_protocol;"])
        targets = {line.strip() for line in conf.splitlines() if line.strip().startswith("proxy_pass ")}
        self.assertEqual(targets, {"proxy_pass http://127.0.0.1:8501;"})
        for part in ("limit_conn total 16", "limit_conn peers 4", "limit_req zone=sessions",
                     "if ($http_origin != https://@HOST@)", "if ($daytime = 0)",
                     "if ($host != @HOST@)", "if ($http_upgrade != \"\")"):
            self.assertIn(part, conf)

    def test_frontend_protections(self):
        config = tomllib.loads((ROOT / ".streamlit/config.toml").read_text())
        self.assertTrue(config["server"]["enableCORS"])
        self.assertTrue(config["server"]["enableXsrfProtection"])
        self.assertFalse(config["server"]["enableStaticServing"])
        self.assertEqual(config["client"]["showErrorDetails"], "none")
        for service in ("cs2-funnel", "cs2-dashboard"):
            unit = (ROOT / f"infra/host/{service}.service").read_text()
            self.assertIn("IPAddressDeny=169.254.169.254/32", unit)
            self.assertIn("NoNewPrivileges=true", unit)
