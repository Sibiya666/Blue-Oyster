from deploy.configure_chat_model import DEEPSEEK, KIMI, WAFER, configure


def test_kimi_is_pinned_without_restricting_the_deepseek_reserve():
    fallback = [{"provider": "openrouter", "model": DEEPSEEK}]
    config = {"model": {"provider": "openrouter"}, "fallback_providers": fallback}
    configure(config, KIMI)
    assert config["model"] == {"provider": f"custom:{WAFER}", "default": KIMI}
    assert config["providers"][WAFER]["extra_body"]["provider"] == {
        "only": ["wafer/us"], "order": ["wafer/us"], "allow_fallbacks": False,
        "max_price": {"prompt": 0.253, "completion": 8.10},
    }
    assert config["fallback_providers"] == fallback
    assert "provider_routing" not in config
    configure(config, DEEPSEEK)
    assert config["model"] == {"provider": "openrouter", "default": DEEPSEEK}
