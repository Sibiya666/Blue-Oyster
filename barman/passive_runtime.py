"""Discord command and listener for temporary banter. Disabled until an admin opts in."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging

from .passive import PassiveMode

log = logging.getLogger(__name__)


def install_passive(bot, env, home, discord, respond):
    from discord import app_commands

    # A repeated factory call must not leave duplicate listeners or requests alive.
    previous = getattr(bot, '_barman_passive', None)
    if previous:
        old_mode, old_listener = previous
        old_mode.sessions.clear()
        bot.remove_listener(old_listener, 'on_message')
    mode = PassiveMode()
    tasks = set()

    def in_scope(guild):
        scope_id = env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', '')
        scope = bot.get_channel(int(scope_id)) if scope_id.isdecimal() else None
        return bool(guild and scope and getattr(scope, 'guild', None) and scope.guild.id == guild.id)

    async def command(interaction, участник, минуты=30):
        quiet = discord.AllowedMentions.none()
        async def hidden(text):
            await interaction.response.send_message(text, ephemeral=True, allowed_mentions=quiet)
        if (not in_scope(interaction.guild)
                or not getattr(getattr(interaction.user, 'guild_permissions', None), 'administrator', False)):
            await hidden('Команда доступна только администратору своего сервера.')
            return
        if (участник.bot or getattr(getattr(участник, 'guild', None), 'id', None) != interaction.guild.id):
            await hidden('Выбери участника этого сервера, не бота.')
            return
        try:
            mode.set(interaction.guild.id, interaction.channel_id, участник.id, минуты, datetime.now(timezone.utc))
        except ValueError as error:
            await hidden(str(error))
            return
        await hidden('Режим для выбранного участника в этом канале выключен.' if минуты == 0 else
                     f'Режим включён в этом канале на {минуты} мин. Не чаще раза в 5 минут, без пингов. '
                     'Отключить: /пассив с тем же участником и минуты:0. Перезапуск выключает режим.')

    command.__annotations__['участник'] = discord.Member
    command.__annotations__['минуты'] = app_commands.Range[int, 0, 120]
    cmd = app_commands.Command(name='пассив', description='Бармен: временная пассивно-агрессивная вежливость', callback=command)
    cmd.default_permissions = discord.Permissions(administrator=True)
    cmd.guild_only = True
    bot.tree.add_command(cmd, override=True)

    async def on_message(message):
        if not in_scope(message.guild):
            return
        ref = getattr(getattr(message, 'reference', None), 'resolved', None)
        addressed = bot.user in message.mentions or getattr(ref, 'author', None) == bot.user
        # An unresolved reply could be a reply to the bot; never double-answer it.
        addressed = addressed or (getattr(message, 'reference', None) is not None and ref is None)
        token = mode.begin(message, datetime.now(timezone.utc), addressed=addressed)
        if token is None:
            return
        original = message.content
        def active():
            return (in_scope(message.guild) and message.content == original
                    and mode.valid(message, token, datetime.now(timezone.utc)))
        async def run():
            try:
                await respond(bot, env, home, discord, message, passive=token, still_active=active)
            except Exception:
                log.warning('barman: passive reply failed')
            finally:
                mode.finish()
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    bot.add_listener(on_message, 'on_message')
    bot._barman_passive = (mode, on_message)
    return cmd
