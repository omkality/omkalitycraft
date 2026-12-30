# Пакеты и артефакты OmkalityCraft

| Компонент | Где получить |
| --- | --- |
| API | Образ `ghcr.io/omkality/omkalitycraft-api` в [GitHub Packages](https://github.com/omkality/omkalitycraft/packages). [Выбор тега](#образ-api). |
| Лаунчер игрока | Переносимые ZIP в [GitHub Releases](https://github.com/omkality/omkalitycraft/releases). Установленный лаунчер обновляется по подписанному каналу TUF. [Кандидаты](RELEASES.md#подготовка-черновика) хранятся в Actions семь дней. |
| Owner TUI | Бинарники Windows и Linux в задании Owner TUI. Для macOS команда `python -m scripts.release.check_macos` собирает локальный файл `tui/target/release/omk-tui`. [Установка и команды владельца](OWNER_TUI.md) · [Сборки GitHub Actions](https://github.com/omkality/omkalitycraft/actions/workflows/checks.yml). |
| Моды проекта | Исходники и инструкции сборки в [`mods/`](../mods/). [Проверка Forge](DEVELOPMENT.md) · [SDK и сборка Horizon](HORIZON_PREVIEW.md) · [Стенд Pumpkin](PUMPKIN_PREVIEW.md). |

## Образ API

После успешного CI для push в `master` [Publish API image](../.github/workflows/publish-api-image.yml)
ищет в GHCR образ из истории `master` с теми же входными данными. В хеш входят
пути, режимы и содержимое файлов, разрешённых [фильтром Docker](../deploy/api/Dockerfile.dockerignore),
сам фильтр, [Dockerfile](../deploy/api/Dockerfile) с закреплёнными базовыми
образами, платформа `linux/amd64` и параметры сборки.

Перед повторным использованием образа workflow проверяет digest и метки
репозитория и коммита. При совпадении сохраняется исходный тег. Если подходящего
образа нет, workflow собирает и публикует новый с тегом `sha-<полный SHA>`.
Ошибка чтения GHCR останавливает проверку.

Принудительная пересборка с `force_rebuild=true` идёт без кэша и получает
отдельный тег `sha-<полный SHA>-rebuild-<run_id>-<attempt>`. Предыдущие теги
сохраняются. Для этого коммита обычные проверки сначала рассматривают
принудительно пересобранный образ.

В сводке задания указаны SHA коммита, из которого собрали образ, хеш входных
данных и digest. При выкладке используйте эти сведения. Выбор образа для
рабочего сервера остаётся за оператором.

[Сборка, подпись и публикация лаунчера и сборок](RELEASES.md) · [Развёртывание сервисов](../deploy/README.md)
