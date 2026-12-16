import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL(
  "../../custom_components/sboom_ha/www/components/sboom-account.js", import.meta.url
), "utf8").replace(/^import .*;/gm, "");
const linked = { connected: true, expired: false, revision: "a1" };
const guest = { connected: false, expired: false, revision: "" };

function setup(reply = () => ({}), account = linked) {
  const calls = [];
  const html = (parts, ...values) => parts.map((p, i) => p +
    (typeof values[i] === "function" ? "" : values[i] ?? "")).join("");
  let View;
  vm.runInNewContext(source, {
    customElements: { get() {}, define: (_, type) => { View = type; } },
    LitElement: class extends EventTarget { disconnectedCallback() {} },
    html, css: html, nothing: "", CustomEvent, choiceStyles: "",
  });
  const input = { value: "" };
  const view = Object.assign(new View(), {
    account,
    renderRoot: { querySelector: () => input },
    hass: {
      user: { id: "owner" },
      callWS: async message => { calls.push({ ...message }); return reply(message); },
      callApi: async (method, path, body) => {
        calls.push({ method, path, ...body });
        return reply(body);
      },
    },
  });
  view.willUpdate(new Map([["account", undefined], ["hass", undefined]]));
  return { view, input, calls };
}

function listen(view, name) {
  const details = [];
  view.addEventListener("sboom-account-" + name, event => {
    assert.ok(event.bubbles && event.composed);
    details.push(event.detail);
  });
  return details;
}

test("Guest connects explicitly over HTTP, immediately clears the input, emits only status", async () => {
  const { view, input, calls } = setup(() => linked, guest);
  assert.match(view.render(), /href="https:\/\/zvuk.com\/api\/tiny\/profile"/);
  assert.match(view.render(), /target="_blank" rel="noopener noreferrer"/);
  assert.match(view.render(), /type="password" autocomplete="off"/);
  assert.match(view.render(), /Мой поток/);
  assert.match(view.render(), /Для вас/);
  assert.deepEqual(calls, []);
  const changes = listen(view, "changed");
  input.value = " sample ";
  const pending = view._connect();
  assert.equal(input.value, "");
  await pending;
  assert.deepEqual(calls, [{ method: "POST", path: "sboom_ha/zvuk/account", token: "sample", revision: "" }]);
  assert.deepEqual({ ...changes[0] }, linked);
  assert.doesNotMatch(view.render(), /sample/);
});

test("Expired token can be replaced, raw failures never reach the user", async () => {
  const { view, input, calls } = setup(() => { throw Error("sample"); }, { ...linked, expired: true });
  const changes = listen(view, "changed");
  input.value = "sample";
  await view._connect();
  assert.equal(input.value, "");
  assert.equal(calls[0].revision, "a1");
  assert.deepEqual(changes, [null]);
  assert.match(view.render(), /role="alert"/);
  assert.doesNotMatch(view.render(), /sample/);
});

test("Switching HA user clears private data and ignores stale replies", async () => {
  let resolve;
  const { view, input } = setup(() => new Promise(done => { resolve = done; }));
  const pending = view._loadLists("recommendations");
  input.value = "sample";
  view._playlist = { id: "8", title: "Приватный", tracks: [] };
  const before = view.hass;
  view.hass = { ...before, user: { id: "guest" } };
  view.willUpdate(new Map([["hass", before]]));
  resolve({ playlists: [{ id: "8", title: "Приватный" }] });
  await pending;
  assert.equal(input.value, "");
  assert.doesNotMatch(view.render(), /Приватный/);
  assert.equal(view._playlist, null);
  assert.equal(view._lists, null);
  assert.ok(!view._busy);
});

const playlist = {
  id: "8", title: "Песни", owned: true, next_offset: null,
  tracks: [{ id: "1", position: 1 }, { id: "2", position: 3 }, { id: "1", position: 4 }],
  edit_ids: ["1", "3", "2", "1", "4"], edit_revision: "p1",
};

