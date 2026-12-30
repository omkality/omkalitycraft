# Настройки запуска API

Часть [#30](https://github.com/omkality/omkalitycraft/issues/30), отдельная задача
[#48](https://github.com/omkality/omkalitycraft/issues/48). Это конфигурация CDN API,
не завершённая конфигурация production auth/Minecraft/VPS.

## Единый запуск

```powershell
uv run python -m api
```

Запуск читает Settings, валидирует значения и заменяет процесс на Granian без shell.
И Dockerfile использует этот же entrypoint. Порт и число воркеров теперь действительно
действуют; раньше Dockerfile передавал фиксированные 8000/1 независимо от Settings.
Ошибка настройки завершает процесс с кодом 2, без входных значений и traceback.

Порядок: окружение процесса → `.env` из текущей рабочей папки → defaults.
Прямой вызов `granian --port ...` по-прежнему управляется аргументами самого Granian;
для согласованного запуска из наших env используйте `python -m api`.

| Переменная | Default | Допустимо / смысл |
| --- | --- | --- |
| `API_HOST` | `127.0.0.1` | Числовой IPv4/IPv6, например `::1`, без URL/скобок |
| `API_PORT` | `8000` | 1…65535 |
| `WORKERS_NUM` | `1` | 1…32 |
| `API_REQUESTS_PER_SECOND` | `128` | 1…10000; bucket штатного middleware в каждом worker |
| `CLIENT_REPORTS_PRUNE_INTERVAL_SECONDS` | `3600` | 60…86400; очистка только при включённом inbox |
| `CONTENT_ROOT` | `data/content` | Для native — папка CDN относительно cwd или абсолютный путь |
| `OMK_API_CPUS` | `1.0` | 0.1…64 CPU, фактически ограничивает Docker |
| `OMK_API_MEMORY_MIB` | `1024` | 128…65536 МиБ, фактически ограничивает Docker |
| `OMK_API_LOG_MIB` | `10` | 1…1024 МиБ на файл Docker local logs |
| `OMK_API_LOG_FILES` | `3` | 1…30 файлов Docker local logs |

CPU/RAM/ротация валидируются Settings, но native-процессу они не создают системные
квоты. Их применяет Docker. Несколько workers имеют отдельные память, кеш онлайна
и rate-limit buckets: это не единая распределённая квота на весь сервис.
Необходимость нескольких workers выбирается по нагрузке; default остаётся 1.
Интервал очистки inbox не меняет сроки/квоты самих отчётов и не включает их приём.

В [.env.example](../.env.example) заданы значения для запуска API локально.
Пустая карта целей явно отключает опрос Minecraft. Для настройки опроса
используйте [пример DJ2](../deploy/api/server-status.example.env). Закрытый
приём отчётов настраивается отдельно по [LOGGING.md](LOGGING.md).

## Compose API

### Локальная сборка

Для разработки достаточно [compose.yaml](../deploy/api/compose.yaml).
На VPS используйте [два файла Compose](#обновление-api-на-vps).
Из корня репозитория проверьте модель на примере:

```powershell
docker compose --env-file deploy/api/example.env -f deploy/api/compose.yaml config --quiet
```

Для закрытого запуска используйте свой env-файл с абсолютным существующим
`OMK_API_CONTENT_SOURCE`. Для запуска из другого cwd указывайте абсолютные
пути сразу к `--env-file` и `-f`. Имя Compose-проекта по умолчанию
`omkalitycraft-api`. Перед переходом остановите прежний экземпляр API его
штатной командой. Если входные данные изменились или подходящего проверенного
образа ещё нет, соберите локальный образ и запустите API.

```powershell
docker compose --env-file <api.env> -f deploy/api/compose.yaml up -d --build
```

Для запуска уже проверенного локального образа с теми же входными данными
замените `--build` на `--no-build`. [Публикация образа в GHCR](PACKAGES.md#образ-api)
не обновляет работающий сервис автоматически.

- Публикация на `127.0.0.1`. Внутри контейнера `API_HOST=0.0.0.0` и
  `CONTENT_ROOT=/data/content`. Bind доступен на чтение. Compose отклоняет
  пустой или отсутствующий источник и не создаёт каталоги автоматически.
- Относительный bind source считается от `deploy/api/`. Значение
  `./data/content` из старого Compose замените абсолютным путём или
  `../../data/content`. Исходный каталог и его содержимое переносить не требуется.
- CPU, RAM и ротация Docker задаются env-файлом API. Настройка
  `net.ipv4.tcp_migrate_req=1` применяется к network namespace контейнера.
  Для нескольких Linux workers требуется ядро ≥5.14.
- Перед сборкой Docker применяет `deploy/api/Dockerfile.dockerignore`. В образ
  входят исходники API, используемые общие модули и зависимости shared/api
  из lock. Пример env и рабочие каталоги владельца находятся вне контекста.
- Процесс API работает с UID и GID 10001, без Linux capabilities. Корень
  контейнера доступен на чтение, временные файлы пишутся в отдельный `tmpfs`.
  Выдайте UID 10001 права обхода и чтения каталога CDN до запуска.

### Обновление API на VPS

Подключите [compose.ghcr.yaml](../deploy/api/compose.ghcr.yaml) вторым файлом
после `compose.yaml`. Он удаляет `build` через `!reset null` и задаёт
образ для `linux/amd64` по digest. Публикация в GHCR и обновление VPS
выполняются отдельно.

1. Возьмите сводку [Publish API image](PACKAGES.md#образ-api) для текущего
   проверенного `master`. Хеш входных данных сборки для коммитов `Tested master`
   и `Image source` должен совпадать с `Inputs`. Для локальной сверки используйте
   `fingerprint` из [scripts/ci/api_image.py](../scripts/ci/api_image.py).
   Сверьте `x-api-revision` с `Image source` и `image` с `Image` из сводки.
   В чистом checkout проверенной версии с полной историей выполните
   `uv run python scripts/smoke_api_container.py --ghcr` до изменения рабочего стека.
   При смене образа обновляйте оба поля вместе. Если уже работает нужный
   образ, пересоздавать API не нужно.
2. Сохраните приватную копию текущих файлов Compose и настроек, прежний образ
   и способ его запуска. Оставьте прежними имя проекта, пути, тома, порт и
   параметры окружения. Сверьте ответ `/health` и SHA-256 контрольного файла
   из опубликованной сборки до переключения.
3. В `API_ENV` укажите абсолютный путь к приватному env-файлу, в `API_PROJECT`
   имя действующего проекта. Из корня репозитория проверьте конфигурацию
   и загрузите только образ API.

```sh
compose_api() {
  docker compose --env-file "$API_ENV" -p "$API_PROJECT" \
    -f deploy/api/compose.yaml -f deploy/api/compose.ghcr.yaml "$@"
}
compose_api config --quiet && compose_api pull api
```

Если рабочая конфигурация использует дополнительные файлы Compose, сохраните
их в команде после этих двух файлов. Проверьте итоговый `config` локально
у оператора. Поле `build` должно отсутствовать, а `image` совпадать с закреплённой ссылкой.
Не подключайте к проверочному контейнеру хранилище отчётов игроков.

Если Compose не поддерживает `!reset` или загрузка не удалась, остановитесь
до переключения. Проверьте digest загруженного образа и метку
`org.opencontainers.image.revision`. При совпадении обновите только `api`.

```sh
compose_api up -d --no-build --no-deps --pull never api
```

Проверьте `RepoDigests` и ревизию образа запущенного контейнера.

```sh
container=$(compose_api ps -q api) &&
running=$(docker inspect --type container --format '{{.Image}}' "$container") &&
docker image inspect --format '{{json .RepoDigests}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$running"
```

На прежнем порту проверьте `/health` со статусом `ok`, доступность манифеста
`/releases/<сборка>/<платформа>/manifest` и SHA-256 того же файла через API.
При ошибке верните сохранённые настройки и прежний образ, запустите только
`api` без сборки и повторите проверки. После успешного обновления
[зарегистрируйте фактическую версию](../deploy/README.md#журнал-выкладок).

### Источники настроек

| Потребитель | Настройки и порядок |
| --- | --- |
| Native API | `.env.example` служит примером для `python -m api`. Окружение процесса выше текущего `.env`. Config проверяет `API_*`, `WORKERS_NUM`, `CONTENT_ROOT`, `OMK_API_*`, `CLIENT_REPORTS_*` и `SERVER_STATUS_*`. |
| Compose API | `deploy/api/example.env`. Переменные оболочки имеют приоритет над указанным `--env-file`. Compose читает путь bind и сервисные лимиты. В контейнер передаются ключи, явно перечисленные в `services.api.environment`. |
| Статус игры | `SERVER_STATUS_TARGETS`, `SERVER_STATUS_CACHE_SECONDS`, `SERVER_STATUS_TIMEOUT_SECONDS` передаются API. Пропущенный или пустой список означает пустую карту. Непустой список — JSON-объект из [примера](../deploy/api/server-status.example.env). TTL 1…300 с, таймаут 0,1…5 с. |
| Drasl | Env стека в [deploy/auth/example.env](../deploy/auth/example.env) задаёт параметры Compose. Приватный TOML монтируется отдельно по `OMK_AUTH_CONFIG`. |
| Операторский CLI | Для команд, читающих параметры из окружения, используйте `uv run --env-file <file> omk …` или заранее заданное окружение. Приватный `operator.toml` передаётся явно в командах администратора. |

| Имя из прежнего env | Текущий потребитель | Действие |
| --- | --- | --- |
| `HOST_CONTENT_ROOT` | Bind API задаёт `OMK_API_CONTENT_SOURCE` | Укажите ожидаемый каталог в env-файле Compose. |
| `CONTENT_ROOT` | Native API | Сохраните значение для native запуска. В Compose путь внутри контейнера задан манифестом. |
| `API_HOST` | Native API | Для Compose публикацию задаёт loopback bind в манифесте. |
| `POSTGRES_*`, `DATABASE_URL`, `REDIS_*` | Прежний стек | Сохраните архив env у владельца. Drasl в текущем стеке использует собственный SQLite volume. |
| `TELEGRAM_BOT_*`, `JWT_*`, `REGISTRATION_SESSION_TTL_SECONDS`, `RESET_SESSION_TTL_SECONDS`, `SSE_*` | Прежняя авторизация и рассылка | Сроки и настройки новой авторизации передавайте через приватную конфигурацию Drasl, сверившись с [runbook](AUTH_STORAGE.md). |

Перед стартом можно проверить пути и план без вывода значений командой
`config --quiet`. Развёрнутую модель смотрите локально у оператора.
Для передачи диагностики указывайте имена полей и ошибки, убрав значения.

## Реальная проверка Linux

```powershell
uv run python scripts/smoke_api_container.py
```

Для `compose.ghcr.yaml` стенд отдельно сверяет итоговую конфигурацию Compose
с базовой. Он проверяет отсутствие `build`, формат ссылки с digest,
платформу и сохранение настроек запуска. Обычный CI для этого не обращается к GHCR.
В режиме `--ghcr` стенд сверяет входы сборки с `HEAD`, скачивает образ по
digest, проверяет платформу и метки происхождения, запускает те же проверки
на временных данных. После проверки общий образ остаётся в локальном кеше Docker.

Стенд собирает закреплённый `deploy/api/Dockerfile`. Проверяет default в контейнере без
публикации порта, затем настоящий Compose с новым loopback-портом, двумя workers,
fixture-контентом read-only, 0.75 CPU / 512 МиБ и ротацией 4 МиБ × 2. Проверяются
ошибки настроек без эха значения, отсутствие приватных host-папок в образе и
чистый SIGTERM без OOM. Ни auth, ни игровой мир, ни рабочая `.env` не подключаются.
Удаляются только UUID-проект/контейнер/тег этого запуска, без глобального prune.

Отчёт: `.local/api-runtime-<id>/report.json`, `build.log` и `server.log`.
После остановки отдельно сохраняются `default-stopped.log`/`override-stopped.log`
(до 120 строк / 32 КиБ) и код выхода/OOM/время stop в JSON. При провале clean-stop
в stdout попадает до 16 КиБ именно fixture-журнала этого контейнера, без auth/игроков.
Это проверка Linux API/Compose, не тест Minecraft и не готовность VPS.

[Локальный отчёт 2 ноября 2026](validation/api-runtime-config-2026-11-02.json):
16 условий прошли, включая оба запуска/остановки и удаление только своих ресурсов.
Unit/UI после изменений: 545 passed, 3 Windows symlink skips; проверка CI выполняется
для точного head PR. Полный аудит env других сервисов #30 остаётся открытым.

Первый CI PR #53 обнаружил единичный отказ остановки двух workers; исходный отчёт
не содержал кода выхода/OOM и post-stop журнала. Два последующих локальных Linux
прогона прошли 16 условий, но это не объясняет CI-отказ. Расследование
[#54](https://github.com/omkality/omkalitycraft/issues/54) остаётся открытым до проверки
причины/жизненного цикла перед VPS. Критерий clean-stop и таймаут не ослаблялись.

Для расследования редкого зависания двух workers добавлен отдельный стенд:

```powershell
uv run python scripts/diagnose_api_shutdown.py --cycles 12
```

Допустимы 1…24 цикла. Каждый запускает новый fixture-контейнер с двумя workers,
0.75 CPU / 512 МиБ, без сети, auth и игровых данных. При stop дольше секунды стенд
запрашивает Python-стеки через SIGUSR1; Docker по-прежнему ждёт 15 секунд.
Инструментирование может менять тайминги и не заменяет обычный smoke.
CI запускает его после отказа API smoke, сохраняя исходный провал job.

Отчёт и ограниченные fixture-журналы: `.local/api-stop-probe-<id>/report.json`,
`cycle-<n>.log` (до 500 строк / 128 КиБ); при запросе стеков или отказе в stdout
выводится до 16 КиБ журнала и до 64 КиБ Python-стеков. Стеки пишутся в отдельные
`<container>-stacks/stack-<pid>.log`, чтобы процессы не перемешивали строки;
сводка читает максимум 32 файла, до 32 КиБ на процесс и отмечает ограничения.
Контейнеры и тег удаляются только после проверки
метки конкретного запуска; чужие ресурсы не затрагиваются. Файлы этого стенда
остаются локально для разбора и не являются постоянным серверным архивом.

[Три локальных Linux-цикла](validation/api-shutdown-probe-2026-11-03.json) завершились
с exit 0 / OOM false, очистка выполнена. Зависание не воспроизведено,
стеки не потребовались; это **не исправление #54**.
Отдельная явная отправка SIGUSR1 в новый fixture подтвердила вывод Python-стеков;
затем API остановился с exit 0 / OOM false, ресурсы очищены. Это проверка механизма
диагностики, а не воспроизведение зависания.

На первом CI этого стенда [зависание поймано в шестом цикле](validation/api-shutdown-ci-reproduction-2026-11-03.json):
exit 137 / OOM false после 15 секунд. Родитель ожидает worker в `multiprocessing.join`,
один worker остаётся внутри `serve` Granian (`mp.py:221`); в дампе также виден поток
tokio в `asyncio.call_soon_threadsafe` / `_write_to_self`. Вывод нескольких процессов
перемешался, поэтому следующая ревизия пишет стеки отдельно по PID. Это сужает
расследование, но ещё не доказывает первопричину. #54 остаётся открытым.

## Исправление воспроизводимого зависания Granian

Раздельные CI-стеки следующей ревизии подтвердили ту же пару потоков в одном worker:
`serve` и `_write_to_self` / `call_soon_threadsafe`. Это соответствует описанию
[upstream #875](https://github.com/emmett-framework/granian/issues/875).
Granian обновлён с 2.7.3 до закреплённого 2.8.6 с исправленным shutdown;
[изменения upstream](https://github.com/emmett-framework/granian/releases/tag/v2.8.0)
включают новые сетевые требования, описанные выше.

[Сравнение на одном Linux-стенде](validation/granian-shutdown-race-comparison-2026-11-03.json):
синтетический busy asyncio loop с задержкой wakeup воспроизводит гонку старой 2.7.3
(exit 137 / OOM false, 15.9 с), новая 2.8.6 завершается чисто (exit 0, 0.39 с).
Это намеренно усиленная гонка, а не обычная нагрузка игроков. Отдельно новая версия
прошла [24 обычных цикла API](validation/granian-shutdown-candidate-2026-11-03.json)
при двух workers, 0.75 CPU / 512 МиБ без OOM/принудительной остановки.

Воспроизводимая регрессия теперь входит в CI:

```powershell
uv run python scripts/diagnose_api_shutdown.py --race --cycles 3
```

`--race` запускает отдельное fixture ASGI-приложение, не меняет код API и не внедряет
задержку в рабочий сервис. Без флага проверяется обычное API. Отчёт различает эти
режимы; оба используют новые контейнеры без сети и пользовательских данных.
Таймаут Docker остаётся 15 секунд, принудительный kill по-прежнему проваливает тест.
Закрытие #54 требует зелёного CI точного head; изменение не развёртывает живой сервис.

После обновления локально прошли [17 условий настоящего API/Compose](validation/api-runtime-granian-2.8.6-2026-11-03.json),
[три цикла публичного race-стенда](validation/granian-shutdown-race-regression-2026-11-03.json),
586 unit/UI tests (3 известных Windows symlink skips), Ruff и Black.

## Интеграция API с Minecraft status

Из корня checkout установите закреплённые группы и запустите набор при доступном
Linux Docker. Тест строит API и проверяет канонический Compose через HTTP.
Отдельный peer отвечает по Java status в тестовой Docker-сети.

```powershell
uv sync --locked --no-default-groups --group shared --group api --group dev --group integration
uv run --no-sync pytest tests/integration -q -n 0
```

Если локальный Docker исчерпал автоматический пул сетей, переменная
`OMK_TEST_DOCKER_SUBNET` задаёт свободную тестовую IPv4-подсеть. Проверьте её
по локальным маршрутам и существующим Docker-сетям перед запуском.
Её читает только тестовый набор.
