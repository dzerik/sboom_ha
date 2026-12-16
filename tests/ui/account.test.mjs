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
