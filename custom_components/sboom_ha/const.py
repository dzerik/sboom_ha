"""Константы интеграции sboom_ha."""
from __future__ import annotations

DOMAIN = "sboom_ha"
DEFAULT_NAME = "SberBoom"

# Config entry keys
CONF_HOST = "host"
CONF_PORT = "port"
CONF_CLIENT_ID = "client_id"
CONF_CLIENT_NAME = "client_name"
CONF_PIN_ACCESS_TOKEN = "pin_access_token"

# Интервалы
RECONNECT_BACKOFF_SEC  = (1, 2, 5, 10, 30, 60)
# Сессия считается стабильной, только если прожила столько секунд — иначе
# reconnect-backoff не сбрасывается. Без этого flapping-соединение (connect
# проходит, но сразу рвётся) даёт вечный tight-loop реконнектов раз в 1-2 с,
# при котором порог недоступности никогда не срабатывает.
STABLE_SESSION_SEC = 30

# Столько подряд полностью неудачных poll-циклов при живом (на вид) сокете →
# принудительный reconnect: страховка от half-open, не пойманного WS ping.
POLL_FAILURES_BEFORE_RECONNECT = 2

PLAYBACK_SPEED_OPTIONS = ["0.5", "0.75", "1.0", "1.25", "1.5", "1.75", "2.0"]

# Конфиг entry
CONF_DEVICE_ID       = "device_id"
CONF_DEVICE_MODEL    = "device_model"
CONF_DEVICE_NAME     = "device_name"
CONF_DEVICE_FIRMWARE = "device_firmware"

# Public image CDN (без auth). Параметры: type=release|track|artist, id, size=NxN.
ZVUK_IMAGE_CDN = "https://cdn-image.zvuk.com/pic"
# Ключ hass.data для единственного разделяемого ZvukClient (services +
# websocket_api). Единственность инстанса держится на этой константе.
ZVUK_CLIENT_KEY = f"{DOMAIN}_zvuk_client"
COVER_SIZE = "600x600"

# Lyrics: сколько треков держим в LRU-кэше coordinator.
LYRICS_CACHE_MAX = 64

# ─── Опции (entry.options), редактируются через Options Flow ───
OPT_VOLUME_POLL_INTERVAL = "volume_poll_interval"      # секунды, default 15
OPT_AVAILABILITY_THRESHOLD = "availability_threshold"  # подряд неудач, default 3
OPT_KEEPALIVE_INTERVAL = "keepalive_interval"          # секунды, default 25
OPT_LYRICS_ENABLED = "lyrics_enabled"                  # bool, default True
OPT_LYRICS_OFFSET = "lyrics_offset"                    # сек, сдвиг лирики, default 0.0
OPT_LYRICS_NETEASE = "lyrics_netease_fallback"         # bool: NetEase как резерв, default True
OPT_KARAOKE_FILL = "karaoke_fill"                      # bool: посимвольная закраска строки, default False
OPT_ENABLE_TV_CONTROLS = "enable_tv_controls"          # bool, default False

# Караоке-стрим: интервал кадров при активном воспроизведении (5 FPS —
# достижимо после кэширования blur-фона и шрифтов; JPEG-encode 720p ~10-20 мс).
LYRICS_FRAME_INTERVAL_SEC = 0.2

# Default 15s — track changes приходят push-events через subscribe-stream
# (см. research/PROTOCOL.md); volume/mute добираем поллингом. Пушится ли
# громкость — вопрос открытый (research-доки противоречат друг другу),
# см. DEBUG-лог «state-push получен» в coordinator._handle_event.
DEFAULT_VOLUME_POLL_INTERVAL = 15
DEFAULT_AVAILABILITY_THRESHOLD = 3
DEFAULT_KEEPALIVE_INTERVAL = 25
DEFAULT_LYRICS_ENABLED = True
DEFAULT_LYRICS_OFFSET = 0.0
DEFAULT_LYRICS_NETEASE = True
DEFAULT_KARAOKE_FILL = False  # по умолчанию статичная строка (закраска — опционально)
