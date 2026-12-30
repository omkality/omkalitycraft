# Развёртывание OmkalityCraft

Запускайте каждый Compose из корня checkout с явным файлом. Для рабочего
окружения укажите абсолютный путь к приватному env-файлу и используйте прежнее
имя проекта при обновлении существующего стека.

| Потребитель | Файл и имя проекта |
| --- | --- |
| Локальный API/CDN | [api/compose.yaml](api/compose.yaml), имя omkalitycraft-api, [пример env](api/example.env) |
| Статусы и Horizon | [api/compose.status.yaml](api/compose.status.yaml), имя omkalitycraft-status |
| Отчёты игроков | [api/compose.client-reports.yaml](api/compose.client-reports.yaml), имя omkalitycraft-client-reports |
| Зеркала CDN | [Синхронизация, TLS и проверка зеркал](cdn/README.md) |
| Drasl | [auth/compose.yaml](auth/compose.yaml), рабочее имя omk-auth, [пример env](auth/example.env) |
| TLS ingress | [ingress/compose.yaml](ingress/compose.yaml), рабочее имя omk-ingress |
| Метрики | [metrics/compose.yaml](metrics/compose.yaml), рабочее имя omk-metrics |
| Локальные стенды | [auth-lab](auth-lab/compose.yaml), [tui-lab](tui-lab/compose.yaml), изолированные проекты |

Шаблоны для [терминала владельца и копий](owner/), [Forge](game/) и
[внешнего хранения копий](offsite/) находятся в отдельных каталогах.
Для рабочих стеков сохраняйте существующие приватные пути и имена томов.

## Журнал выкладок

[GitHub Deployments](https://github.com/omkality/omkalitycraft/deployments/activity_log)
показывает проверенные выкладки в окружениях `vps-prod` и `launcher-stable`.
Для [служб резервного копирования](#проверка-служб-резервного-копирования)
используйте команду `backups`. Команда `vps --component` больше не принимает
`profile-backups`, `hourly-backups`, `recovery-console` и `dj2-backup`.

После [обновления API на VPS](../docs/API_RUNTIME.md#обновление-api-на-vps)
сверьте digest каждого работающего контейнера с [общим образом](api/compose.ghcr.yaml).
Для каждой роли отдельно задайте `COMPONENT` равным `api-status` или `api-reports`.
Для `--verified-digest` сохраните в приватном файле одну строку с 64 знаками
SHA-256 из фактического `RepoDigests` для репозитория API. Укажите в `REVISION`
полный SHA из `Image source`, в `VERSION` версию из `/version`, в `EXPECTED_SHA256`
ожидаемый digest из сводки workflow. Оба значения digest нужны без `sha256:`.

```sh
uv run --group shared python -m scripts.release.record_deployment vps --component "$COMPONENT" --revision "$REVISION" --version "$VERSION" --sha256 "$EXPECTED_SHA256" --verified-digest "$VERIFIED_DIGEST_FILE"
```

После замены другого компонента VPS проверьте запуск службы, состояние её рабочего
интерфейса и SHA-256 установленного артефакта. Сохраните вывод `sha256sum`
для этого артефакта в локальный файл только после успешных проверок.
Передайте исходный Git SHA сборки и её ожидаемый SHA-256.

```console
uv run --group shared python -m scripts.release.record_deployment vps --revision "$REVISION" --component "$COMPONENT" --version "$VERSION" --sha256 "$EXPECTED_SHA256" --verified-digest "$VERIFIED_DIGEST_FILE"
```

Для [лаунчера](../docs/RELEASES.md#публикация-обновления-лаунчера) команда
сама проверяет публичный канал TUF и опубликованные архивы. Команда берёт
авторизацию из `GH_TOKEN` или Git credential helper. Для токена нужен
доступ на запись Deployments. Повторный запуск с теми же данными возвращает
идентификатор существующей записи. В журнал отправляются версия, коммит
и хеши, а локальные отчёты и доступ к VPS остаются у оператора.

### Проверка служб резервного копирования

Проверьте файл `DJ2-HYBRID-REVISION` в корне кода каждой службы на VPS.
У DJ2, CTE2 и Horizon в нём должен быть один и тот же полный Git SHA
установленного коммита. При разных маркерах общая запись невозможна.
Сразу после переключения всех трёх служб сохраните время на VPS в секундах
Unix командой `AFTER=$(date +%s)`.

Дождитесь, пока каждая служба [по расписанию](../docs/PROFILE_BACKUPS.md)
создаст и проверит новый снимок Restic. В той же сессии на VPS соберите
приватный отчёт из корня доверенной копии репозитория.

```sh
umask 077
PROOF=$(mktemp)
sudo /usr/bin/python3 -I -B scripts/release/check_backup_deployment.py --after "$AFTER" > "$PROOF"
```

При успехе передайте файл оператору по закрытому каналу. Локально задайте
`PROOF` как путь к полученному файлу. В `--revision` передайте полный Git SHA
эталона для сравнения. Например, после `git fetch origin` задайте
`REVISION=$(git rev-parse origin/master)`. Выполните команду из корня
локального Git-репозитория в течение часа после создания отчёта.

```sh
uv run --group shared python -m scripts.release.record_deployment backups --revision "$REVISION" --proof "$PROOF"
```

На VPS нужны `systemctl` и `busctl` с выводом JSON. Сборщик сверяет цель
каждого таймера и получает время срабатывания, запуска и выхода процесса.
Проверка допускает до пяти секунд между срабатыванием и запуском. Время
завершения копии должно попадать в период работы службы. Если задание
задержалось или было запущено вручную, дождитесь следующей плановой копии.

Команда проверяет возраст отчёта, состав профилей и подтверждения Restic.
Для каждого профиля она сверяет SHA-256 всех 19 модулей из списка `MODULES`
сначала с установленным коммитом из отчёта, затем с эталоном. Если Git SHA
различаются, но модули совпадают, переустанавливать службы не нужно.
В GitHub Deployments попадают только установленный SHA и сводные хеши.
Повторная проверка той же выкладки с другим эталоном не создаёт дубликат.
Если проверка не проходит, регистрация в `vps-prod` блокируется. Таймеры
продолжают работать. Проверка не запускает игры и не создаёт копий.

## Подготовка Connectivity на CTE2

Служба `omk-cte2-game.service` перед запуском Forge находит IPv4-адрес
шлюза текущего моста Docker и записывает его в
`malformedtraffic.proxywhitelist` в томе CTE2. Мод учитывает ошибки
отдельно по соединениям с этого адреса. Настройка нужна при замене конфига
сборкой или при пересоздании контейнера в другой сети.

Сценарий `deploy/game/apply_cte2_policy.py` устанавливает проверку вместе со
службой. В уже настроенном окружении её можно обновить из корня checkout.

```console
sudo install -D -m 0644 scripts/configure_cte2.py /usr/local/lib/omkalitycraft/configure_cte2.py
sudo install -D -m 0644 deploy/game/omk-cte2-game.service.d/connectivity.conf /etc/systemd/system/omk-cte2-game.service.d/connectivity.conf
sudo systemctl daemon-reload
```

Для обновления сборки используйте штатную остановку с резервной копией.
Сохраните имя контейнера, том `/data` и привязку игрового порта к loopback,
прописанные в службе и её дополнении. После подготовки файлов и контейнера
запустите службу. Она применит настройку к `config/connectivity.json` из
серверной сборки до первого игрового подключения.

Порядок запуска и восстановления описан в
[инструкции закрытого переноса](../docs/LAUNCH_READINESS.md#закрытый-перенос-на-vps).
