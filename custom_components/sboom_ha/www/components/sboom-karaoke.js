/** Общая вкладка панели и карточки. Синхронизация по локальным часам, без WS-опроса. */
import { LitElement, html, css, nothing } from "../lit-base.js";
import { targetFields } from "./sboom-target.js";

class SboomKaraoke extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false }, entryId: { type: String }, pairId: { type: String },
      track: { attribute: false }, stereo: { attribute: false }, connected: { type: Boolean },
      _result: { state: true }, _error: { state: true }, _following: { state: true },
      _seeking: { state: true },
    };
  }

  constructor() {
    super();
    this._generation = 0;
    this._result = null;
    this._following = true;
    this._key = "";
    this._row = -1;
  }

  get _target() {
    return targetFields(this.entryId, this.pairId);
  }

  get _identity() {
    const target = this._target;
    const id = this.track?.track_id;
    if (!target || !id || !this.hass?.callWS || !this.connected) return "";
    return JSON.stringify([target, this.hass.user?.id, this.stereo?.source_entry_id,
      String(id), this.track.media_source,
      this.track.provider, this.track.duration_sec, this.track.title, this.track.artists]);
  }

  connectedCallback() {
    super.connectedCallback();
    this.requestUpdate();
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this._reset();
  }

  _reset() {
    ++this._generation;
    this._key = "";
    clearTimeout(this._tick);
    clearTimeout(this._retry);
    this._observer?.disconnect();
    this._result = null;
    this._error = "";
    this._row = -1;
    this._following = true;
    this._seeking = false;
  }

  shouldUpdate(changed) {
    // HA меняет hass при обновлении любой сущности дома.
    return changed.size !== 1 || !changed.has("hass") || this._key !== this._identity;
  }

  willUpdate() {
    if (!this.isConnected) return;
    const key = this._identity;
    const track = this.track;
    const stamp = track?.received_ts_ms ?? track?.position_ts_ms;
    const anchor = JSON.stringify([key, stamp, track?.position_sec, track?.playing, track?.buffering]);
    if (this._anchor !== anchor) {
      this._anchor = anchor;
      const now = Date.now();
      this._time = stamp > 0 && stamp <= now && now - stamp < 600000 ? stamp : now;
    }
    if (key === this._key) return;
    this._reset();
    this._key = key;
    if (key) this._load();
  }

  async _load(attempt = 0) {
    if (!this._key || this._key !== this._identity) return;
    clearTimeout(this._retry);
    const generation = ++this._generation;
    this._error = "";
    this._result = null;
    const track_id = String(this.track.track_id);
    try {
      const result = await this.hass.callWS({ type: "sboom/lyrics", ...this._target, track_id });
      if (generation !== this._generation || this._key !== this._identity) return;
      if (String(result?.track_id) !== track_id || !Array.isArray(result.lines)) {
        this._error = "Трек изменился";
      } else if (result.source === "pending" && attempt < 4) {
        this._retry = setTimeout(() => this._load(attempt + 1), 1500 * (attempt + 1));
      } else {
        this._result = result;
        this._row = -1;
      }
    } catch {
      if (generation === this._generation) this._error = "Не удалось загрузить текст";
    }
  }

  get _canSeek() {
    return this._key && this._key === this._identity && this.track.duration_sec > 0 &&
      !this._seeking && (!this.pairId || !this.stereo ||
        this.stereo.control_track_id === String(this.track.track_id));
  }

  async _seek(line) {
    if (!this._canSeek || !Number.isFinite(line.start) || !this._result?.lines.includes(line)) return;
    const generation = this._generation;
    // Колонка принимает целые секунды. Округление вниз сохраняет первый слог.
    const value = Math.max(0, Math.floor(line.start - (this._result.offset || 0)));
    if (value > this.track.duration_sec) return;
    this._seeking = true;
    this._error = "";
    try {
      await this.hass.callWS({
        type: "sboom/command", action: "seek", ...this._target,
        track_id: String(this.track.track_id), value,
      });
      if (generation === this._generation) this._following = true;
    } catch {
      if (generation === this._generation) this._error = "Перемотка недоступна";
    } finally {
      if (generation === this._generation) this._seeking = false;
    }
  }

  get _playing() {
    return this.track?.playing && !this.track.buffering;
  }

  _position() {
    const track = this.track;
    const seconds = this._playing ? Math.max(0, Date.now() - this._time) / 1000 : 0;
    const pos = (Number(track.position_sec) || 0) + seconds * (track.playback_speed || 1);
    return Math.max(0, Math.min(pos, track.duration_sec || Infinity) + (this._result?.offset || 0));
  }

  _activeWords(line, position) {
    // Фоновый вокал может звучать одновременно с основной партией.
    return line.words.flatMap((word, i) => word.start <= position && position < word.end ? [i] : []);
  }

  _pauseFollow() {
    this._following = false;
  }

  _center(pane, row, smooth = false) {
    if (!this._following || !row) return;
    pane.scrollTo({
      top: row.offsetTop + (row.offsetHeight - pane.clientHeight) / 2,
      behavior: smooth && !window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "smooth" : "auto",
    });
  }

  updated(changed) {
    if (!this.isConnected) return;
    const pane = this.renderRoot?.querySelector(".lines");
    if (changed.has("_result")) {
      this._observer?.disconnect();
      if (pane && typeof ResizeObserver !== "undefined") {
        this._observer = new ResizeObserver(() => this._center(pane, pane.children[this._row]));
        this._observer.observe(pane);
      }
    }
    if (pane && changed.has("_following")) this._center(pane, pane.children[this._row]);
    this._sync();
  }

  _sync() {
    clearTimeout(this._tick);
    const lines = this._result?.lines;
    if (!lines?.length || !Number.isFinite(lines[0].start) || !this.isConnected) return;
    const position = this._position();
    let index = -1;
    for (let i = 0; i < lines.length && lines[i].start <= position; i++) index = i;
    const pane = this.renderRoot?.querySelector(".lines");
    const row = pane?.children[index];
    if (index !== this._row) {
      const old = pane?.children[this._row];
      old?.removeAttribute("aria-current");
      old?.querySelectorAll(".active").forEach(span => span.classList.remove("active"));
      row?.setAttribute("aria-current", "true");
      if (row) this._center(pane, row, this._row >= 0 && index === this._row + 1);
      else if (pane && this._following) pane.scrollTop = 0;
      this._row = index;
    }

    // Перерисовываем только слова активной строки и только на границах слов.
    let next = lines[index + 1]?.start ?? Infinity;
    if (index >= 0) {
      const active = new Set(this._activeWords(lines[index], position));
      lines[index].words.forEach((word, i) => {
        row?.children[i]?.classList.toggle("active", active.has(i));
        if (word.start > position) next = Math.min(next, word.start);
        if (word.end > position) next = Math.min(next, word.end);
      });
    }
    const end = (this.track.duration_sec || Infinity) + (this._result.offset || 0);
    if (this._playing && Number.isFinite(next) && next <= end && position < end) {
      const delay = 1000 * (next - position) / (this.track.playback_speed || 1);
      this._tick = setTimeout(() => this._sync(), Math.max(16, Math.ceil(delay)));
    }
  }

  static get styles() {
    return css`
      :host { display: block; min-width: 0; color: var(--sb-ink); container-type: inline-size; }
      header { display: flex; align-items: center; gap: 8px; padding: 8px 4px 12px; }
      header div { flex: 1; min-width: 0; }
      strong { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      small, .status { color: var(--sb-ink-dim); }
      .status { text-align: center; padding: 24px 8px; }
      button { font: inherit; color: inherit; border: 0; background: none; cursor: pointer; }
      button:focus-visible { outline: 2px solid var(--sb-accent); outline-offset: -2px; }
      .action { font-size: 13px; font-weight: 600; padding: 8px 12px; min-height: 40px;
        border-radius: 20px; color: var(--sb-accent); background: var(--sb-glow-soft); }
      .status .action { display: block; margin: 12px auto 0; }
      .versions summary { padding: 12px; color: var(--sb-accent); font-weight: 600; cursor: pointer; }
      .versions p { margin: 0 12px 12px; max-height: 36vh; overflow-y: auto;
        white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.6; }
      .versions summary:focus-visible { outline: 2px solid var(--sb-accent); outline-offset: -2px; }
      .lines { position: relative; overflow-y: auto; overscroll-behavior: contain;
        max-height: min(460px, 56vh); max-height: min(460px, 56dvh); scrollbar-gutter: stable; }
      .line { display: block; box-sizing: border-box; text-align: start; width: 100%; padding: 10px 12px;
        min-height: 44px; margin: 0; font-size: 19px; font-size: clamp(17px, 5cqi, 25px);
        line-height: 1.4; font-weight: 650; color: var(--sb-ink-dim); overflow-wrap: anywhere;
        white-space: pre-wrap; border-radius: var(--sb-radius-sm); }
      .line:disabled { cursor: default; opacity: 1; }
      .line[aria-current] { color: var(--sb-ink); background: var(--sb-elev-2); }
      .active { color: var(--sb-accent); text-decoration: underline; text-underline-offset: .18em; }
      [role="alert"] { color: var(--error-color, var(--sb-ink)); }
      @media (hover: hover) { .line:enabled:hover { background: var(--sb-glow-soft); } }
      @container (max-width: 300px) {
        header { flex-wrap: wrap; }
        header div { flex-basis: 100%; }
        .line { padding-inline: 8px; }
      }
    `;
  }

  render() {
    const result = this._result;
    if (!result?.lines.length) {
      const reason = {
        instrumental: "Инструментальная композиция", disabled: "Тексты отключены в настройках SBoom",
        unsupported: "Караоке недоступно для этого источника",
      }[result?.source];
      const message = !this.connected ? "Нет связи с колонкой" : !this._key ? "Включите трек из каталога"
        : this._error || reason || (result ? "Текст пока не найден" : "Загружаем текст…");
      return html`<div role="status" class="status">${message}
        ${this._key && !reason && (result || this._error)
          ? html`<button class="action" @click=${() => this._load()}>Повторить</button>` : nothing}
      </div>`;
    }

    const timed = Number.isFinite(result.lines[0].start);
    const mode = result.lines.some(line => line.words.length) ? "По словам" : timed ? "По строкам" : "Текст";
    const canSeek = this._canSeek;
    return html`
      <header>
        <div><strong>${this.track.title}</strong><small>${mode} · ${result.source}</small></div>
        ${timed ? html`<button class="action" aria-pressed=${String(this._following)}
          @click=${() => { this._following = !this._following; }}>
          ${this._following ? "Автопрокрутка" : "К текущей строке"}
        </button>` : nothing}
      </header>
      ${this._error ? html`<div role="alert">${this._error}</div>` : nothing}
      ${result.original || result.translation ? html`<div class="versions">
        ${result.original ? html`<details><summary>Оригинал · Звук</summary><p dir="auto">${result.original}</p></details>` : nothing}
        ${result.translation ? html`<details><summary>Перевод · Звук</summary><p dir="auto">${result.translation}</p></details>` : nothing}
      </div>` : nothing}
      <div class="lines" @wheel=${this._pauseFollow} @touchmove=${this._pauseFollow}
        @keydown=${this._pauseFollow}>
        ${result.lines.map(line => html`<button class="line" dir="auto"
          ?disabled=${!canSeek || !Number.isFinite(line.start)}
          @click=${() => this._seek(line)}>${line.words.length
            ? line.words.map(word => html`<span>${word.text}</span>`) : line.text}</button>`)}
      </div>
    `;
  }
}

if (!customElements.get("sboom-karaoke")) customElements.define("sboom-karaoke", SboomKaraoke);
