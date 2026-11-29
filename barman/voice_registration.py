"""Publish voice commands to the bot's scoped guild, not the global catalog."""
from __future__ import annotations

import asyncio
import logging

from .reaction_roles import commands_to_push

log = logging.getLogger(__name__)
_FIELDS = {'name', 'description', 'type', 'options', 'default_member_permissions',
           'name_localizations', 'description_localizations', 'nsfw'}


async def sync_voice_commands(bot, commands, env) -> bool:
    """Bind real guild handlers; remove only our own guild command when disabled."""
    try:
        # Standalone factories may run before the guild/channel cache is ready.
        await asyncio.wait_for(bot.wait_until_ready(), timeout=30)
        raw = env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', '')
        scope = bot.get_channel(int(raw)) if raw.isascii() and raw.isdecimal() else None
        guild = getattr(scope, 'guild', None)
        if guild is None:
            log.warning('barman: voice command scope unavailable')
            return False
        bot.tree.remove_command('голос')
        bot.tree.remove_command('голос', guild=guild)
        for command in commands:
            bot.tree.add_command(command, guild=guild, override=True)
        existing = await bot.http.get_guild_commands(bot.application_id, guild.id)
        ours = [c for c in existing if c.get('name') == 'голос' and c.get('type', 1) == 1]
        if not commands:
            for command in ours:
                await bot.http.delete_guild_command(bot.application_id, guild.id, command['id'])
            return True
        desired = [{k: v for k, v in c.to_dict(bot.tree).items() if k in _FIELDS} for c in commands]
        normalized = [{k: v for k, v in c.items() if k in _FIELDS} for c in ours]
        for payload in commands_to_push(desired, normalized):
            await bot.http.upsert_guild_command(bot.application_id, guild.id, payload)
        log.info('barman: voice guild commands synchronized')
        return True
    except Exception:
        log.warning('barman: voice guild command sync failed')
        return False