test("Reorder and remove by position preserve duplicate and invisible IDs", async () => {
  const { view, calls } = setup(() => playlist);
  await view._open("8");
  view._edit();
  view._move(0, 2);
  view._move(3, null);
  assert.equal(calls.length, 1);
  await view._save();
  assert.deepEqual({ ...calls[1], track_ids: [...calls[1].track_ids] }, {
    type: "sboom/account", revision: "a1", action: "update", content_id: "8",
    track_ids: ["2", "3", "1", "4"], edit_revision: "p1",
  });
});

test("Read-only, incomplete or inconsistent playlists cannot become editable", async () => {
  for (const patch of [
    { owned: false }, { edit_ids: undefined }, { edit_revision: "" }, { next_offset: 50 },
    { edit_ids: ["3", "1"] }, { tracks: [playlist.tracks[0], playlist.tracks[0]] },
  ]) {
    const { view, calls } = setup(() => ({ ...playlist, ...patch }));
    await view._open("8");
    view._edit();
    assert.equal(view._draft, null);
    assert.equal(calls.length, 1);
  }
});

test("Pagination uses source offsets and keeps duplicate tracks", async () => {
  const { view, calls } = setup(request => request.offset
    ? { ...playlist, tracks: playlist.tracks.slice(1) }
    : { ...playlist, tracks: playlist.tracks.slice(0, 1), next_offset: 2 });
  await view._open("8");
  await view._open("8", view._playlist.next_offset);
  assert.equal(calls[1].offset, 2);
  assert.equal(view._playlist.tracks.length, 3);
  view._edit();
  assert.equal(view._draft.length, 5);
});

test("A change of playlist revision between pages cancels the unsafe edit", async () => {
  const { view } = setup(request => request.offset
    ? { ...playlist, edit_revision: "p2" }
    : { ...playlist, next_offset: 2 });
  await view._open("8");
  await view._open("8", 2);
  assert.equal(view._playlist, null);
  assert.match(view.render(), /Плейлист изменился/);
});

test("Changing account revision or removing the element clears the draft and password field", async () => {
  const { view, input } = setup(() => playlist);
  await view._open("8");
  view._edit();
  input.value = "sample";
  view.account = { ...linked, revision: "a2" };
  view.willUpdate(new Map([["account", linked]]));
  assert.equal(input.value, "");
  assert.equal(view._draft, null);
  assert.equal(view._playlist, null);
  input.value = "sample";
  view.disconnectedCallback();
  assert.equal(input.value, "");
});

const saved = { id: "7", title: "Сохранённый", owned: false };
const mine = { id: "8", title: "Мой", owned: true };
const lists = { playlists: [saved, mine, { id: "6" }] };
const titleEvent = value => ({ preventDefault() {}, currentTarget: { elements: { title: { value } } } });

test("Only owned playlists accept a track, and a successful addition clears the selection", async () => {
  const { view, calls } = setup(request => request.action === "playlists" ? lists : { id: "8" });
  const done = listen(view, "add-done");
  view.addTrackId = "1";
  await view._loadLists("playlists");
  assert.deepEqual(view._lists, [mine]);
  await view._add(saved);
  assert.equal(calls.length, 1);
  await view._add(mine);
  assert.deepEqual({ ...calls[1], track_ids: [...calls[1].track_ids] }, {
    type: "sboom/account", revision: "a1", action: "add", content_id: "8", track_ids: ["1"],
  });
  assert.deepEqual(done, [null]);
  view.addTrackId = null;
  view.willUpdate(new Map([["addTrackId", "1"]]));
  assert.match(view.render(), /Трек добавлен/);
  assert.equal(view._lists, null);
});

test("A missing status keeps the exit available and does not fetch playlists", () => {
  const { view, calls } = setup(undefined, null);
  view.addTrackId = "1";
  view.willUpdate(new Map([["addTrackId", null]]));
  assert.match(view.render(), /Отмена/);
  assert.match(view.render(), /Проверить/);
  assert.deepEqual(calls, []);
});

