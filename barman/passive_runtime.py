"""Discord command and listener for temporary banter. Disabled until an admin opts in."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import logging
import random

from .passive import PassiveMode
from .rubi_discord import is_rubi_soul

log = logging.getLogger(__name__)


def install_passive(bot, env, home, discord, respond, *, interval=None, sleep=None):
    from discord import app_commands

    # A repeated factory call must not leave duplicate listeners or requests alive.
    previous = getattr(bot, '_barman_passive', None)
    if previous:
        old_mode, old_listener = previous
        old_mode.sessions.clear()
        bot.remove_listener(old_listener, 'on_message')
    for old_task in getattr(bot, '_barman_passive_tasks', ()):
        old_task.cancel()
    mode = PassiveMode()
    tasks = set()
    campaigns = {}
    reserved = {}
    rubi_openings = deque(maxlen=32)
    generation_lock = asyncio.Lock()
    pause = sleep or asyncio.sleep
    interval = interval or (lambda: random.uniform(30, 90))

    def schedule(token):
        token.next_at = datetime.now(timezone.utc) + timedelta(seconds=max(30, min(90, interval())))

    def in_scope(guild):
        scope_id = env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', '')
        scope = bot.get_channel(int(scope_id)) if scope_id.isdecimal() else None
        return bool(guild and scope and getattr(scope, 'guild', None) and scope.guild.id == guild.id)

    async def configure(interaction, участник, минуты):
        quiet = discord.AllowedMentions.none()
        async def hidden(text):
            await interaction.response.send_message(text, ephemeral=True, allowed_mentions=quiet)
        if (not in_scope(interaction.guild)
                or not getattr(getattr(interaction.user, 'guild_permissions', None), 'manage_roles', False)):
            await hidden('Нужно право «Управлять ролями» на своём сервере.')
            return
        if (участник.bot or getattr(getattr(участник, 'guild', None), 'id', None) != interaction.guild.id):
            await hidden('Выбери участника этого сервера, не бота.')
            return
        key = (interaction.guild.id, interaction.channel_id, участник.id)
        existing = mode.sessions.get(key)
        rubi = False
        if минуты:
            try:
                rubi = is_rubi_soul((home / "SOUL.md").read_text(encoding="utf-8"))
            except (OSError, UnicodeError):
                pass
        if минуты and (rubi or key in campaigns) and existing and datetime.now(timezone.utc) < existing.until:
            existing.until = datetime.now(timezone.utc) + timedelta(minutes=минуты)
            await hidden('Режим уже активен, продлён на 30 минут. '
                         + ('Дальше жду новых реплик участника.' if rubi
                            else 'Следующие колкости придут автоматически.'))
            return
        if минуты and mode.pending:
            await hidden('Уже готовлю колкость. Дождись ответа, затем запусти команду снова.')
            return
        try:
            mode.set(interaction.guild.id, interaction.channel_id, участник.id, минуты, datetime.now(timezone.utc))
        except ValueError as error:
            await hidden(str(error))
            return
        if not минуты:
            old_task = campaigns.pop(key, None)
            if old_task:
                old_task.cancel()
                if not generation_lock.locked():
                    mode.finish()
        token = (mode.begin_opening(interaction.guild.id, interaction.channel_id, участник.id,
                                    datetime.now(timezone.utc)) if минуты else None)
        text = ('Режим для выбранного участника в этом канале выключен.' if минуты == 0 else
                f'Режим включён на {минуты} минут. '
                + ('Готовлю новую колкость. ' if token else '')
                + ('Дальше жду новых реплик участника. ' if rubi
                   else 'Дальше — автоматически со случайными паузами 30–90 секунд, без пингов. ')
                + 'Отключить: /недушни.')
        try:
            await hidden(text)
        except BaseException:
            if token is not None:
                mode.finish()
            raise
        key = (interaction.guild.id, interaction.channel_id, участник.id)
        def active():
            return (token is not None and mode.sessions.get(key) is token
                    and datetime.now(timezone.utc) < token.until and in_scope(interaction.guild))
        if token is None:
            return
        if not active():
            mode.finish()
            return

        async def opening():
            from types import SimpleNamespace
            from .digest import sanitize
            first = True
            candidate = reservation = None
            history_scope = key[:2] if rubi else None
            async def wait_until_due():
                while active() and token.next_at is not None:
                    remaining = (token.next_at - datetime.now(timezone.utc)).total_seconds()
                    if remaining <= 0:
                        break
                    await pause(remaining)

            try:
                prefix = ''
                if not rubi:
                    name = discord.utils.escape_markdown(sanitize(getattr(участник, 'display_name', 'Гость'), 80))
                    prefix = f'{name}, '
                message = SimpleNamespace(guild=interaction.guild, channel=interaction.channel,
                                          author=участник, content='', webhook_id=None)
                while active():
                    delivered = False
                    candidate = reservation = None
                    async with generation_lock:
                        if not active():
                            break
                        mode.pending = True
                        try:
                            async def generate():
                                nonlocal candidate, reservation
                                for attempt in range(2):
                                    if rubi:
                                        history = tuple(text for channel, text in rubi_openings
                                                        if channel == history_scope)[-8:]
                                    else:
                                        history = tuple(mode.openings)
                                    history += tuple(text for (scope, _), text in reserved.items()
                                                     if scope == history_scope)
                                    text = await respond(bot, env, home, discord, message, passive=token,
                                                         still_active=active, opening_history=history,
                                                         draft_only=True)
                                    if not active():
                                        return
                                    if not isinstance(text, str) or not text.strip():
                                        if first and rubi:
                                            continue
                                        return
                                    body = sanitize(text, 300 - len(prefix))
                                    norm = ' '.join(body.casefold().split())
                                    if any(norm == ' '.join(old.casefold().split()) for old in history):
                                        continue
                                    candidate = body
                                    reservation = (history_scope, norm)
                                    reserved[reservation] = body
                                    return
                            await asyncio.wait_for(generate(), timeout=25 if first and rubi else 15)
                        except Exception:
                            log.warning('barman: periodic banter generation failed')
                        finally:
                            mode.finish()
                    if candidate is not None and active():
                        if not first:
                            await wait_until_due()
                        if not active():
                            break
                        try:
                            await asyncio.wait_for(interaction.channel.send(prefix + candidate,
                                                                           allowed_mentions=quiet), timeout=5)
                            if rubi:
                                rubi_openings.append((history_scope, candidate))
                            else:
                                mode.openings.append(candidate)
                            delivered = True
                        except Exception:
                            log.warning('barman: periodic banter delivery failed')
                    if not delivered and first and active():
                        try:
                            await interaction.followup.send('Не удалось подготовить колкость. '
                                                            + ('Дальше жду новых реплик участника.' if rubi
                                                               else 'Попробую снова автоматически.'),
                                                            ephemeral=True, allowed_mentions=quiet)
                        except Exception:
                            log.warning('barman: opening failure notification failed')
                    if reservation is not None:
                        reserved.pop(reservation, None)
                    if rubi:
                        break
                    schedule(token)
                    if not delivered:
                        await wait_until_due()
                    first = False
                    await pause(0)
            finally:
                if reservation is not None:
                    reserved.pop(reservation, None)
                if campaigns.get(key) is asyncio.current_task():
                    campaigns.pop(key, None)

        task = asyncio.create_task(opening())
        campaigns[key] = task
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def enable(interaction, участник):
        await configure(interaction, участник, 30)

    async def disable(interaction, участник):
        await configure(interaction, участник, 0)

    commands = []
    for name, callback, description in (
        ('душни', enable, 'Бармен: подкалывать участника в этом канале 30 минут'),
        ('недушни', disable, 'Бармен: прекратить подкалывать участника в этом канале'),
    ):
        callback.__annotations__['участник'] = discord.Member
        command = app_commands.Command(name=name, description=description, callback=callback)
        command.default_permissions = discord.Permissions(manage_roles=True)
        command.guild_only = True
        commands.append(command)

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
                async with generation_lock:
                    if active():
                        mode.pending = True
                        posted = await asyncio.wait_for(respond(bot, env, home, discord, message,
                                                                passive=token, still_active=active), timeout=15)
                        if posted and active():
                            schedule(token)
            except Exception:
                log.warning('barman: passive reply failed')
            finally:
                mode.finish()
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    bot.add_listener(on_message, 'on_message')
    bot._barman_passive = (mode, on_message)
    bot._barman_passive_tasks = tasks
    return commands


async def sync_passive_commands(bot, commands, env) -> bool:
    """Publish and bind only our server commands; leave voice and roles untouched."""
    from .reaction_roles import commands_to_push
    names = {'пассив', 'душни', 'недушни'}
    fields = {'name', 'description', 'type', 'options', 'default_member_permissions',
              'name_localizations', 'description_localizations', 'nsfw'}
    try:
        await asyncio.wait_for(bot.wait_until_ready(), timeout=30)
        raw = env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', '')
        scope = bot.get_channel(int(raw)) if raw.isascii() and raw.isdecimal() else None
        guild = getattr(scope, 'guild', None)
        if guild is None:
            log.warning('barman: passive command scope unavailable')
            return False
        for name in names:
            bot.tree.remove_command(name)
        for command in commands:
            bot.tree.add_command(command, guild=guild, override=True)
        existing = await bot.http.get_guild_commands(bot.application_id, guild.id)
        ours = [c for c in existing if c.get('name') in names and c.get('type', 1) == 1]
        desired = [{k: v for k, v in c.to_dict(bot.tree).items() if k in fields} for c in commands]
        wanted = {c['name'] for c in desired}
        for command in ours:
            if command['name'] not in wanted:
                bot.tree.remove_command(command['name'], guild=guild)
                await bot.http.delete_guild_command(bot.application_id, guild.id, command['id'])
        normalized = [{k: v for k, v in c.items() if k in fields} for c in ours if c['name'] in wanted]
        for payload in commands_to_push(desired, normalized):
            await bot.http.upsert_guild_command(bot.application_id, guild.id, payload)
        log.info('barman: passive guild commands synchronized')
        return True
    except Exception:
        log.warning('barman: passive guild command sync failed')
        return False
