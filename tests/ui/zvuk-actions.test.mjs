import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

function fixture(reply = () => ({ favorite: false, hidden: false })) {
  const calls = [];
  let Actions;
  const html = (parts, ...values) => parts.map((p, i) => p +
    (typeof values[i] === "function" ? "" : values[i] ?? "")).join("");
  const code = readFileSync(new URL("../../custom_components/sboom_ha/www/components/sboom-zvuk-actions.js", import.meta.url),
    "utf8").replace(/^import .*;/gm, "");
  vm.runInNewContext(code, {
    customElements: { get: () => undefined, define: (_, type) => { Actions = type; } },
    LitElement: class extends EventTarget {}, html, css: html, nothing: "", CustomEvent,
  });
  const view = Object.assign(new Actions(), {
    hass: { user: { id: "one", is_admin: true }, callWS: async msg => { calls.push({ ...msg }); return reply(msg); } },
    account: { connected: true, revision: "user-1" }, item: { kind: "track", id: "123" },
  });
  return { view, calls };
}

test("Local HA favorite and remote changes do not share commands", async () => {
  const { view, calls } = fixture();
  await view._load();
  assert.match(view.render(), /В коллекцию Zvuk/);
  assert.match(view.render(), /Скрыть/);
  await view._change("favorite");
  assert.deepEqual(calls[1], { type: "sboom/account", revision: "user-1", action: "favorite",
    content_id: "123", kind: "track", enabled: true });
  assert.match(view.render(), /Убрать из Zvuk/);
  await view._change("hide");
  assert.equal(calls[2].action, "hide");
  assert.match(view.render(), /Вернуть/);
});

test("Guest, stale account and files without export grants cannot start a transfer", async () => {
  const { view, calls } = fixture();
  view.account.connected = false;
  await view._load();
  assert.equal(calls.length, 0);
  view.account.connected = true;
  await view._load();
  await view._change("export");
  assert.equal(calls.length, 1);
  view.account.revision = "user-2";
  await view._change("favorite");
  assert.equal(calls.length, 1);
});

test("Download carries the track ID but never a URL, and never overwrites", async () => {
  const { view, calls } = fixture(() => ({ favorite: true, export: { available: true } }));
  await view._load();
  assert.match(view.render(), /Скачать в HA/);
  await view._change("export");
  assert.deepEqual(calls[1], { type: "sboom/account", revision: "user-1", action: "export", content_id: "123" });
  await view._change("export");
  assert.equal(calls.length, 2);
  assert.match(view.render(), /файл в HA|Файл в HA/);
});

test("A late reply cannot paint another profile's preferences", async () => {
  let finish;
  const { view, calls } = fixture(() => new Promise(resolve => { finish = resolve; }));
  const pending = view._load();
  view.hass.user.id = "two";
  finish({ favorite: true, hidden: true });
  await pending;
  assert.doesNotMatch(view.render(), /Убрать из Zvuk|Вернуть/);
  await view._change("favorite");
  assert.equal(calls.length, 1);
});
