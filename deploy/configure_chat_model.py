"""Persist the Discord gateway's chat route while keeping its reserve independent."""

import copy
import os
from pathlib import Path
import stat
import sys
import tempfile

KIMI = "moonshotai/kimi-k3.1-pro"
WAFER = "or-barman-kimi-wafer"
DEEPSEEK = "deepseek/deepseek-v4.1-flash-1017"


def configure(config, model):
    chat = config.get("model")
    if not isinstance(chat, dict):
        chat = config["model"] = {}
    chat["default"] = model
    if model == KIMI:
        config.setdefault("providers", {})[WAFER] = {
            "api": "https://openrouter.ai/api/v1",
            "key_env": "OPENROUTER_API_KEY",
            "transport": "chat_completions",
            "default_model": KIMI,
            "extra_body": {"provider": {
                "only": ["wafer/us"], "order": ["wafer/us"], "allow_fallbacks": False,
                "max_price": {"prompt": 0.253, "completion": 8.10},
            }},
        }
        chat["provider"] = f"custom:{WAFER}"
        config.setdefault("fallback_providers", [{"provider": "openrouter", "model": DEEPSEEK}])
    elif chat.get("provider") == f"custom:{WAFER}":
        chat["provider"] = "openrouter"


def main(path, model):
    import yaml

    path = Path(path)
    original = path.read_text(encoding="utf-8")
    existing = yaml.safe_load(original)
    config = copy.deepcopy(existing)
    configure(config, model)
    if config == existing:
        return
    updated = yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
    metadata = path.stat()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        pending = Path(output.name)
        try:
            os.fchown(output.fileno(), metadata.st_uid, metadata.st_gid)
            os.fchmod(output.fileno(), stat.S_IMODE(metadata.st_mode))
            output.write(updated)
            output.close()
            if path.read_text(encoding="utf-8") != original:
                raise RuntimeError("Hermes config changed during deployment")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
