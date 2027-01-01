<h1 align="center">
  <img src="launcher/assets/branding/eden.png" width="104" alt="">
  <br>
  OmkalityCraft
</h1>

<p align="center">
  <a href="https://github.com/omkality/omkalitycraft/actions/workflows/checks.yml?query=branch%3Adev+event%3Apush">
    <img src="https://github.com/omkality/omkalitycraft/actions/workflows/checks.yml/badge.svg?branch=dev&amp;event=push" alt="Проверки dev">
  </a>
</p>

## Наши серверы

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/readme/dj2.png" alt="Divine Journey 2 RU, 2.23.4 · Minecraft 1.12.2">
      <p>Кооперативная сборка с квестами и цепочками производств.</p>
      <p><a href="docs/DJ2_WORLDS.md">Лимиты монстров, порталы и растения в мирах DJ2</a></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/readme/cte2.png" alt="Craft to Exile 2 RU, 2.1.4 · Minecraft 1.20.1">
      <p>Ролевая сборка с классами, навыками и подземельями.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/readme/horizon.png" alt="Horizon, Minecraft 26.3 · Нативный клиент">
      <p>Ванильный Minecraft для слабых ПК. Клиент и сервер написаны на Rust.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/readme/pumpkin.png" alt="Pumpkin, 0.2.2 · Minecraft Java 26.3">
      <p>Minecraft Java на быстром сервере Pumpkin, написанном на Rust.</p>
    </td>
  </tr>
</table>

## Как начать играть

Перед установкой прочтите [политику конфиденциальности](launcher/assets/PRIVACY.md).
В выпуске 0.3.25 при вылете игры лаунчер автоматически отправляет краткий отчёт.
В 0.3.26 с переключателем «Конфиденциальность» отправка по умолчанию выключена.

1. Скачайте лаунчер. [Windows x64](https://github.com/omkality/omkalitycraft/releases/latest/download/OmkalityCraft-windows-x64.zip) · [Linux x64](https://github.com/omkality/omkalitycraft/releases/latest/download/OmkalityCraft-linux-x64.zip) · [macOS Apple Silicon](https://github.com/omkality/omkalitycraft/releases/latest/download/OmkalityCraft-macos-arm64.zip)
2. Распакуйте архив целиком в папку, доступную для записи, и запустите
   `OmkalityCraft.exe` на Windows, `OmkalityCraft` на Linux или
   `OmkalityCraft.app` на macOS. Для Divine Journey 2 на Apple Silicon нужна
   [Rosetta 2](https://support.apple.com/ru-ru/102527).
   Если система не смогла подтвердить издателя, см. [проверку при первом открытии](docs/RELEASES.md#проверка-издателя-при-первом-открытии).
3. Зарегистрируйтесь с приглашением или войдите в свой аккаунт. На карточке сборки
   нажмите **«Скачать сборку»**, затем **«Играть»**. Лаунчер установит игру
   и среду запуска в распакованную папку.
4. В Minecraft откройте **«Сетевая игра»** и выберите сервер своей сборки.
   Команда `/guide` в игровом чате показывает команды сервера, а `/rghelp`
   объясняет, как занять территорию. Чтобы
   посмотреть иллюстрации и подробности, снова откройте лаунчер и выберите
   **«Памятка игрока» → «Приваты»** в разделе своей сборки. Там же есть
   инструкция по общим квестам для DJ2 и CTE2.

Лаунчер проверяет обновления при старте. Открывайте его прежним ярлыком.
Начиная с 0.3.25 обновляется и само приложение в распакованной папке.
Первую загрузку показывает старая версия, следующие показывает новая.
Настройки, сессия и установленные игровые файлы сохраняются.

- [Системные требования всех сборок](docs/CLIENT_REQUIREMENTS.md)
- [Команды и правила серверов](docs/commands/README.md)
  - [Divine Journey 2 RU](docs/commands/dj2/README.md)
  - [Craft to Exile 2 RU](docs/commands/cte2/README.md)
  - [Horizon](docs/commands/horizon.md)
  - [Pumpkin](docs/commands/pumpkin.md)
- [Журналы и файлы диагностики](docs/LOGGING.md)

## Code signing policy

Для подписи Windows-лаунчера готовим подключение [SignPath Foundation](https://signpath.org/).
В выпуске 0.3.26 подписи SignPath ещё нет.
[Порядок подписи и проверки](docs/CODE_SIGNING.md) ·
[Лицензия кода лаунчера GPL-3.0-only](LICENSE.md) ·
[Конфиденциальность и удаление](launcher/assets/PRIVACY.md).

## Для владельца и разработчиков

- [Документация и схемы LikeC4](https://omkality.github.io/omkalitycraft/)
- [Терминал владельца, приглашения, модерация и вайп](docs/OWNER_TUI.md)
- [Развёртывание и обслуживание](deploy/README.md)
- [Сборка, публикация и автообновление](docs/RELEASES.md)
- [Пакеты и артефакты проекта](docs/PACKAGES.md)
- [Структура проекта и локальные проверки](docs/DEVELOPMENT.md)
- [История изменений](CHANGELOG.md)
