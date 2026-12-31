"""Read the actual private app's first render. Never select or submit a widget."""
import asyncio

from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg


async def check():
    host = "127.0.0.1:8501"
    url = f"ws://{host}/_stcore/stream"
    origin = f"http://{host}"
    request = BackMsg()
    request.rerun_script.query_string = ""
    payload = request.SerializeToString()
    try:
        from websockets import connect
    except ImportError:
        from tornado.httpclient import HTTPRequest
        from tornado.websocket import websocket_connect
        ws = await websocket_connect(HTTPRequest(url, headers={"Origin": origin}), subprotocols=["streamlit"])
        await ws.write_message(payload, binary=True)
        receive = ws.read_message
    else:
        ws = await connect(url, subprotocols=["streamlit"], origin=origin, max_size=8*1024*1024)
        await ws.send(payload)
        receive = ws.recv
    found = set()
    try:
        for _ in range(1500):
            raw = await receive()
            msg = ForwardMsg.FromString(raw)
            if msg.HasField("delta"):
                element = msg.delta.new_element
                if element.HasField("exception"):
                    raise ValueError("Streamlit render failed")
                if element.HasField("button"):
                    for key in ("risk_open", "add_favorite", "manage_favorite", "ops_open"):
                        if element.button.id.endswith("-" + key):
                            found.add(key)
            if msg.WhichOneof("type") == "script_finished":
                break
        assert {"risk_open", "ops_open"} <= found and {"add_favorite", "manage_favorite"} & found, found
        print("PASS loopback WebSocket displayed private controls")
    finally:
        closing = ws.close()
        if closing is not None:
            await closing


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(check(), timeout=35))
