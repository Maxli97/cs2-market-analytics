# Private MCP reader

An authorized operator can start `python -m dashboard.mcp_server` in the
repository root as a local subprocess. The process opens no listening port.
It uses the existing psycopg reader, role checks, statement timeout and
publication gate. Discovery and ping require only the Python standard library
and the project code. SQL calls require the existing reader environment.

Grant subprocess access only to trusted clients. Anyone who can start this
process with database credentials can query the four tools independently of
the Streamlit session. Supply only the necessary reader settings (`PGHOST`,
`PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`) through the host's private
environment. Keep model keys, AWS credentials and dashboard approval tokens
out of this process. The reader never invokes a model, creates alerts or
writes data. A connected client controls where it sends query results.

## Calls

All parameters below are required. `item` is the exact original
`market_hash_name` including wear and variant, up to 300 characters.

| Tool | Arguments | Result |
| --- | --- | --- |
| `latest_prices` | `item` | Up to five marketplace quotes including raw values, eligibility, timestamps and batch IDs. Use only eligible USD asks for comparisons. |
| `compare_markets` | `item` | Eligible USD spread and tied markets. A null result means insufficient comparable evidence. |
| `daily_trends` | `item`, `market`, `source`, `days` | One market, 1–30 days. Choose `candles` for the primary closing series, `provider` for native cross-checks or `observed` for daily observed asks. Gaps stay null. |
| `rankings` | `kind`, `limit` | 1–10 rows. `cheapest` and `spread` use eligible live asks. `gainers` and `losers` use seven-day closing endpoints. |

Read market codes and field limits from `tools/list`. A successful call
returns one text block containing a JSON object with `arguments` and `data`.
Exact decimal amounts and percentages are strings, and timestamps use ISO
8601. Check `isError` before parsing. Invalid arguments and failed reads
return a short error with no driver details.

## Smoke check

From the project root on an approved host, run the following in Bash with the
existing virtual environment and restricted reader settings. Use an exact
catalog name already present on that host.

```bash
/opt/cs2/venv/bin/python -m dashboard.mcp_server <<'EOF'
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"smoke","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"ping"}
{"jsonrpc":"2.0","id":3,"method":"tools/list"}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"latest_prices","arguments":{"item":"AK-47 | Redline (Field-Tested)"}}}
EOF
```

Expect four response lines, an empty ping result, four tools and
`isError: false` for the lookup. Compare batch IDs, markets, raw asks and
timestamps with the dashboard for the same variant. An empty result does
not verify the price path. To check transport alone, omit the final call.

## Protocol scope

This subset negotiates the 2025-11-25 version and waits for the initialized
notification before enabling tool requests. EOF ends the session.
[MCP lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)

Send one UTF-8 JSON-RPC message per line. The reader limits each input line
to 16 KiB including its newline and writes responses only to stdout.
[MCP stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

The supported operations are ping, tool discovery and synchronous tool calls.
Unknown tools and malformed requests produce protocol errors.
[MCP ping](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/ping)
and [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)