test("Leaving during playlist selection invalidates the reply and cannot restart the request", async () => {
  let resolve;
  const { view, calls } = setup(() => new Promise(done => { resolve = done; }));
  view.addTrackId = "1";
  const pending = view._loadLists("playlists");
  view.isConnected = false;
  view.disconnectedCallback();
  view.willUpdate(new Map([["_section", "playlists"]]));
  resolve(lists);
  await pending;
  assert.equal(view._lists, null);
  assert.equal(calls.length, 1);
});

test("Create with a selected track is one request, a blank name is refused", async () => {
  const { view, calls } = setup(() => ({ id: "8" }));
  const done = listen(view, "add-done");
  view.addTrackId = "1";
  view._show("create");
  await view._submitTitle(titleEvent("    "));
  assert.equal(calls.length, 0);
  await view._submitTitle(titleEvent("  Лето  "));
  assert.equal(calls.length, 1);
  assert.deepEqual({ ...calls[0], track_ids: [...calls[0].track_ids] }, {
    type: "sboom/account", revision: "a1", action: "create", title: "Лето", track_ids: ["1"],
  });
  assert.deepEqual(done, [null]);
});

test("Rename reopens the playlist, deletion requires confirmation", async () => {
  const { view, calls } = setup(request => request.action === "playlists" ? lists : playlist);
  await view._loadLists("playlists");
  await view._open("8");
  view._show("rename");
  await view._submitTitle(titleEvent("Новый"));
  assert.deepEqual(calls[2], {
    type: "sboom/account", revision: "a1", action: "rename", content_id: "8", title: "Новый",
  });
  assert.equal(calls[3].action, "playlist");
  await view._delete();
  assert.equal(calls.length, 4);
  view._show("delete");
  assert.match(view.render(), /Удалить навсегда/);
  await view._delete();
  assert.deepEqual(calls[4], { type: "sboom/account", revision: "a1", action: "delete", content_id: "8" });
  assert.equal(view._playlist, null);
  assert.ok(view._lists.every(item => item.id !== "8"));
});

test("Sync and disconnect are scoped to the current revision, confirmation is separate", async () => {
  const { view, calls } = setup(request => request.action === "sync" ? linked : guest);
  const changes = listen(view, "changed");
  await view._status("sync");
  view._show("disconnect");
  assert.match(view.render(), /Отключить и удалить/);
  assert.equal(calls.length, 1);
  await view._status("disconnect");
  assert.deepEqual(calls, [
    { type: "sboom/account", action: "sync", revision: "a1" },
    { type: "sboom/account", action: "disconnect", revision: "a1" },
  ]);
  assert.deepEqual(changes.map(item => ({ ...item })), [linked, guest]);
});

test("A service outage does not tell users their token is invalid", async () => {
  const { view, input } = setup(() => { throw { status: 503, body: { message: "private" } }; }, guest);
  input.value = "sample";
  await view._connect();
  assert.match(view.render(), /сейчас недоступен/);
  assert.doesNotMatch(view.render(), /private|sample/);
});

const profile = {
  name: "Лена", registered: "2020-05-01", avatar_url: "https://image.example/a.png",
  allow_explicit: false, is_active: true, counts: { tracks: 812, releases: 0 },
  synced_at: "2026-12-17T10:01:14Z", shared_entry_id: null,
};

test("Profile is loaded once per visible account, never for a guest, expired token or track picker", async () => {
  for (const account of [null, guest, { ...linked, expired: true }]) {
    const { view, calls } = setup(undefined, account);
    await view.updated(new Map());
    await view.updated(new Map([["refreshToken", 1]]));
    assert.deepEqual(calls, []);
    assert.doesNotMatch(view.render(), /Статистика|Скрытые|Настройки Звука|Профиль/);
  }
  const { view, calls } = setup(() => profile);
  view.addTrackId = "15";
  await view.updated(new Map());
  assert.deepEqual(calls, []);
  view.addTrackId = null;
  await view.updated(new Map([["addTrackId", "15"]]));
  await view.updated(new Map([["hass", view.hass]]));
  assert.deepEqual(calls, [{ type: "sboom/account", revision: "a1", action: "profile" }]);
  await view.updated(new Map([["refreshToken", 1]]));
  assert.equal(calls.length, 2);
});

