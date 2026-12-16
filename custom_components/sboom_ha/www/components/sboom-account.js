/** Личный Звук. Панель и карточка используют одну сессию текущего пользователя HA. */
import { LitElement, html, css, nothing } from "../lit-base.js";
import { choiceStyles } from "./sboom-tokens.css.js";

// Позиции Звука отсчитываются от 1. В tracks могут отсутствовать недоступные
// песни. Слоты сохраняют и их, и каждое отдельное вхождение одного трека.
function editSlots(playlist) {
  if (playlist?.owned !== true || playlist.next_offset != null ||
      !playlist.edit_revision || !Array.isArray(playlist.edit_ids)) return null;
  const slots = playlist.edit_ids.map(id => ({ id: String(id) }));
  for (const track of playlist.tracks) {
    const slot = slots[track.position - 1];
    if (!slot || slot.track || slot.id !== String(track.id)) return null;
    slot.track = track;
  }
  return slots;
}

class SboomAccount extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false },
      account: { attribute: false },
      addTrackId: { attribute: false },
      _busy: { state: true },
      _error: { state: true },
      _notice: { state: true },
      _dialog: { state: true },
      _section: { state: true },
      _lists: { state: true },
      _playlist: { state: true },
      _draft: { state: true },
    };
  }

  constructor() {
    super();
    this._requestId = 0;
    this._reset();
  }

  get _connected() {
    return this.account?.connected && !this.account.expired;
  }

  _clearPassword() {
    const input = this.renderRoot?.querySelector('input[type="password"]');
    if (input) input.value = "";
  }

  _reset(notice = "") {
    this._clearPassword();
    this._requestId++;
    this._busy = this._dialog = this._section = "";
    this._error = "";
    this._notice = notice;
    this._lists = this._playlist = this._draft = null;
  }

  disconnectedCallback() {
    this._reset();
    super.disconnectedCallback();
  }

  willUpdate(changed) {
    // Lit продолжает запланированные обновления после удаления элемента.
    // Сброс выбора при уходе из каталога не должен снова запросить списки.
    if (this.isConnected === false) return;
    const old = changed.get("account");
    const switched = this._owner && this._owner !== this.hass?.user?.id;
    this._owner = this.hass?.user?.id;
    const relinked = changed.has("account") && (
      old?.revision !== this.account?.revision || old?.connected !== this.account?.connected ||
      old?.expired !== this.account?.expired
    );
    if (switched || relinked) this._reset();
    else if (changed.has("addTrackId")) this._reset(this.addTrackId ? "" : this._notice);
    if (switched && this.addTrackId) this._emit("add-done");
    else if (this.addTrackId && this._connected && !this._section) this._loadLists("playlists");
  }

  _emit(name, detail = null) {
    this.dispatchEvent(new CustomEvent("sboom-account-" + name, { bubbles: true, composed: true, detail }));
  }

  async _run(action, fields, done) {
    if (this.isConnected === false || this._busy || !this.hass || !this.account ||
        (!this._connected && !["connect", "disconnect"].includes(action))) return;
    this._busy = action;
    this._error = this._notice = "";
    const request = ++this._requestId;
    const user = this.hass.user?.id;
    const revision = this.account.revision;
    const current = () => this._requestId === request && user === this.hass?.user?.id &&
      revision === this.account?.revision;
    let result;
    try {
      result = action === "connect"
        ? await this.hass.callApi("POST", "sboom_ha/zvuk/account", { token: fields.token, revision: revision || "" })
        : await this.hass.callWS({ type: "sboom/account", action, ...fields, ...(revision ? { revision } : {}) });
    } catch (error) {
      if (!current()) return;
      this._busy = "";
      const unavailable = error?.status === 503 || error?.message === "zvuk_unavailable" ||
        error?.body?.message === "zvuk_unavailable";
      this._error = action === "connect" && unavailable
        ? "Звук сейчас недоступен. Попробуйте подключиться позже."
        : action === "connect"
        ? "Не удалось подключить Звук. Проверьте токен в профиле и вставьте его снова."
        : action === "update"
          ? "Не удалось сохранить изменения. Откройте плейлист заново и проверьте его состав."
          : "Звук не выполнил запрос. Проверьте подключение и повторите попытку.";
      this._emit("changed");
      return;
    }
    if (!current()) return;
    this._busy = "";
    return done(result);
  }

  _status(action, fields = {}) {
    return this._run(action, fields, ({ connected, expired, revision }) => {
      this._reset();
      if (action === "sync") this._notice = "Библиотека обновлена";
      this._emit("changed", { connected, expired, revision });
    });
  }

  _connect() {
    const input = this.renderRoot.querySelector('input[type="password"]');
    const token = input.value.trim();
    input.value = "";
    if (!token || /[\s"{}]/.test(token)) {
      this._error = "Вставьте только значение token без кавычек.";
      return;
    }
    return this._status("connect", { token });
  }

  _loadLists(section) {
    this._section = section;
    this._dialog = "";
    this._playlist = this._lists = null;
    return this._run(section, {}, data => {
      this._lists = data.playlists.filter(item => !this.addTrackId || item.owned === true);
    });
  }

  _open(id, offset = 0) {
    const previous = offset ? this._playlist : null;
    return this._run("playlist", { content_id: String(id), offset }, data => {
      if (previous?.edit_revision && data.edit_revision && previous.edit_revision !== data.edit_revision) {
        this._error = "Плейлист изменился. Откройте его заново.";
        this._playlist = null;
        return;
      }
      this._playlist = previous ? {
        ...data,
        tracks: [...previous.tracks, ...data.tracks],
        // Если одна из страниц не была пригодна для записи, не разрешаем её задним числом.
        edit_revision: previous.edit_revision && data.edit_revision,
      } : data;
      this._dialog = "";
    });
  }

  _edit() {
    this._draft = editSlots(this._playlist);
  }

  _move(from, to) {
    const slots = [...this._draft];
    if (!slots[from]?.track) return;
    if (to == null) slots.splice(from, 1);
    else if (slots[to]?.track) [slots[from], slots[to]] = [slots[to], slots[from]];
    this._draft = slots;
  }

  _save() {
    if (!this._draft) return;
    const { id, edit_revision } = this._playlist;
    return this._run("update", {
      content_id: String(id), edit_revision, track_ids: this._draft.map(slot => slot.id),
    }, () => {
      this._draft = this._playlist = null;
      return this._open(id);
    });
  }

  _add(item) {
    if (!this.addTrackId || item.owned !== true) return;
    return this._run("add", { content_id: String(item.id), track_ids: [String(this.addTrackId)] }, () => {
      this._finishAdd();
    });
  }

  _finishAdd() {
    this._notice = "Трек добавлен в плейлист";
    this._emit("add-done");
  }

  _submitTitle(event) {
    event.preventDefault();
    const title = event.currentTarget.elements.title.value.trim();
    if (!title || title.length > 100) {
      this._error = "Введите название от 1 до 100 символов.";
      return;
    }
    const rename = this._dialog === "rename";
    if (rename && this._playlist?.owned !== true) return;
    const fields = { title };
    if (rename) fields.content_id = String(this._playlist.id);
    else if (this.addTrackId) fields.track_ids = [String(this.addTrackId)];
    return this._run(rename ? "rename" : "create", fields, ({ id }) => {
      this._dialog = "";
      if (this.addTrackId) return this._finishAdd();
      const item = { id, title, owned: true };
      this._lists = rename
        ? this._lists.map(list => String(list.id) === String(id) ? { ...list, title } : list)
        : [item, ...this._lists];
      this._playlist = null;
      return this._open(id);
    });
  }

  _delete() {
    if (this._dialog !== "delete" || this._playlist?.owned !== true) return;
    const content_id = String(this._playlist.id);
    return this._run("delete", { content_id }, () => {
      this._lists = this._lists.filter(item => String(item.id) !== content_id);
      this._playlist = null;
      this._dialog = "";
      this._notice = "Плейлист удалён";
    });
  }


  _button(text, click, primary = false, disabled = false) {
    return html`<button class=${primary ? "action primary" : "action"}
      ?disabled=${!!this._busy || disabled} @click=${click}>${text}</button>`;
  }

  _icon(label, path, click, disabled = false) {
    return html`<button class="icon" title=${label} aria-label=${label}
      ?disabled=${!!this._busy || disabled} @click=${click}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d=${path}></path></svg>
    </button>`;
  }

  _show(dialog = "") {
    this._clearPassword();
    this._dialog = dialog;
    this._error = this._notice = "";
  }

  _login() {
    return html`
      <p>Войдите на <a href="https://zvuk.com/" target="_blank" rel="noopener noreferrer">zvuk.com</a>,
        откройте <a href="https://zvuk.com/api/tiny/profile" target="_blank" rel="noopener noreferrer">данные профиля</a>
        и скопируйте значение <code>token</code> без кавычек.</p>
      <p>Home Assistant сохранит токен для вашего пользователя без отдельного шифрования.
        Он может попасть в резервные копии.</p>
      <div class="line">
        <input type="password" autocomplete="off" spellcheck="false"
          placeholder="Токен Звука" aria-label="Токен Звука" ?disabled=${!!this._busy}
          @keydown=${e => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); this._connect(); } }}>
        ${this._button(this.account.expired || this._connected ? "Заменить" : "Подключить", this._connect, true)}
        ${this._connected ? this._button("Отмена", () => this._show()) : nothing}
      </div>`;
  }

  _profile() {
    if (!this.account) return html`<div class="line">
      <strong class="grow">Подключение Звука</strong>
      ${this._button("Проверить", () => this._emit("changed"))}
    </div>`;
    if (this._dialog === "disconnect") return html`
      <p>Отключить Звук и удалить токен из Home Assistant?</p>
      <div class="line">
        ${this._button("Отключить и удалить", () => this._status("disconnect"))}
        ${this._button("Отмена", () => this._show())}
      </div>`;
    if (this._dialog === "settings") return html`
      <div class="line">
        ${this._button("Заменить токен", () => this._show("replace"))}
        ${this._button("Отключить", () => this._show("disconnect"))}
        ${this._icon("Закрыть", "M6 6l12 12M6 18L18 6", () => this._show())}
      </div>`;
    if (this._dialog === "replace") return this._login();
    if (this._connected) return html`
      <div class="line profile">
        <strong class="grow">Звук подключён</strong>
        ${this._button("Обновить библиотеку", () => this._status("sync"), false, !!this._draft)}
        ${this._icon("Настройки Звука", "M4 12h.5M12 12h.5M20 12h.5", () => this._show("settings"), !!this._draft)}
      </div>`;
    return html`
      <div class="line">
        <strong class="grow">${this.account.expired ? "Токен Звука истёк" : "Подключить Звук"}</strong>
        ${this.account.expired ? this._button("Отключить", () => this._show("disconnect")) : nothing}
      </div>
      ${this._login()}`;
  }

  _navigation() {
    const disabled = !this._connected || !!this._busy || !!this._draft;
    return html`
      <div class="line sections" role="group" aria-label="Личная музыка"
        title=${!this._connected ? "Подключите Звук для доступа к личной музыке" : nothing}>
        <button class="action" ?disabled=${disabled}
          @click=${() => this._emit("flow")}>Мой поток</button>
        ${[["recommendations", "Для вас"], ["playlists", "Мои плейлисты"]].map(([key, title]) =>
          html`<button aria-pressed=${String(this._section === key)} ?disabled=${disabled}
            @click=${() => this._section === key ? this._reset() : this._loadLists(key)}>${title}</button>`)}
      </div>
      ${!this._connected && this.account
        ? html`<p>Поток, рекомендации и плейлисты доступны после подключения.</p>`
        : nothing}`;
  }

  _titleForm() {
    const rename = this._dialog === "rename";
    const label = rename ? "Сохранить" : this.addTrackId ? "Создать и добавить" : "Создать";
    return html`
      <form class="line" @submit=${this._submitTitle}>
        <input name="title" type="text" maxlength="100" required placeholder="Название плейлиста"
          aria-label="Название плейлиста" .value=${rename ? this._playlist.title : ""}
          ?disabled=${!!this._busy}>
        <button class="action primary" type="submit" ?disabled=${!!this._busy}>${label}</button>
        <button class="action" type="button" ?disabled=${!!this._busy}
          @click=${() => this._show()}>Отмена</button>
      </form>`;
  }

  _choose(event) {
    event.stopPropagation();
    if (this._busy) return;
    const { item } = event.detail;
    return this.addTrackId ? this._add(item) : this._open(item.id);
  }

  _renderLists() {
    if (!this._lists) return this._busy ? nothing :
      this._button("Повторить", () => this._loadLists(this._section));
    const own = this._section === "playlists";
    return html`
      ${own ? this._dialog === "create" ? this._titleForm() :
        this._button("Создать плейлист", () => this._show("create")) : nothing}
      ${this._lists.length ? html`
        <div class="covers" ?inert=${!!this._busy} @open=${this._choose}>
          ${this._lists.map(item => html`<sboom-tile .item=${item} shape="square"></sboom-tile>`)}
        </div>` : html`<p>${own ? "У вас пока нет своих плейлистов." : "Рекомендаций пока нет."}</p>`}
    `;
  }

  _playlistTools() {
    const list = this._playlist;
    if (list.owned !== true) return nothing;
    if (this._dialog === "rename") return this._titleForm();
    if (this._dialog === "delete") return html`
      <p>Удалить плейлист «${list.title}» из Звука? Это действие нельзя отменить.</p>
      <div class="line">
        ${this._button("Удалить навсегда", this._delete)}
        ${this._button("Отмена", () => this._show())}
      </div>`;
    if (this._draft) return html`
      <div class="line">
        ${this._button("Сохранить", this._save, true)}
        ${this._button("Отмена", () => { this._draft = null; this._show(); })}
      </div>`;
    const editable = list.tracks.length && editSlots(list);
    return html`
      <div class="line playlist-tools">
        ${this._button("Изменить треки", this._edit, false, !editable)}
        ${this._button("Переименовать", () => this._show("rename"))}
        ${this._icon("Удалить плейлист", "M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
          () => this._show("delete"))}
      </div>
      ${!editable && list.tracks.length ? html`<p>${list.next_offset != null
        ? "Чтобы изменить порядок, загрузите все треки."
        : "Изменение треков для этого плейлиста недоступно."}</p>` : nothing}`;
  }

  _renderPlaylist() {
    const list = this._playlist;
    const rows = this._draft
      ? this._draft.map((slot, index) => ({ ...slot, index })).filter(row => row.track)
      : list.tracks.map((track, index) => ({ track, index }));
    return html`
      <div class="line">
        ${this._icon("Назад к плейлистам", "M15 5l-7 7 7 7", () => {
          this._playlist = null;
          this._show();
        }, !!this._draft)}
        <strong class="grow">${list.title}</strong>
      </div>
      ${this._playlistTools()}
      <div @open=${event => { event.stopPropagation(); this._emit("play", event.detail.track); }}>
        ${rows.map(({ track, index }, n) => html`
          <div class="track">
            <sboom-track-row class="grow" .track=${track} .index=${this._draft ? index + 1 : track.position}>
            </sboom-track-row>
            ${this._draft ? html`
              ${this._icon("Выше — " + track.title, "M5 15l7-7 7 7",
                () => this._move(index, rows[n - 1].index), n === 0)}
              ${this._icon("Ниже — " + track.title, "M5 9l7 7 7-7",
                () => this._move(index, rows[n + 1].index), n === rows.length - 1)}
              ${this._icon("Убрать — " + track.title, "M6 6l12 12M6 18L18 6",
                () => this._move(index, null))}
            ` : nothing}
          </div>`)}
      </div>
      ${list.next_offset != null ? this._button("Ещё треки", () => this._open(list.id, list.next_offset))
        : rows.length ? nothing : html`<p>В плейлисте нет доступных треков.</p>`}`;
  }

  render() {
    const adding = this.addTrackId && this._connected;
    const configuring = ["settings", "replace", "disconnect"].includes(this._dialog);
    return html`
      ${this.addTrackId ? html`
        <div class="line">
          <strong class="grow">Добавить в плейлист</strong>
          ${this._dialog === "create" ? nothing : this._button("Отмена", () => this._emit("add-done"))}
        </div>` : nothing}
      ${adding ? nothing : this._profile()}
      ${this._busy ? html`<p role="status">${this._busy === "connect" ? "Проверяем токен…" : "Загрузка…"}</p>` : nothing}
      ${this._error ? html`<p role="alert">${this._error}</p>` : nothing}
      ${this._notice ? html`<p role="status">${this._notice}</p>` : nothing}
      ${!adding && !configuring ? this._navigation() : nothing}
      ${!configuring && this._connected && this._section
        ? this._playlist ? this._renderPlaylist() : this._renderLists() : nothing}
    `;
  }

  static get styles() {
    return [choiceStyles, css`
      :host {
        display: block;
        min-width: 0;
        container-type: inline-size;
        color: var(--sb-ink);
        font: var(--sb-control-font);
        margin: 10px 0;
      }
      p {
        margin: 7px 0;
        max-width: 74ch;
        overflow-wrap: anywhere;
        font-weight: 400;
        line-height: 1.45;
        color: var(--sb-ink-dim);
      }
      strong { font: 600 15px/1.3 var(--sb-disp); overflow-wrap: anywhere; }
      p[role="alert"], a { color: var(--sb-ink); }
      a { text-decoration-color: var(--sb-accent); text-underline-offset: .2em; }
      code { font: 500 13px var(--sb-mono); }
      .line, .track { display: flex; align-items: center; }
      .line { flex-wrap: wrap; gap: 6px; margin-block: 8px; }
      .grow { flex: 1; min-width: 0; }
      .sections button { flex: 1; padding-inline: 5px; white-space: nowrap; }
      .action.primary {
        color: var(--sb-ink);
        border-color: var(--sb-accent);
        background: var(--sb-glow-soft);
      }
      input {
        flex: 1 1 130px;
        min-width: 0;
        box-sizing: border-box;
        padding: 6px 10px;
        font-size: 16px;
        min-height: var(--sb-button-height);
        border-radius: var(--sb-radius-sm);
        border: 1px solid var(--sb-line);
        background: var(--sb-elev);
        color: var(--sb-ink);
      }
      :is(input, a):focus-visible { outline: 2px solid var(--sb-accent); outline-offset: 2px; }
      .icon {
        border: 0;
        padding: 0;
        width: var(--sb-button-height);
        height: var(--sb-button-height);
        border-radius: var(--sb-radius-sm);
        color: var(--sb-ink-dim);
        background: transparent;
        display: grid;
        place-items: center;
        cursor: pointer;
      }
      .icon:enabled:hover { background: var(--sb-elev-2); color: var(--sb-ink); }
      svg { width: 20px; fill: none; stroke: currentColor; stroke-width: 2.4; stroke-linecap: round; }
      .covers {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(min(126px, 45%), 1fr));
        gap: 6px;
        --tile-width: 100%;
      }
      @container (max-width: 365px) {
        .profile > strong { flex-basis: 100%; }
        .playlist-tools .action { padding-inline: 5px; }
      }
    `];
  }
}

if (!customElements.get("sboom-account")) customElements.define("sboom-account", SboomAccount);
