from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from barman.passive import PassiveMode

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def message(uid=2, channel=30, guild=10, **kwargs):
    return NS(id=100, author=NS(id=uid, bot=False), channel=NS(id=channel), guild=NS(id=guild),
              content='Я опять всё объясню за вас', webhook_id=None, mentions=[], reference=None, **kwargs)


def test_scoped_expiring_session_and_channel_isolation():
    mode = PassiveMode()
    mode.set(10, 30, 2, 30, NOW)
    assert mode.begin(message(), NOW)
    mode.finish()
    assert not mode.begin(message(channel=31), NOW)
    assert not mode.begin(message(guild=11), NOW)
    assert not mode.begin(message(uid=3), NOW)
    assert not mode.begin(message(), NOW + timedelta(minutes=30))


def test_cooldown_pending_and_stop_invalidate_inflight_response():
    mode = PassiveMode()
    mode.set(10, 30, 2, 30, NOW)
    token = mode.begin(message(), NOW)
    assert mode.valid(message(), token, NOW)
    assert not mode.begin(message(), NOW)
    mode.finish()
    assert not mode.begin(message(), NOW + timedelta(minutes=4))
    assert mode.begin(message(), NOW + timedelta(minutes=5))
    mode.set(10, 30, 2, 0, NOW)
    assert not mode.valid(message(), token, NOW)


def test_renewal_cannot_resurrect_old_request_and_preserves_cooldown():
    mode = PassiveMode()
    mode.set(10, 30, 2, 30, NOW)
    token = mode.begin(message(), NOW)
    mode.finish()
    mode.set(10, 30, 2, 120, NOW)
    assert not mode.valid(message(), token, NOW)
    assert not mode.begin(message(), NOW)


def test_rejects_commands_links_short_bots_webhooks_and_bot_addresses():
    mode = PassiveMode()
    mode.set(10, 30, 2, 30, NOW)
    for text in ('/help секретная команда', 'https://example.org', '!!!'):
        msg = message(); msg.content = text
        assert not mode.begin(msg, NOW)
    msg = message(); msg.author.bot = True
    assert not mode.begin(msg, NOW)
    msg = message(); msg.webhook_id = 99
    assert not mode.begin(msg, NOW)
    assert not mode.begin(message(), NOW, addressed=True)
    msg = message(); msg.guild = None
    assert not mode.begin(msg, NOW)


def test_single_request_global_cooldown_and_bounded_sessions():
    mode = PassiveMode()
    for uid in range(1, 6): mode.set(10, 30, uid, 30, NOW)
    import pytest
    with pytest.raises(ValueError): mode.set(10, 30, 6, 30, NOW)
    mode.begin(message(), NOW)
    assert not mode.begin(message(uid=3), NOW)
    mode.finish()
    assert not mode.begin(message(uid=3), NOW + timedelta(seconds=29))
    assert mode.begin(message(uid=3), NOW + timedelta(seconds=30))


def test_invalid_duration_and_expired_entries_are_removed():
    import pytest
    mode = PassiveMode()
    for minutes in (-1, 121):
        with pytest.raises(ValueError): mode.set(10, 30, 2, minutes, NOW)
    for uid in range(1, 6): mode.set(10, 30, uid, 1, NOW)
    mode.set(10, 30, 6, 1, NOW + timedelta(minutes=2))
    assert len(mode.sessions) == 1


def test_opening_leaves_first_reply_available_after_global_cooldown():
    mode = PassiveMode()
    mode.set(10, 30, 2, 30, NOW)
    token = mode.begin_opening(10, 30, 2, NOW)
    assert token and mode.valid(message(), token, NOW)
    assert not mode.begin(message(), NOW)
    assert not mode.begin_opening(10, 30, 2, NOW)
    mode.finish()
    assert mode.begin(message(), NOW + timedelta(seconds=30))


def test_repeated_enable_cannot_spam_opening_and_stop_cancels_it():
    mode = PassiveMode()
    mode.set(10, 30, 2, 30, NOW)
    token = mode.begin_opening(10, 30, 2, NOW)
    mode.set(10, 30, 2, 30, NOW)
    assert not mode.begin_opening(10, 30, 2, NOW)
    assert not mode.valid(message(), token, NOW)
    mode.set(10, 30, 2, 0, NOW)
    assert not mode.begin_opening(10, 30, 2, NOW)
