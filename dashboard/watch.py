"""Opt-in price alerts for a single connected Streamlit browser session."""

from dataclasses import dataclass, field
from decimal import Decimal
import re

from dashboard.display import market_label, timestamp
from dashboard.item_names import item_label
from dashboard.rankings import eligible_quotes
from dashboard.sql_tools import ReadOnlyTools, exact_amount
from dashboard.traffic import allow_rerun
from src.openskin_bulk import MARKETS


MAX_RULES = 5
MAX_EVENTS = 50
POLL_SECONDS = 300

# Pair the parameters rather than joining every selected item to every market.
# The item name and the latest (item_id, market_id) quote both have unique indexes.
WATCH_QUOTES = """
SELECT q.* FROM unnest(%s::text[], %s::text[]) AS requested(item, market)
CROSS JOIN LATERAL (
    SELECT market_hash_name, market_code, ask, ask_state, currency, usable_ask,
           freshness_status, checked_at, eligible_until, observed_at, source_updated_at,
           batch_id, present_in_latest_batch, trusted_receipt
    FROM marts.market_prices
    WHERE market_hash_name = requested.item COLLATE "C" AND market_code = requested.market
    LIMIT 1
) AS q LIMIT 5"""


@dataclass(frozen=True)
class Rule:
    item: str
    market: str
    operator: str
    threshold: Decimal

    def matches(self, amount):
        return amount <= self.threshold if self.operator == "<=" else amount >= self.threshold

    def condition(self):
        symbol = "≤" if self.operator == "<=" else "≥"
        return f"{symbol} {exact_amount(self.threshold)} USD"


@dataclass
class Watch:
    # A rule is latched after firing. Only an eligible, non-matching quote resets it.
    rules: dict[Rule, bool] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)

    def add(self, item, market, operator, text):
        ReadOnlyTools._name(item)
        if (market not in MARKETS or operator not in ("<=", ">=")
                or not isinstance(text, str) or len(text) > 32
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text.strip())
                or Decimal(text) <= 0 or len(self.rules) >= MAX_RULES):
            raise ValueError("Invalid watch rule or rule limit reached")
        rule = Rule(item, market, operator, Decimal(text))
        if rule in self.rules:
            return False
        self.rules[rule] = False
        return True

    def remove(self, rule):
        self.rules.pop(rule, None)

    def check(self, tools):
        """One gated read, even with several thresholds on the same quote."""
        if not self.rules:
            return {}
        pairs = list(dict.fromkeys((rule.item, rule.market) for rule in self.rules))
        items, markets = zip(*pairs)
        rows = tools._query(WATCH_QUOTES, (list(items), list(markets)))
        quotes = {}
        for row in eligible_quotes(rows):
            key = row["market_hash_name"], row["market_code"]
            if (key not in pairs or key in quotes or not row.get("batch_id")
                    or row.get("observed_at") is None or row.get("source_updated_at") is None):
                raise ValueError("Inconsistent watch evidence")
            quotes[key] = row
        if len({(row["batch_id"], row["checked_at"]) for row in quotes.values()}) > 1:
            raise ValueError("Watch quotes must share the latest batch and query clock")

        for rule, latched in self.rules.items():
            quote = quotes.get((rule.item, rule.market))
            if quote is None:
                continue
            matched = rule.matches(quote["usable_ask"])
            if matched and not latched:
                self.events.insert(0, dict(rule=rule, amount=quote["usable_ask"],
                                           checked_at=quote["checked_at"], batch_id=quote["batch_id"],
                                           observed_at=quote["observed_at"],
                                           source_updated_at=quote["source_updated_at"]))
            self.rules[rule] = matched
        del self.events[MAX_EVENTS:]
        return quotes


