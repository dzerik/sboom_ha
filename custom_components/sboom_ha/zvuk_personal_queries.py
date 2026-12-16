"""Статические операции личного кабинета Звука. Значения передаются в variables."""

COLLECTION = """
query SBoomCollection {
  collection { tracks { id } artists { id } releases { id } playlists { id } }
  listeningHistory(limit: 100, offset: 0) { mediaContent { ... on Track { id } } }
}
"""

HIDDEN = """
query Hidden {
  hidden_collection { tracks { id } artists { id } }
}
"""

TRACKS = """
query Tracks($ids: [ID!]!) {
  getTracks(ids: $ids) {
    id title duration explicit hasFlac lyrics artists { id title }
    release { id title image { src palette } }
  }
}
"""

PLAYLIST_IDS = """
query SavedPlaylists { collection { playlists { id } } }
"""

# Без limit и offset Звук возвращает исходную последовательность.
# Для страницы подгружаем отдельно только данные нужных треков.
_PLAYLIST_FIELDS = "id title userId isPublic isDeleted trackCount image { src palette }"
PLAYLIST = f"""
query Playlist($ids: [ID!]!) {{
  getPlaylists(ids: $ids) {{ {_PLAYLIST_FIELDS} tracks {{ id }} }}
}}
"""
PLAYLISTS = f"""
query Playlists($ids: [ID!]!) {{
  getPlaylists(ids: $ids) {{ {_PLAYLIST_FIELDS} }}
}}
"""

CREATE = """
mutation Create($name: String!, $items: [PlaylistItem!]!) {
  playlist { create(name: $name, items: $items) }
}
"""
RENAME = """
mutation Rename($id: ID!, $name: String!) {
  playlist { rename(id: $id, name: $name) }
}
"""
ADD = """
mutation Add($id: ID!, $items: [PlaylistItem!]!) {
  playlist { addItems(id: $id, items: $items) }
}
"""
UPDATE = """
mutation Update($id: ID!, $items: [PlaylistItem!]!, $name: String!, $isPublic: Boolean!) {
  playlist { update(id: $id, items: $items, name: $name, isPublic: $isPublic) }
}
"""
DELETE = """
mutation Delete($id: ID!) { playlist { delete(id: $id) } }
"""
