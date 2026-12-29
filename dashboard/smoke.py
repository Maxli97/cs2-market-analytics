"""Check service queries as the real reader, without logging quotes or prompts."""

import argparse

from dashboard.assistant import explain_docs, retrieve_docs, price_evidence
from dashboard.bedrock import InvalidResponse, failure_reason, require_model
from dashboard.research import model_route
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bedrock", action="store_true",
                        help="Run only the optional Bedrock probe (up to two billable requests)")
    if parser.parse_args(argv).bedrock:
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
