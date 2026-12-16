# Лицензия лаунчера OmkalityCraft

Copyright © 2026 omkality (https://github.com/omkality).

Собственный код лаунчера, указанный ниже, распространяется по
[GNU General Public License, только версия 3](https://github.com/omkality/omkalitycraft/blob/master/scripts/release/release_licenses/GPL-3.0.txt)
(`GPL-3.0-only`). Вы можете использовать, изменять и распространять
его на условиях этой лицензии. Программа предоставляется без гарантий,
включая гарантии пригодности для продажи или для определённой цели.

## Область действия

- Файлы Python в `launcher/` и собственная таблица стилей `launcher/assets/theme.qss`.
- Общие модули, которые сборщик включает в лаунчер
  - `omk/__init__.py`
  - `omk/accounts/__init__.py`
  - `omk/accounts/drasl.py`
  - `omk/game/__init__.py`
  - `omk/game/minecraft_status.py`
  - `omk/observability/__init__.py`
  - `omk/observability/diagnostics.py`
  - `omk/observability/incident_delivery.py`
  - `omk/observability/incidents.py`
  - `omk/shared/__init__.py`
  - `omk/shared/content_policy.py`
  - `omk/shared/fs.py`
  - `omk/shared/nbt.py`
  - `omk/shared/profiles.py`
- Собственные скрипты сборки и подготовки архива
  - `scripts/__init__.py`
  - `scripts/build_launcher.py`
  - `scripts/release_materials.py`
  - `scripts/release/__init__.py`
  - `scripts/release/build_launcher.py`
  - `scripts/release/macos_bootstrap.m`
  - `scripts/release/release_materials.py`

Остальные части репозитория, включая код серверов, API, TUI и моды,
не получают лицензию GPL по этому документу. Права на чужие материалы,
библиотеки, шрифты, игровые изображения, скины и логотипы остаются у их
правообладателей. Их собственные условия сохраняются. Этот документ
не даёт прав на товарные знаки или на выдачу стороннего выпуска за официальный.

Текст лицензии прилагается к архиву лаунчера в файле `licenses/omkalitycraft/GPL-3.0.txt`.

## Как получить исходники

На [странице выпуска](https://github.com/omkality/omkalitycraft/releases)
выберите нужную версию и ссылку Source code. Ей соответствует тег
`launcher-v<версия>`. В репозитории есть [порядок сборки](https://github.com/omkality/omkalitycraft/blob/master/docs/RELEASES.md),
версии зависимостей в `uv.lock` и их декларации в `pyproject.toml`.
Материалы сторонних компонентов перечислены в `components.json` внутри ZIP.
При распространении изменённой версии передавайте получателям текст лицензии,
сведения об изменениях и соответствующие исходники в порядке, предусмотренном GPLv3.
