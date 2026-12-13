/** Только физическая колонка. Пустой device_ids у SberHome означает все колонки. */
export async function speechTargets(hass, speakers, targets = speakers) {
  if (!hass?.services?.sberhome?.tts_send) return [];
  const [inventory, status, audio] = await Promise.all([
    hass.callWS({ type: "sberhome/get_devices" }),
    hass.callWS({ type: "sberhome/tts_surrogate/status" }),
    // У старых версий нет отдельной проверки готовности голосового транспорта.
    hass.callWS({ type: "sberhome/voice/status" }).catch(error => {
      if (error?.code === "unknown_command") return null;
      throw error;
    }),
  ]);
  if (status.mode !== "native" || (audio !== null && !audio?.loaded)) return [];
  const voice = status.homes.flatMap(home => home.speakers || []);
  const readiness = audio?.homes.flatMap(home => home.speakers || []);
  const devices = inventory.devices.filter(d => d.category === "sber_speaker");
  const matches = [];
  for (const { serial, entry_id } of speakers) {
    if (!entry_id || typeof serial !== "string" || !serial.trim() ||
        targets.filter(s => s.serial === serial).length !== 1) continue;
    const hardware = devices.filter(d => d.serial_number === serial);
    if (hardware.length !== 1) continue;
    const uid = hardware[0].device_id;
    if (typeof uid !== "string" || !uid.trim() ||
        devices.filter(d => d.device_id === uid).length !== 1) continue;
    const endpoint = voice.filter(s => s.id === uid);
    if (endpoint.length !== 1) continue;
    const routes = readiness?.filter(s => s.id === uid);
    const available = !routes || (routes.length === 1 && routes[0].available === true);
    matches.push({ entry_id, uid, online: endpoint[0].online, available: available && endpoint[0].online !== false });
  }
  return matches;
}
