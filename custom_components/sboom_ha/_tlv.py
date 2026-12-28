"""Совместимость со скриптами локальной диагностики, использующими sboom_ha._tlv."""

from salute_client.sboom._tlv import _read_varint, decode, decode_repeated, field, varint

__all__ = ["_read_varint", "decode", "decode_repeated", "field", "varint"]
