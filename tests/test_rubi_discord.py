import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from barman.chat import install_chat_hooks


@pytest.mark.parametrize(("verdict", "expected"), [
    ('{"allow":true}', "Ладно, я проверила."),
    ('{"allow":false}', "Давай без такого. О чём ещё поговорим?"),
    (None, "Давай без такого. О чём ещё поговорим?"),
    ('{"allow":"true"}', "Давай без такого. О чём ещё поговорим?"),
    ("ALLOW, но есть оговорки", "Давай без такого. О чём ещё поговорим?"),
])
def test_gateway_filters_rubi_before_delivery(tmp_path, monkeypatch, verdict, expected):
    class Session:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def post(self, url, *, json: dict, **kwargs):
            assert not json.get("tools") and not json.get("plugins")
            assert json["reasoning"] == {"enabled": False}
            assert json["response_format"]["type"] == "json_schema"
            assert json["messages"][-1]["content"] == '{"candidate": "Ладно, я проверила."}'
            return self

        def raise_for_status(self):
            pass

        async def json(self):
            return {"choices": [{"message": {"content": verdict}}]}

    monkeypatch.setitem(sys.modules, "aiohttp", SimpleNamespace(ClientSession=Session, ClientTimeout=lambda **kwargs: None))
    soul = Path("persona/SOUL.rubi.md").read_text()
    (tmp_path / "SOUL.md").write_text(soul)
    hooks = {}
    ctx = type("Context", (), {"register_hook": lambda self, name, hook: hooks.update({name: hook})})()
    install_chat_hooks(ctx, {"OPENROUTER_API_KEY": "test-key"}, tmp_path, lambda: None)
    transform = hooks["transform_llm_output"]
    assert asyncio.run(transform(response_text="Ладно, я проверила.", platform="discord")) == expected
    assert asyncio.run(transform(response_text="Ладно, я проверила.", platform="telegram")) is None

    (tmp_path / "SOUL.md").write_text("Прежний Бармен")
    assert asyncio.run(transform(response_text="Реплика.", platform="discord")) == "Реплика."