test("Only known profile fields are shown, zero counts survive and unknown values stay absent", async () => {
  const { view } = setup(() => ({ ...profile, email: "private", phone: "secret", token: "token!" }));
  await view.updated(new Map());
  const header = view.render();
  assert.match(header, /Лена/);
  assert.match(header, /referrerpolicy="no-referrer"/);
  assert.match(header, /Треки.*812/s);
  assert.match(header, /Релизы.*0/s);
  assert.doesNotMatch(header, /Артисты|Профиль активен|private|secret|token!/);
  view._show("settings");
  assert.match(view.render(), /Профиль активен/);
  assert.match(view.render(), /18\+ скрыт/);
  assert.match(view.render(), /2020/);
  assert.doesNotMatch(view.render(), /Подписка|private|secret|token!/);
});

test("Loading profile never blocks sync or disconnect, stale replies cannot replace the fresh snapshot", async () => {
  const pending = [];
  const { view, calls } = setup(({ action }) => action === "profile"
    ? new Promise(resolve => pending.push(resolve)) : action === "sync" ? linked : guest);
  const original = view.updated(new Map());
  assert.ok(!view._busy);
  await view._status("sync");
  const latest = view.updated(new Map());
  pending[1]({ ...profile, subscription: "Премиум" });
  await latest;
  pending[0]({ name: "Старые данные" });
  await original;
  assert.match(view.render(), /Лена.*Премиум/s);
  assert.doesNotMatch(view.render(), /Старые данные/);
  const refresh = view.updated(new Map([["refreshToken", 1]]));
  await view._status("disconnect");
  pending[2](profile);
  await refresh;
  assert.doesNotMatch(view.render(), /Лена/);
  assert.deepEqual(calls.map(call => call.action), ["profile", "sync", "profile", "profile", "disconnect"]);
});

test("Private profile and panel are forgotten on user switch, relinking and element removal", async () => {
  for (const reason of ["user", "account", "disconnect"]) {
    let resolve;
    const { view } = setup(({ action }) => action === "profile"
      ? new Promise(done => { resolve = done; }) : { podcasts: [{ title: "Мой подкаст" }] });
    const first = view.updated(new Map());
    resolve(profile);
    await first;
    await view._loadPanel("podcasts");
    const pending = view.updated(new Map([["refreshToken", 1]]));
    if (reason === "user") {
      view.hass = { ...view.hass, user: { id: "another" } };
      view.willUpdate(new Map([["hass", null]]));
    } else if (reason === "account") {
      view.account = { ...linked, revision: "other" };
      view.willUpdate(new Map([["account", linked]]));
    } else {
      view.isConnected = false;
      view.disconnectedCallback();
    }
    resolve(profile);
    await pending;
    assert.doesNotMatch(view.render(), /Лена|Мой подкаст/);
    assert.equal(view._panel, null);
  }
});

test("Profile failure leaves account controls usable, disables sharing and retries only on request", async () => {
  let fail = true;
  const { view, calls } = setup(() => {
    if (fail) throw Error("secret");
    return profile;
  });
  view.hass.user.is_admin = true;
  view.shareEntryId = "left";
  await view.updated(new Map());
  await view.updated(new Map());
  assert.equal(calls.length, 1);
  assert.match(view.render(), /Повторить/);
  view._show("settings");
  assert.match(view.render(), /Отключить/);
  assert.doesNotMatch(view.render(), /secret|Настроить доступ/);
  fail = false;
  await view._loadProfile();
  assert.match(view.render(), /Настроить доступ/);
});

