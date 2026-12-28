# SBoom (LAN) — Home Assistant Integration

> [!IMPORTANT]
> **Кандидат в стабильный выпуск.** Колонки и стереопары остаются в SBoom. Панель и карточки переехали в SberStack UI, личная библиотека в «Звук». Замените custom:sboom-card на custom:sberstack-player. Повторное сопряжение не требуется.
>
> Перед обновлением сделайте полную резервную копию Home Assistant. Обновите используемые интеграции вместе и перезапустите HA. [Как перенести настройки, профиль и карточки](https://github.com/dzerik/ha-sberstack-ui/blob/v1.10.0b9/docs/migration.md).

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![Validate](https://github.com/dzerik/sboom_ha/actions/workflows/validate.yml/badge.svg)](https://github.com/dzerik/sboom_ha/actions/workflows/validate.yml)
[![GitHub Release](https://img.shields.io/github/v/release/dzerik/sboom_ha)](https://github.com/dzerik/sboom_ha/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Home Assistant управляет колонками SberBoom по локальной сети через WSS на порту 20000. Для сопряжения нажмите `+` на корпусе. Для личной библиотеки Zvuk можно дополнительно подключить музыкальный аккаунт.

## 🔊 Работает в паре с SberHome

Для **облачных настроек колонки** (эквалайзер, детские ограничения, режимы) есть
родственная интеграция [**ha-sberhome**](https://github.com/dzerik/ha-sberhome).
Вместе они дают полный контроль над колонкой из **одной карточки устройства**:

- **sboom_ha** (эта интеграция) управляет плеером и громкостью локально. Каталог и обложки загружаются из Zvuk.
- **ha-sberhome** — облачный **эквалайзер** (пресеты «Ровный/Эмбиент/Басы/Голос»,
  5 полос), детские ограничения, звуковой отклик, режимы.

SberStack UI сопоставляет колонку с устройством SberHome по серийному номеру. Если соответствия нет, настройки эквалайзера скрыты.

## Поддерживаемые устройства

- SberBoom Home
- Прочие колонки SberDevices, анонсирующие сервис `_staros._tcp` в локальной сети
- Sber TV — экспериментальная поддержка. Команды сверены по прошивке SDX-32H2010B. Проверка на экране телевизора открыта для бета-тестировщиков.

## Возможности

### Стереопара

Создайте пару в Салюте, добавьте обе колонки в SBoom через «+» и выберите
«Стереопара» в панели. Для автоматизаций включите дополнительный медиаплеер
пары в списке сущностей. Для выбора нового трека используйте
`sboom_ha.play_music` с устройством пары. В панели и карточке стереопары
доступны общая громкость, предыдущий и следующий треки. Когда обе колонки
играют один трек, выберите другой в каталоге без предварительной паузы.
Перемотка, перемешивание, повтор, скорость и оценки работают из плеера пары.
В SberHome 6.7.1 или новее подключите саму пару. В панели SBoom и в
SBoom Card 0.3.1 появится блок **Звук стереопары** с одним эквалайзером.
Для управления Bluetooth конкретной колонки раскройте её канал под обложкой.
Подробнее в [инструкции по стереопаре](docs/STEREO_BETA.md).

### Media Player (`media_player.<name>`)
- 🎵 Музыка, волна, подкаст, **радио** и **Bluetooth-аудио** — все режимы. У радио станция → `media_channel`, песня → `media_title`; у BT — title/исполнитель/альбом. На паузе радио остаётся `PAUSED` со станцией (не «пусто»)
- 📻 Контекст трека в атрибутах: `playlist` (название станции/плейлиста, напр. «Персональная волна»), `playlist_type` (endless/album/user), `media_source` (MUSIC/RADIO/BLUETOOTH), `provider`, `buffering`, `child_mode`
- ▶️ Play / ⏸ Pause / ⏭ Next / ⏮ Previous
- 🔊 Volume / 🔇 Mute / Volume Up/Down
- ⏩ Seek по позиции трека
- 🔀 Shuffle / 🔁 Repeat (off/playlist/track)
- ❤️ Like / 💔 Dislike (через service-вызовы)
- 🎵 Метаданные трека: title, artist, album, position, duration, cover
- 📡 Push-обновления — никакого поллинга для смены трека
- ⚡ Optimistic-обновления: громкость/mute/play-pause отражаются в UI мгновенно, повторные нажатия Volume Up/Down аккумулируются

### Панель SberStack

Установите **[SberStack UI](https://github.com/dzerik/ha-sberstack-ui)** и откройте «Музыку». Для карточки используйте `custom:sberstack-player` с полем `entity` для нужной колонки или стереопары. Существующие записи SBoom оставьте в HA. При обновлении удалите старый ресурс SBoom Card после переноса карточек. Сервисы, сущности и автоматизации не требуют UI.

### Сервис `sboom_ha.play_music`
Запуск контента на колонке по:
- ссылке `zvuk.com` (напр. `https://zvuk.com/track/84279897`),
- поисковому запросу (`query: "Егор Летов"`),
- паре `id` + `kind` (`track` / `artist` / `release` / `playlist` / `podcast` / `abook` / `chapter`).

### Управление Sber TV (бета)

Откройте страницу сопряжённого телевизора в **Настройки → Устройства и службы → Устройства**. В разделе **Настройки** администратор может включить **Экспериментальные функции ТВ**. Home Assistant перезагрузит запись, и на странице появятся пять кнопок управления. Ту же опцию можно изменить в параметрах записи SBoom, даже когда устройство отключено.

На обычной колонке режим по умолчанию выключен. Если его включить, Home Assistant покажет те же кнопки. ТВ-команда отправляется только при нажатии кнопки или вызове действия.

| Команда | Действие |
|---|---|
| `show_inputs` | Открыть список входов |
| `next_input` | Переключиться на следующий вход |
| `channel_up` | Переключиться на следующий телеканал |
| `channel_down` | Переключиться на предыдущий телеканал |
| `settings` | Открыть настройки телевизора |

В автоматизации используйте действие `sboom_ha.tv_action`. В его форме можно выбрать устройство и команду из выпадающих списков.

```yaml
action: sboom_ha.tv_action
data:
  device_id: "<идентификатор устройства в Home Assistant>"
  command: show_inputs
```

Сервер подтверждает приём команды. Фактическое переключение проверьте на экране ТВ. При таймауте проверьте результат перед повторным вызовом. Для участия в бете есть [инструкция и форма отчёта](docs/sber-tv-beta-testing.md).

### Camera Entity (`camera.<name>_lyrics_na_tv`) — отключена по умолчанию
MJPEG-стрим с **синхронизированными lyrics** в стиле Яндекс.Музыки:

- 🎤 **Караоке-заливка** (опция, по умолчанию **off**): текущая строка подсвечивается акцентным цветом по мере пропевания (~5 FPS), посимвольно в порядке чтения. Включается в настройках интеграции. Рассчитана на LTR (для арабского/иврита направление пока не инвертируется)
- 🌫 Blur-обложка фоном с затемнением (кэшируется — CPU щадит)
- ✨ Текущая строка lyrics + следующая (помельче, серая)
- 🎵 Footer с title и artist
- ⏱ Прогресс-бар + время `MM:SS / MM:SS` — обновляются каждую секунду, в том числе между строками
- 📺 Можно отправить на ТВ как изображение через `media_player.play_media`
- 🖼 Snapshot камеры показывает актуальный lyrics-кадр (уважает запрошенный размер)
- 🎧 Текст ищется и для **Bluetooth** (напрямую из провайдеров, без диск-кэша — у него нет каталожного `track_id`), синхронизируется по позиции. Радио караоке не поддерживает: колонка отдаёт позицию эфира, а не песни — синхронизировать нечем
- 🖼 Обложка для **Bluetooth и радио** ищется по исполнителю+треку (iTunes → Deezer, без ключей) — появляется и на карточке media_player, и blur-фоном караоке
- 🌈 Если обложки нет — вместо чёрного экрана красивый свободный (CC0) градиент, стабильно-случайный по треку
- 📻 Плашка источника вверху кадра: «Персональная волна · Zvuk» (название станции/плейлиста + провайдер)

### Sensors
- `sensor.<name>_lyrics_current_line` — текущая строка lyrics; тик планируется на границу следующей строки (без запаздывания). Для треков без текста — `unknown`, а не `unavailable`
- `sensor.<name>_lyrics` (диагностический, enum) — статус текста, полный текст в attributes
- `sensor.<name>_playback_mode` — тип воспроизведения: `music` / `wave` / `podcast` / `audiobook` / `radio` / `bluetooth` (работает даже когда media_player пуст)
- Подсистемы колонки из GET_STATE: яркость дисплея, будильники, таймеры, активное приложение, персона ассистента, multiroom (с каналом/партнёром стереопары в атрибутах), тип подключения, спаренные BT-устройства
- Диагностические (выкл. по умолчанию): IP-адрес, часовой пояс, возрастной режим профиля, рассинхрон часов колонки с HA, `sensor.<name>_device_links` — межустройственная связка (SberCast / группировка / саундбар); `0` на одиночной колонке, наполняется при объединении с SberBox/ТВ/другой колонкой
- `device_tracker.<name>_location` (выкл. по умолчанию) — колонка сама себя позиционирует по Wi-Fi-геолокации; удобно для зон и карты
- `sensor.<name>_coordinates` (диагностический, выкл. по умолчанию) — сырые координаты строкой + lat/lon/accuracy/source в атрибутах (в отличие от device_tracker, где state = имя зоны)
- `sensor.<name>_next_alarm` / `_next_timer` — время ближайшего будильника/таймера (timestamp)
- На колонках с дополнительными датчиками доступны `sensor.<name>_illuminance` (люксы) и `sensor.<name>_soc_temperature` (°C). Списки подключённых к хабу устройств доступны через `sensor.<name>_zigbee_inventory` и `sensor.<name>_matter_inventory`. Это датчики только для чтения.

При старте SBoom проверяет каждый источник на выбранном устройстве. Например, на R2 могут быть доступны все четыре сенсора. Код модели не гарантирует наличие датчика. Если источник недоступен при запуске, соответствующая сущность не создаётся. При временной потере связи после запуска последний полученный список устройств сохраняется до следующего успешного чтения.
- `binary_sensor.*`: дисплей, активность, стереопара, подписка, домашняя безопасность, утреннее шоу, **будильник звонит** (триггер сценариев пробуждения), у трека есть текст, автогромкость и проактивное уведомление ассистента

### Calendar (`calendar.<name>_schedule`)
Будильники, таймеры и напоминания колонки одним календарём — читаются из GET_STATE, синхронизируются с приложением «Салют»:
- **Будильники** с корректным раскрытием повторов (iCalendar RRULE: каждый день / будни / выбранные дни).
- **Таймеры** — событие до момента окончания (`timeLeftSec`).
- **Напоминания** — по времени срабатывания, с заголовком и подзаголовком.
Категория события (Будильник/Таймер/Напоминание) — в его описании. Read-only.

### Buttons / Switch / Number / Select
- `button.<name>_play_pause` / `next_track` / `previous_track`
- `button.<name>_like` / `dislike` / `remove_like` / `remove_dislike`
- `button.<name>_bt_pairing` (режим Bluetooth-сопряжения) / `find_remote` (поиск пульта)
- `switch.<name>_shuffle` / `mute`
- `number.<name>_volume`
- `select.<name>_repeat` (off/playlist/track), `select.<name>_playback_speed` (0.5×–2.0×)

### Автоматизации
- **События** в HA bus: смена трека / воспроизведения / громкости / связи (см. [События для автоматизаций](#события-для-автоматизаций)).
- **Device-триггеры и device-действия** — те же события и команды колонки в UI-конструкторе без YAML (см. [Управление из автоматизаций](#управление-из-автоматизаций)).

### Подключение устройств

В SberStack UI выберите отдельную колонку и откройте Bluetooth под учётной записью администратора. Для стереопары управление Bluetooth недоступно.

## Музыка Zvuk и караоке

Для поиска и запуска по ID или ссылке на колонке достаточно SBoom. **Zvuk** добавляет личный кабинет, библиотеку, каталог, историю аккаунта и потоковые выходы. Поиск, обложки и источники текстов требуют интернета.

- **Караоке** подсвечивает слова, если для записи есть разметка. Нажмите на строку с меткой времени, чтобы перейти к ней. С обычными текстами доступны построчная подсветка либо чтение без перемотки. Когда готовой разметки нет, при открытии вкладки SBoom отправляет название песни и исполнителя в [lrc.red](https://lrc.red/). Отключение текстов в настройках SBoom отключает этот запрос.
- В разделе **Музыка → Книги** введите название и выберите главу. Действие `sboom_ha.play_music` с `kind: chapter` принимает ID главы, с `kind: abook` — ID книги для запуска с первой доступной главы. Доступ к книге определяет профиль колонки. Запуск выпусков подкастов зависит от прошивки.

### Как работает автоподбор

Для стереопары выберите общий плеер. Очередь автоподбора хранится в памяти HA и пополняется по мере воспроизведения. Можно закрыть браузер. Команды «Следующий» и «Предыдущий» выбранного плеера управляют этой очередью. Чтобы увидеть её или выбрать конкретную песню, откройте **Автоподбор**. Вкладка **Очередь** показывает очередь колонки и активную очередь HA.

В меню трека доступны **Добавить следующим** и **В конец очереди**. Если ничего не играет, первый трек запустится сразу. Повторное добавление перемещает песню. В очереди HA можно переставлять и удалять будущие треки (до 150). **Очистить очередь** отключает автопополнение и оставляет текущую песню играть до конца.

**Отключить автоподбор** оставляет текущую песню играть. Новый запуск через SBoom, смена источника, обрыв соединения, распад пары или перезапуск HA завершают сеанс. Если колонка сама сменила трек, SBoom отдаёт ей управление. Если рекомендации закончились или колонка не подтвердила команду, повторный запуск доступен из вкладки **Автоподбор**. Переходы между песнями зависят от задержки сети и прошивки.

Ссылки из приложения также принимаются действием HA. Пример для режима YAML, где нужно подставить идентификатор устройства HA и свою ссылку.

```yaml
action: sboom_ha.play_music
data:
  device_id: "YOUR_HA_DEVICE_ID"
  url: "https://zvuk.com/track/33956259"
```

### Личная библиотека

Подключите отдельно интеграцию **Zvuk**. У каждого пользователя HA свой профиль. После обновления можно перенести существующий профиль под тем же пользователем. Подключение двух интеграций оставляет один музыкальный раздел. Для доступа к личной библиотеке через автоматизации используйте действия Zvuk. Старые счётчики и кнопки профиля SBoom удалены.

## Автоматическое обнаружение
Колонка находится автоматически через Zeroconf (`_staros._tcp.local.`) — если mDNS в сети работает. Если в Wi-Fi включена клиентская изоляция (см. [Troubleshooting](#колонка-не-находится-автоматически-mdns--wi-fi-ap-isolation)) — IP вводится вручную в один экран.

## Плеер, расписание и автоматизации

В панели SberStack UI откройте меню **…** рядом с музыкой. Выберите плеер, сохраните запись в избранное или закрепите её для быстрого запуска. Для автоматизации можно скопировать действие либо указать дни и время и перенести YAML в редактор HA. Всегда указывайте конкретную цель. Для стереопары выбирайте общий плеер.

- **Сон** ставит плеер на паузу через 15, 30, 45 или 60 минут. Новая установка заменяет прежнюю. HA хранит один таймер на пару даже при выборе отдельной стороны. Закрытие страницы не отменяет таймер. После перезапуска HA восстанавливаются будущие сроки. При изменении состава или недоступности воспроизведение может продолжиться.
- **Профили** переключают уровни громкости. Настройки и до 100 избранных записей хранятся в HA для текущего пользователя.
- **Расписание** появляется при наличии ближайших будильников, таймеров или напоминаний за неделю. Данные обеих колонок доступны для просмотра. Точность зависит от обновлений колонки.
- **Связь** показывает доступность каждой стороны. Для **Речи** нужен SberHome с нативной озвучкой. Текст получает одна выбранная физическая колонка.

В каталоге [blueprints/automation](blueprints/automation) есть шаблоны для запуска музыки по событию или расписанию, уведомления об изменении состава пары и действий при звонке будильника. Для уведомлений выберите один физический плеер пары. Шаблоны начинают действовать после создания автоматизации в HA.

## Установка

С версии 1.2.0-beta.6 нужны Home Assistant Core 2025.2.0 или новее и Python 3.13+.
При обновлении с более ранней версии Core сначала обновите Home Assistant.
При установке и обновлении Home Assistant загружает зависимости из PyPI.
Справочник моделей и правила стереопары поставляет [salute-mapper](https://pypi.org/project/salute-mapper/).
Смена ведущей колонки сохраняет идентификатор пары. Перед отправкой команды
SBoom повторно проверяет состав пары.

### Через HACS (рекомендуется)

1. HACS → Integrations → ⋮ (правый верхний) → **Custom repositories**
2. Добавить:
   - Repository: `https://github.com/dzerik/sboom_ha`
   - Category: **Integration**
3. HACS → Integrations → искать **"SBoom (LAN)"** → **Install**
4. Перезагрузить Home Assistant

### Вручную

1. Скачать репо
2. Скопировать `custom_components/sboom_ha/` в `<config>/custom_components/`
3. Перезагрузить Home Assistant

## Настройка

1. **Settings** → **Devices & Services** → **Add Integration** → искать **"SBoom (LAN)"**
   - Если колонка в той же подсети — будет найдена через Zeroconf, появится баннер
   - Иначе — введи IP-адрес вручную
2. После Submit интеграция попросит **нажать `+` на корпусе колонки** (там где обычно показывается громкость)
3. Готово

PIN-токен сохраняется в HA storage. Колонка работает дальше без вашего участия.

## Примеры Lovelace

> Карточки входят в SberStack UI. Например, `custom:sberstack-player`.

### Полная карточка плеера

```yaml
type: vertical-stack
cards:
  - type: media-control
    entity: media_player.sberboom_home

  # Karaoke-стрим (если включена camera entity)
  - type: picture-entity
    entity: camera.sberboom_home_lyrics_na_tv
    camera_view: live
    aspect_ratio: 16:9
    show_state: false
    show_name: false
    tap_action:
      action: none
```

### Текущая строка lyrics в markdown-карте

```yaml
type: markdown
content: >
  ### {{ state_attr('media_player.sberboom_home', 'media_title') }}

  *{{ state_attr('media_player.sberboom_home', 'media_artist') }}*

  **{{ states('sensor.sberboom_home_lyrics_current_line') }}**
```

### Отправить lyrics-стрим на ТВ

```yaml
service: media_player.play_media
target:
  entity_id: media_player.living_room_tv
data:
  media_content_id: >-
    /api/camera_proxy_stream/camera.sberboom_home_lyrics_na_tv?token={{ state_attr('camera.sberboom_home_lyrics_na_tv', 'access_token') }}
  media_content_type: image/jpeg
```

### Автоматизация — приглушать музыку при звонке

```yaml
trigger:
  - platform: state
    entity_id: binary_sensor.doorbell
    to: "on"
action:
  - service: media_player.volume_set
    target:
      entity_id: media_player.sberboom_home
    data:
      volume_level: 0.1
```

## Управление из автоматизаций

Все сущности интеграции — стандартные HA-сущности и управляются обычными действиями (actions) в автоматизациях и скриптах:

| Сущность | Действия |
|----------|----------|
| `media_player.<name>` | `media_player.volume_set`, `volume_mute`, `media_play` / `media_pause`, `media_next_track` / `media_previous_track`, `media_seek`, `shuffle_set`, `repeat_set` |
| `switch.<name>_shuffle` / `_mute` | `switch.turn_on` / `turn_off` / `toggle` |
| `number.<name>_volume` | `number.set_value` |
| `select.<name>_repeat` / `_playback_speed` | `select.select_option` |
| `button.<name>_*` (next, like, BT-пейринг, поиск пульта, …) | `button.press` |

Плюс кастомные сервисы `sboom_ha.*` (см. ниже) с таргетингом по `device_id`. Команды применяются optimistic — состояние в UI обновляется сразу, подтверждение приходит push'ем/поллингом.

В UI-конструкторе автоматизаций (без YAML) доступны **триггеры устройства** — «SberBoom → Сменился трек / Изменилась громкость / Изменилась связь» — и **действия устройства** — «SberBoom → Пауза / Следующий трек / Найти пульт / Bluetooth-сопряжение / Обновить метаданные».

```yaml
# Пример: ночью замедлять воспроизведение и приглушать громкость
trigger:
  - platform: time
    at: "22:30:00"
action:
  - service: select.select_option
    target: { entity_id: select.sberboom_home_playback_speed }
    data: { option: "0.75" }
  - service: number.set_value
    target: { entity_id: number.sberboom_home_volume }
    data: { value: 20 }
```

## События для автоматизаций

Интеграция выпускает три типа событий в HA bus при изменениях на колонке. Триггерить можно через `platform: event`.

| Событие | Когда | Поля |
|---------|-------|------|
| `sboom_track_changed` | сменился `track_id` (новый трек начал играть) | `track_id`, `title`, `artists`, `album`, `provider`, `previous_track_id`, `entry_id`, `device_id`, `host` |
| `sboom_playback_changed` | тот же track_id, но изменилось `playing` / `shuffle` / `repeat` | `track_id`, `playing`, `shuffle`, `repeat`, `entry_id`, `device_id`, `host` |
| `sboom_volume_changed` | сменилась громкость или mute | `volume_percent`, `muted`, `entry_id`, `device_id`, `host` |
| `sboom_connection_changed` | колонка стала недоступна (3 неудачные reconnect-попытки) или вернулась online | `connected` (bool), `entry_id`, `device_id`, `host` |

```yaml
# Логировать каждый новый трек
trigger:
  - platform: event
    event_type: sboom_track_changed
action:
  - service: logbook.log
    data:
      name: SberBoom
      message: "{{ trigger.event.data.artists | join(', ') }} — {{ trigger.event.data.title }}"

# Подсветить лампу красным когда колонка замьючена
trigger:
  - platform: event
    event_type: sboom_volume_changed
condition:
  - "{{ trigger.event.data.muted }}"
action:
  - service: light.turn_on
    target: { entity_id: light.studio }
    data: { rgb_color: [255, 0, 0] }
```

## Настройки (Options Flow)

`Settings → Integrations → SBoom → Configure`:

| Параметр | Default | Описание |
|----------|---------|----------|
| `volume_poll_interval` | 15 s | Как часто опрашивать громкость/mute |
| `keepalive_interval` | 25 s | WebSocket KeepAlive интервал |
| `availability_threshold` | 3 | После скольки подряд неудачных reconnect entity становятся `Unavailable` |
| `lyrics_enabled` | true | Загружать synced lyrics с Lrclib.net |
| `lyrics_netease_fallback` | true | Резервный источник текстов NetEase, когда Lrclib не нашёл synced-текст |
| `lyrics_offset` | 0.0 s | Сдвиг синхронизации текста (+ раньше / − позже), на media_position не влияет |
| `enable_tv_controls` | false | Разрешить экспериментальные команды ТВ для этой записи |

Изменения применяются мгновенно (auto-reload).

## Сервисы

| Service | Что делает |
|---------|------------|
| `sboom_ha.refresh_metadata` | Force-fetch текущего трека/состояния (без ожидания poll-цикла) |
| `sboom_ha.reauth` | Запустить переавторизацию (нужно нажать `+` на колонке после вызова) |
| `sboom_ha.bluetooth_device` | Подключить / отключить / удалить спаренное BT-устройство по MAC |
| `sboom_ha.play_music` | Запустить контент на колонке по ссылке `zvuk.com`, поисковому запросу (`query`), либо паре `id` + `kind` (`track` / `artist` / `release` / `playlist` / `podcast` / `abook` / `chapter`) |
| `sboom_ha.tv_action` | Отправить одну из пяти команд сопряжённому Sber TV с включённой опцией ТВ |

Для `tv_action` передайте один `device_id` строкой в `data`. Остальные сервисы принимают также список устройств.

## Изменение IP / переавторизация

- **Автоматически**: если mDNS в сети работает, смена IP лечится сама — discovery обновит адрес и перезагрузит интеграцию (в т.ч. для колонок, добавленных вручную: их entry «долечивается» до device-id при первом же discovery).
- **Из Repairs**: если колонка недоступна > 5 минут, в `Settings → System → Repairs` появляется issue с формой нового IP — соединение проверяется до применения, pair-токен сохраняется.
- **Вручную**: `Settings → Integrations → SBoom → ⋮ → Reconfigure`. PIN-токен сохраняется.
- **PIN-токен умер** (factory reset, переустановка) — service `sboom_ha.reauth`, затем нажать `+` на колонке. Автоматического reauth-триггера нет: локальный протокол не отличает отзыв токена от недоступности.

## Удаление интеграции

1. **Settings → Devices & Services → SBoom (LAN)** → меню entry (⋮) → **Delete**.
2. Если интеграция ставилась через HACS и больше не нужна: **HACS → SBoom (LAN)** → ⋮ → **Remove**, затем перезапустить Home Assistant.
3. На колонке ничего чистить не нужно: pair-токен, выданный при нажатии «+», хранится только в Home Assistant и умирает вместе с config entry. Кэш текстов песен (`.storage/sboom_ha_lyrics_*`) удаляется автоматически вместе с entry.

## Включение опциональных entity

Camera и диагностические sensors отключены по умолчанию (это тяжеловесные сущности). Чтобы их включить:

1. **Settings** → **Devices & Services** → найти ваш SberBoom → **N entities**
2. Включить нужные (они помечены как _disabled by default_)

## Иконка интеграции в HA UI

Brand-ассеты лежат прямо внутри интеграции: `custom_components/sboom_ha/brand/{icon,icon@2x}.png` (256×256 + 512×512, заимствованы из `custom_integrations/sberdevices` репо `home-assistant/brands`). Никаких PR в сторонние репозитории не требуется — это новый механизм HA **2026.3+** через [Brands Proxy API](https://developers.home-assistant.io/blog/2026/02/24/brands-proxy-api/): локальные иконки автоматически обслуживаются HA по `/api/brands/integration/sboom_ha/icon.png` и **имеют приоритет** над CDN.

> Note: HACS dashboard может временно показывать пустую иконку для интеграции — это [известная проблема HACS](https://github.com/hacs/integration/issues/5171). В самом Home Assistant (Settings → Integrations, карточка устройства) иконка отображается корректно.

## Зависимости

Устанавливаются Home Assistant'ом автоматически:

- `websockets >= 13.0` — WebSocket-клиент
- `Pillow >= 10.0` — рендер lyrics-кадров для camera entity (≈10 MB)
- `httpx >= 0.27` — HTTP-клиент для lyrics-провайдеров (Lrclib.net + NetEase) и Zvuk-каталога

### Внешние источники данных

Управление колонкой работает локально. За метаданными обращается сервер HA.
Внешние источники доступны без входа, кроме личных разделов Zvuk.

| Источник | Что берётся | Когда |
|---|---|---|
| **Профиль Zvuk** (`zvuk.com`) | библиотека, рекомендации, тексты, изменение плейлистов | только при подключении аккаунта |
| **[Lrclib.net](https://lrclib.net/)** | synced lyrics (`.lrc`) | primary lyrics для музыки с известным `track_id` и Bluetooth |
| **[lrc.red](https://lrc.red/)** | текст с временными метками слов | при открытии караоке с включёнными текстами, если нет готовой разметки |
| **NetEase Cloud Music** (`music.163.com`) | synced lyrics (`.lrc`) | fallback lyrics, если Lrclib не нашёл; отключается в Options |
| **[iTunes Search API](https://itunes.apple.com/search)** | обложка альбома | Bluetooth / радио (когда нет `track_id` из каталога Zvuk) |
| **[Deezer public API](https://api.deezer.com/search)** | обложка альбома | fallback после iTunes, тот же кейс |
| **Zvuk каталог + CDN** (`zvuk.com`, `cdn-image.zvuk.com`) | треки/альбомы/артисты/плейлисты для панели-браузера и сервиса `play_music`; обложки каталожных треков | drill-down браузер боковой панели + сервис `sboom_ha.play_music` + обложка для media_player, когда колонка играет из Zvuk |

Если ни один источник обложки не отдал результат — выводится **свободный (CC0) градиент**, стабильно-случайный по треку (см. `image_render.fallback_cover`).

## Известные ограничения

- **Lyrics доступны не для всех треков** — даже цепочка Lrclib → NetEase не покрывает 100% каталога. Для редких/новых треков sensor будет `not_found`.
- **Громкость / mute, изменённые физическими кнопками или голосом**, доезжают до HA с задержкой до `volume_poll_interval` (15 с по умолчанию). Команды из HA отражаются мгновенно (optimistic). Пушит ли колонка изменения громкости — вопрос открытый (research-доки противоречат друг другу); включите DEBUG-лог и поищите `state-push получен: volume=` — если появляется, откройте issue, поллинг можно будет ослабить.
- **Автоматического reauth нет** — протокол не отдаёт различимого признака «токен отвергнут» (см. раздел про переавторизацию).
- **WSS-соединение с колонкой не верифицирует сертификат** (`check_hostname=False`, `CERT_NONE`). Колонка предъявляет self-signed сертификат, для которого нет доверенной цепочки, поэтому проверка отключена — это осознанный трейдофф локальной интеграции. Практическое следствие: активный MITM в вашей локальной сети (например, ARP-spoofing) теоретически может перехватить pair-токен. Модель угроз — доверенная домашняя LAN; при недоверенной сети это следует учитывать. Пиннинг fingerprint'а на этапе pair (TOFU) — возможное будущее ужесточение.

## Troubleshooting

### Колонка не находится автоматически (mDNS / Wi-Fi AP isolation)

В разделе `Add Integration` колонка не появляется в списке "Discovered", и при попытке поиска через `_staros._tcp` тоже пусто? Скорее всего, ваш роутер блокирует multicast между клиентами.

**Типичные причины:**
- На Wi-Fi включена **AP/client isolation** (изоляция клиентов) — устройства не видят друг друга, mDNS-пакеты не доходят
- HA и колонка в **разных VLAN/SSID** (например, IoT-сеть отдельно от основной)
- Mesh-роутер режет multicast между нодами (часто бывает у TP-Link Deco, Asus AiMesh при некоторых настройках)
- HA в Docker без `host`-network — контейнеру не виден multicast-трафик

**Как проверить с HA-хоста:**
```bash
# Должно показать колонку. Если timeout — mDNS заблокирован
avahi-browse -rt _staros._tcp

# Прямой ping multicast-адреса. Колонка должна ответить
ping -c 3 224.0.0.251

# IP-скан если знаете подсеть. Открытый :20000 = ваша колонка
nmap -p 20000 --open 192.168.1.0/24
```

**Решения (в порядке предпочтения):**

1. **Ввести IP вручную.** `Settings → Devices & Services → Add Integration → SBoom (LAN)` → нет Zeroconf-баннера → форма попросит host. Узнайте IP колонки в роутере (DHCP-leases, обычно по имени `SberBoom-...`) и введите. Дальше — обычный pair-flow с нажатием `+`.

2. **Зафиксировать IP колонки в DHCP-резерве** — чтобы при смене не пришлось переконфигурировать. Если IP всё-таки сменится, у интеграции есть Reconfigure flow (см. ниже).

3. **Выключить AP/client isolation** на роутере (если для вашего use-case это безопасно) — тогда автообнаружение заработает и для будущих устройств тоже.

4. **HA в Docker** — запускать с `--network=host` или включить `homeassistant_zeroconf` репликатор.

После того как колонка добавлена по IP, push-обновления и WSS-связь работают без mDNS — он нужен только для discovery и автоматического реагирования на смену IP.

### Спиннер при добавлении колонки

Проверьте что:
- Колонка в той же подсети, что HA (или маршрутизация между подсетями работает)
- Порт 20000 открыт (`nc -zv <colonka-ip> 20000`)
- HA имеет доступ к интернету (для DNS, если используете hostname)

Включите DEBUG-логи:
```yaml
logger:
  logs:
    custom_components.sboom_ha: debug
```

### "pair_timeout" — кнопка `+` не была нажата

Таймаут — 120 секунд. Просто запустите ещё раз и нажмите быстрее.

### Lyrics не подгружаются

- Lrclib не покрывает все треки. Проверьте через curl: `curl 'https://lrclib.net/api/get?track_name=Sledgehammer&artist_name=Peter+Gabriel'`
- Камера показывает заглушку — значит для текущего трека нет synced lyrics

## Архитектура

```mermaid
flowchart LR
    subgraph HA["Home Assistant"]
        CF[config_flow.py]
        CO["coordinator<br/>push + poll fallback"]
        LM["lyrics_manager<br/>кэш + персист"]
        ENT["media_player • camera • sensor •<br/>binary_sensor • button • switch •<br/>number • select • device_tracker • calendar"]
        CF --> CO
        CO --> ENT
        CO --> LM
        ENT -.commands.-> CO
    end
    SPK[(SberBoom<br/>wss :20000<br/>TLS + бинарный TLV<br/>KeepAlive 25s)]
    LRC[(Lrclib.net → NetEase<br/>public API, без ключей)]
    CO <--> SPK
    LM --> LRC
```

### Локальный клиент и файлы интеграции

Сопряжение и управление колонкой работают локально без SberHome.
Home Assistant устанавливает [salute-client](https://pypi.org/project/salute-client/)
и `salute-mapper` по версиям из `manifest.json`. Повторное сопряжение
при обновлении не требуется.

Модуль `salute_client.sboom` содержит WebSocket-клиент, кодек TLV, модели,
парсеры и общий канал Cast. Путь `sboom_ha._tlv` сохранён для совместимости
с диагностическими скриптами.

Для тестов создайте отдельное окружение с Python 3.13 или 3.14.
Тесты подменяют модули Home Assistant, поэтому в этом окружении
устанавливайте только зависимости из `requirements-test.txt`.

```bash
python -m venv .venv-tests
source .venv-tests/bin/activate
python -m pip install -r requirements-test.txt
python -m pytest tests/ -q
ruff check custom_components/ tests/
```

При обновлении библиотек синхронизируйте версии в `requirements.txt` и
`custom_components/sboom_ha/manifest.json`. Проверьте совместимость с
SberHome и MQTT Bridge, поскольку все интеграции используют общее окружение
Home Assistant. Команда `python -m pytest tests/test_wheel_delivery.py`
проверяет версии и источники импорта.

| Файл в `custom_components/sboom_ha/` | Назначение |
|---|---|
| `__init__.py` | entry point, lifecycle, async_setup_entry/unload |
| `const.py` | константы протокола и enum'ы команд |
| `config_flow.py` | UI добавления (user + zeroconf + reconfigure + reauth) |
| `coordinator.py` | DataUpdateCoordinator + supervisor task |
| `lyrics_manager.py` | кэш/загрузка/персист текстов песен (выделен из координатора) |
| `_entity_base.py` | базовый класс с DeviceInfo |
| `helpers.py` | общие утилиты (track_position, lyrics_position, cover_url) |
| `media_player.py` | MediaPlayerEntity (device_class: speaker) |
| `camera.py` | Camera с MJPEG караоке-стримом (~5 FPS) |
| `sensor.py` | lyrics-сенсоры + декларативные сенсоры подсистем |
| `binary_sensor.py` | декларативные бинарные сенсоры подсистем |
| `device_tracker.py` | GPS-трекер колонки по Wi-Fi-геолокации |
| `calendar.py` | будильники/таймеры/напоминания колонки |
| `_schedule.py` | разбор расписания (iCalendar RRULE, таймеры, напоминания) |
| `device_trigger.py` | device-триггеры (события колонки в конструкторе) |
| `device_action.py` | device-действия (команды колонки в конструкторе) |
| `button.py` | Button entities (next/prev/play_pause/like/BT/...) |
| `number.py` | Number entity (volume) |
| `switch.py` | Switch entities (shuffle, mute) |
| `select.py` | Select entities (repeat, playback_speed) |
| `diagnostics.py` | Download diagnostics (с redaction токена/host) |
| `repairs.py` | Issue speaker_unreachable + flow исправления |
| `services.py` | Custom services (refresh_metadata, reauth, bluetooth_device) |
| `system_health.py` | Метрики в Settings → System → System Information |
| `lyrics_client.py` | цепочка lyrics-источников (Lrclib → NetEase) с retry |
| `salute_client.sboom.discovery` | Разбор объявления StarOS и кода модели |
| `salute_client.sboom.capabilities` | Проверка доступных источников и чтение показаний |
| `salute_client.sboom.iio` | Освещённость и температура процессора по TCP 30431 |
| `salute_client.sboom.hub` | Списки устройств Zigbee и Matter по TCP 4242 |
| `image_render.py` | PIL-рендер lyrics-кадров + idle-обложки |

## Диагностика мультирума

В выгрузке диагностики раздел `multiroom` различает подтверждённую стереопару и временный режим `MULTIROOM`. Для стереопары `position_delta_sec` показывает, на сколько секунд позиция этой колонки опережает позицию партнёра на общей шкале времени Home Assistant. Исходные позиции передаются с шагом в секунду, задержка доставки неизвестна. При несопоставимых данных поле `reason` объясняет отсутствие оценки. У временной группы нет подтверждённого состава и отметок начала и конца роспуска. Запросов к колонкам диагностика не отправляет.

## Изменения

См. [CHANGELOG.md](CHANGELOG.md).

## Contributions

Поиск, каталог и ссылки Zvuk обслуживает общий пакет `zvuk-client==1.1.0`. SBoom создаёт гостевой клиент и управляет устройством самостоятельно.

Issues и PR приветствуются. Перед PR:
- Код на Python 3.13+ (CI проверяет 3.13 и 3.14)
- Запустить pytest и Ruff в [тестовом окружении](#локальный-клиент-и-файлы-интеграции)
- Новая логика — с осмысленными тестами (каждый тест должен ловить реальную регрессию)
- Описать изменения в CHANGELOG.md

## Лицензия

MIT, см. [LICENSE](LICENSE).

## Disclaimer

Этот проект:
- **не аффилирован** с ПАО Сбербанк, SberDevices или любыми их дочерними структурами
- работает **только с теми колонками, которыми владеет конечный пользователь** — авторизация требует физического нажатия кнопки `+` на корпусе устройства
- предоставляется **AS-IS, без гарантий**: SberDevices может в любой момент изменить протокол в новом firmware, и интеграция перестанет работать до обновления адаптера
- управляет колонкой по локальной сети без личных токенов Сбера и не выдаёт себя за официальное приложение

Если вы считаете что этот проект нарушает чьи-то права — откройте issue или напишите автору. Мы обязательно прислушаемся.

## Полезные ссылки
[Telegram](https://t.me/+k_w9uO0h73FkNjJi) c обсуждением этой и других интеграций

### Атрибуция внешних источников данных

- Знак [Zvuk](https://zvuk.com/favicon.ico) обозначает музыкальный сервис. Идеи по работе с публичным каталогом, автоподбором и караоке взяты из [zvuk-desktop](https://github.com/Corvych/zvuk-desktop). Реализация для SBoom написана отдельно.
- Разметку слов для караоке предоставляет [lrc.red](https://lrc.red/).

- **Lyrics**: [Lrclib.net](https://lrclib.net/) (primary) — open-source community-проект — и [NetEase Cloud Music](https://music.163.com/) public search/lyric API (fallback). Оба сервиса не аффилированы с Sber.
- **Обложки Bluetooth/радио**: [iTunes Search API](https://itunes.apple.com/search) → fallback [Deezer public API](https://api.deezer.com/search). Без авторизации.
- **Zvuk-каталог и обложки** для боковой панели-браузера и сервиса `sboom_ha.play_music`: публичное HTTP API `zvuk.com` + CDN `cdn-image.zvuk.com`. Аналогично тому, как их использует веб-плеер `zvuk.com` в браузере.

Публичный каталог и базовое караоке доступны без входа. Для личной музыки можно [подключить Zvuk](#личная-библиотека-по-желанию).


### Совместимость с голосовыми командами SberHome

С **SBoom 0.41.0+** и **SberHome 6.6.0+** нативный TTS и голосовые команды
SberHome используют общее соединение с колонкой. SBoom сохраняет свой единственный
WebSocket, опрос состояния, push-уведомления и локальное управление. Закрытие
логического канала SberHome не отключает SBoom.

SberHome проверяет сертификат колонки и самостоятельно получает JWT через
Сбер ID. SBoom не сохраняет JWT интеграции SberHome. PIN SBoom используется только
для его локальных команд. Без установленного SBoom SberHome работает напрямую
по JWT, дополнительное сопряжение кнопкой «+» не требуется.

Для сочетания SBoom 0.40.x / SberHome 6.5.1+ сохранена временная аренда сокета
на время голосовой команды с последующим автоматическим восстановлением.
При ошибке общего канала SberHome не повторяет команду другим транспортом:
колонка могла её уже выполнить.
