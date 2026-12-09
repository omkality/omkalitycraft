# OmkalityCraft

[![Проверки dev](https://github.com/omkality/omkalitycraft/actions/workflows/checks.yml/badge.svg?branch=dev&event=push)](https://github.com/omkality/omkalitycraft/actions/workflows/checks.yml?query=branch%3Adev+event%3Apush)

В одном лаунчере доступны Divine Journey 2 RU 2.23.4 и Craft to Exile 2 RU 2.1.4.
В версии для Windows x64 также доступен Pumpkin, Minecraft Java 26.3 на сервере
с движком на Rust. Для регистрации нужно приглашение.

## Как начать играть

1. Скачайте лаунчер. [Windows x64](https://github.com/omkality/omkalitycraft/releases/latest/download/OmkalityCraft-windows-x64.zip) · [Linux x64](https://github.com/omkality/omkalitycraft/releases/latest/download/OmkalityCraft-linux-x64.zip) · [macOS Apple Silicon](https://github.com/omkality/omkalitycraft/releases/latest/download/OmkalityCraft-macos-arm64.zip)
2. Распакуйте архив целиком в папку, доступную для записи, и запустите
   `OmkalityCraft.exe` на Windows, `OmkalityCraft` на Linux или
   `OmkalityCraft.app` на macOS. Для Divine Journey 2 на Apple Silicon нужна
   [Rosetta 2](https://support.apple.com/ru-ru/102527).
3. Зарегистрируйтесь с приглашением или войдите в свой аккаунт. На карточке сборки
   нажмите **«Скачать сборку»**, затем **«Играть»**. Лаунчер сам установит игру и Java.
4. В Minecraft откройте **«Сетевая игра»** и выберите сервер своей сборки.
   Команда `/guide` в игровом чате объясняет, как занять территорию. Чтобы
   посмотреть иллюстрации и подробности, снова откройте лаунчер и выберите
   **«Памятка игрока» → «Приваты»** в разделе своей сборки. Там же есть
   инструкция по общим квестам для DJ2 и CTE2.

Лаунчер проверяет обновления при старте. Настройки, сессия и установленные
игровые файлы сохраняются при обновлении.

- [Системные требования всех сборок](docs/CLIENT_REQUIREMENTS.md)
- [Команды и правила DJ2](docs/commands/dj2/README.md)
- [Журналы и файлы диагностики](docs/LOGGING.md)

## Для владельца и разработчиков

- [Документация и схемы LikeC4](https://omkality.github.io/omkalitycraft/)
- [Терминал владельца, приглашения, модерация и вайп](docs/OWNER_TUI.md)
- [Развёртывание и обслуживание](deploy/README.md)
- [Сборка, публикация и автообновление](docs/RELEASES.md)
- [Структура проекта и локальные проверки](docs/DEVELOPMENT.md)
- [История изменений](CHANGELOG.md)
