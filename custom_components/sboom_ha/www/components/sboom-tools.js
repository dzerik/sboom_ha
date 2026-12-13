/** Общая полоса под плеером. Отсчёт локальный, паузу в назначенный срок делает HA. */
import { LitElement, html, css, nothing } from "../lit-base.js";
import { choiceStyles } from "./sboom-tokens.css.js";
import { targetFields } from "./sboom-target.js";
import { speechTargets } from "./sboom-speech.js";
import { playData, playOnDevice } from "./sboom-music.js";

const profiles = { day: "День", night: "Ночь", kids: "Дети" };
const eventLabels = { alarm: "Будильник", timer: "Таймер", reminder: "Напоминание", sleep: "Сон" };
const sections = {
  sleep: ["Сон", "M20 14a9 9 0 0 1-10-10 9 9 0 1 0 10 10Z"],
  volume: ["Профили", "M4 13v-2m4 7V6m4 15V3m4 15V6m4 7v-2"],
  speech: ["Речь", "M5 18H3V5h18v13h-9l-5 4v-4zM7 10h10m-10 4h6"],
  status: ["Связь", "M2 9a15 15 0 0 1 20 0M5 13a10 10 0 0 1 14 0m-11 4a6 6 0 0 1 8 0m-4 3v.2"],
};

export function countdown(ms) {
  const sec = Math.max(0, Math.ceil(ms / 1000));
  const pad = n => String(n).padStart(2, "0");
  return [sec >= 3600 ? Math.floor(sec / 3600) : null, pad(Math.floor(sec / 60) % 60), pad(sec % 60)]
    .filter(n => n !== null).join(":");
}

