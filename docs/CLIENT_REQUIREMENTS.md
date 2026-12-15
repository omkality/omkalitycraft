# Системные требования

Откройте **«Системные требования»** на карточке нужной сборки в лаунчере. В таблицах указана ОЗУ компьютера целиком.

| Сборка | Windows | Linux | macOS |
| --- | --- | --- | --- |
| Divine Journey 2 RU | 10 и 11, x64 | x64, Ubuntu 24.04 | Apple M1 и новее, Rosetta 2 |
| Craft to Exile 2 RU | 10 и 11, x64 | x64 | Apple M1 и новее |
| Horizon | 10 и 11, x64 | x64 | Apple Silicon (тестовый пакет) |
| Pumpkin | 10 и 11, x64 | x64 | 12 и новее, Apple Silicon |

| Сборка | Процессор | ОЗУ | Графика | Диск |
| --- | --- | --- | --- | --- |
| Divine Journey 2 RU | Core i5-4460 / Ryzen 3 1200 | 8 ГБ | Intel HD 4600 / GTX 750 | 10 ГБ |
| Craft to Exile 2 RU | Core i5-8400 / Ryzen 5 2600 | 12 ГБ | GTX 1050 / RX 560 | 10 ГБ |
| Horizon | Core i7-7500U / Apple Silicon | 8 ГБ | Vulkan, DirectX 12 или Metal | 4 ГБ |
| Pumpkin | Core i3-10100 / Ryzen 3 3100 / Apple M1 | 8 ГБ, 12 ГБ со встроенной графикой | GTX 950 / RX 460, Vulkan 1.3 | 2 ГБ |

Для Horizon указана конфигурация для 720p и 6 чанков. Пример процессора взят из замера разработчиков на Core i7-7500U, Intel HD Graphics 620 и 32 ГБ ОЗУ под Linux при 720p. [Замеры Horizon](https://playhorizon.dev/benchmarks#pick-a-computer) · [Требования к графике](https://playhorizon.dev/docs/install#what-you-need)

Характеристики для Pumpkin взяты из требований Mojang к Minecraft Java 26.3 для 30 FPS при 1080p с быстрой графикой. [Minecraft Java Edition](https://www.minecraft.net/en-us/store/minecraft-java-bedrock-edition-pc#java-system-requirements)

На Apple Silicon сборке DJ2 нужна Rosetta 2 для x86-64 Java 8. Система предлагает установить этот компонент Apple при первом запуске Intel-программы. CTE2 и Pumpkin используют Java для ARM64. [Документация Apple](https://support.apple.com/en-us/102527)

Клиент Horizon для Apple Silicon использует Metal и готовит ресурсы с помощью комплектной Java 25. В лаунчере 0.3.22 для macOS этого профиля ещё нет. Для его появления нужны подписанный пакет macOS и новый выпуск лаунчера.