test("Profile session errors refresh the account binding, transient failures do not", async () => {
  for (const code of ["account_changed", "expired", "zvuk_error"]) {
    const { view } = setup(() => { throw { code, message: "private" }; });
    const changes = listen(view, "changed");
    await view.updated(new Map());
    assert.deepEqual(changes, code === "zvuk_error" ? [] : [null]);
    assert.doesNotMatch(view.render(), /private/);
  }
});

test("Creating and deleting a playlist refresh counts, independently from the playlist view", async () => {
  let count = 0;
  const { view, calls } = setup(({ action }) => {
    if (action === "profile") return { counts: { playlists: count } };
    if (action === "playlists") return { playlists: [] };
    if (action === "create") count++;
    if (action === "delete") count--;
    return playlist;
  });
  await view.updated(new Map());
  await view._loadLists("playlists");
  await view._submitTitle(titleEvent("Лето"));
  await view.updated(new Map());
  assert.equal(view._profileState.data.counts.playlists, 1);
  assert.equal(view._playlist.id, playlist.id);
  view._show("delete");
  await view._delete();
  await view.updated(new Map());
  assert.equal(view._profileState.data.counts.playlists, 0);
  assert.equal(calls.filter(call => call.action === "profile").length, 3);
});

test("Sharing requires an administrator, profile, explicit consent and the same selected speaker", async () => {
  const { view, calls } = setup(message => message.action === "profile"
    ? profile : { shared_entry_id: message.entry_id || null });
  view.shareEntryId = "left";
  view.shareEntryName = "Левая";
  await view.updated(new Map());
  view._show("settings");
  assert.doesNotMatch(view.render(), /доступ|Левая/);
  view._show("share");
  await view._share(true);
  view.hass.user.is_admin = true;
  view._show("settings");
  await view._share(true);
  view._show("share");
  assert.match(view.render(), /автоматизации.*скрывать.*Левая/s);
  view.shareEntryId = "right";
  await view._share(true);
  view.willUpdate(new Map([["shareEntryId", "left"]]));
  assert.equal(view._dialog, "settings");
  assert.equal(calls.length, 1);
  view._show("share");
  await view._share(true);
  assert.deepEqual(calls[1], {
    type: "sboom/account", revision: "a1", action: "share", enabled: true, entry_id: "right",
  });
  view.shareEntryId = null;
  assert.match(view.render(), /Отключить доступ/);
  assert.doesNotMatch(view.render(), /right|Левая/);
  await view._share(false);
  assert.deepEqual(calls[2], { type: "sboom/account", revision: "a1", action: "share", enabled: false });
  assert.match(view.render(), /выберите одну колонку/);
  assert.doesNotMatch(view.render(), /Настроить доступ/);
});

test("Statistics are on demand and partial social counters are not invented", async () => {
  const { view, calls } = setup(() => ({
    total: 18, unique: 8, followers: 0, following: null,
    tracks: [{ title: "Песня", count: 6 }], artists: [{ title: "Группа", count: 11 }],
  }));
  await view._loadPanel("statistics");
  assert.deepEqual(calls, [{ type: "sboom/account", revision: "a1", action: "statistics" }]);
  assert.match(view.render(), /Подписчики.*0.*Группа.*11.*Песня.*6/s);
  assert.doesNotMatch(view.render(), /Подписки|undefined|NaN/);
});

