/** Точный адрес каталога Звука и адрес HA используются и в YAML, и для запуска. */
export function musicItem(item, kind = item.pt || item.kind || "track") {
  const id = String(item.id ?? item.track_id ?? "");
  if (!/^\d{1,64}$/.test(id) || !["track", "artist", "release", "playlist", "podcast", "abook"].includes(kind)) {
    return null;
  }
  const artists = Array.isArray(item.artists) ? item.artists
    .map(a => typeof a === "string" ? a : a?.title || a?.name).filter(Boolean).join(", ") : item.artists;
  return {
    id, kind,
    title: String(item.title || id).slice(0, 256),
    subtitle: String(item.subtitle || item.artist || artists || "").slice(0, 256),
  };
}

export function playData(item, deviceId) {
  const content = musicItem(item);
  if (!content || typeof deviceId !== "string" || !deviceId.trim()) return null;
  return { device_id: deviceId, kind: content.kind, id: content.id };
}

export async function playOnDevice(hass, target, item, deviceId, stillSelected) {
  const data = playData(item, deviceId);
  if (!data || !target) return false;
  const latest = await hass.callWS({ type: "sboom/tools", ...target });
  if (!stillSelected()) return false;
  if (!latest.connected || data.device_id !== latest.device_id) {
    throw new Error("Устройство недоступно или изменилось. Выберите его заново.");
  }
  await hass.callService("sboom_ha", "play_music", data);
  return true;
}

export const weekdays = { mon: "Пн", tue: "Вт", wed: "Ср", thu: "Чт", fri: "Пт", sat: "Сб", sun: "Вс" };

export function musicYaml(item, deviceId, time = null, days = []) {
  const data = playData(item, deviceId);
  if (!data) return "";
  const action = [
    "action: sboom_ha.play_music", "data:",
    ...Object.entries(data).map(([key, value]) => `  ${key}: ${JSON.stringify(value)}`),
  ].join("\n");
  if (time === null) return action;
  const selected = Object.keys(weekdays).filter(day => days.includes(day));
  if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time) || !selected.length) return "";
  return [
    `alias: ${JSON.stringify("Музыка · " + item.title)}`,
    "triggers:", "  - trigger: time", `    at: "${time}:00"`,
    "conditions:", "  - condition: time", `    weekday: [${selected.join(", ")}]`,
    "actions:", "  - " + action.replaceAll("\n", "\n    "), "mode: single",
  ].join("\n");
}
