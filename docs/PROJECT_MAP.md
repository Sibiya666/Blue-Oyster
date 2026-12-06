# Карта проекта: Бармен

Пилот и команда его проверки сверены по рабочему дереву 2026-11-27; остальные разделы — 2026-11-09. Discord-бот на Hermes, профиль `barmen`. Карта помогает выбрать область чтения; политика доступа, отправки сообщений и выкатки — в AGENTS.md.

Градации и переключение режима: [напор Йенифер](PASSIVE_LEVELS.md). [Музыкальный корпус и подбор подачи](PASSIVE_MUSIC.md).

## Точки входа и связи

`barman/__init__.py` регистрирует плагин, Discord-обработчики и команды. Чистая логика отделена от SDK и сети; тесты запускаются без Discord и реальных запросов.

| Задача | Куда смотреть сначала | Проверки |
|---|---|---|
| Роли по реакциям | `barman/reaction_roles.py`, регистрация в `barman/__init__.py` | `tests/test_reaction_roles.py` |
| Доступ, ответы и поиск | `barman/chat.py`, `barman/dialogue.py` | `tests/test_chat_policy.py`, `tests/test_dialogue.py`, `tests/test_search_quality.py` |
| Автоматические изолированные навыки (сверено 2026-12-01) | `barman/skills.py` ограничивает namespace, native операции и выбор; `barman/chat.py` и `barman/routed_chat.py` передают скрытое предложение и сохраняют его после доставки | `tests/test_skills.py`, `tests/test_search_quality.py`, `tests/test_routed_chat.py`, `tests/test_common_context.py`; native/model smoke — `deploy/check_isolated_skills.py` |
| Подхват обращений в общих каналах (сверено 2026-12-01) | `barman/common_context.py` собирает ограниченный SDK-эпизод, проверяет управляемую роль бота и оценивает адресата; `barman/chat.py` обрабатывает обычный канал, `barman/routed_chat.py` сохраняет выделенную комнату; listener подключается в `barman/__init__.py` | `tests/test_common_context.py`, `tests/test_chat_policy.py`, `tests/test_routed_chat.py`, `tests/test_search_quality.py` |
| Выделенная комната ответа, изолированный поиск и продолжение без тега на 180 секунд (сверено 2026-12-01) | `barman/routed_chat.py`, поисковый pipeline и хук в `barman/chat.py`, память `barman/dialogue.py`, регистрация в `barman/__init__.py` | `tests/test_routed_chat.py`, `tests/test_search_quality.py` |
| Голосовой собеседник (сверено 2026-11-29, по умолчанию выключен) | `barman/voice.py`, `barman/voice_api.py`, `barman/voice_runtime.py`, `docs/VOICE.md`, `deploy/Dockerfile.voice` | `tests/test_voice.py`, `tests/test_voice_api.py`, `tests/test_voice_runtime.py` |
| Серверная регистрация голоса (сверено 2026-11-29) | `barman/voice_registration.py`, `docs/VOICE_COMMANDS.md`, регистрация в `barman/__init__.py` | `tests/test_voice_registration.py` |
| Личность и голосовой доступ (сверено 2026-11-29) | `barman/identity.py`, `barman/voice_runtime.py`, `barman/voice_api.py`, `docs/VOICE_POLICY.md` | `tests/test_identity.py`, `tests/test_voice_policy.py`, `tests/test_voice_addressing.py` |
| Эксперимент общего голосового компаньона (только test, сверено 2026-11-29) | `barman/voice_companion.py`, переключение в `barman/voice_runtime.py`, `docs/VOICE_COMPANION.md` | `tests/test_voice_companion.py` |
| Ежедневная выжимка | `barman/digest.py` | `tests/test_digest.py` |
| Режим «душни»: баттловый ритм только в режиме, таймер 3–7 минут по свежим репликам адресата (сверено 2026-12-02) | `barman/passive.py`, `barman/passive_runtime.py`, навык и правки владельца в `barman/yennifer_skill.py`, подбор примера в `barman/battle_examples.py` из `barman/battle_examples.jsonl`, общий генератор в `barman/__init__.py` | `tests/test_passive.py`, `tests/test_passive_runtime.py`, `tests/test_passive_registration.py`, `tests/test_comment_runtime.py` |
| Редкие реплики | `barman/comments.py` | `tests/test_comments.py`, `tests/test_comment_runtime.py` |
| Ограниченный эпизод разговора | `barman/conversation.py` | `tests/test_conversation.py` |
| Пилот ссылок и исследование | `barman/link_pilot.py`, `barman/link_research.py`, `deploy/check_link_pilot.py` | `tests/test_link_pilot.py`, `tests/test_link_research.py`, `tests/test_link_images.py` |
| Скриншоты и OCR | `barman/screenshots.py`, `deploy/Dockerfile.ocr` | `tests/test_screenshots.py`, `tests/test_screenshots_rapid.py` |
| Личность и эмодзи (Йенифер добавлена, сверено 2026-12-01) | `persona/`, новая вариация `persona/SOUL.yennefer.md`, `deploy/render_soul.py` | `tests/test_render_soul.py` |
| Руби в текстовых ответах (сверено 2026-12-06) | `persona/SOUL.rubi.md` выбирается через `BARMAN_SOUL=rubi`. `barman/rubi_discord.py` проверяет ответы перед отправкой. `deploy/update.sh` сохраняет прежнюю личность голоса в `VOICE_SOUL.md` | `tests/test_rubi_discord.py`, `tests/test_routed_chat.py`, `tests/test_search_quality.py`, `tests/test_update_sh.py` |
| Выкатка и совместимость Hermes | `deploy/update.sh`, `deploy/check_chat_runtime.py`, `deploy/stale_sessions.py` | `tests/test_update_sh.py`, `tests/test_chat_runtime.py`, `tests/test_stale_sessions.py` |