class SboomTools extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false }, state: { attribute: false }, tools: { attribute: false },
      targets: { attribute: false }, saveTools: { attribute: false },
      entryId: { type: String }, pairId: { type: String },
      _open: { state: true }, _expanded: { state: true }, _now: { state: true },
      _draft: { state: true }, _busy: { state: true }, _error: { state: true },
      _cloud: { state: true }, _uid: { state: true }, _text: { state: true },
    };
  }

  connectedCallback() {
    super.connectedCallback();
    this._now = Date.now();
    this._tick();
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this._scope = null;
    clearTimeout(this._clock);
  }

  willUpdate(changed) {
    if (!this._scope || changed.has("entryId") || changed.has("pairId") ||
        (changed.has("hass") && changed.get("hass")?.user?.id !== this.hass?.user?.id)) {
      this._scope = {};
      this._open = this._draft = this._uid = this._cloud = null;
      this._busy = this._expanded = false;
      this._error = this._text = "";
    }
    if (this._open === "speech" && !this.hass?.services?.sberhome?.tts_send) {
      this._open = this._uid = this._cloud = null;
      this._text = this._error = "";
    }
    if (changed.has("tools")) this._tick();
  }

  _tick() {
    clearTimeout(this._clock);
    this._now = Date.now();
    if (this.isConnected && this._events.length) this._clock = setTimeout(() => this._tick(), 1000);
  }

  get _speakers() {
    const ids = this.pairId
      ? this.state?.stereo?.members?.map(member => member.entry_id) || []
      : [this.entryId];
    return ids.map(id => this.targets.find(d => d.entry_id && d.entry_id === id)).filter(Boolean);
  }

  get _events() {
    const items = [...(this.tools?.schedule || [])];
    if (this.tools?.sleep_until) items.push({ kind: "sleep", at: this.tools.sleep_until });
    return items.filter(e => eventLabels[e.kind] && Date.parse(e.at) > this._now)
      .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  }

  _time(event) {
    const ms = Date.parse(event.at) - this._now;
    if (["timer", "sleep"].includes(event.kind)) return countdown(ms);
    return new Date(event.at).toLocaleString("ru-RU", {
      timeZone: this.hass.config?.time_zone, hour: "2-digit", minute: "2-digit",
      ...(ms >= 86400000 ? { month: "short", day: "numeric" } : {}),
    });
  }

  _schedule() {
    const events = this._events;
    if (!events.length) return nothing;
    const event = events[0];
    const label = e => eventLabels[e.kind] + (e.title && e.title !== eventLabels[e.kind] ? " · " + e.title : "");
    return html`
      <button class="schedule" aria-label="Расписание" aria-expanded=${String(!!this._expanded)}
        @click=${() => { this._expanded = !this._expanded; }}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
        <span class="ellipsis">${this._expanded ? "Расписание" : label(event)}</span>
        ${this._expanded ? nothing : html`<time datetime=${event.at}>${this._time(event)}</time>`}
        ${!this._expanded && events.length > 1 ? html`<small>+${events.length - 1}</small>` : nothing}
        <svg class="chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
      </button>
      ${this._expanded ? html`<ul>${events.map(e => html`
        <li>
          <div>${label(e)}${this.pairId && e.entry_id ? html`<small>
            ${this._speakers.find(s => s.entry_id === e.entry_id)?.label}
          </small>` : nothing}</div>
          <time datetime=${e.at}>${this._time(e)}
            ${e.kind === "alarm" ? html`<small>через ${countdown(Date.parse(e.at) - this._now)}</small>` : nothing}
          </time>
        </li>`)}</ul>` : nothing}
    `;
  }

  async _toggle(name) {
    this._open = this._open === name ? null : name;
    this._draft = this._uid = null;
    this._error = "";
    const request = this._pending = {};
    const scope = this._scope;
    if (["status", "speech"].includes(this._open)) {
      this._cloud = null;
      if (name === "status") this.saveTools();
      const cloud = await speechTargets(this.hass, this._speakers, this.targets).catch(() => null);
      if (scope !== this._scope || request !== this._pending) return;
      this._cloud = cloud || [];
      if (!cloud) this._error = "Не удалось получить состояние SberHome. Откройте раздел ещё раз.";
    }
  }

  async _run(fn, message) {
    if (this._busy || !this._scope || !targetFields(this.entryId, this.pairId)) return;
    this._busy = true;
    this._error = "";
    const scope = this._scope;
    try {
      const result = await fn();
      if (result !== false && this._scope === scope) {
        this.dispatchEvent(new CustomEvent("toast", {
          detail: { message, type: "success" }, bubbles: true, composed: true,
        }));
      }
    } catch (error) {
      if (this._scope === scope) this._error = error?.message || "Не удалось выполнить команду";
    } finally {
      if (this._scope === scope) this._busy = false;
    }
  }

  _sleep() {
    const timer = this._events.find(e => e.kind === "sleep");
    return html`
      <h3>${timer ? "Пауза через " + this._time(timer) : "Таймер сна"}</h3>
      <div class="line">${[15, 30, 45, 60].map(minutes => html`
        <button class="action" ?disabled=${this._busy || !this.state.connected}
          @click=${() => this._run(() => this.saveTools({ minutes }), "Пауза через " + minutes + " мин")}
        >${minutes} мин</button>`)}</div>
      ${timer ? html`<button class="action wide" ?disabled=${this._busy}
        @click=${() => this._run(() => this.saveTools({ minutes: 0 }), "Таймер отменён")}
        >Отменить таймер сна</button>` : nothing}
      <small>Home Assistant поставит музыку на паузу, даже если закрыть страницу.</small>
    `;
  }

  async _volume(value) {
    if (!this.state.connected || (this.pairId && !this.state.stereo?.shared_volume) ||
        !Number.isInteger(value) || value < 0 || value > 100) return false;
    const result = await this.hass.callWS({
      type: "sboom/command", action: "volume", value, ...targetFields(this.entryId, this.pairId),
    });
    if (!result?.success) throw new Error(result?.message || "Громкость не изменилась");
    this.dispatchEvent(new CustomEvent("command-done", { bubbles: true, composed: true }));
  }

  _profiles() {
    const levels = this._draft || this.tools.profiles;
    const enabled = this.state.connected && (!this.pairId || this.state.stereo?.shared_volume);
    return html`
      <h3>${this.pairId ? "Общая громкость пары" : "Громкость колонки"}</h3>
      ${this._draft ? html`
        ${Object.entries(profiles).map(([key, title]) => html`<label class="level">${title}
          <input type="range" min="0" max="100" aria-label=${title} .value=${String(levels[key])}
            ?disabled=${this._busy}
            @input=${e => { this._draft = { ...levels, [key]: Number(e.target.value) }; }} />
          <output>${levels[key]}%</output>
        </label>`)}
        <div class="line">
          <button class="action" ?disabled=${this._busy} @click=${() => { this._draft = null; }}>Отмена</button>
          <button class="action" ?disabled=${this._busy} @click=${() => this._run(async () => {
            if (await this.saveTools({ profiles: levels })) this._draft = null;
          }, "Профили сохранены")}>Сохранить</button>
        </div>` : html`
        <div class="line">${Object.entries(profiles).map(([key, title]) => html`
          <button aria-pressed=${String(levels[key] === this.state.state?.volume_percent)}
            ?disabled=${this._busy || !enabled}
            @click=${() => this._run(() => this._volume(levels[key]), "Громкость " + levels[key] + "%")}
          >${title}<small>${levels[key]}%</small></button>`)}
        </div>
        <button class="action wide" @click=${() => { this._draft = { ...levels }; }}>Настроить уровни</button>`}
    `;
  }

  get _voice() {
    if (!this.hass?.services?.sberhome?.tts_send) return null;
    return this._cloud?.find(d => d.available &&
      (this.pairId ? d.uid === this._uid : d.entry_id === this.entryId));
  }

  async _send() {
    const voice = this._voice;
    const message = this._text.trim();
    if (!voice?.uid || !message || message.length > 1000) return false;
    const scope = this._scope;
    // Повторная сверка сразу перед вызовом. Даже поздний ответ не меняет адресата.
    const cloud = await speechTargets(this.hass, this._speakers, this.targets);
    if (scope !== this._scope || this._open !== "speech" || this._voice?.uid !== voice.uid) return false;
    this._cloud = cloud;
    if (this._voice?.uid !== voice.uid || this._voice.entry_id !== voice.entry_id) {
      this._uid = null;
      throw new Error("Состав колонок изменился. Проверьте адресата.");
    }
    await this.hass.callService("sberhome", "tts_send", { message, device_ids: [voice.uid] });
    if (this._scope === scope) this._text = "";
  }

  _speech() {
    if (!this._cloud) return html`<small role="status">Проверяем колонки…</small>`;
    if (!this._cloud.some(d => d.available)) {
      return html`<small>Нет доступной колонки. Проверьте подключение в разделе «Связь».</small>`;
    }
    return html`
      <h3>Озвучить через SberHome</h3>
      ${this.pairId ? html`<select aria-label="Колонка для озвучивания" ?disabled=${this._busy}
        @change=${e => { this._uid = e.target.value; }}>
        <option value="" ?selected=${!this._uid}>Выберите один канал</option>
        ${this._speakers.map(s => {
          const endpoint = this._cloud.find(d => d.entry_id === s.entry_id);
          return html`<option value=${endpoint?.uid || ""} ?disabled=${!endpoint?.available}
            ?selected=${!!this._uid && this._uid === endpoint?.uid}>${s.label}</option>`;
        })}
      </select>` : html`<small>${this._speakers[0]?.label}</small>`}
      <textarea rows="3" maxlength="1000" placeholder="Текст сообщения" aria-label="Текст сообщения"
        ?disabled=${this._busy} .value=${this._text}
        @input=${e => { this._text = e.target.value; }}></textarea>
      <button class="action wide send" ?disabled=${this._busy || !this._voice || !this._text.trim()}
        @click=${() => this._run(() => this._send(), "Сообщение отправлено")}>Озвучить</button>
    `;
  }

  _status() {
    return html`<h3>Доступность управления</h3>
      ${this._speakers.map(s => {
        const online = this.pairId
          ? this.tools.speakers?.find(d => d.entry_id === s.entry_id)?.connected : this.state.connected;
        const endpoint = this._cloud?.find(d => d.entry_id === s.entry_id);
        const status = !this.hass?.services?.sberhome?.tts_send ? "сервис речи не подключён"
          : !this._cloud ? "проверка…" : this._error ? "статус неизвестен"
          : !endpoint ? "проверьте привязку колонки"
          : endpoint.online === false ? "не в сети" : !endpoint.available ? "речь недоступна"
          : endpoint.online ? "в сети" : "статус неизвестен";
        return html`<div class="connections">${s.label}
          <small class=${online ? "online" : ""}>Локально · ${online == null ? "статус неизвестен" : online ? "в сети" : "нет связи"}</small>
          <small class=${endpoint?.available && endpoint.online ? "online" : ""}>SberHome · ${status}</small>
        </div>`;
      })}
      ${!this.state.stereo?.replace_track_id && this.state.stereo?.stereo_playback_block_reason
        ? html`<small>${this.state.stereo.stereo_playback_block_reason}</small>` : nothing}
    `;
  }

  _quickPlay(item) {
    const scope = this._scope;
    const target = targetFields(this.entryId, this.pairId);
    return playOnDevice(this.hass, target, item, this.tools.device_id,
      () => scope === this._scope && this.tools.favorites.some(f =>
        f.pinned && f.id === item.id && f.kind === item.kind));
  }

  render() {
    const pinned = this.tools.favorites.filter(item => item.pinned);
    return html`
      ${this._schedule()}
      <div class="line tabs">
        ${Object.entries(sections).map(([key, [title, icon]]) =>
          key === "speech" && !this.hass?.services?.sberhome?.tts_send ? nothing : html`
            <button aria-expanded=${String(this._open === key)} ?disabled=${this._busy}
              @click=${() => this._toggle(key)}>
              <svg aria-hidden="true" viewBox="0 0 24 24"><path d=${icon}/></svg>${title}
            </button>`)}
      </div>
      ${this._open ? html`<section>
        ${this._open === "sleep" ? this._sleep() : this._open === "volume" ? this._profiles()
          : this._open === "speech" ? this._speech() : this._status()}
      </section>` : nothing}
      ${pinned.length ? html`<div class="pins" role="group" aria-label="Быстрый запуск">
        ${pinned.map(item => {
          const data = playData(item, this.tools.device_id);
          return html`<button class="action" ?disabled=${this._busy || !data || !this.state.connected}
            aria-label=${"Запустить " + item.title} title=${item.title}
            @click=${() => this._run(() => this._quickPlay(item), "Команда принята")}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5v14l11-7z"/></svg>
            <span class="ellipsis">${item.title}</span>
          </button>`;
        })}
      </div>` : nothing}
      ${this._error ? html`<small role="alert">${this._error}</small>` : nothing}
    `;
  }

  static get styles() {
    return [choiceStyles, css`
      :host {
        display: block; container-type: inline-size; margin: 6px 0;
        color: var(--sb-ink); font: var(--sb-control-font); overflow-wrap: anywhere;
      }
      button, select, textarea {
        color: inherit; background: transparent; font: inherit; box-sizing: border-box;
        border: 0; border-radius: var(--sb-radius-sm); min-height: 42px;
      }
      button { cursor: pointer; }
      button:enabled:hover, button[aria-expanded="true"] { background: var(--sb-elev-2); }
      button[aria-expanded="true"] svg:first-child { color: var(--sb-accent); }
      svg { flex: none; width: 18px; height: 18px; stroke: currentColor; fill: none;
        stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
      .line, .schedule, .pins, .tabs button, .pins button, li {
        display: flex; align-items: center; gap: 6px;
      }
      .line > button { flex: 1; min-height: 42px; padding: 6px 3px; white-space: nowrap; }
      .tabs { gap: 2px; }
      .tabs button { justify-content: center; gap: 5px; }
      .schedule { width: 100%; padding: 0 8px; text-align: left; }
      .schedule time, .chevron { margin-left: auto; }
      .schedule[aria-expanded="true"] .chevron { transform: rotate(180deg); }
      .ellipsis { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
      .schedule .ellipsis { flex: 1; }
      time, output { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
      ul { padding: 0 8px; margin: 0; max-height: 220px; overflow-y: auto; }
      li { justify-content: space-between; padding: 8px 0; border-bottom: 1px solid var(--sb-line); }
      section { display: grid; gap: 10px; padding: 10px 6px; }
      h3 { margin: 0; font-size: 14px; font-weight: 600; }
      small { display: block; color: var(--sb-ink-dim); font-size: 12px; }
      .connections small { margin-top: 4px; display: flex; align-items: center; gap: 7px; }
      .connections small::before {
        content: ""; flex: none; width: 7px; height: 7px; border-radius: 50%; background: var(--sb-ink-faint);
      }
      .connections .online::before { background: var(--success-color, #2eae85); }
      .level { display: grid; grid-template-columns: 55px 1fr 44px; align-items: center; }
      output { text-align: right; }
      input { accent-color: var(--sb-accent); min-height: 32px; min-width: 0; }
      select, textarea { font-size: 16px; width: 100%; padding: 8px; border: 1px solid var(--sb-line);
        background: var(--sb-elev); min-width: 0; resize: vertical; }
      .wide { min-height: 42px; }
      .send:enabled { color: var(--sb-ink); background: color-mix(in srgb, var(--sb-accent) 15%, transparent); }
      textarea:focus-visible { outline: 2px solid var(--sb-accent); }
      .pins { overflow-x: auto; padding: 6px 3px; scrollbar-width: thin; }
      .pins button { flex: none; max-width: 75%; }
      .pins svg { fill: currentColor; width: 14px; }
      @container (max-width: 360px) {
        .tabs button { flex-direction: column; font-size: 12px; gap: 3px; }
      }
    `];
  }
}

if (!customElements.get("sboom-tools")) customElements.define("sboom-tools", SboomTools);
