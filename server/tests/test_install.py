"""Exercise the standalone installer without live client files or network traffic."""

import io
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from starlens import install

OTHER = {
    "matcher": "Bash",
    "hooks": [{"type": "command", "command": "python /unrelated/adapter.py --notify"}],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    home = tmp_path / "Test home 'quoted'"
    codex = tmp_path / "separate codex"
    codex.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setattr(install, "ROOT", home / ".config" / "starlens-client")
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("starlens-mcp", "starlens-notify"):
        (bin_dir / name).touch(mode=0o700)
    monkeypatch.setattr(install.shutil, "which", lambda command: command)
    calls = []

    def fake_codex(args, **kwargs):
        calls.append(args)
        assert args[:2] == ["codex", "mcp"]
        return subprocess.CompletedProcess(args, 1 if args[2] == "get" else 0)

    monkeypatch.setattr(install.subprocess, "run", fake_codex)
    monkeypatch.setattr(install, "rpc", lambda *a, **kw: pytest.fail("Unexpected request"))
    return codex / "hooks.json", calls


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["starlens-install.py", *args])
    install.main()


@pytest.mark.parametrize("remote", [False, True])
def test_opt_in_preserves_hooks_and_trust(client, monkeypatch, tmp_path, remote):
    path, calls = client
    config = {"extra": True, "hooks": {"UserPromptSubmit": [OTHER], "Stop": [OTHER]}}
    path.write_text(json.dumps(config))
    trust = path.with_name("config.toml")
    trust.write_text("[hooks.state]\n")
    args = []
    if remote:
        source = tmp_path / "download.json"
        source.write_text('{"client_secret":"synthetic"}')
        args = ["--remote", str(source)]
        tools = [{"name": "starlens_list"}, {"name": "starlens_notifications"}]
        monkeypatch.setattr(install, "rpc", lambda *a: {"result": {"tools": tools}})
    run(monkeypatch, *args)
    assert json.loads(path.read_text()) == config
    run(monkeypatch, *args, "--notifications")
    content = path.read_bytes()
    updated = json.loads(content)
    assert updated["hooks"]["UserPromptSubmit"][:-1] == [OTHER]
    assert updated["hooks"]["Stop"] == [OTHER]
    assert updated["extra"] is True
    assert b"synthetic" not in content
    assert not (Path.home() / ".codex").exists()
    for event in install.EVENTS:
        group = updated["hooks"][event][-1]
        assert list(group) == ["hooks"]
        (handler,) = group["hooks"]
        assert handler["type"] == "command"
        if remote:
            adapter = install.ROOT / "adapter.py"
            assert adapter.read_bytes() == Path(install.__file__).read_bytes()
            assert (install.ROOT / "remote.json").stat().st_mode & 0o777 == 0o600
            assert handler["timeout"] == 6 and handler["async"] is True
            assert shlex.split(handler["command"]) == [
                sys.executable,
                "-I",
                str(adapter),
                "--notify",
            ]
            assert calls[-1][5:] == [sys.executable, str(adapter), "--bridge"]
        else:
            assert handler["timeout"] == 3 and not handler.get("async")
            assert shlex.split(handler["command"]) == [
                str(Path.home() / ".local" / "bin" / "starlens-notify")
            ]
    run(monkeypatch, *args, "--notifications")
    assert path.read_bytes() == content
    calls.clear()
    run(monkeypatch, "--remove-notifications")
    run(monkeypatch, "--remove-notifications")
    assert calls == []
    assert json.loads(path.read_text()) == config
    assert trust.read_text() == "[hooks.state]\n"


def test_refuse_changed_order_or_definition(client, monkeypatch):
    path, calls = client
    run(monkeypatch, "--notifications")
    config = json.loads(path.read_text())
    groups = config["hooks"]["PostToolUse"]
    groups.append(OTHER)
    path.write_text(json.dumps(config))
    with pytest.raises(SystemExit, match="shift"):
        run(monkeypatch, "--remove-notifications")
    assert json.loads(path.read_text()) == config
    groups.pop()
    groups[0]["hooks"][0]["timeout"] = 4
    path.write_text(json.dumps(config))
    calls.clear()
    for option in ("--notifications", "--remove-notifications"):
        with pytest.raises(SystemExit, match="different notification"):
            run(monkeypatch, option)
    assert json.loads(path.read_text()) == config
    assert calls == []


