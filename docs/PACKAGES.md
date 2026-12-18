# Пакеты и артефакты OmkalityCraft

| Компонент | Где получить |
| --- | --- |
| API | Образ `ghcr.io/omkality/omkalitycraft-api:sha-<коммит>` в [GitHub Packages](https://github.com/omkality/omkalitycraft/packages). |
| Лаунчер игрока | Переносимые ZIP в [GitHub Releases](https://github.com/omkality/omkalitycraft/releases). Установленный лаунчер обновляется по подписанному каналу TUF. [Кандидаты](RELEASES.md#подготовка-черновика) хранятся в Actions семь дней. |
| Owner TUI | Бинарники Windows и Linux в задании Owner TUI. Для macOS команда `python -m scripts.release.check_macos` собирает локальный файл `tui/target/release/omk-tui`. [Установка и команды владельца](OWNER_TUI.md) · [Сборки GitHub Actions](https://github.com/omkality/omkalitycraft/actions/workflows/checks.yml). |
| Моды проекта | Исходники и инструкции сборки в [`mods/`](../mods/). [Проверка Forge](DEVELOPMENT.md) · [SDK и сборка Horizon](HORIZON_PREVIEW.md) · [Стенд Pumpkin](PUMPKIN_PREVIEW.md). |

Образ API собирается с проверенного коммита `master` после зелёного CI.
Тег содержит полный SHA. После публикации workflow сохраняет digest образа.
Выбор образа для рабочего сервера выполняется при выкладке.

[Сборка, подпись и публикация лаунчера и сборок](RELEASES.md) · [Развёртывание сервисов](../deploy/README.md)
