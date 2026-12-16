/** Owner-scoped actions in the album, podcast and track menus. */
import { LitElement, html, css, nothing } from "../lit-base.js";
import { choiceStyles } from "./sboom-tokens.css.js";

class SboomZvukActions extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false }, item: { attribute: false }, account: { attribute: false },
      _busy: { state: true }, _notice: { state: true }, _state: { state: true },
    };
  }

  get _key() {
    if (!this.account?.connected || this.account.expired || !this.hass?.user?.id ||
        !this.account.revision || !["track", "artist", "release", "playlist", "podcast"].includes(this.item?.kind) ||
        !/^[1-9][0-9]{0,19}$/.test(this.item?.id)) return "";
    return JSON.stringify([this.hass.user.id, this.account.revision, this.item.kind, this.item.id]);
  }

  updated() {
    if (this._key !== this._loaded) this._load();
  }

  disconnectedCallback() {
    this._loaded = this._request = this._state = null;
    super.disconnectedCallback();
  }

  _signal(detail) {
    this.dispatchEvent(new CustomEvent("zvuk-item-changed", { detail, bubbles: true, composed: true }));
  }

  async _load() {
    this._loaded = this._key;
    this._state = null;
    this._notice = this._busy = "";
    if (this._key) await this._send("membership", { kind: this.item.kind });
  }

  async _change(action) {
    if (!this._state || !this._key || this._loaded !== this._key || this._busy) return;
    if (action === "export") {
      if (!this.hass.user.is_admin || this.item.kind !== "track" || !this._state.export?.available) return;
      return this._send("export", {});
    }
    const key = action === "hide" ? "hidden" : "favorite";
    if (typeof this._state[key] !== "boolean") return;
    await this._send(action, { kind: this.item.kind, enabled: !this._state[key] });
  }

  async _send(action, fields) {
    const key = this._key;
    const request = this._request = {};
    const current = () => this._key === key && request === this._request;
    this._busy = action;
    this._notice = "";
    try {
      const result = await this.hass.callWS({
        type: "sboom/account", revision: this.account.revision, action,
        content_id: String(this.item.id), ...fields,
      });
      if (!current()) return;
      if (action === "membership") {
        this._state = result;
      } else if (action === "export") {
        this._state = { ...this._state, export: { exists: true } };
        this._notice = "Сохранено в «Мои медиа → SBoom»";
      } else {
        const prop = action === "hide" ? "hidden" : "favorite";
        this._state = { ...this._state, [prop]: fields.enabled };
        this._notice = action === "hide"
          ? (fields.enabled ? "Скрыто в рекомендациях Zvuk" : "Возвращено в рекомендации")
          : (fields.enabled ? "Добавлено в коллекцию Zvuk" : "Убрано из коллекции Zvuk");
        this._signal(action);
      }
    } catch (error) {
      if (!current()) return;
      if (action === "export" && error?.code === "export_exists") {
        this._state = { ...this._state, export: { exists: true } };
      }
      this._notice = action === "export" ? "Проверьте источник и медиатеку HA." : "Не удалось обновить Zvuk.";
      if (["expired", "account_changed", "not_connected"].includes(error?.code)) this._signal("stale");
    } finally {
      if (current()) this._busy = "";
    }
  }

  render() {
    if (!this._key || this._key !== this._loaded) return nothing;
    const state = this._state;
    const save = state?.export;
    return html`<section aria-label="Личная коллекция Zvuk">
      ${state ? html`<div>
        <button class="action" ?disabled=${!!this._busy} @click=${() => this._change("favorite")}>
          ${state.favorite ? "Убрать из Zvuk" : "В коллекцию Zvuk"}
        </button>
        ${typeof state.hidden === "boolean" ? html`<button class="action" ?disabled=${!!this._busy}
          @click=${() => this._change("hide")}>
          ${state.hidden ? "Вернуть в рекомендации" : "Скрыть в Zvuk"}
        </button>` : nothing}
        ${save && this.hass.user.is_admin ? html`<button class="action"
          ?disabled=${!!this._busy || !save.available} @click=${() => this._change("export")}>
          ${save.exists ? "Файл в HA" : this._busy === "export" ? "Скачивание…" : "Скачать в HA"}
        </button>` : nothing}
      </div>` : this._busy ? html`<small>Проверяю коллекцию Zvuk…</small>`
        : html`<button class="action" @click=${this._load}>Обновить Zvuk</button>`}
      ${save && !save.available && !save.exists ? html`<small>
        Для трека №${this.item.id} нет разрешённого источника файла.
      </small>` : nothing}
      ${this._notice ? html`<small role="status">${this._notice}</small>` : nothing}
    </section>`;
  }

  static get styles() {
    return [choiceStyles, css`
      :host { display: block; min-width: 0; }
      section { margin-block: 10px; padding-block: 10px; border-block: 1px solid var(--sb-line); }
      div { display: flex; flex-wrap: wrap; gap: 6px; }
      button.action { flex: 1 1 auto; color: var(--sb-ink); padding: 6px 9px; }
      small { display: block; margin-top: 6px; color: var(--sb-ink-dim); line-height: 1.4; }
    `];
  }
}

if (!customElements.get("sboom-zvuk-actions")) customElements.define("sboom-zvuk-actions", SboomZvukActions);
