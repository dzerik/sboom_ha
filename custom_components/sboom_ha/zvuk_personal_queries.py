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

HISTORY = """
query History {
  listeningHistory(limit: 100, offset: 0) { mediaContent { __typename ... on Track { id } } }
}
"""

SOCIAL = """
query Social($id: ID!) {
  profiles(ids: [$id]) { id collectionItemData { likesCount } }
  follows(item: { itemType: profile, itemId: $id }) { followings { count } }
}
"""

PODCASTS = """
query Podcasts($count: Int!, $cursor: String) {
  paginatedCollection {
    podcasts(pagination: { first: $count, after: $cursor }) {
      items { id title authors { name } image { src } }
      page { endCursor hasNextPage }
    }
  }
}
"""

LISTENED = """
query Listened { getPlayState { episodes } }
"""

EPISODES = """
query Episodes($ids: [ID!]!) {
  getEpisodes(ids: $ids) { id title duration podcast { title } }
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

VISIBILITY = """
mutation Visibility($id: ID!, $isPublic: Boolean!) {
  playlist { setPublic(id: $id, isPublic: $isPublic) }
}
"""

SAVE = """
mutation Save($id: ID!, $type: CollectionItemType!) {
  collection { addItem(id: $id, type: $type) }
}
"""
UNSAVE = """
mutation Unsave($id: ID!, $type: CollectionItemType!) {
  collection { removeItem(id: $id, type: $type) }
}
"""
HIDE = """
mutation Hide($id: ID!, $type: CollectionItemType!) {
  hidden_collection { addItem(id: $id, type: $type) }
}
"""
UNHIDE = """
mutation Unhide($id: ID!, $type: CollectionItemType!) {
  hidden_collection { removeItem(id: $id, type: $type) }
}
"""
