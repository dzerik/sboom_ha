import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const pairId = "504644658c6af35ed0548beb";
const track = { id: "123", title: "Звёзды" };
const load = name => readFileSync(new URL(
  "../../custom_components/sboom_ha/www/components/sboom-" + name + ".js", import.meta.url
), "utf8").replace(/^import .*;|^await import\(.*;|^const _historyVersion = .*;|^export /gm, "");

function browse(reply = () => ({})) {
  const calls = [];
  let View;
  const html = (parts, ...values) => parts.map((p, i) => p +
    (typeof values[i] === "function" ? "" : values[i] ?? "")).join("");
  vm.runInNewContext(["target", "music", "queue-editor", "browse"].map(load).join("\n"), {
    customElements: {
      get: name => name === "sboom-karaoke" ? class {} : undefined,
      define: (_, type) => { View = type; },
    },
    LitElement: class extends EventTarget {}, html, css: html, nothing: "", CustomEvent,
    window: { matchMedia: () => ({ matches: true }) }, setTimeout: () => 1, clearTimeout() {},
  });
  const view = Object.assign(new View(), {
    entryId: "room", connected: true, track: { track_id: "123", title: track.title },
    currentTrackId: "123", tools: { favorites: [] },
    hass: {
      user: { id: "owner" },
      callWS: async msg => { calls.push({ ...msg }); return reply(msg); },
    },
  });
  return { view, calls };
}

test("Public shelves drill down without play, page by source offset and preserve back navigation", async () => {
  const item = { type: "playlist", id: "44", title: "Ночь" };
  const { view, calls } = browse(({ action, offset }) => {
    if (action === "discover") return { playlists: [item] };
    return { ...item, tracks: [offset ? track : { id: "22" }], next_offset: offset ? null : 3, total: 4 };
  });
  await view._section("discover");
  assert.match(view.render(), /sboom-tile/);
  await view._onTileOpen(item);
  assert.equal(view._active.kind, "playlist");
  assert.match(view.render(), /Ещё треки/);
  await view._page();
  assert.equal(calls.at(-1).offset, 3);
  assert.equal(view._active.data.tracks[1].id, "123");
  assert.doesNotMatch(view.render(), /Ещё треки/);
  view._pop();
  assert.equal(view._active.kind, "discover");
  assert.deepEqual(calls.map(c => c.action), ["discover", "playlist", "playlist"]);
});

test("Artists show genres, related artists and deduplicated discography", async () => {
  const { view, calls } = browse(msg => msg.type === "sboom/artist"
    ? { id: "1", genres: ["Рок"], related_artists: [{ id: "2" }], releases: [{ id: "3" }], cursor: "abc" }
    : { releases: [{ id: "3" }, { id: "4" }], cursor: "abc" });
  await view._drillArtist({ id: "1" });
  assert.match(view.render(), /Рок.*Похожие исполнители/s);
  await view._page();
  assert.equal(view._active.data.releases.length, 2);
  assert.equal(calls[1].cursor, "abc");
  assert.doesNotMatch(view.render(), /Ещё альбомы/);
});

test("Search recognizes shared links without automatic playback or falling back to text search", async () => {
  const { view, calls } = browse(msg => msg.action ? { ...track, type: "track", pt: "track" } : {});
  for (const url of ["https://share.zvuk.com/123", "zvukapp://track/123", "zvuk.com/track/123"]) {
    await view._runSearch(url);
    assert.deepEqual(calls.at(-1), { type: "sboom/music", action: "resolve", url });
    assert.match(view.render(), /sboom-track-row/);
  }
  await view._runSearch("Группа");
  assert.equal(calls.at(-1).type, "sboom/search");
  assert.equal(calls.length, 4);
});

test("Library requires intentional access and resets when switching HA user", async () => {
  const { view, calls } = browse(m => ({ connected: m.action === "library", tracks: [track] }));
  await view._section("queue");
  await view._section("discover");
  assert.ok(calls.every(m => m.action !== "library"));
  await view._section("library");
  assert.equal(calls.at(-1).section, "favorites");
  await view._library("history");
  assert.match(view.render(), /sboom-track-row/);
  await view._library("playlists", true);
  assert.equal(calls.at(-1).action, "disconnect_library");
  assert.match(view.render(), /sync_zvuk.py/);
  await view._library("playlists");
  const old = view.hass;
  view.hass = { ...old, user: { id: "someone" } };
  view.updated(new Map([["hass", old]]));
  assert.equal(view._active.kind, "queue");
  assert.doesNotMatch(view.render(), /sboom-track-row/);
});

test("Catalogue and automatic recommendations have distinct labels, including the stop action", async () => {
  const { view } = browse(() => ({ active: false, tracks: [] }));
  const root = view.render();
  assert.match(root, /<img[^>]+src="\/sboom_panel\/zvuk.png"[^>]+alt=""[^>]*>\s*Zvuk<\/button>/);
  assert.match(root, />Автоподбор<\/button>/);
  assert.doesNotMatch(root, />(Звук|Радио)<\/button>/);
  assert.match(view._row(track), /Включить автоподбор по треку/);
  await view._section("radio");
  assert.match(view.render(), /Включить автоподбор/);
  view._radio = { active: true, kind: "artist", title: "Радио по артисту", tracks: [] };
  assert.match(view.render(), /По артисту/);
  assert.doesNotMatch(view.render(), /радио/iu);
  view._radio = { active: true, kind: "queue", tracks: [], title: "Очередь HA" };
  assert.match(view.render(), /Отключить очередь/);
  assert.doesNotMatch(view.render(), /Отключить автоподбор|радио/iu);
  view._radio = { active: true, kind: "personal", tracks: [], title: "Мой поток" };
  assert.match(view.render(), /Отключить поток/);
  assert.doesNotMatch(view.render(), /радио/iu);
});

test("Radio scopes start, queue controls and stop to one target with safe pair replacement", async () => {
  const { view, calls } = browse(({ action }) => ({ active: action !== "stop", tracks: [track] }));
  Object.assign(view, { entryId: null, pairId, stereo: { stereo_playback_blocked: true } });
  await view._startRadio("track", "123");
  assert.equal(calls.length, 0);
  view.stereo.replace_track_id = "123";
  await view._startRadio("artist", "99");
  assert.deepEqual(calls[0], {
    type: "sboom/radio", pair_id: pairId, action: "start", kind: "artist", seed: "99", replace_track_id: "123",
  });
  assert.match(view.render(), /Отключить автоподбор/);
  await view._onOpen({ detail: { track } });
  assert.deepEqual(calls[1], { type: "sboom/radio", pair_id: pairId, action: "select", content_id: track.id });
  await view._radioCommand("stop");
  assert.doesNotMatch(view.render(), /Отключить автоподбор/);
  view.entryId = "room";
  await view._startRadio("wave");
  assert.equal(calls.length, 3);
});

test("Wave settings are numeric, activation and track changes refresh status but HA ticks do not", async () => {
  const { view, calls } = browse(() => ({ active: true, tracks: [track] }));
  await view._section("radio");
  assert.equal(calls[0].action, "status");
  view._queueFetched = true;
  view.updated(new Map([["hass", view.hass]]));
  assert.equal(calls.length, 1);
  view.currentTrackId = "7";
  view.updated(new Map([["currentTrackId", "123"]]));
  assert.equal(calls[1].action, "status");
  view._wave = { energy: 0.3, mood: 0.7, popular: 0 };
  await view._startRadio("wave");
  assert.deepEqual(calls.at(-1), {
    type: "sboom/radio", entry_id: "room", action: "start", kind: "wave", ...view._wave,
  });
});

test("Late replies from an old speaker or pair cannot replace any view or radio", async () => {
  const { promise, resolve } = Promise.withResolvers();
  const { view } = browse(msg => msg.type === "sboom/queue" ? { queue: [] } : promise);
  const old = [view._section("library"), view._startRadio("wave")];
  view.entryId = null;
  view.pairId = pairId;
  view.updated(new Map([["entryId", "room"], ["pairId", null]]));
  resolve({ connected: true, active: true, tracks: [track] });
  await Promise.all(old);
  assert.equal(view._active.kind, "queue");
  assert.ok(!view._radio?.active);
  assert.equal(view._radioBusy, false);
});

test("Karaoke receives position changes, catalogues ignore HA and playback ticks", async () => {
  const { view } = browse();
  view._queueFetched = true;
  const changed = new Map([["hass", view.hass], ["track", { ...view.track, position: 3 }]]);
  assert.equal(view.shouldUpdate(changed), false);
  await view._section("karaoke");
  assert.equal(view.shouldUpdate(changed), true);
  assert.match(view.render(), /sboom-karaoke/);
});

test("Library pages append by section, preserving previous collections", async () => {
  const { view, calls } = browse(m => m.offset ? {
    connected: true, tracks: [track], artists: [], next_offset: null,
  } : {
    connected: true, tracks: [{ id: "2" }], artists: [{ id: "8" }], next_offset: 50,
  });
  await view._section("library");
  assert.match(view.render(), /Показать ещё/);
  await view._page();
  assert.deepEqual(calls.at(-1), { type: "sboom/music", action: "library", section: "favorites", offset: 50 });
  assert.equal(view._active.data.artists[0].id, "8");
  assert.equal(view._active.data.tracks[1].id, "123");
  assert.doesNotMatch(view.render(), /Показать ещё/);
});

test("Leaving a section cancels its pending navigation", async () => {
  const query = Promise.withResolvers();
  const { view } = browse(() => query.promise);
  const old = view._onTileOpen({ type: "playlist", id: "12" });
  await view._section("favorites");
  query.resolve({ title: "Не показывать" });
  await old;
  assert.equal(view._active.kind, "favorites");
  assert.equal(view._navLoading, false);
});

test("Karaoke receives playback state, stereo and the selected target", async () => {
  const { view } = browse();
  await view._section("karaoke");
  assert.match(view.render(), /\.entryId=room[\s\S]*\.track=[\s\S]*\.stereo=[\s\S]*\.connected=true/);
});

test("Clearing a partial search during a library load doesn't strand a pending spinner", async () => {
  const wait = Promise.withResolvers();
  const { view } = browse(() => wait.promise);
  const library = view._section("library");
  view._onInput({ target: { value: "Пес" } });
  view._clearSearch();
  wait.resolve({ connected: true, tracks: [track] });
  await library;
  assert.equal(view._active.loading, false);
  assert.match(view.render(), /sboom-track-row/);
});

test("Radio highlights the playing track and scrolls inside its list only", async () => {
  const { view } = browse(() => ({ active: true, current_id: track.id, tracks: [track] }));
  await view._section("radio");
  const list = { offsetTop: 100, scrollTop: 0, clientHeight: 200 };
  const row = { offsetTop: 580, offsetHeight: 40, parentElement: list };
  view.renderRoot = { querySelector: () => row };
  view.updated(new Map([["_radio", { current_id: "88" }]]));
  assert.ok(list.scrollTop > 0 && list.scrollTop <= 480);
});

test("Radio status errors clear stale personal queues on access loss", async () => {
  const { view } = browse(() => { throw { code: "unauthorized", message: "Нет доступа" }; });
  view._radio = { active: true, tracks: [track] };
  await view._section("radio");
  assert.doesNotMatch(view.render(), /sboom-track-row/);
  assert.match(view.render(), /Нет доступа/);
});

test("Suggestions are only for short fragments, submitting always runs a full search", async () => {
  const { view, calls } = browse();
  await view._runSearch("AC", true);
  assert.equal(calls.at(-1).quick, true);
  await view._runSearch("AC");
  assert.ok(!calls.at(-1).quick);
  await view._runSearch("Highway", true);
  assert.ok(!calls.at(-1).quick);
});

test("Library snapshot can be deleted if metadata service fails", async () => {
  const { view } = browse(() => { throw new Error("Сеть недоступна"); });
  await view._section("library");
  assert.match(view._renderActive(), /Отключить библиотеку/);
});

test("Connecting and disconnecting a user invalidates the previous library and flow", async () => {
  const {view, calls} = browse(msg => msg.type === "sboom/account"
    ? {connected:true,revision:"session", expired:false}
    : msg.action === "personal" ? {active:true,kind:"personal",tracks:[track]} : {connected:true,tracks:[track]});
  await view._readAccount();
  assert.equal(view._account.connected, true);
  await view._section("library");
  assert.match(view.render(), /sboom-account/);
  await view._personalFlow();
  assert.equal(calls.at(-1).action, "personal");
  await view._accountChanged({connected:false, revision:"", expired:false});
  assert.equal(view._radio, null);
  const count=calls.length;
  await view._personalFlow();
  assert.equal(calls.length,count);
  view._cancelRequests();
  assert.equal(view._account,null);
});

test("Guest spoken search, detail, next page and explicit play keep the target", async () => {
  const book = { id: "14", title: "Земля", type: "book" };
  const { view, calls } = browse(({ action, offset }) => {
    if (action === "spoken_search") return { books: [book], podcasts: [] };
    return { ...book, items: [{ id: offset ? "46" : "45", pt: "podcast", title: "Глава" }],
      next_offset: offset ? null : 50 };
  });
  await view._section("spoken");
  await view._runSearch("земля");
  assert.equal(calls.at(-1).action, "spoken_search");
  assert.match(view.render(), /Земля/);
  await view._onTileOpen(book);
  assert.equal(calls.at(-1).action, "book");
  assert.match(view.render(), /Глава/);
  await view._page();
  assert.equal(calls.at(-1).offset, 50);
  assert.equal(calls.some(msg => msg.type === "sboom/play"), false);
  await view._playTrack(view._active.data.items[1]);
  const play = calls.find(msg => msg.type === "sboom/play");
  assert.equal(play.pt, "podcast");
  assert.equal(play.content_id, "46");
  view._pop();
  assert.equal(view._query, "земля");
  view._clearSearch();
  assert.doesNotMatch(view.render(), /Земля/);
});

test("Only a unique left speaker is suggested for an explicit pair grant", () => {
  const { view } = browse();
  view.targets = [{ entry_id:"left", name:"Левая" }, { entry_id:"right", name:"Правая" },
    { pair_id: pairId, members: [{entry_id:"right",channel:"right"}, {entry_id:"left",channel:"left"}] }];
  view.entryId = "right";
  assert.equal(view._sharingTarget.name, "Правая");
  view.entryId = null;
  view.pairId = pairId;
  assert.equal(view._sharingTarget.entry_id, "left");
  view.targets[2].members[0].channel = "left";
  assert.equal(view._sharingTarget, null);
  view.targets[2].members = [];
  assert.equal(view._sharingTarget, null);
});
