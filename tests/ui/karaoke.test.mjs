import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const pairId = "0123456789abcdef01234567";
const track = { track_id: "41", position_sec: 1, duration_sec: 180, playing: false };
const lyrics = {
  track_id: "41", offset: 0.25, source: "lrc.red",
  lines: [
    { start: 1, text: "Раз два", words: [
      { start: 1, end: 1.5, text: "Раз " }, { start: 2, end: 2.8, text: "два" },
    ] },
    { start: 4.1, text: "Три", words: [] },
  ],
};

function karaoke(callWS) {
  const component = file => readFileSync(
    new URL("../../custom_components/sboom_ha/www/components/" + file, import.meta.url), "utf8",
  ).replace(/^import .*;\s*$/gm, "").replace(/^export /gm, "");
  const registry = new Map(), timers = new Set();
  class Element extends EventTarget {
    isConnected = true;
    connectedCallback() {}
    disconnectedCallback() {}
    requestUpdate() {}
  }
  vm.runInNewContext(component("sboom-target.js") + "\n" + component("sboom-karaoke.js"), {
    LitElement: Element, css: () => "", html: (strings, ...values) => strings.join(" ") + values.flat().join(" "),
    nothing: "", window: { matchMedia: () => ({ matches: true }) },
    customElements: { get: tag => registry.get(tag), define: (tag, cls) => registry.set(tag, cls) },
    Date: { now: () => 100000 }, setTimeout: fn => { timers.add(fn); return fn; },
    clearTimeout: fn => timers.delete(fn),
  });
  const view = new (registry.get("sboom-karaoke"))();
  Object.assign(view, { entryId: "room", track, hass: { callWS }, connected: true });
  const update = async () => {
    view.willUpdate(new Map());
    await new Promise(setImmediate);
    view.updated(new Map());
  };
  return { view, update, timers };
}

test("A late reply for another speaker cannot overwrite the pair's lyrics", async () => {
  let resolve;
  const calls = [];
  const { view, update } = karaoke(msg => {
    calls.push({ ...msg });
    return msg.entry_id ? new Promise(done => { resolve = done; }) : Promise.resolve(lyrics);
  });
  await update();
  view.entryId = null;
  view.pairId = pairId;
  await update();
  resolve({ ...lyrics, source: "old" });
  view.track = { ...track, position_sec: 90 };
  await update();
  assert.equal(view._result.source, "lrc.red");
  assert.deepEqual(calls, [
    { type: "sboom/lyrics", track_id: "41", entry_id: "room" },
    { type: "sboom/lyrics", track_id: "41", pair_id: pairId },
  ]);
});

test("Seeking uses the pair's control id, whole seconds and lyrics offset", async () => {
  const calls = [];
  const { view, update } = karaoke(async msg => {
    if (msg.type === "sboom/lyrics") return lyrics;
    calls.push({ ...msg });
  });
  view.entryId = null;
  view.pairId = pairId;
  view.stereo = { control_track_id: "41" };
  await update();
  await view._seek(lyrics.lines[1]);
  await view._seek({ start: null });
  view.stereo = { control_track_id: "88" };
  await view._seek(lyrics.lines[1]);
  view.stereo = { control_track_id: "41" };
  view.track = { ...track, track_id: "5" };
  await view._seek(lyrics.lines[1]);
  assert.deepEqual(calls, [
    { type: "sboom/command", action: "seek", pair_id: pairId, track_id: "41", value: 3 },
  ]);
});

test("Playback clock respects gaps, speed, HA timestamp and pause", async () => {
  const { view, update, timers } = karaoke(async () => lyrics);
  view.track = { ...track, received_ts_ms: 99500, position_ts_ms: 200000, playback_speed: 2 };
  await update();
  assert.equal(view._position(), 1.25);
  assert.deepEqual([...view._activeWords(lyrics.lines[0], 1.25)], [0]);
  assert.deepEqual([...view._activeWords(lyrics.lines[0], 1.5)], []);
  view.track = { ...view.track, playing: true };
  await update();
  assert.equal(view._position(), 2.25);
  assert.deepEqual([...view._activeWords(lyrics.lines[0], view._position())], [1]);
  assert.equal(timers.size, 1);
  view.disconnectedCallback();
  assert.equal(timers.size, 0);
});

test("Scroll stays inside the lyrics pane and can be suspended", async () => {
  const { view, update } = karaoke(async () => lyrics);
  await update();
  const calls = [];
  const pane = { clientHeight: 200, scrollTo: options => calls.push({ ...options }) };
  const row = { offsetTop: 500, offsetHeight: 60 };
  view._center(pane, row);
  view._pauseFollow();
  view._center(pane, row);
  assert.deepEqual(calls, [{ top: 430, behavior: "auto" }]);
});

test("Disconnect, ambiguous target or a missing track clear lyrics without querying", async () => {
  let requests = 0;
  const { view, update } = karaoke(async () => { requests++; return lyrics; });
  await update();
  view.connected = false;
  await update();
  assert.equal(view._result, null);
  view.connected = true;
  view.pairId = pairId;
  await update();
  view.entryId = null;
  view.track = null;
  await update();
  assert.equal(requests, 1);
});

test("An unavailable source can be retried and an obsolete answer cannot be played", async () => {
  let requests = 0;
  const { view, update } = karaoke(async () => {
    if (++requests === 1) throw Error("offline");
    return { ...lyrics, track_id: "5" };
  });
  await update();
  assert.match(view.render(), /Повторить/);
  await view._load();
  assert.equal(view._result, null);
  assert.equal(requests, 2);
});

test("Negative offset cannot leave a ticking clock past the end of playback", async () => {
  const { view, update, timers } = karaoke(async () => ({ ...lyrics, offset: -0.75 }));
  view.track = { ...track, position_sec: 2, duration_sec: 2, playing: true };
  await update();
  assert.equal(view._position(), 1.25);
  assert.equal(timers.size, 0);
});

test("A pending local fallback is retried once and cancelled on a changed target", async () => {
  let count = 0;
  const { view, update, timers } = karaoke(async () => {
    count++;
    return { ...lyrics, source: "pending", lines: [] };
  });
  await update();
  assert.equal(timers.size, 1);
  await [...timers][0]();
  assert.equal(count, 2);
  assert.equal(timers.size, 1);
  view.connected = false;
  await update();
  assert.equal(timers.size, 0);
});

test("A new source in the same pair invalidates a seek and the pending lyrics", async () => {
  let count = 0;
  const { view, update } = karaoke(async () => ({ ...lyrics, offset: ++count }));
  view.entryId = null;
  view.pairId = pairId;
  view.stereo = { control_track_id: "41", source_entry_id: "A" };
  await update();
  view.stereo = { control_track_id: "41", source_entry_id: "B" };
  await view._seek(lyrics.lines[0]);
  assert.equal(count, 1);
  await update();
  assert.equal(view._result.offset, 2);
});
