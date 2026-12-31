"""Vega-Lite chart data for paired forecast errors and flagged daily prices."""
from dashboard.sql_tools import exact_amount


def _base(labels, t):
    return {
        "height": 290,
        "encoding": {
            "x": {"field": "day", "type": "ordinal", "sort": labels, "title": t("日期（UTC）", "Date (UTC)"),
                  "scale": {"domain": labels}, "axis": {"labelAngle": 0, "labelOverlap": "greedy"}},
            "y": {"field": "value", "type": "quantitative", "scale": {"zero": False},
                  "title": t("价格（USD）", "Price (USD)")},
        },
    }


def _hint(name, title):
    return {"field": name, "type": "nominal", "title": title}


def backtest_chart(pairs, t):
    """Three matched series, split when one or more evaluation dates are absent."""
    names = {"actual": t("实际收盘", "Actual close"), "estimate": t("模型回测", "Model replay"),
             "origin_close": t("不变基线", "Persistence")}
    data, labels, segment = [], [], 0
    last = None
    for row in pairs:
        day = row["target"]
        if last is None or (day - last).days != 1:
            segment += 1
        label = day.strftime("%m-%d")
        labels.append(label)
        for field, name in names.items():
            data.append({"day": label, "target": day.isoformat(), "segment": segment,
                         "origin": row["origin"].isoformat(), "series": name, "value": float(row[field]),
                         "amount": exact_amount(row[field]) if field != "estimate" else f"{row[field]:.6g}"})
        last = day
    chart = _base(labels, t)
    chart["mark"] = {"type": "line", "point": {"filled": True, "size": 8 if len(pairs)>90 else 46},
                     "strokeWidth": 1.4 if len(pairs)>90 else 2}
    chart["encoding"].update({
        "color": {"field": "series", "type": "nominal", "title": None, "legend": {"orient": "bottom"},
                  "scale": {"domain": list(names.values()), "range": ["#57DDB3", "#74ADFF", "#FFC668"]}},
        "detail": {"field": "segment", "type": "nominal"},
        "tooltip": [_hint("origin", t("预测起点", "Origin")), _hint("target", t("目标日期", "Target")),
                    _hint("series", t("序列", "Series")), _hint("amount", "USD")]})
    return data, chart


def anomaly_chart(points, t):
    labels, data = [], []
    for p in points:
        day = p["price_date"].strftime("%m-%d")
        labels.append(day)
        if p["close"] is None:
            continue
        flag = p["flag"]
        data.append({
            "day": day, "date": p["price_date"].isoformat(), "value": float(p["close"]),
            "segment": p["segment"], "close": exact_amount(p["close"]), "flag": flag,
            "status": t("异常", "Flagged") if flag else (
                t("正常范围", "Within range") if flag is False else t("样本不足", "Insufficient data")),
            "change": "—" if p["change_pct"] is None else f"{p['change_pct']:+.2f}%",
            "coverage": f"{p['valid']} / 24",
        })
    chart = _base(labels, t)
    chart["encoding"]["tooltip"] = [_hint("date", t("日期", "Date")), _hint("close", t("收盘", "Close")),
                                    _hint("change", t("日涨跌", "Daily return")),
                                    _hint("coverage", t("有效小时", "Valid hours")),
                                    _hint("status", t("检测", "Check"))]
    chart["layer"] = [
        {"mark": {"type": "line", "stroke": "#6B99B5", "strokeWidth": 2},
         "encoding": {"detail": {"field": "segment", "type": "nominal"}}},
        {"mark": {"type": "circle", "size": 9 if len(labels)>90 else 44, "opacity": 1},
         "encoding": {"color": {"condition": {"test": "isValid(datum.flag)", "value": "#57DDB3"},
                                "value": "#8696AA"}}},
        {"transform": [{"filter": "datum.flag === true"}],
         "mark": {"type": "point", "shape": "diamond", "filled": True, "opacity": 1,
                  "size": 50 if len(labels)>90 else 170, "fill": "#FF9A65", "stroke": "#18222D", "strokeWidth": 1.5}},
    ]
    return data, chart