def render_watch(selected, lang, tools):
    """Rules, latches and past events live only in this tab's session state."""
    import streamlit as st

    def t(zh, en):
        return zh if lang == "zh" else en

    watch = st.session_state.setdefault("_price_watch", Watch())
    st.subheader(t("价格提醒", "Price alerts"))
    st.caption(t("仅在此标签页连接时每 5 分钟及刷新时检查。关闭页面或会话结束后，规则和记录会丢失。"
                 "提醒只显示在这里，不发邮件，不调用 AI。",
                 "Checks run every 5 minutes while connected and on refresh. Rules and alerts expire "
                 "when this tab's session ends. In-app only, with no email or AI calls."))
    st.caption(t("首次达标时提醒一次。只有合格卖价回到阈值另一侧后，才会再次提醒。",
                 "An alert fires on the first match. Another requires an eligible ask to move "
                 "back across the threshold first."))
    if selected and len(watch.rules) < MAX_RULES:
        with st.form("watch_create"):
            st.text(item_label(selected, lang))
            left, middle, right = st.columns(3)
            market = left.selectbox(t("市场", "Market"), MARKETS, key="watch_market",
                                    format_func=lambda value: market_label(value, lang))
            operator = middle.selectbox(
                t("卖价条件", "Ask condition"), ("<=", ">="), key="watch_operator",
                format_func=lambda value: t("不高于 ≤", "At most ≤") if value == "<="
                else t("不低于 ≥", "At least ≥"))
            text = right.text_input(t("阈值（USD）", "Threshold (USD)"), max_chars=32,
                                    placeholder="10.50", key="watch_threshold")
            if st.form_submit_button(t("添加提醒", "Add alert"), key="watch_add"):
                try:
                    if not watch.add(selected, market, operator, text):
                        st.info(t("此提醒已存在。", "This alert already exists."))
                except ValueError:
                    st.warning(t("请输入大于零的美元金额，例如 10.50。",
                                 "Enter a positive USD amount such as 10.50."))

    st.markdown(t("**已启用的提醒**", "**Active alerts**") + f" · {len(watch.rules)}/{MAX_RULES}")
    for index, rule in enumerate(watch.rules):
        label, action = st.columns([5, 1])
        label.text(f"{item_label(rule.item, lang)} · {market_label(rule.market, lang)} · {rule.condition()}")
        action.button(t("移除", "Remove"), key=f"watch_remove_{index}",
                      on_click=watch.remove, args=(rule,))

    @st.fragment(run_every=POLL_SECONDS if watch.rules else None)
    def monitor():
        if watch.rules:
            # A fragment rerun bypasses the full dashboard's request limiter.
            st.button(t("立即检查", "Check now"), key="watch_check")
            if allow_rerun(st.session_state.setdefault("_watch_traffic", {})):
                try:
                    quotes = watch.check(tools)
                except Exception:
                    st.warning(t("无法核实最新报价，本次未检查，稍后将自动重试。",
                                 "Unable to verify the latest asks. The next check will retry."))
                else:
                    for rule, matched in watch.rules.items():
                        row = quotes.get((rule.item, rule.market))
                        name = f"{item_label(rule.item, lang)} · {market_label(rule.market, lang)}"
                        if row is None:
                            st.caption(f"{name} · " + t("暂无合格报价", "No eligible ask"))
                            continue
                        amount = exact_amount(row["usable_ask"])
                        checked = timestamp(row["checked_at"], lang)
                        detail = f"{name} · {amount} USD · {rule.condition()} · {checked}"
                        if matched:
                            st.success(t("已达标", "Matched") + f" · {detail}")
                        else:
                            st.caption(t("尚未达标", "Waiting") + f" · {detail}")
            else:
                st.info(t("检查过于频繁，请稍后再试。", "Too many checks. Try again shortly."))

        if watch.events:
            st.markdown(t("**历史提醒 · 最近 50 条**", "**Alert history · Latest 50**"))
            st.dataframe([{
                t("触发时间", "Triggered at"): timestamp(event["checked_at"], lang),
                t("商品", "Item"): item_label(event["rule"].item, lang),
                t("市场", "Market"): market_label(event["rule"].market, lang),
                t("条件", "Condition"): event["rule"].condition(),
                t("触发卖价（USD）", "Trigger ask (USD)"): exact_amount(event["amount"]),
                t("采集时间", "Collected at"): timestamp(event["observed_at"], lang),
                t("来源时间", "Source update"): timestamp(event["source_updated_at"], lang),
                t("批次编号", "Batch ID"): event["batch_id"],
            } for event in watch.events], hide_index=True, use_container_width=True)

    monitor()
