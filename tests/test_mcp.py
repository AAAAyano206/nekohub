import json
import time

from nekohub.db import connect, migrate
from nekohub.mcp import McpServer


def seed(db_path):
    conn = connect(db_path)
    migrate(conn)
    conn.execute(
        "INSERT INTO metrics (ts, kind, value, labels) VALUES (?, 'cpu_percent', 12.5, '{}')",
        (time.time(),),
    )
    conn.commit()
    conn.close()


def server(data_dir):
    return McpServer(data_dir / "nekohub.db")


def test_initialize_and_ping(data_dir):
    mcp = server(data_dir)
    init = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["protocolVersion"]
    assert "tools" in init["result"]["capabilities"]
    assert mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}
    assert mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_tools_list(data_dir):
    tools = server(data_dir).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert names == {
        "neko_status",
        "neko_history",
        "neko_rules",
        "neko_alerts",
        "neko_probes",
        "neko_report",
    }


def test_tool_call_report(data_dir):
    seed(data_dir / "nekohub.db")
    mcp = server(data_dir)
    result = mcp.handle({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "neko_report", "arguments": {"hours": 24}},
    })
    payload = json.loads(result["result"]["content"][0]["text"])
    assert payload["cpu"]["samples"] == 1
    assert "CPU 平均" in payload["verdict"]


def test_tool_unknown(data_dir):
    result = server(data_dir).handle({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "nope", "arguments": {}},
    })
    assert result["result"]["isError"] is True


def test_unknown_method(data_dir):
    result = server(data_dir).handle({"jsonrpc": "2.0", "id": 5, "method": "nope"})
    assert result["error"]["code"] == -32601


def test_serve_roundtrip(data_dir):
    import io
    import json as _json

    seed(data_dir / "nekohub.db")
    mcp = server(data_dir)
    stream_in = io.StringIO(
        _json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        + "not json\n"
        + _json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n"
    )
    stream_out = io.StringIO()
    mcp.serve(stream_in, stream_out)
    lines = [line for line in stream_out.getvalue().splitlines() if line]
    assert len(lines) == 3
    assert _json.loads(lines[0])["id"] == 1
    assert _json.loads(lines[1])["error"]["code"] == -32700
    assert _json.loads(lines[2])["result"]["tools"]
