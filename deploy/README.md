# Развёртывание OmkalityCraft

Запускайте каждый Compose из корня checkout с явным файлом. Для рабочего
окружения укажите абсолютный путь к приватному env-файлу и используйте прежнее
имя проекта при обновлении существующего стека.

| Потребитель | Файл и имя проекта |
| --- | --- |
| API/CDN | [api/compose.yaml](api/compose.yaml), имя omkalitycraft-api, [пример env](api/example.env) |
| Зеркала CDN | [Синхронизация, TLS и проверка зеркал](cdn/README.md) |
| Drasl | [auth/compose.yaml](auth/compose.yaml), рабочее имя omk-auth, [пример env](auth/example.env) |
| TLS ingress | [ingress/compose.yaml](ingress/compose.yaml), рабочее имя omk-ingress |
| Метрики | [metrics/compose.yaml](metrics/compose.yaml), рабочее имя omk-metrics |
| Локальные стенды | [auth-lab](auth-lab/compose.yaml), [tui-lab](tui-lab/compose.yaml), изолированные проекты |

Шаблоны для [терминала владельца и копий](owner/), [Forge](game/) и
[внешнего хранения копий](offsite/) находятся в отдельных каталогах.
Для рабочих стеков сохраняйте существующие приватные пути и имена томов.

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
