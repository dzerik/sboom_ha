import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL(
  "../../custom_components/sboom_ha/www/components/sboom-queue-editor.js", import.meta.url
), "utf8").replace(/^import .*;|^export /gm, "");
const track = id => ({ id: String(id), title: "Трек " + id });

function fixture() {
  const calls = [];
  const view = {
    _radio: {
      active: true, tracks: [10, 20, 30, 40].map(track), current_index: 1, revision: "v1",
    },
    _radioCommand: (action, options) => calls.push({ action, ...options }),
    _more: () => "",
  };
  const handlers = { click: [], open: [] };
  const html = (parts, ...values) => parts.map((p, i) => {
    const value = values[i];
    if (typeof value !== "function") return p + (value ?? "");
    const type = p.match(/@(click|open)=$/)[1];
    return p + (handlers[type].push(value) - 1);
  }).join("");
  const { renderQueueActions, renderQueueEditor } = vm.runInNewContext(
    source + "\n({ renderQueueActions, renderQueueEditor })", { html, css: html, nothing: "" }
  );
  return { view, calls, handlers, renderQueueActions, renderQueueEditor };
}

test("Catalogue choices enqueue track ids, never the active album or a playback command", () => {
  const { view, calls, handlers, renderQueueActions } = fixture();
  for (const invalid of [{ id: "bad" }, { id: 1, pt: "artist" }, { id: "2", kind: "release" }]) {
    assert.equal(renderQueueActions(view, invalid), "");
  }
  const output = renderQueueActions(view, { track_id: 7, release_id: 23, title: "Огонь" });
  assert.match(output, /Добавить в очередь · Огонь/);
  assert.match(output, /Добавить следующим/);
  assert.match(output, /В конец очереди/);
  let open = false;
  const dialog = { showModal() { open = true; }, close() { open = false; } };
  const event = { currentTarget: { nextElementSibling: dialog, closest: () => dialog } };
  assert.match(output, /Подключите Звук в Моей библиотеке/);
  const [show, next, end, playlist, cancel] = handlers.click;
  playlist(event);
  show(event);
  assert.equal(open, true);
  cancel(event);
  assert.equal(open, false);
  assert.equal(calls.length, 0);
  show(event);
  next(event);
  assert.equal(open, false);
  show(event);
  end(event);
  assert.deepEqual(calls, [
    { action: "enqueue", content_id: "7", position: "next" },
    { action: "enqueue", content_id: "7", position: "end" },
  ]);
});

test("Connected users can add directly to a playlist without changing playback", () => {
  const { view, calls, handlers, renderQueueActions } = fixture();
  view._account = { connected: true };
  let closed = false;
  const dialog = { close() { closed = true; } };
  view._openAddTrack = id => { assert.equal(closed, true); calls.push(id); };
  const output = renderQueueActions(view, track(55));
  assert.match(output, /В плейлист Звука/);
  assert.doesNotMatch(output, /Подключите Звук/);
  handlers.click[3]({ currentTarget: { closest: () => dialog } });
  assert.deepEqual(calls, ["55"]);
});

test("Editor uses absolute indices and a version for every mutation", () => {
  const { view, calls, handlers, renderQueueEditor } = fixture();
  const output = renderQueueEditor(view);
  assert.match(output, /Уже звучали · 1/);
  assert.match(output, /Очередь HA · 2/);
  assert.doesNotMatch(output, /Удалить из очереди · Трек [12]0/);
  assert.match(output, /Удалить из очереди · Трек 30/);
  const invoke = name => {
    const control = output.split("<button").find(part => part.split("</button>")[0].includes(name));
    handlers.click[control.match(/@click=(\d+)/)[1]]();
  };
  invoke("Переместить ниже · Трек 30");
  invoke("Удалить из очереди · Трек 30");
  invoke("Переместить выше · Трек 40");
  invoke("Очистить очередь");
  assert.deepEqual(calls, [
    { action: "move", content_id: "30", to_index: 3, revision: "v1" },
    { action: "remove", content_id: "30", revision: "v1" },
    { action: "move", content_id: "40", to_index: 2, revision: "v1" },
    { action: "clear", revision: "v1" },
  ]);
});

test("Managed rows intercept open and ignore clicks on active or replaced rows", () => {
  const { view, calls, handlers, renderQueueEditor } = fixture();
  renderQueueEditor(view);
  let intercepted = 0;
  const click = (row, selected) => handlers.open[row]({
    stopPropagation() { intercepted++; }, detail: { track: selected },
  });
  const { tracks } = view._radio;
  click(1, tracks[1]);
  click(2, tracks[3]);
  click(2, tracks[2]);
  assert.equal(intercepted, 3);
  assert.deepEqual(calls, [{ action: "select", content_id: "30", revision: "v1" }]);
});

test("Unavailable players and native queues cannot trigger managed actions", () => {
  const { view, calls, handlers, renderQueueEditor } = fixture();
  view.connected = false;
  renderQueueEditor(view);
  handlers.click.forEach(fn => fn());
  assert.equal(calls.length, 0);
  view._radio = { active: false, tracks: [track(1)] };
  assert.equal(renderQueueEditor(view), "");
});
