"""Views of a single authenticated music account. No raw API records reach HA."""

from __future__ import annotations

from collections import Counter

from .zvuk_personal import PersonalAuthError, PersonalError

COLLECTIONS = {
    "track": "tracks",
    "artist": "artists",
    "release": "releases",
    "playlist": "playlists",
}
PROFILE_FIELDS = (
    "name",
    "avatar_url",
    "registered",
    "allow_explicit",
    "is_active",
    "subscription",
    "subscription_until",
)


def counts(record):
    data = record.get("library") or {}
    return {key: len(data[key]) for key in COLLECTIONS.values() if key in data}


async def profile(client, record):
    fields = await client.profile()
    data = record.get("library") or {}
    return {
        **{key: fields[key] for key in PROFILE_FIELDS if key in fields},
        "counts": {**counts(record), "history": len(data.get("history", []))},
        "synced_at": record.get("synced_at"),
        "shared_entry_id": record.get("shared_entry_id"),
    }


async def statistics(client):
    """Count each listen, including repeated plays, but each artist only once per play."""
    history = (await client.listening_history())[:100]
    plays = Counter(history)
    ids = list(plays)
    songs = {}
    for offset in range(0, len(ids), 50):
        for row in await client.get_tracks(ids[offset : offset + 50]):
            songs[str(row["id"])] = row

    artists = Counter()
    names = {}
    tracks = []
    for tid, count in plays.most_common():
        row = songs.get(tid)
        if not row:
            continue
        if row.get("title") and len(tracks) < 5:
            tracks.append({"title": row["title"], "count": count})
        credited = set()
        for artist in row.get("artists", []):
            title = artist.get("title")
            if not title:
                continue
            key = str(artist.get("id") or title)
            names[key] = title
            credited.add(key)
        for key in sorted(credited):
            artists[key] += count
    try:
        social = await client.social_counts()
    except PersonalAuthError:
        raise
    except PersonalError:
        social = {}
    return {
        "total": len(history),
        "unique": len(plays),
        "tracks": tracks,
        "artists": [{"title": names[key], "count": n} for key, n in artists.most_common(5)],
        "followers": social.get("followers"),
        "following": social.get("following"),
    }


async def hidden_page(client, offset):
    hidden = await client.hidden()
    result = {"next_offset": None}
    for kind in ("track", "artist"):
        key = COLLECTIONS[kind]
        ids = hidden[key][offset : offset + 50]
        if len(hidden[key]) > offset + 50:
            result["next_offset"] = offset + 50
        try:
            cards = await client.get_cards(kind, ids) if ids else []
        except PersonalAuthError:
            raise
        except PersonalError:
            cards = []
        found = {str(card["id"]): card for card in cards}
        result[key] = []
        for cid in ids:
            row = found.get(cid, {})
            label = "Трек" if kind == "track" else "Артист"
            people = row.get("artists") or []
            subtitle = ", ".join(a if isinstance(a, str) else a.get("title", "") for a in people)
            result[key].append(
                {"id": cid, "title": row.get("title") or f"{label} {cid}", "subtitle": subtitle}
            )
    return result


async def membership(client, record, kind, cid):
    """Collection and hidden list are independently mutable in Zvuk."""
    if kind == "podcast":
        following = await client.podcasts()
        saved = any(str(row["id"]) == cid for row in following["podcasts"])
    else:
        saved = cid in record["library"][COLLECTIONS[kind]]
    hidden = None
    if kind in {"track", "artist"}:
        try:
            hidden = cid in (await client.hidden())[COLLECTIONS[kind]]
        except PersonalAuthError:
            raise
        except PersonalError:
            pass
    return {"favorite": saved, "hidden": hidden}