test("Unhiding tracks and artists keeps pagination complete without repeating the other group", async () => {
  const track = { id: "3", title: "Скрытый трек" };
  const artist = { id: "7", title: "Скрытый артист" };
  const { view, calls } = setup(({ offset }) => offset
    ? { tracks: [{ id: "8", title: "Далее" }], artists: [artist] }
    : { tracks: [track], artists: [artist], next_offset: 50 });
  await view._loadPanel("hidden");
  await view._remove("track", track);
  assert.doesNotMatch(view.render(), /Скрытый трек/);
  await view._loadPanel("hidden", view._panel.next_offset);
  assert.match(view.render(), /Далее/);
  assert.equal(view._panel.artists.length, 1);
  await view._remove("artist", artist);
  assert.doesNotMatch(view.render(), /Скрытый артист/);
  const common = { type: "sboom/account", revision: "a1" };
  assert.deepEqual(calls, [
    { ...common, action: "hidden" },
    { ...common, action: "hide", kind: "track", content_id: "3", enabled: false },
    { ...common, action: "hidden", offset: 49 },
    { ...common, action: "hide", kind: "artist", content_id: "7", enabled: false },
  ]);
});

test("Failure to remove a podcast keeps it visible, episodes never promise resume or start playing automatically", async () => {
  const podcast = { id: "42", title: "Говорим" };
  let fail = true;
  const { view, calls } = setup(({ action }) => {
    if (action === "podcasts") return { podcasts: [podcast] };
    if (action === "favorite" && fail) throw Error("private");
    return { episodes: [{ id: "6", title: "Выпуск", pt: "podcast", duration: 196 }] };
  });
  const play = listen(view, "play");
  await view._loadPanel("podcasts");
  await view._remove("podcast", podcast);
  assert.match(view.render(), /Говорим/);
  assert.doesNotMatch(view.render(), /private/);
  fail = false;
  await view._remove("podcast", podcast);
  assert.deepEqual(calls[2], {
    type: "sboom/account", revision: "a1", action: "favorite", kind: "podcast", content_id: "42", enabled: false,
  });
  assert.doesNotMatch(view.render(), /Говорим/);
  await view._loadPanel("episodes");
  assert.match(view.render(), /экспериментальн.*Выпуск.*3:16/s);
  assert.doesNotMatch(view.render(), /олжить|позици/);
  assert.deepEqual(play, []);
});

test("Only explicitly owned playlists with a known visibility can be published or hidden, after confirmation", async () => {
  const { view, calls } = setup();
  for (const list of [playlist, { ...playlist, is_public: null }, { ...playlist, owned: false, is_public: true }]) {
    view._playlist = list;
    view._show("visibility");
    await view._visibility();
    assert.doesNotMatch(view._playlistTools(), /Опубликовать|Скрыть/);
  }
  view._playlist = { ...playlist, is_public: false };
  view._show();
  await view._visibility();
  assert.deepEqual(calls, []);
  for (const enabled of [true, false]) {
    view._show("visibility");
    assert.match(view._playlistTools(), enabled ? /Опубликовать плейлист/ : /Скрыть плейлист/);
    await view._visibility();
    assert.deepEqual(calls.at(-1), {
      type: "sboom/account", revision: "a1", action: "visibility", content_id: "8", enabled,
    });
    assert.equal(view._playlist.is_public, enabled);
    assert.equal(view._dialog, "");
  }
});

test("Playlist actions target the selected track without playing it and stay hidden during editing", () => {
  const { view, calls } = setup();
  const actions = listen(view, "actions");
  const play = listen(view, "play");
  const tracks = playlist.tracks.map((track, i) => ({ ...track, title: "Трек " + i }));
  view._playlist = { ...playlist, tracks };
  assert.doesNotMatch(view._renderPlaylist(), /Действия с треком/);
  view.canOpenActions = true;
  const icon = view._icon;
  const triggers = [];
  view._icon = function (label, path, click, disabled) {
    if (label.startsWith("Действия с треком")) triggers.push(click);
    return icon.call(this, label, path, click, disabled);
  };
  assert.match(view._renderPlaylist(), /Действия с треком — Трек 2/);
  assert.equal(triggers.length, 3);
  triggers[2]();
  assert.deepEqual(actions, [tracks[2]]);
  assert.deepEqual(play, []);
  assert.deepEqual(calls, []);
  view._edit();
  assert.doesNotMatch(view._renderPlaylist(), /Действия с треком/);
});
