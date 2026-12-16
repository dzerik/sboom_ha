/** Меню трека, исполнителя, альбома или плейлиста. */
import { LitElement, html, css, nothing } from "../lit-base.js";
import { choiceStyles } from "./sboom-tokens.css.js";
import { targetFields } from "./sboom-target.js";
import { musicYaml, playData, playOnDevice, weekdays } from "./sboom-music.js";

function keyFor(target) {
  return target.pair_id ? "pair:" + target.pair_id : "entry:" + target.entry_id;
}

class SboomActions extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false }, item: { attribute: false }, tools: { attribute: false },
      account: { attribute: false },
      targets: { attribute: false }, home: { attribute: false }, saveTools: { attribute: false },
      _key: { state: true }, _device: { state: true }, _connected: { state: true },
      _busy: { state: true }, _loading: { state: true }, _notice: { state: true },
      _mode: { state: true }, _time: { state: true }, _days: { state: true },
    };
  }

  firstUpdated() {
    this._time = "07:00";
    this._days = Object.keys(weekdays);
    this._choose(keyFor(this.home));
    this.renderRoot.querySelector("dialog").showModal();
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this._request = null;
  }

  get _target() {
    const target = this.targets.find(d => keyFor(d) === this._key);
    return target && targetFields(target.entry_id, target.pair_id);
  }

  get _favorite() {
    return this.tools.favorites.find(f => f.kind === this.item.kind && f.id === this.item.id);
  }

  async _choose(key) {
    this._key = key;
    this._device = null;
    this._notice = "";
    this._loading = true;
    const request = this._request = {};
    try {
      if (!this._target) throw new Error("Выберите устройство");
      const data = key === keyFor(this.home) ? this.tools
        : await this.hass.callWS({ type: "sboom/tools", ...this._target });
      if (request !== this._request) return;
      if (!playData(this.item, data?.device_id)) throw new Error("Нет устройства в реестре Home Assistant");
      this._device = data.device_id;
      this._connected = data.connected;
    } catch (error) {
      if (request === this._request) this._notice = error.message || "Устройство недоступно";
    } finally {
      if (request === this._request) this._loading = false;
    }
  }

  async _run(fn, success) {
    if (this._busy || !this.isConnected) return;
    this._busy = true;
    this._notice = "";
    try {
      if (await fn() !== false) this._notice = success;
    } catch (error) {
      this._notice = error?.message || "Не удалось выполнить действие";
    } finally {
      this._busy = false;
    }
  }

  _save(pin) {
    const current = this._favorite;
    const { kind, id } = this.item;
    const remove = current && !pin;
    const pinned = pin && !current?.pinned;
    const update = remove ? { remove: { kind, id } } : { favorite: { ...this.item, pinned } };
    this._run(() => this.saveTools(update), remove ? "Удалено из избранного"
      : pinned ? "Добавлено под обложку" : "Сохранено в избранном");
  }

  _send() {
    if (!this._connected) return false;
    const request = this._request;
    return playOnDevice(this.hass, this._target, this.item, this._device,
      () => this.isConnected && request === this._request && this._target &&
        this.renderRoot.querySelector("dialog")?.open);
  }

  async _copy() {
    const text = this.renderRoot.querySelector("textarea");
    try {
      await navigator.clipboard.writeText(text.value);
      this._notice = "YAML скопирован";
    } catch {
      // У локального HA по HTTP Clipboard API недоступен. Старый механизм
      // работает только из жеста пользователя, без фонового доступа к буферу.
      text.focus();
      text.select();
      this._notice = "Скопируйте выделенный YAML вручную";
      try {
        if (document.execCommand?.("copy")) this._notice = "YAML скопирован";
      } catch {
        // Оставляем выделение для ручного копирования.
      }
    }
  }

  _yaml() {
    const automation = this._mode === "automation";
    const text = musicYaml(this.item, this._device, automation ? this._time : null, this._days);
    return html`
      ${automation ? html`
        <label>Время запуска в Home Assistant
          <input type="time" required .value=${this._time}
            @input=${e => { this._time = e.target.value; }} />
        </label>
        <div class="days" role="group" aria-label="Дни недели">
          ${Object.entries(weekdays).map(([key, day]) => html`
            <button aria-pressed=${String(this._days.includes(key))}
              @click=${() => { this._days = this._days.includes(key)
                ? this._days.filter(d => d !== key) : [...this._days, key]; }}>${day}</button>`)}
        </div>` : nothing}
      ${text ? html`
        <textarea readonly aria-label="YAML" rows=${automation ? 9 : 5} .value=${text}></textarea>
        <button class="action primary" @click=${this._copy}>Скопировать YAML</button>
        ${automation ? html`<small>Вставьте в редактор YAML новой автоматизации и сохраните её.</small>` : nothing}
      ` : html`<small>Выберите время и хотя бы один день.</small>`}
    `;
  }

  render() {
    const favorite = this._favorite;
    const ready = this._device && this._target;
    return html`
      <dialog aria-labelledby="title" @close=${() => this.dispatchEvent(new CustomEvent("dismiss"))}>
        <header>
          <div><h2 id="title">${this.item.title}</h2><small>${this.item.subtitle}</small></div>
          <button aria-label="Закрыть" @click=${() => this.renderRoot.querySelector("dialog").close()}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>
          </button>
        </header>
        <div class="line">
          <button aria-pressed=${String(!!favorite)} ?disabled=${this._busy} @click=${() => this._save(false)}>
            ${favorite ? "Убрать из избранного" : "В избранное"}
          </button>
          <button aria-pressed=${String(!!favorite?.pinned)} ?disabled=${this._busy} @click=${() => this._save(true)}>
            ${favorite?.pinned ? "Открепить" : "В быстрый запуск"}
          </button>
        </div>
        ${this.account?.connected && this.item.kind !== "podcast" ? html`
          <sboom-zvuk-actions .hass=${this.hass} .account=${this.account}
            .item=${this.item}></sboom-zvuk-actions>` : nothing}
        <label>Где воспроизвести
          <select @change=${e => this._choose(e.target.value)} ?disabled=${this._busy}>
            ${this.targets.map(d => html`
              <option value=${keyFor(d)} ?selected=${keyFor(d) === this._key}>${d.label}</option>`)}
          </select>
        </label>
        <button class="action primary" ?disabled=${this._busy || !ready || !this._connected}
          @click=${() => this._run(() => this._send(), "Команда отправлена")}
        >${this._loading ? "Проверка…" : ready && !this._connected ? "Устройство не в сети" : "Воспроизвести"}</button>
        <div class="line">
          ${[["action", "YAML действия"], ["automation", "Автоматизация"]].map(([mode, label]) => html`
            <button aria-pressed=${String(this._mode === mode)} ?disabled=${!ready}
              @click=${() => { this._mode = this._mode === mode ? null : mode; this._notice = ""; }}>
              ${label}
            </button>`)}
        </div>
        ${this._notice ? html`<p role="status">${this._notice}</p>` : nothing}
        ${this._mode && ready ? this._yaml() : nothing}
      </dialog>
    `;
  }

  static get styles() {
    return [choiceStyles, css`
      dialog {
        box-sizing: border-box; width: min(406px, 94vw); max-width: none; max-height: 90dvh;
        overflow: auto; overscroll-behavior: contain; padding: 18px; border: 1px solid var(--sb-line);
        border-radius: var(--sb-radius); background: var(--sb-elev); color: var(--sb-ink);
        font: var(--sb-control-font); overflow-wrap: anywhere;
      }
      dialog[open] { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
      dialog::backdrop { background: rgba(0, 0, 0, .52); }
      header, .line, .days { display: flex; align-items: center; gap: 8px; }
      header { justify-content: space-between; }
      header button { flex: none; width: 42px; background: transparent; border: 0; color: inherit; cursor: pointer; }
      header svg { width: 20px; stroke: currentColor; fill: none; stroke-width: 2; stroke-linecap: round; }
      small { color: var(--sb-ink-dim); font-size: 12px; }
      p, h2 { margin: 0; }
      h2 { font-size: 17px; }
      p { text-align: center; }
      button, .line button, .days button, .primary { min-height: 42px; }
      .line button, .days button { flex: 1; align-self: stretch; padding: 5px 3px; }
      .days { gap: 3px; }
      .primary { color: var(--sb-ink); background: color-mix(in srgb, var(--sb-accent) 15%, transparent); }
      label { display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; }
      select, input, textarea {
        width: 100%; min-width: 0; box-sizing: border-box; background: var(--sb-stage); color: inherit;
        border: 1px solid var(--sb-line); border-radius: var(--sb-radius-sm); padding: 9px;
        min-height: 42px; font: inherit; font-size: 16px;
      }
      textarea { font: 12px/1.45 var(--sb-mono); resize: vertical; }
    `];
  }
}

if (!customElements.get("sboom-actions")) customElements.define("sboom-actions", SboomActions);
