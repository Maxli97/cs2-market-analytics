"""Bilingual Vega-Lite evidence chart. Decimal strings stay in tooltips."""
from dashboard.sql_tools import exact_amount


def candle_chart(series, lang, *, native=True):
    """Render each UTC date on a fixed band, even when no candle exists."""
    def t(zh, en):
        return zh if lang == "zh" else en

    labels = {
        "open": t("开盘", "Open"), "high": t("最高", "High"), "low": t("最低", "Low"),
        "close": t("收盘", "Close"), "mean": t("小时均价", "Hourly mean"),
        "ma7": t("7 日均线", "7-day MA"), "ma30": t("30 日均线", "30-day MA"),
    }
    if native:
        labels["native_price"] = t("原生日价", "Native daily price")
        labels["close_minus_native"] = t("收盘减原生", "Close minus native")

    data = []
    days = []
    for p in series:
        day = p["price_date"].strftime("%m-%d")
        days.append(day)
        direction = "flat"
        if p["close"] is not None:
            if p["close"] > p["open"]:
                direction = "up"
            elif p["close"] < p["open"]:
                direction = "down"
        record = dict(day=day, date=p["price_date"].isoformat(), direction=direction,
                      coverage=f"{p['valid']} / 24", segment=p["segment"])
        for key in labels:
            amount = p.get(key)
            record[key] = None if amount is None else float(amount)
            # Keep exact OHLC and comparison evidence. Long repeating means
            # otherwise obscure the candle on smaller screens.
            if key in {"mean", "ma7", "ma30"} and amount is not None and abs(amount) >= 1:
                record[key + "_text"] = f"{amount:.4f}"
            else:
                record[key + "_text"] = exact_amount(amount)
        data.append(record)

    def axis(field):
        return {"field": field, "type": "quantitative", "scale": {"zero": False},
                "title": t("价格（USD）", "Price (USD)")}

    tooltip = [{"field": "date", "type": "nominal", "title": t("日期（UTC）", "Date (UTC)")},
               {"field": "coverage", "type": "nominal", "title": t("有效小时", "Valid hours")}]
    tooltip.extend({"field": key + "_text", "type": "nominal", "title": label}
                   for key, label in labels.items())
    color = {"field": "direction", "type": "nominal", "legend": None,
             "scale": {"domain": ["up", "down", "flat"], "range": ["#50D7AE", "#FF778A", "#C3D2E0"]}}
    candles = [{"filter": "isValid(datum.close)"}]
    dense = len(days) > 90
    layers = [
        {"transform": candles, "mark": {"type": "rule", "strokeWidth": 0.8 if dense else 1.6},
         "encoding": {"y": axis("low"), "y2": {"field": "high"}, "color": color}},
        {"transform": candles, "mark": {"type": "bar", "width": {"band": 0.6}, "cornerRadius": 1},
         "encoding": {"y": axis("open"), "y2": {"field": "close"}, "color": color}},
        {"transform": [{"filter": "isValid(datum.close) && datum.direction === 'flat'"}],
         "mark": {"type": "tick", "orient": "horizontal", "thickness": 1 if dense else 2.5, "opacity": 1},
         "encoding": {"y": axis("close"), "color": color}},
    ]
    for key, stroke in (("ma7", "#66ADFF"), ("ma30", "#BA98FF")):
        layers.append({"transform": [{"filter": f"isValid(datum.{key})"}],
                       "mark": {"type": "line", "strokeWidth": 1.3 if dense else 2, "color": stroke,
                                "point": False if dense else {"filled": True, "fill": stroke, "opacity": 1,
                                          "size": 24 if key == "ma7" else 54}},
                       "encoding": {"y": axis(key), "detail": {"field": "segment", "type": "nominal"},
                                    "order": {"field": "date", "type": "ordinal"}}})
    if native:
        layers.append({"transform": [{"filter": "isValid(datum.native_price)"}],
                       "mark": {"type": "point", "shape": "diamond", "size": 8 if dense else 72,
                                "filled": True, "opacity": 0.95, "color": "#FFCB66"},
                       "encoding": {"y": axis("native_price")}})
    # A transparent band makes thin candles and single-hour days easy to inspect.
    layers.append({"mark": {"type": "rect", "opacity": 0}, "encoding": {"tooltip": tooltip}})
    return data, {
        "height": 350,
        "encoding": {"x": {"field": "day", "type": "ordinal", "sort": days, "scale": {"domain": days},
                           "title": t("日期（UTC）", "Date (UTC)"),
                           "axis": {"labelAngle": 0, "labelOverlap": "greedy", "labelPadding": 7}},
                     "tooltip": tooltip},
        "layer": layers,
    }
