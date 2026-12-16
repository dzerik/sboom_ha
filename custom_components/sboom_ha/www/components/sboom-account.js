/** Личный Звук. Панель и карточка используют одну сессию текущего пользователя HA. */
import { LitElement, html, css, nothing } from "../lit-base.js";
import { choiceStyles } from "./sboom-tokens.css.js";

const sections = [["recommendations", "Для вас"], ["playlists", "Мои плейлисты"]];
const moreSections = [
  ["statistics", "Статистика"], ["hidden", "Скрытые"],
  ["podcasts", "Подкасты"], ["episodes", "Выпуски"],
];
const countLabels = [
  ["tracks", "Треки"], ["artists", "Артисты"], ["releases", "Релизы"],
  ["playlists", "Плейлисты"], ["history", "Недавние"],
];

function dateLabel(value, time = false) {
  if (!value) return "";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  return date.toLocaleString("ru-RU", time
    ? { dateStyle: "short", timeStyle: "short" }
    : { dateStyle: "medium", timeZone: "UTC" });
}

function metrics(data, labels) {
  const present = labels.filter(([key]) => Number.isInteger(data?.[key]) && data[key] >= 0);
  return present.length ? html`<dl class="metrics">
    ${present.map(([key, title]) => html`<div><dt>${title}</dt><dd>${data[key].toLocaleString("ru-RU")}</dd></div>`)}
  </dl>` : nothing;
}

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
      canOpenActions: { type: Boolean, attribute: false },
      shareEntryId: { attribute: false },
      shareEntryName: { attribute: false },
      refreshToken: { attribute: false },
      _profileState: { state: true },
      _more: { state: true },
      _panel: { state: true },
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
    this._lists = this._playlist = this._draft = this._panel = null;
    this._more = false;
    this._consentEntry = null;
  }

  disconnectedCallback() {
    this._profileState = null;
    this._reset();
    super.disconnectedCallback();
  }

  connectedCallback() {
    super.connectedCallback();
    if (this.hasUpdated) this.requestUpdate();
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
    if (switched || relinked) {
      this._reset();
      // При смене HA-пользователя ждём статус его аккаунта от родителя.
      this._profileState = switched && !relinked ? { waiting: true } : null;
    } else if (changed.has("addTrackId")) this._reset(this.addTrackId ? "" : this._notice);
    if (changed.has("refreshToken") && this.addTrackId) this._profileState = null;
    if (this._dialog === "share" && (this.shareEntryId !== this._consentEntry ||
        !this.hass?.user?.is_admin || this._profileState?.data?.shared_entry_id || this._profileState?.error)) {
      this._show("settings");
    }
    if (switched && this.addTrackId) this._emit("add-done");
    else if (this.addTrackId && this._connected && !this._section) this._loadLists("playlists");
  }

  updated(changed) {
    if (changed.has("refreshToken") || !this._profileState) return this._loadProfile();
  }

  // Фоновый запрос не занимает _busy и не отменяет команды пользователя.
  // Сброс сессии и следующее обновление заменяют объект ожидающего запроса.
  async _loadProfile() {
    const user = this.hass?.user?.id;
    const revision = this.account?.revision;
    if (this.isConnected === false || !this._connected || !user || !revision ||
        this._profileState?.waiting || this.addTrackId) return;
    const request = this._profileState = { loading: true, data: this._profileState?.data };
    const current = () => this._profileState === request && user === this.hass?.user?.id &&
      revision === this.account?.revision && this._connected;
    try {
      const data = await this.hass.callWS({ type: "sboom/account", action: "profile", revision });
      if (current()) this._profileState = data ? { data } : { error: true };
    } catch (error) {
      if (!current()) return;
      this._profileState = { error: true };
      if (["expired", "account_changed"].includes(error?.code)) this._emit("changed");
    }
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
      if (action === "share" && error?.code === "entry_in_use") {
        this._error = "Для этой колонки уже настроен доступ. Выберите другую колонку.";
      } else if (action === "share" && error?.code === "unauthorized") {
        this._error = "Проверьте права и выбранную колонку.";
      }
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
      if (action === "sync") {
        this._profileState = null;
        this._notice = "Библиотека обновлена";
      } else this._profileState = { waiting: true };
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
    this._more = false;
    this._panel = null;
    this._section = section;
    this._dialog = "";
    this._playlist = this._lists = null;
    return this._run(section, {}, data => {
      this._lists = data.playlists.filter(item => !this.addTrackId || item.owned === true);
    });
  }

  _loadPanel(section, offset = 0) {
    if (this._busy || this._draft || !this._connected) return;
    const previous = offset ? this._panel : null;
    this._more = true;
    this._section = section;
    this._dialog = "";
    this._playlist = this._lists = null;
    this._panel = previous;
    return this._run(section, offset ? { offset } : {}, data => {
      if (!previous) {
        this._panel = data;
        return;
      }
      const merged = { ...data };
      for (const key of ["tracks", "artists"]) {
        const items = [...(previous[key] || []), ...(data[key] || [])];
        merged[key] = [...new Map(items.map(item => [String(item.id), item])).values()];
      }
      this._panel = merged;
    });
  }

  _remove(kind, item) {
    const key = kind + "s";
    if (!this._panel?.[key]?.includes(item)) return;
    const podcast = kind === "podcast";
    return this._run(podcast ? "favorite" : "hide", {
      kind, content_id: String(item.id), enabled: false,
    }, () => {
      const panel = { ...this._panel, [key]: this._panel[key].filter(row => row !== item) };
      // Общий offset у скрытых треков и артистов. После удаления берём страницу
      // с перекрытием, а повтор другой группы отбрасываем при объединении.
      if (!podcast && panel.next_offset != null) panel.next_offset = Math.max(0, panel.next_offset - 1);
      this._panel = panel;
      this._notice = podcast ? "Подкаст убран из коллекции"
        : kind === "track" ? "Трек убран из скрытых" : "Артист убран из скрытых";
    });
  }

  _share(enabled) {
    const state = this._profileState;
    if (!this.hass?.user?.is_admin || !state?.data || state.loading) return;
    if (enabled) {
      if (this._dialog !== "share" || !this.shareEntryId || this._consentEntry !== this.shareEntryId ||
          state.data.shared_entry_id) return;
    } else if (this._dialog !== "settings" || !state.data.shared_entry_id) return;
    const fields = enabled ? { enabled, entry_id: this.shareEntryId } : { enabled };
    return this._run("share", fields, ({ shared_entry_id }) => {
      this._profileState = { data: { ...(this._profileState?.data || state.data), shared_entry_id } };
      this._show("settings");
      this._notice = shared_entry_id ? "Доступ включён" : "Доступ отключён";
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
      if (!rename) this._profileState = null;
      if (this.addTrackId) return this._finishAdd();
      const item = { id, title, owned: true };
      this._lists = rename
        ? this._lists.map(list => String(list.id) === String(id) ? { ...list, title } : list)
        : [item, ...this._lists];
      this._playlist = null;
      return this._open(id);
    });
  }

  _visibility() {
    const list = this._playlist;
    if (this._dialog !== "visibility" || this._draft || list?.owned !== true ||
        typeof list.is_public !== "boolean") return;
    const enabled = !list.is_public;
    return this._run("visibility", { content_id: String(list.id), enabled }, () => {
      this._playlist = { ...list, is_public: enabled };
      this._show();
      this._notice = enabled ? "Плейлист опубликован" : "Плейлист скрыт";
    });
  }

  _delete() {
    if (this._dialog !== "delete" || this._playlist?.owned !== true) return;
    const content_id = String(this._playlist.id);
    return this._run("delete", { content_id }, () => {
      this._profileState = null;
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
    this._consentEntry = dialog === "share" ? this.shareEntryId : null;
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

  _sharing() {
    const state = this._profileState;
    if (!this.hass?.user?.is_admin || !state?.data) return nothing;
    const shared = state.data.shared_entry_id;
    const target = shared && shared !== this.shareEntryId ? "другой колонки"
      : this.shareEntryName ? `колонки «${this.shareEntryName}»` : "выбранной колонки";
    if (this._dialog === "share") return html`
      <strong>Открыть доступ в Home Assistant?</strong>
      <p>Пользователи с доступом к колонке и автоматизации увидят счётчики библиотеки.
        Они смогут менять отметку «Нравится» и скрывать текущий трек в вашем Звуке.</p>
      <p>Включить доступ для ${target}?</p>
      <div class="line">
        ${this._button("Разрешить доступ", () => this._share(true), true, state.loading)}
        ${this._button("Отмена", () => this._show("settings"))}
      </div>`;
    return html`
      <strong>Доступ в Home Assistant</strong>
      ${shared || this.shareEntryId ? html`
        <p>${shared ? `Счётчики и кнопки включены для ${target}.`
          : `Можно включить счётчики и кнопки для ${target}.`}</p>
        <div class="line">
          ${shared ? this._button("Отключить доступ", () => this._share(false), false, state.loading)
            : this._button("Настроить доступ", () => this._show("share"), false, state.loading)}
        </div>` : html`<p>Для настройки доступа выберите одну колонку.</p>`}
    `;
  }

  _profileError() {
    return this._profileState?.error ? html`<div class="line">
      <span class="grow" role="status">Не удалось загрузить профиль</span>
      ${this._button("Повторить", this._loadProfile)}
    </div>` : nothing;
  }

  _settings() {
    const data = this._profileState?.data || {};
    const registered = dateLabel(data.registered);
    const synced = dateLabel(data.synced_at, true);
    const until = dateLabel(data.subscription_until);
    return html`
      <div class="line">
        <strong class="grow">Настройки Звука</strong>
        ${this._icon("Закрыть", "M6 6l12 12M6 18L18 6", () => this._show())}
      </div>
      ${this._profileError()}
      ${registered ? html`<p>В Звуке с ${registered}</p>` : nothing}
      ${typeof data.is_active === "boolean"
        ? html`<p>Профиль ${data.is_active ? "активен" : "неактивен"}</p>` : nothing}
      ${data.subscription || until ? html`<p>${data.subscription || "Подписка"}${until ? " до " + until : ""}</p>` : nothing}
      ${typeof data.allow_explicit === "boolean"
        ? html`<p>Контент 18+ ${data.allow_explicit ? "разрешён" : "скрыт"}</p>` : nothing}
      ${synced ? html`<p>Библиотека обновлена ${synced}</p>` : nothing}
      <div class="line">
        ${this._button("Заменить токен", () => this._show("replace"))}
        ${this._button("Отключить", () => this._show("disconnect"))}
      </div>
      ${this._sharing()}`;
  }

  _summary() {
    const state = this._profileState;
    const data = state?.data || {};
    return html`
      <div class="line profile">
        <div class="avatar" aria-hidden="true">
          <svg viewBox="0 0 24 24"><path d="M3 10v4m4-8v12m5-15v18m5-15v12m4-8v4"></path></svg>
          ${data.avatar_url?.startsWith("https://") ? html`<img alt="" referrerpolicy="no-referrer" loading="lazy"
            src=${data.avatar_url} @error=${event => { event.target.hidden = true; }}
            @load=${event => { event.target.hidden = false; }}>` : nothing}
        </div>
        <div class="identity grow">
          <strong title=${data.name || nothing}>${data.name || "Звук подключён"}</strong>
          ${data.subscription ? html`<span>${data.subscription}</span>` : nothing}
        </div>
        ${this._icon("Обновить библиотеку", "M20 5v6h-6M4 19v-6h6M5 8a8 8 0 0 1 15 3M19 16a8 8 0 0 1-15-3",
          () => this._status("sync"), !!this._draft)}
        ${this._icon("Настройки Звука", "M4 12h.5M12 12h.5M20 12h.5", () => this._show("settings"), !!this._draft)}
      </div>
      ${metrics(data.counts, countLabels)}
      ${this._profileError()}`;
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
    if (this._dialog === "share" && this._profileState?.data && this.hass?.user?.is_admin) return this._sharing();
    if (this._dialog === "settings" || this._dialog === "share") return this._settings();
    if (this._dialog === "replace") return this._login();
    if (this._connected) return this._summary();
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
        ${sections.map(([key, title]) =>
          html`<button aria-pressed=${String(this._section === key)} ?disabled=${disabled}
            @click=${() => this._section === key ? this._reset() : this._loadLists(key)}>${title}</button>`)}
        ${this._connected ? html`<button class="action" aria-expanded=${String(this._more)}
          ?disabled=${disabled} @click=${() => {
            const expand = !this._more;
            this._reset();
            this._more = expand;
          }}>Ещё <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 9l7 7 7-7"></path></svg></button>` : nothing}
      </div>
      ${this._more ? html`<div class="line sections" role="group" aria-label="Ещё из Звука">
        ${moreSections.map(([key, title]) => html`
          <button aria-pressed=${String(this._section === key)} ?disabled=${disabled}
            @click=${() => this._loadPanel(key)}>${title}</button>`)}
      </div>` : nothing}
      ${!this._connected && this.account
        ? html`<p>Поток, рекомендации и плейлисты доступны после подключения.</p>`
        : nothing}`;
  }

  _statistics(data) {
    const groups = [["artists", "Артисты"], ["tracks", "Треки"]];
    return html`
      <p>Последние прослушивания в Звуке (до 100 записей)</p>
      ${metrics(data, [
        ["total", "Прослушивания"], ["unique", "Разных треков"],
        ["followers", "Подписчики"], ["following", "Подписки"],
      ])}
      <div class="charts">
        ${groups.map(([key, title]) => {
          const rows = data[key];
          if (!rows?.length) return nothing;
          const max = Math.max(1, ...rows.map(row => row.count));
          return html`<div>
            <strong>${title}</strong>
            <ol>
              ${rows.map(row => html`<li>
                <span class="grow">${row.title}</span><b>${row.count}</b>
                <meter min="0" max=${max} value=${row.count} aria-hidden="true"></meter>
              </li>`)}
            </ol>
          </div>`;
        })}
      </div>
      ${data.total === 0 ? html`<p>В истории пока нет прослушиваний.</p>` : nothing}`;
  }

  _caption(item) {
    return html`<span class="caption grow">${item.title}
      ${item.subtitle ? html`<small>${item.subtitle}</small>` : nothing}</span>`;
  }

  _hidden(data) {
    const groups = [["track", "Треки"], ["artist", "Артисты"]];
    return html`
      ${groups.map(([kind, title]) => {
        const rows = data[kind + "s"];
        return rows?.length ? html`<strong>${title}</strong>
          ${rows.map(item => html`<div class="item">
            ${this._caption(item)}
            <button class="action" aria-label=${"Вернуть из скрытых — " + item.title}
              ?disabled=${!!this._busy} @click=${() => this._remove(kind, item)}>Вернуть</button>
          </div>`)}` : nothing;
      })}
      ${data.next_offset != null
        ? this._button("Показать ещё", () => this._loadPanel("hidden", data.next_offset))
        : !data.tracks?.length && !data.artists?.length
          ? html`<p>Нет скрытых треков и артистов.</p>` : nothing}`;
  }

  _podcasts(data) {
    const episodes = this._section === "episodes";
    const rows = data[this._section];
    if (!rows?.length) return html`<p>${episodes
      ? "В истории пока нет выпусков." : "В коллекции пока нет подкастов."}</p>`;
    return html`
      ${episodes ? html`<p>Выпуски из истории. Воспроизведение на колонке экспериментальное.</p>` : nothing}
      ${rows.map(item => html`<div class="item">
        <button class="open grow" ?disabled=${!!this._busy}
          aria-label=${(episodes ? "Воспроизвести выпуск " : "Открыть подкаст ") + item.title}
          @click=${() => this._emit(episodes ? "play" : "podcast", item)}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path
            d=${episodes ? "M7 5l11 7-11 7Z" : "M9 5l7 7-7 7"}></path></svg>
          ${this._caption(item)}
          ${episodes && item.duration > 0 ? html`<small>
            ${Math.floor(item.duration / 60)}:${String(Math.floor(item.duration % 60)).padStart(2, "0")}
          </small>` : nothing}
        </button>
        ${episodes ? nothing : this._icon("Убрать из коллекции — " + item.title,
          "M5 12h14", () => this._remove("podcast", item))}
      </div>`)}`;
  }

  _renderPanel() {
    if (!this._panel) return this._busy ? nothing :
      this._button("Повторить", () => this._loadPanel(this._section));
    if (this._section === "statistics") return this._statistics(this._panel);
    if (this._section === "hidden") return this._hidden(this._panel);
    return this._podcasts(this._panel);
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
    const visibility = typeof list.is_public === "boolean";
    const action = list.is_public ? "Скрыть" : "Опубликовать";
    if (visibility && this._dialog === "visibility") return html`
      <p>${action} плейлист «${list.title}»?
        ${list.is_public ? "Он больше не будет общедоступным." : "Другие пользователи Звука смогут его открыть."}</p>
      <div class="line">
        ${this._button(action, this._visibility, true)}
        ${this._button("Отмена", () => this._show())}
      </div>`;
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
        ${visibility ? this._button(action, () => this._show("visibility")) : nothing}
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
            ` : this.canOpenActions && !this._dialog
              ? this._icon("Действия с треком — " + (track.title || track.position),
                "M4 12h.5M12 12h.5M20 12h.5", () => this._emit("actions", track))
              : nothing}
          </div>`)}
      </div>
      ${list.next_offset != null ? this._button("Ещё треки", () => this._open(list.id, list.next_offset))
        : rows.length ? nothing : html`<p>В плейлисте нет доступных треков.</p>`}`;
  }

  render() {
    const adding = this.addTrackId && this._connected;
    const configuring = ["settings", "replace", "disconnect", "share"].includes(this._dialog);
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
        ? this._more ? this._renderPanel() : this._playlist ? this._renderPlaylist() : this._renderLists() : nothing}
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
      .profile { flex-wrap: nowrap; }
      .avatar {
        position: relative;
        width: 38px;
        height: 38px;
        border-radius: 50%;
        overflow: hidden;
        display: grid;
        place-items: center;
        background: var(--sb-glow-soft);
        color: var(--sb-ink);
      }
      .avatar img { position: absolute; width: 100%; height: 100%; object-fit: cover; }
      .identity { display: grid; gap: 1px; margin-inline-start: 4px; }
      .identity > * { white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
      .identity strong { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; white-space: normal; }
      .identity span, .metrics, small { font-size: 12px; color: var(--sb-ink-dim); }
      .metrics { display: flex; flex-wrap: wrap; gap: 5px 14px; margin: 10px 0; }
      .metrics div { display: flex; gap: 4px; }
      dd, li b {
        color: var(--sb-ink);
        margin: 0;
        font-weight: 600;
        font-variant-numeric: tabular-nums;
      }
      .sections button { flex: 1 1 auto; padding-inline: 5px; }
      .sections button svg { width: 14px; vertical-align: middle; }
      button[aria-expanded=true] svg { transform: rotate(180deg); }
      .charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(224px, 100%), 1fr)); gap: 14px; }
      .charts ol { padding: 0; margin: 0; }
      .charts li { display: flex; gap: 8px; position: relative; padding: 8px 0; overflow-wrap: anywhere; }
      .charts meter {
        position: absolute;
        bottom: 0;
        width: 100%;
        height: 4px;
      }
      .charts meter::-webkit-meter-bar { background: var(--sb-line); border: none; }
      .charts meter::-webkit-meter-optimum-value { background: var(--sb-accent); }
      .item, .open { display: flex; gap: 8px; align-items: center; }
      .item { padding-block: 4px; }
      .item + .item { border-top: 1px solid var(--sb-line); }
      .open {
        border: 0;
        border-radius: var(--sb-radius-sm);
        background: transparent;
        color: var(--sb-ink);
        padding: 4px 0;
        min-height: var(--sb-button-height);
        font: inherit;
        text-align: left;
        cursor: pointer;
      }
      .open:enabled:hover { background: var(--sb-elev-2); }
      .open svg { width: 16px; }
      .caption { overflow-wrap: anywhere; }
      .caption small { display: block; font-weight: 400; margin-top: 2px; }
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
      @container (max-width: 390px) {
        .sections button { flex-basis: calc(50% - 3px); }
        .playlist-tools .action { padding-inline: 5px; }
      }
    `];
  }
}

if (!customElements.get("sboom-account")) customElements.define("sboom-account", SboomAccount);