def test_refuse_symlink_invalid_or_concurrently_edited_hooks(client, monkeypatch, tmp_path):
    path, calls = client
    target = tmp_path / "unrelated.json"
    target.write_text("{}")
    path.symlink_to(target)
    with pytest.raises(SystemExit, match="linked"):
        run(monkeypatch, "--notifications")
    assert path.is_symlink() and target.read_text() == "{}"
    path.unlink()
    change = install.hook_config()
    path.write_text("invalid")
    with pytest.raises(SystemExit, match="changed"):
        install.save_hooks(change)
    with pytest.raises(SystemExit, match="safely"):
        run(monkeypatch, "--notifications")
    assert path.read_text() == "invalid"
    duplicate_keys = '{"hooks":{"PostToolUse":[]},"hooks":{}}'
    path.write_text(duplicate_keys)
    with pytest.raises(SystemExit, match="safely"):
        run(monkeypatch, "--notifications")
    assert path.read_text() == duplicate_keys
    assert not calls


def test_mismatched_connection_leaves_credentials_and_hooks_unchanged(client, monkeypatch):
    path, _ = client
    install.ROOT.mkdir(parents=True)
    source = path.with_name("download.json")
    source.write_text("{}")
    previous = install.ROOT / "remote.json"
    previous.write_text('{"existing":true}')
    other = {"transport": {"command": "different", "args": []}}
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout=json.dumps(other)),
    )
    with pytest.raises(SystemExit, match="different connection"):
        run(monkeypatch, "--remote", str(source), "--notifications")
    assert not path.exists()
    assert json.loads(previous.read_text()) == {"existing": True}


@pytest.mark.parametrize("name", install.EVENTS)
def test_remote_notice_only_sends_conversation_and_returns_counts(
    client, monkeypatch, capsys, name
):
    install.ROOT.mkdir(parents=True)
    (install.ROOT / "remote.json").write_text("{}")
    event = {
        "session_id": "thread:example_2",
        "hook_event_name": name,
        "prompt": "private",
        "tool_input": {"file": "private"},
    }
    requests = []
    counts = {"photos": 2, "videos": 1, "text": "untrusted server output"}

    def rpc(cfg, request, timeout):
        requests.append(request)
        return {"result": {"structuredContent": counts}}

    monkeypatch.setattr(install, "rpc", rpc)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    run(monkeypatch, "--notify")
    assert requests == [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "starlens_notifications",
                "arguments": {"conversation_id": event["session_id"]},
            },
        }
    ]
    result = json.loads(capsys.readouterr().out)
    assert list(result) == ["hookSpecificOutput"]
    output = result["hookSpecificOutput"]
    assert set(output) == {"hookEventName", "additionalContext"}
    assert output["hookEventName"] == name
    assert "2 photos and 1 video" in output["additionalContext"]
    assert "server output" not in output["additionalContext"]

    for change in ({"agent_id": "child"}, {"session_id": "../bad"}, {"hook_event_name": "Stop"}):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event | change)))
        run(monkeypatch, "--notify")
    assert len(requests) == 1
    for photos in (0, -2, False, "server output"):
        counts.update(photos=photos, videos=0)
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
        run(monkeypatch, "--notify")

    def offline(*args, **kwargs):
        raise TimeoutError("private error")

    monkeypatch.setattr(install, "rpc", offline)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    run(monkeypatch, "--notify")
    monkeypatch.setattr(sys, "stdin", io.StringIO("malformed"))
    run(monkeypatch, "--notify")
    assert capsys.readouterr() == ("", "")


def test_bridge_limits_outgoing_tool_metadata(client, monkeypatch):
    install.ROOT.mkdir(parents=True)
    (install.ROOT / "remote.json").write_text("{}")
    safe = {"threadId": "thread_1", "sessionId": "session_2", "progressToken": 0}
    meta = safe | {"x-codex-turn-metadata": {"cwd": "private"}, "other": "irrelevant"}
    params = {"name": "starlens_list", "arguments": {"unread_only": True}}
    message = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": params | {"_meta": meta},
    }
    requests = []
    monkeypatch.setattr(install, "rpc", lambda cfg, request: requests.append(request))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(message)))
    run(monkeypatch, "--bridge")
    assert requests == [message | {"params": params | {"_meta": safe}}]
