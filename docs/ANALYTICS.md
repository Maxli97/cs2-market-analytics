# V2 market analytics

## Daily refresh

The daily job starts at 08:15 fixed UTC−07 (15:15 UTC). Its target is the
previous completed UTC date. It requests hourly history for the primary
candles and separate native daily history for comparison. It normally
rechecks three calendar dates for corrections. Missing dates after downtime
can expand that request within the last 30 days. Both series remain on the
last verified publication until the next pair passes all checks. Refresh the
dashboard to read the newly published window. Coverage varies by market.

## Price trends and moving averages

The primary chart uses OHLC candles derived from OpenSkin hourly history.
Open and close are the first and last positive hourly prices on each UTC
date. High and low are the positive extremes. Each date has at most 24
valid hours. Partial days remain visible with counts. A single valid hour
produces a flat candle. No valid price means no candle.

Use the close for changes, moving averages, volatility and historical rankings.
Gold diamonds show independently imported native prices for the same exact
variant, marketplace and UTC date. The table reports close minus native price
in USD. A missing side leaves the difference blank. An observed difference
does not establish a data error. The native value never replaces a close.

Select one exact variant, market and source. OpenSkin native daily history ends on
the last date of the newest complete import and can be older than yesterday.
Observed daily means end on the previous UTC date. A closed date can still
have partial coverage. Inspect valid and total observation counts. The two
series have different meanings and are never spliced.

Only positive USD prices qualify. The 1-day and 7-day price changes are
100 × (end / start − 1) using exact calendar endpoints. A missing endpoint
leaves a blank. A gap inside that interval breaks the plotted line. A 7-day
or 30-day moving average requires consecutive valid days, including the
endpoint. Provider days have equal weight. For observed asks divide the sum
of valid USD asks by the total valid sample count over the window. Up to 29
earlier dates may contribute to the first visible point.

## Volatility

Seven-day volatility is the sample standard deviation of seven consecutive
daily percentage changes, with divisor six. It requires eight consecutive
positive daily prices. The result is in percent and is not annualized.
A blank means insufficient data. A zero means the returns are constant.
Percentage labels use two decimal places. Raw monetary evidence retains its
decimal precision.

## Cross-market spread and rankings

Lowest ask and spread rankings require at least two eligible markets for
the same original item name in one latest trusted batch at query time.
All ties for each extreme are shown. Absolute spread is highest minus lowest
eligible USD ask. Relative spread is 100 × spread / lowest ask. The minimum
ask filter applies after identifying the true minimum. Quotes can expire
while results are visible. Run the ranking again to refresh. Neither fees
nor transaction feasibility are included.

Gainers and losers compare positive prices at both endpoints for each
item and market using the latest completed hourly-derived closes. The selected
interval is 1, 7 or 14 UTC days ending on the snapshot's last date. The
minimum price filter applies to the start date. Unchanged pairs and markets
missing an endpoint are excluded. A missing final day never falls back to a
different date. The name filter matches a literal original-name substring.

## Price alerts and research tools

Each connected dashboard tab holds up to five rules. Each targets one
exact variant, one market and a positive USD ask threshold. Checks run on
refresh and about every five minutes while connected. An eligible ask at or
below the ceiling or at or above the floor triggers an in-app record. Another
match requires an intervening eligible observation on the opposite side.
A missing or expired quote cannot trigger or reset a rule. The latest 50
records and all rules expire with the session. No email, trading, model call
or background worker is involved.

The research assistant uses the selected item. Ask for a cross-market spread,
closing price trends, native prices or observed ask trends. SQL and deterministic arithmetic
supply the numbers. Single-horizon questions about changes, volatility and
moving averages surface the requested values by market and flag gaps. The
optional model describes the method without receiving SQL results. The private MCP
subprocess exposes separately bounded read tools as described in [MCP.md](MCP.md).
