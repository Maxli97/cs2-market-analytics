"""Check service queries as the real reader, without logging quotes or prompts."""

import argparse

from dashboard.assistant import explain_docs, retrieve_docs, price_evidence
from dashboard.bedrock import InvalidResponse, failure_reason, require_model
from dashboard.research import model_route, answer, inference_error
from dashboard.project_ai import ProjectAI
from dashboard.sql_tools import ReadOnlyTools


def probe_bedrock(client=None):
    """Use fixed prompts only. Abort after a failed tool selection or uncited answer."""
    step = "tool"
    try:
        require_model()
        selected = model_route("Show the latest observed prices for the selected item.", client)
        if selected != "latest_prices":
            raise InvalidResponse()
        step = "docs"
        question = "How do source freshness and observation time differ? Cite the supporting file path."
        docs = retrieve_docs(question)
        if not docs:
            raise InvalidResponse()
        text = explain_docs(question, docs, client)
        if not isinstance(text, str) or not any(doc["source"] in text for doc in docs):
            raise InvalidResponse()
    except Exception as exc:
        print("# CS2-BEDROCK-UNAVAILABLE", step, failure_reason(exc))
        return 1
    print("# CS2-BEDROCK-READY latest_prices and cited documentation")
    return 0


def probe_project():
    """One opt-in synthetic tool call followed by a local SQL check. No model prose."""
    # This CLI-only diagnostic is explicitly requested by a host operator.
    project = ProjectAI(authorize=lambda: True)
    if not project.available():
        print("# PROJECT-AI disabled_or_budget")
        return 1
    try:
        tools = ReadOnlyTools()
        item = tools.search_items("AK-47", limit=1)[0]["market_hash_name"]
        before = project.remaining()
        result = answer("Show the latest observed prices for the selected item.", item, 7,
                        tools, use_model=True, project_ai=project)
        if result["model_error"]:
            print("# PROJECT-AI", result["model_error"])
            return 1
        if result["routing"] != "OpenAI tool selection" or result["tool"] != "latest_prices":
            raise InvalidResponse()
        def facts(rows):
            return sorted((r["market"], r["batch_id"], r["raw_ask"], r["currency"],
                           r["observed_at"], r["source_updated_at"]) for r in rows)
        if len(result["rows"]) != 5 or facts(result["rows"]) != facts(price_evidence(tools.latest_prices(item))):
            raise InvalidResponse()
        print("# PROJECT-AI-READY latest_prices markets=5 ledger_delta_microusd=", before-project.remaining())
        return 0
    except Exception as exc:
        print("# PROJECT-AI", inference_error(exc))
        return 1


def probe_citations():
    """One opt-in documentation call. Return only the synthetic answer and citations."""
    question = ("请用中文说明 Steam 和 Skinport 报价时效上限分别是多久，"
                "采集时间上限是多少？如果只有一个市场合格，可以比价吗？"
                "请用阿拉伯数字，引用文档路径，不要提供市场价格。")
    docs = retrieve_docs(question)
    policy = "\n".join(d["text"] for d in docs if d["source"] == "docs/FRESHNESS.md")
    if not all(term in policy for term in ("70 min", "7 h", "two hours", "At least two distinct")):
        print("# CITATIONS missing_policy")
        return 1
    api = ProjectAI(authorize=lambda: True)
    if not api.available():
        print("# CITATIONS disabled_or_budget")
        return 1
    try:
        text = api.explain(question, docs)
    except Exception as exc:
        print("# CITATIONS", inference_error(exc))
        return 1
    if "docs/FRESHNESS.md" not in text:
        print("# CITATIONS missing_reference")
        return 1
    print("# CITATIONS", [(d["source"], d["section"]) for d in docs])
    print(text)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    probes = parser.add_mutually_exclusive_group()
    probes.add_argument("--bedrock", action="store_true",
                        help="Run only the optional Bedrock probe (up to two billable requests)")
    probes.add_argument("--project-ai", action="store_true",
                        help="Check project tool selection and SQL (one request)")
    probes.add_argument("--citations", action="store_true",
                        help="Ask a fixed documentation question for manual evidence review (one request)")
    args = parser.parse_args(argv)
    if args.citations:
        return probe_citations()
    if args.project_ai:
        return probe_project()
    if args.bedrock:
        return probe_bedrock()
    tools = ReadOnlyTools()
    health = tools.health()
    if health["published_batches"]:
        item = tools.search_items("AK-47", limit=1)[0]["market_hash_name"]
        latest = tools.latest_prices(item)
        if len(price_evidence(latest)) != 5 or not tools.price_history(item, days=30, limit=5):
            raise RuntimeError("Dashboard query acceptance failed")
        if not tools.daily_prices(item, days=31):
            raise RuntimeError("Daily evidence missing")
        tools.provider_daily(item)
        print("# CS2-READER-READY five markets, history and read-only checks")
    question = "How do source freshness and observation time differ?"
    docs = retrieve_docs(question)
    if not docs:
        raise RuntimeError("Documentation retrieval failed")
    print("# CS2-RETRIEVAL-READY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