Политика чата проверяется до вызовов моделей и доставки. `dialogue.py` хранит ограниченный контекст; исследовательский pipeline и публичный fetch имеют собственные ограничения. Не переносить их возможности в обычный чат без отдельной задачи и проверок.

## Команды проверки

Из корня: `reslop t -- .venv/bin/pytest -q`. Для локальной правки передавать соответствующий тестовый файл; перед коммитом нужен весь pytest. Если Reslop недоступен — `.venv/bin/pytest -q`, явно сообщив о fallback. Для изменений только этой карты достаточно проверить пути и ссылку из AGENTS.md.

CI: `.github/workflows/tests.yml`; выкатка: `.github/workflows/deploy-test.yml` и `.github/workflows/deploy.yml`. Порядок test → main и ограничения продакшена сохраняются; наличие команды в карте не разрешает выкатку.

Изолированный сетевой прогон четырёх обезличенных примеров: `python deploy/check_link_pilot.py --profile-home /opt/data --output /tmp/pilot-receipt.json` в контейнере тестового Бармена из отдельной папки кандидата. Команда использует реальный OpenRouter/поиск и синтетические SDK-сообщения, не подключает Discord-клиент, блокирует отправку и не изменяет рабочие профили или срок пилота. `--runtime-env-stdin` допускает временный ключ провайдера через JSON в stdin без записи в профиль; ключ нельзя передавать аргументом команды или выводить в отчёт.

Синтетическая проверка навыков: `python deploy/check_isolated_skills.py --model --profile-home /opt/data` из отдельной папки с проверяемым плагином. Проверяет native create/view/edit, новый процесс, чужие области, пути, запрет препроцессинга, native guard и автоматическое создание/применение/обновление моделью. Использует временный профиль, синтетические SDK-сообщения и перехватывает все отправки; рабочие навыки и Discord не изменяет.

## Документы и границы чтения

- Описание запуска — `README.md`; планы и спецификации — `docs/superpowers/`. Открывать только документ по задаче.
- `persona/` содержит исходные тексты личностей, а не генерируемые ассеты.
- Обычно не читать `.venv/`, `.git/`, `__pycache__/`, `blue_oyster.egg-info/`, `.log/`, бинарные OCR-модели и временные результаты.
- Секреты и живые данные не являются материалом для карты; ключи, пользовательские ID и серверные .env не читать для обычной разработки.
- Компаньон находится в отдельном репозитории; контейнер Бармена не менять в рамках задач компаньона.

При изменении маршрутизации, точки входа или команды проверки обновлять соответствующий раздел карты и дату.
