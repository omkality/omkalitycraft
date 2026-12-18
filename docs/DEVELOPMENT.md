# Разработка OmkalityCraft

Изменения обсуждаются в [GitHub Issues](https://github.com/omkality/omkalitycraft/issues)
и попадают в `dev` через пул-реквесты. В `master` входят проверенные изменения.
Правила репозитория описаны в [AGENTS.md](../AGENTS.md).

## Структура репозитория

| Папка | Назначение |
| --- | --- |
| `launcher/` | Переносимое приложение Python/Qt, установка и обновление |
| `api/` | Litestar API для игровых файлов, статуса и диагностики |
| `omk/` | CLI и сервисы владельца. `accounts` — Drasl, `owner` — управление, `worlds` и `backups` — сохранения, `deployment` — инфраструктура, `distribution` — релизы, `observability` — метрики, `labs` — тестовые стенды |
| `tui/` | Терминал владельца на Rust/Ratatui поверх Python CLI |
| `mods/` | Исходники Forge Core, DJ2Fix и клиентских компонентов |
| `profiles/` | Профили серверов и настройки сборки |
| `deploy/` | Compose и примеры настроек окружения |
| `docs/architecture/` и `docs/src/content/docs/` | Модель LikeC4 и статьи статической документации |
| `tests/` | `unit`, `ui`, `integration` и общие фикстуры в `fixtures` |

Точки входа — `uv run omk` и `uv run python -m api`. Публичные репозитории
содержат исходники, профили и шаблоны. Рабочие конфиги, ключи, игровые миры и
артефакты сборок хранятся вне Git.

## Архитектурная документация

`npm --prefix docs ci --ignore-scripts` устанавливает зависимости из lock-файла.
`npm --prefix docs run dev` открывает сайт на loopback. Перед отправкой изменений
выполните `npm --prefix docs run build`. Эта команда проверяет модель LikeC4,
локальные ссылки и якоря. GitHub Actions публикует проверенную сборку после
push в `dev`. [GitHub Pages](https://omkality.github.io/omkalitycraft/)

## Карточки серверов в README

После изменения профиля сборки или логотипа выполните из корня репозитория
`uv run --no-sync python -m scripts.render_readme_cards`. Команда обновит PNG и
альтернативный текст карточек, используя профили лаунчера. CI проверяет, что
карточки соответствуют исходным данным.

## Команды игроков и артефакты

[Справочник команд](commands/README.md) перечисляет все игровые профили.
Справочники Horizon и Pumpkin генерируются из данных памятки лаунчера
командой `uv run --no-sync python -m scripts.render_player_commands`.
В CI проверяется их актуальность.

[Где публикуются лаунчер, TUI, моды и API](PACKAGES.md).

## Проверки GitHub Actions

На push в `dev` и в PR в `dev` задание `Select verification suites`
сравнивает все коммиты push или ветку PR от общего предка. Переименование
учитывается по обоим путям. Linux всегда проверяет Python, генераторы и тесты.
Код дополнительно проходит Windows unit. Сайт и LikeC4 проверяются отдельно
в `Architecture documentation`. Только push в `dev` и явный запуск документации
на `dev` обновляют Pages.

При синхронизации dev без изменения файлов сравниваются идентификаторы
деревьев Git. Только если последний push предыдущего SHA в dev успешно
прошёл этот же workflow, достаточно Linux Python, сайта и итоговой проверки.
При отменённом или незавершённом запуске, недоступном API или пустом
изменении в PR выполняется полная матрица.

| Изменение | Дополнительные задания |
| --- | --- |
| Документация | Без сборки приложений |
| API | Compose, запуск и остановка API, Drasl |
| Интерфейс | Qt на Windows и Linux, три прогона с GC, вход через Drasl |
| Установка, загрузчик, сборщик, обновление | Включая portable и переход с прежней версии |
| Forge, TUI | Gradle на Linux для Forge, Rust на Windows и Linux для TUI |
| Общие модули, workflow, корневой lock, неизвестный путь или неполная история | Полная матрица |

Для PR в `master`, push в `master`, ручного запуска и подготовки выпуска
работает полная матрица. После успешного push в `master` отдельный workflow
собирает образ API. Сервисы автоматически не перезапускаются.
В правилах веток выбирайте `Required checks` и `Validate LikeC4 and build the site`
для PR. Условные задания по отдельности выбирать не нужно. Итоговый статус
сверяет каждый результат с планом, включая отмену и неожиданный пропуск.

Обычный CI использует Windows и Linux. На Apple Silicon локальная команда
проверяет Owner TUI, Python, интерфейс Qt, запуск приложения и передачу
управления при обновлении.

В задаче Portable startup на Windows и Linux и при локальной проверке
на Mac без параметров выпуска тест `scripts.release.smoke_upgrade` открывает
две версии через один путь в чистой папке. Тест сверяет исходное приложение
с обновлением, проверяет сохранность профиля и единственную загрузку ZIP.

Для Desktop UI, Drasl и Portable startup на Ubuntu 24.04 команда
`bash scripts/ci/install_qt_ubuntu.sh` устанавливает `libegl1` и `libopengl0`.
Оба вызова APT читают только `/etc/apt/sources.list.d/ubuntu.sources`
с проверкой подписей. Отсутствие файла или ошибка обновления индексов
останавливает задачу. При смене образа раннера проверьте путь к источникам.

Windows x64, Linux x64 и macOS Apple Silicon получают одну стабильную
версию лаунчера из одного коммита. До приёмки всех трёх архивов выпуск
остаётся черновиком. Владелец переключает автообновление один раз,
когда итоговый снимок TUF включает все три проверенные цели.

Перед выпуском лаунчера выполните локальную проверку на физическом Mac
по [инструкции для готового ZIP](https://github.com/omkality/omkalitycraft/blob/dev/docs/RELEASES.md#приёмка-готового-комплекта).
Для отдельной проверки исходников с тестовыми адресами выполните команду ниже.

```console
uv run --locked --all-groups python -m scripts.release.check_macos
```

## Локальная проверка

Из корня репозитория с Python 3.14.2 и `uv`:

```console
uv sync --locked --all-groups
uv run omk doctor
uv run omk server list
uv run --no-sync ruff check
uv run --no-sync pytest tests/unit -q -n 4 --dist=loadfile
uv run --no-sync pytest tests/ui -q -n 0
```

Qt и игровые сценарии выполняйте последовательно. Для Drasl и игровых
проверок нужны изолированные тестовые контейнеры. `uv run omk lab --help`
показывает доступные стенды. Проверка запуска пакета и входа в Minecraft
проводится отдельно от проверки лаунчера и API.

| Задача | Документация |
| --- | --- |
| Локальный API и Compose | [API Runtime](API_RUNTIME.md), [развёртывание](../deploy/README.md) |
| Сборка лаунчера и публикация пакета | [Релизы](RELEASES.md) |
| Операции владельца | [TUI](OWNER_TUI.md), [CLI](ADMIN.md) |
| Forge и игровая приёмка | [Моды](../mods/README.md), [матрица проверок](GAME_TEST_MATRIX.md) |
| Локальная сборка Minecraft на Rust | [Тест Pumpkin](PUMPKIN_PREVIEW.md) |
| Нативный клиент и сервер Minecraft | [Тест Horizon](HORIZON_PREVIEW.md) |
| История изменений | [CHANGELOG](../CHANGELOG.md), [журнал разработки до 0.3.3](https://github.com/omkality/omkalitycraft/blob/820fc8dac3e452755cd2c97d2b23ad73fb4e7f88/docs/DEVELOPMENT.md) |
