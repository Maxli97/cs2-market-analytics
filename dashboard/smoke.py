"""Check service queries as the real reader, without logging quotes or prompts."""

import os
from dashboard.assistant import explain_docs, retrieve_docs, price_evidence
from dashboard.sql_tools import ReadOnlyTools


def main():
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
    if os.environ.get("BEDROCK_MODEL_ID"):
        try:
            if not explain_docs(question, docs):
                raise RuntimeError("No generated explanation")
            print("# CS2-BEDROCK-READY")
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
            print("# CS2-BEDROCK-UNAVAILABLE", code)


if __name__ == "__main__":
    main()
