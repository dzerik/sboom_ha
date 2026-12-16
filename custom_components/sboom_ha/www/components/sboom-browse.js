/**
 * SBoom — Browse (единый drill-down браузер каталога Звука).
 *
 * Постоянный поиск, выбранный раздел в _stack[0], открытые страницы над ним.
 * Плитки открывают страницы. Строки играют на выбранной цели или переключают
 * трек внутри радио. Управление радио не зависит от навигации по каталогу.
 * ВАЖНО: WS-поле идентификатора — `content_id` (не `id`, оно занято HA).
 *
 * Компонент потребляет дизайн-токены --sb-* (заданы на host, см. DESIGN_SPEC.md)
 * и НЕ переопределяет их. Тёмная «сцена»: карточка --sb-elev, hover --sb-elev-2,
 * текст --sb-ink / --sb-ink-dim / --sb-ink-faint, акцент --sb-accent.
 */

import { LitElement, html, css, nothing } from "../lit-base.js";
import { choiceStyles } from "./sboom-tokens.css.js";
import { targetFields } from "./sboom-target.js";
import { musicItem } from "./sboom-music.js";
import { queueEditorStyles, renderQueueEditor, renderQueueActions } from "./sboom-queue-editor.js";
const _historyVersion = new URL(import.meta.url).searchParams.get("v");
await import(`./sboom-history.js${_historyVersion ? `?v=${_historyVersion}` : ""}`);
await import(`./sboom-actions.js${_historyVersion ? `?v=${_historyVersion}` : ""}`);
await import(`./sboom-account.js${_historyVersion ? `?v=${_historyVersion}` : ""}`);
await import(`./sboom-zvuk-actions.js${_historyVersion ? `?v=${_historyVersion}` : ""}`);
// Примитивы sboom-track-row / sboom-tile прелоадятся host'ом (sboom-panel.js)
// с cache-bust ?v — здесь используем только теги (регистрируются глобально).

const DEBOUNCE_MS = 350;
const SEARCH_LIMIT = 8;
const TOP_TRACKS_MAX = 8;

class SboomBrowse extends LitElement {
  static get properties() {
    return {
      hass: { type: Object },
      tools: { attribute: false },
      targets: { attribute: false },
      saveTools: { attribute: false },
      _item: { state: true },
      entryId: { type: String },
      pairId: { type: String },
      stereo: { type: Object },
      track: { attribute: false },
      connected: { type: Boolean },
      _radio: { state: true },
      _account: { state: true },
      _profileRevision: { state: true },
      _addTrackId: { state: true },
      _radioBusy: { state: true },
      _radioError: { state: true },
      _wave: { state: true },
      currentTrackId: { type: String },
      historyTrackKey: { type: String },
      _stack: { type: Array, state: true },
      _query: { type: String, state: true },
      _queue: { type: Array, state: true },
      _queueLoading: { type: Boolean, state: true },
      _queueHint: { type: String, state: true },
      _navLoading: { type: Boolean, state: true },
      _pendingId: { type: String, state: true },
      _historyRevision: { type: Number, state: true },
      _replacing: { state: true },
    };
  }

  constructor() {
    super();
    this.hass = null;
    this.entryId = null;
    this.pairId = null;
    this._queueRequest = 0;
    this._generation = 0;
    this._radioRequest = 0;
    this._accountRequest = 0;
    this._profileRevision = 0;
    this._account = null;
    this._addTrackId = null;
    this._wave = { mood: 0.5, energy: 0.5 };
    this.currentTrackId = null;
    this._stack = [{ kind: "queue" }];
    this._query = "";
    this._queue = [];
    this._queueLoading = false;
    this._queueFetched = false;
    this._navLoading = false;
    this._debounce = null;
    this._reqId = 0;
    this._animKey = "";
    this._pendingId = null; // оптимистичная подсветка запускаемого трека
    this._pendingTimer = null;
    this._lastPlayId = null; // дедуп двойных play-команд
    this._lastPlayAt = 0;
    this._historyRevision = 0;
  }

  connectedCallback() {
    super.connectedCallback();
    // The first updated() loads the initial target. Reconnects need a new request.
    if (this.hass && this.hasUpdated) {
      this._fetchQueue();
      this._readAccount();
      if (["radio", "queue"].includes(this._active.kind)) this._radioCommand("status");
    }
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this._cancelRequests();
    // Не оставляем личный каталог в отсоединённой карточке.
    if (this._stack[0]?.kind === "library" || this._active.loading) {
      this._stack = [{ kind: "queue" }];
      this._query = "";
    }
  }

  _cancelRequests() {
    this._accountRequest++;
    this._account = null;
    this._addTrackId = null;
    this._item = null;
    this._replacing = false;
    this._generation++;
    this._reqId++;
    this._queueRequest++;
    this._resetRadio();
    this._queueLoading = false;
    this._navLoading = false;
    this._lastPlayId = null;
    this._pendingId = null;
    if (this._debounce) clearTimeout(this._debounce);
    clearTimeout(this._queueSync);
    clearTimeout(this._pendingTimer);
  }

  shouldUpdate(changed) {
    // Списки не зависят от каждого события HA или тика плеера.
    // Караоке нужны свежие метки времени даже в пределах одной песни.
    if (!changed.size || [...changed.keys()].some(k => k !== "hass" && k !== "track")) return true;
    if (changed.has("hass") && (!this._queueFetched || this._userChanged(changed))) return true;
    return changed.has("track") && (this._active.kind === "karaoke" ||
      changed.get("track")?.title !== this.track?.title);
  }

  _userChanged(changed) {
    return changed.has("hass") && changed.get("hass")?.user?.id !== this.hass?.user?.id;
  }

  updated(changed) {
    if (changed.has("tools") && !this.tools) this._item = null;
    const sourceChanged = this.pairId && changed.has("stereo") &&
      changed.get("stereo")?.source_entry_id !== this.stereo?.source_entry_id;
    if (sourceChanged || changed.has("currentTrackId") || changed.has("historyTrackKey")) this._historyRevision += 1;
    const targetChanged = changed.has("entryId") || changed.has("pairId") || this._userChanged(changed);
    if (targetChanged) {
      this._cancelRequests();
      if (this.hass) this._readAccount();
      // Смена колонки — сброс в корень + перечитать очередь.
      this._stack = [{ kind: "queue" }];
      this._query = "";
      this._queue = [];
      this._queueFetched = false;
      if (this.hass) this._fetchQueue();
    } else if (sourceChanged) {
      this._resetRadio();
      clearTimeout(this._queueSync);
      this._queueRequest++;
      this._queue = [];
      this._queueLoading = false;
      this._queueFetched = false;
      if (this.hass) this._fetchQueue();
    } else if (
      changed.has("hass") &&
      this.hass &&
      !this._queueFetched &&
      !this._queueLoading
    ) {
      // HA заменяет объект hass на каждый state_changed — тянем очередь один
      // раз на колонку (флаг), а не пока пусто (иначе спам backend'а).
      this._fetchQueue();
    }
    if ((["radio", "queue"].includes(this._active.kind) || this._radio?.active) &&
        (sourceChanged || changed.has("currentTrackId") || changed.has("connected"))) {
      this._radioCommand("status");
    }
    const radioMoved = changed.has("_radio") && changed.get("_radio")?.current_id !== this._radio?.current_id;
    if (this._active.kind === "radio" && this._radio?.active && (changed.has("_stack") || radioMoved)) {
      // Прокручиваем только очередь. scrollIntoView сдвинул бы всю карточку.
      const row = this.renderRoot?.querySelector(".rows .with-menu:has(sboom-track-row[active])");
      if (row) {
        const list = row.parentElement;
        const top = row.offsetTop - list.offsetTop;
        if (top < list.scrollTop || top + row.offsetHeight > list.scrollTop + list.clientHeight) {
          list.scrollTop = Math.max(0, top - row.offsetHeight);
        }
      }
    }
    // Сменился текущий трек. Перечитываем очередь ТОЛЬКО если новый трек ушёл
    // из неё (реальная смена контекста) — иначе не трогаем список (подсветка
    // сдвинется сама), чтобы не пересобирать DOM под пальцем пользователя.
    if (
      changed.has("currentTrackId") &&
      !targetChanged && !sourceChanged &&
      this.hass &&
      this._active.kind === "queue" &&
      this.currentTrackId != null
    ) {
      const inQueue = (this._queue || []).some(
        (t) => String(t.track_id) === String(this.currentTrackId)
      );
      if (!inQueue) {
        clearTimeout(this._queueSync);
        this._queueSync = setTimeout(() => {
          this._queueFetched = false;
          this._fetchQueue();
        }, 2000);
      }
    }
    // Колонка подтвердила переключение на запускаемый трек — снимаем pending.
    if (
      changed.has("currentTrackId") &&
      this._pendingId != null &&
      String(this.currentTrackId) === String(this._pendingId)
    ) {
      this._pendingId = null;
      clearTimeout(this._pendingTimer);
    }
    // Плавный fade при смене активного представления.
    const key = this._activeKey();
    if (key !== this._animKey) {
      this._animKey = key;
      this._animateView();
    }
  }

  // ── Навигационный стек ─────────────────────────────────────────
  get _active() {
    return this._stack[this._stack.length - 1] || { kind: "queue" };
  }

  _activeKey() {
    const v = this._active;
    return `${this._stack.length}:${v.kind}:${v.title || v.query || ""}`;
  }

  _push(view) {
    this._stack = [...this._stack, view];
  }

  _replaceTop(patch) {
    const next = this._stack.slice();
    next[next.length - 1] = { ...next[next.length - 1], ...patch };
    this._stack = next;
  }

  _pop() {
    if (this._stack.length <= 1) return;
    this._cancelNavigation();
    this._stack = this._stack.slice(0, -1);
    // Синхронизируем строку поиска с тем, куда вернулись.
    const top = this._active;
    if (top.kind === "radio") this._radioCommand("status");
    if (top.loading) {
      if (top.kind === "library") this._library(top.section);
      if (top.kind === "discover" || top.kind === "karaoke") this._section(top.kind);
    }
    this._query = ["search", "spoken"].includes(top.kind) ? top.query || "" : "";
    // Вернулись к очереди — перечитываем на актуальную (пока браузили,
    // текущий трек/контекст мог смениться).
    if (top.kind === "queue" && this.hass) {
      this._queueFetched = false;
      this._fetchQueue();
    }
  }

  _animateView() {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    this.updateComplete.then(() => {
      const el = this.renderRoot?.querySelector(".view");
      if (!el || !el.animate) return;
      el.animate(
        [
          { opacity: 0, transform: "translateY(6px)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: 220, easing: "cubic-bezier(0.22,0.61,0.36,1)" }
      );
    });
  }

  // ── Данные: очередь ────────────────────────────────────────────
  async _fetchQueue() {
    const target = targetFields(this.entryId, this.pairId);
    if (!this.hass || this.isConnected === false || !target) return;
    const request = ++this._queueRequest;
    this._queueLoading = true;
    this._queueHint = "";
    this._queueFetched = true; // тянем один раз на колонку (см. updated)
    try {
      const resp = await this.hass.callWS({
        type: "sboom/queue",
        ...target,
      });
      if (request !== this._queueRequest) return;
      this._queue = resp?.queue || [];
    } catch (err) {
      if (request !== this._queueRequest) return;
      this._queue = [];
      if (err.code === "stereo_source_unknown") this._queueHint = err.message;
      else this._toast(`Ошибка очереди: ${err.message || err}`, "error");
    } finally {
      if (request === this._queueRequest) this._queueLoading = false;
    }
  }

  // ── Данные: поиск ──────────────────────────────────────────────
  _onInput(e) {
    this._query = e.target.value;
    if (this._active.kind === "spoken") {
      this._cancelNavigation();
      this._replaceTop({ data: null, error: "", loading: false, query: this._query });
    }
    // Пока не истекла задержка поиска, открытая библиотека может догрузиться.
    if (this._active.kind === "search" || this._navLoading) this._cancelNavigation();
    else clearTimeout(this._debounce);
    const q = this._query.trim();
    if (!q) {
      // Очистка: если верхний view — search, возвращаемся назад.
      if (this._active.kind === "search") this._pop();
      return;
    }
    this._debounce = setTimeout(() => this._runSearch(q, true), DEBOUNCE_MS);
  }

  _onSubmit(e) {
    e.preventDefault();
    if (this._debounce) clearTimeout(this._debounce);
    const q = this._query.trim();
    if (q) this._runSearch(q);
  }

  _clearSearch() {
    if (this._debounce) clearTimeout(this._debounce);
    this._query = "";
    if (this._active.kind === "spoken") this._section("spoken");
    if (this._active.kind === "search") this._pop();
    const input = this.renderRoot?.querySelector("input");
    if (input) input.focus();
  }

  async _runSearch(query, typing = false) {
    if (!this.hass) return;
    if (this._active.kind === "spoken") {
      this._replaceTop({ query });
      return this._loadMusic({ action: "spoken_search", query });
    }
    this._cancelNavigation();
    // Верхний view не search → push; иначе обновляем существующий.
    if (this._active.kind === "search") {
      this._replaceTop({ query, loading: true, result: null, error: "" });
    } else {
      this._push({
        kind: "search",
        query,
        result: null,
        loading: true,
        searched: false,
      });
    }
    const reqId = this._reqId;
    try {
      // Распознавание и проверка адресов выполняются на сервере. Ссылка не
      // становится текстовым запросом к поисковику и не запускается сама.
      const link = /^(?:[a-z][\w+.-]*:\/\/|(?:[\w-]+\.)*zvuk\.com\/|zvk\.onelink\.me\/)/i.test(query);
      let resp;
      if (link) {
        const item = await this.hass.callWS({ type: "sboom/music", action: "resolve", url: query });
        const key = { artist: "artists", release: "releases", playlist: "playlists" }[item?.pt];
        if (!item?.id) throw new Error("Проверьте ссылку Звука");
        resp = { [key || "tracks"]: [item] };
      } else {
        resp = await this.hass.callWS({
          type: "sboom/search", query, limit: SEARCH_LIMIT,
          ...(typing && query.length <= 3 ? { quick: true } : {}),
        });
      }
      if (reqId !== this._reqId) return; // устаревший ответ
      if (this._active.kind !== "search") return; // ушли со страницы
      this._replaceTop({ result: resp || {}, loading: false, searched: true });
    } catch (err) {
      if (reqId !== this._reqId) return;
      if (this._active.kind === "search") {
        this._replaceTop({ result: null, loading: false, searched: true, error: err.message || "Ошибка поиска" });
      }
    }
  }

  // ── Действия: @open от примитивов ──────────────────────────────
  _onOpen(e) {
    const detail = e.detail || {};
    if (detail.track) {
      if (this._active.kind === "radio") {
        const id = detail.track.id ?? detail.track.track_id;
        if (id != null) return this._radioCommand("select", { content_id: String(id) });
        return;
      }
      return this._playTrack(detail.track);
    } else if (detail.item) {
      return this._onTileOpen(detail.item);
    }
  }

  async _playTrack(track) {
    const contentId = String(track.id ?? track.track_id ?? "");
    if (!contentId || !this._canPlay()) return;
    if (this._replaceTrackId) return this._play(contentId, track.pt || "track", false, track);
    // Оптимистично подсвечиваем выбранный трек и честно сообщаем — колонка
    // грузит трек с заметной задержкой (несколько секунд).
    this._pendingId = contentId;
    clearTimeout(this._pendingTimer);
    this._pendingTimer = setTimeout(() => {
      this._pendingId = null;
    }, 25000);
    this._toast(track.title ? `Запускаю «${track.title}»…` : "Запускаю…", "info");
    await this._play(contentId, track.pt || "track", true, track);
  }

  _cancelNavigation() {
    clearTimeout(this._debounce);
    this._reqId++;
    this._navLoading = false;
  }

  _onTileOpen(item) {
    if (["book", "podcast"].includes(item.type)) return this._drill(item, item.type, "sboom/music");
    if (item.type === "artist") return this._drillArtist(item);
    if (item.type === "release") return this._drillAlbum(item);
    if (item.type === "playlist") return this._drill(item, "playlist", "sboom/music");
  }

  _drillArtist(item) {
    return this._drill(item, "artist", "sboom/artist");
  }

  _drillAlbum(item) {
    return this._drill(item, "album", "sboom/release");
  }

  async _drill(item, kind, type) {
    if (!this.hass || item?.id == null) return;
    this._cancelNavigation();
    const request = this._reqId;
    this._navLoading = true;
    try {
      const result = await this.hass.callWS({
        type, content_id: String(item.id),
        ...(type === "sboom/music" ? { action: kind } : {}),
      });
      if (request !== this._reqId) return;
      if (!result) throw new Error("Запись недоступна");
      const data = { ...item, ...result };
      this._push({ kind, data, title: data.title });
      this._query = "";
    } catch (err) {
      if (request === this._reqId) this._toast(err.message || "Не удалось открыть страницу", "error");
    } finally {
      if (request === this._reqId) this._navLoading = false;
    }
  }

  async _page() {
    const { kind, data, section } = this._active;
    if (!data || this._navLoading) return;
    const spoken = ["book", "podcast"].includes(kind);
    const library = kind === "library";
    const byOffset = kind === "playlist" || spoken || library;
    if (byOffset ? data.next_offset == null : !data.cursor) return;
    const request = ++this._reqId;
    this._navLoading = true;
    try {
      const fields = library ? { action: "library", section, offset: data.next_offset } : {
        content_id: String(data.id),
        ...(byOffset ? { action: kind, offset: data.next_offset }
          : { action: "discography", cursor: data.cursor }),
      };
      const result = await this.hass.callWS({
        type: "sboom/music", ...fields,
      });
      if (request !== this._reqId) return;
      if (library && !result.connected) {
        this._replaceTop({ data: result, confirm: false });
      } else if (byOffset) {
        // Плейлисты допускают повторы. Смещение учитывает и недоступные треки.
        const next_offset = result.next_offset > data.next_offset ? result.next_offset : null;
        const page = { ...data, next_offset };
        const keys = library ? ["artists", "tracks", "releases", "playlists"] : [spoken ? "items" : "tracks"];
        for (const key of keys) {
          page[key] = [...(data[key] || []), ...(result[key] || [])];
        }
        this._replaceTop({ data: page });
      } else {
        const releases = data.releases || [];
        const seen = new Set(releases.map(a => String(a.id)));
        const more = result.releases.filter(a => !seen.has(String(a.id)));
        const cursor = result.cursor !== data.cursor && more.length ? result.cursor : null;
        this._replaceTop({ data: { ...data, releases: [...releases, ...more], cursor } });
      }
    } catch (err) {
      if (request === this._reqId) {
        if (library) this._readAccount();
        this._toast(err.message || "Не удалось загрузить продолжение", "error");
      }
    } finally {
      if (request === this._reqId) this._navLoading = false;
    }
  }

  async _readAccount() {
    const request = ++this._accountRequest;
    const owner = this.hass?.user?.id;
    if (!owner) return;
    try {
      const state = await this.hass.callWS({type: "sboom/account", action: "status"});
      if (request !== this._accountRequest || this.hass?.user?.id !== owner) return;
      const changed = this._account && state.revision !== this._account.revision;
      this._account = state;
      if (changed) {
        this._addTrackId = null;
        if (this._radio?.kind === "personal") this._resetRadio();
        if (this._active.kind === "library") await this._library("favorites");
      }
    } catch {
      if (request === this._accountRequest) this._account = null;
    }
  }

  async _accountChanged(status) {
    if (!status) return this._readAccount();
    ++this._accountRequest;
    if (this._radio?.kind === "personal" && status.revision !== this._account?.revision) this._resetRadio();
    this._account = status;
    this._addTrackId = null;
    // The first page fetches a fresh collection when the user has just connected.
    if (this._active.kind === "library") await this._library(this._active.section || "favorites");
  }

  get _sharingTarget() {
    let id = this.entryId;
    if (this.pairId) {
      // One set of entities on the left speaker. Never guess a channel.
      const members = this.targets?.find(t => t.pair_id === this.pairId)?.members || [];
      const left = members.filter(member => String(member.channel).toLowerCase() === "left");
      if (members.length !== 2 || left.length !== 1) return null;
      id = left[0].entry_id;
    }
    return id ? this.targets?.find(target => target.entry_id === id) || null : null;
  }

  _onZvukItemChanged(event) {
    if (event.detail === "stale") return this._readAccount();
    this._profileRevision++;
    if (event.detail === "favorite" && this._active.kind === "library") {
      this._library(this._active.section || "favorites");
    }
  }

  _openAddTrack(id) {
    if (!this._account?.connected) return;
    this._addTrackId = String(id);
    this._section("library");
  }

  _personalFlow() {
    if (!this._account?.connected || !this._canPlay()) return;
    return this._radioCommand("personal",
      this._replaceTrackId ? {replace_track_id: this._replaceTrackId} : {});
  }

  _library(section, disconnect = false) {
    this._replaceTop({ section, confirm: false });
    return this._loadMusic(disconnect ? { action: "disconnect_library" } : { action: "library", section });
  }

  async _loadMusic(fields) {
    this._cancelNavigation();
    const request = this._reqId;
    this._replaceTop({ loading: true, error: "", data: null });
    try {
      const data = await this.hass.callWS({ type: "sboom/music", ...fields });
      if (request === this._reqId) this._replaceTop({ data, loading: false });
    } catch (err) {
      if (request === this._reqId) {
        this._replaceTop({ error: err.message || "Не удалось загрузить музыку", loading: false });
        if (fields.action === "library") this._readAccount();
      }
    }
  }

  _resetRadio() {
    this._radioRequest++;
    this._radio = null;
    this._radioError = "";
    this._radioBusy = false;
  }

  _startRadio(kind, seed) {
    const options = kind === "wave" ? this._wave : { seed: String(seed) };
    return this._radioCommand("start", {
      kind, ...options,
      ...(this._replaceTrackId ? { replace_track_id: this._replaceTrackId } : {}),
    });
  }

  async _radioCommand(action, options = {}) {
    const target = targetFields(this.entryId, this.pairId);
    if (!target || !this.hass || this.isConnected === false || this._radioBusy) return;
    if (action === "start" && !this._canPlay()) return;
    const request = ++this._radioRequest;
    const view = this._active;
    this._radioBusy = action !== "status";
    this._radioError = "";
    try {
      const state = await this.hass.callWS({ type: "sboom/radio", ...target, action, ...options });
      if (request !== this._radioRequest) return;
      this._radio = state;
      if (action === "enqueue") this._toast("Добавлено в очередь HA", "info");
      if (["start", "personal"].includes(action) && view === this._active && view.kind !== "radio") {
        this._cancelNavigation();
        this._query = "";
        this._push({ kind: "radio", title: action === "personal" ? "Мой поток" : "Автоподбор" });
      }
    } catch (err) {
      if (request !== this._radioRequest) return;
      if (err.code === "unauthorized" || ["start", "personal"].includes(action)) this._radio = null;
      if (action === "personal" || this._radio?.kind === "personal") this._readAccount();
      this._radioError = err.message || "Не удалось обновить очередь треков";
      if (this._active.kind !== "radio" && action !== "status") this._toast(this._radioError, "error");
    } finally {
      if (request === this._radioRequest) this._radioBusy = false;
    }
  }

  _onHistoryPlay(event) {
    const item = event.detail;
    if (item?.id && item?.kind) this._play(String(item.id), item.kind, false, item);
  }

  get _replaceTrackId() {
    const previous = this.stereo?.replace_track_id;
    return this.pairId && previous && previous === String(this.currentTrackId) ? previous : null;
  }

  _canPlay() {
    if (this._replacing) return false;
    if (!this.hass || this.isConnected === false || !targetFields(this.entryId, this.pairId)) return false;
    if (this.connected === false) {
      this._toast("Колонка недоступна", "info");
      return false;
    }
    if (this.stereo?.stereo_playback_blocked && !this._replaceTrackId) {
      this._toast(this.stereo.stereo_playback_block_reason || "Запуск временно недоступен", "info");
      return false;
    }
    return true;
  }

  async _play(contentId, pt, silent, item = {}) {
    if (!contentId || !this._canPlay()) return;
    const replaceTrack = this._replaceTrackId;
    const generation = this._generation;
    // Дедуп: один пользовательский клик может породить 2 события (pointer/
    // click + ре-рендер) — не шлём одинаковую play-команду дважды за 2с,
    // иначе колонка получает бэклог deeplink'ов.
    const now = Date.now();
    const playKey = `${this.pairId || this.entryId}:${pt || "track"}:${contentId}`;
    if (this._lastPlayId === playKey && now - this._lastPlayAt < 2000) {
      return;
    }
    this._lastPlayId = playKey;
    this._lastPlayAt = now;
    this._replacing = !!replaceTrack;
    try {
      const artists = Array.isArray(item.artists) ? item.artists
        .map((artist) => typeof artist === "string" ? artist : artist?.title || artist?.name || "")
        .filter(Boolean).join(", ") : "";
      const res = await this.hass.callWS({
        type: "sboom/play",
        content_id: contentId,
        pt: pt || "track",
        ...(replaceTrack ? { replace_track_id: replaceTrack } : {}),
        // A single has no album queue to preserve. R2 can ignore its release link.
        ...(this.pairId && pt === "track" && this._active?.kind === "album"
          && this._active.data?.id && this._active.data.tracks?.length !== 1
          ? { release_id: String(this._active.data.id) } : {}),
        ...targetFields(this.entryId, this.pairId),
        history_item: {
          title: String(item.title || contentId).slice(0, 512),
          subtitle: String(item.subtitle || item.artist || artists).slice(0, 512),
          ...(item.cover_url ? { cover_url: String(item.cover_url).slice(0, 2048) } : {}),
        },
      });
      if (generation !== this._generation) return;
      if (!res?.success) throw new Error(res?.message || res?.block_reason || "Колонка не подтвердила запуск");
      this._historyRevision += 1;
      this._resetRadio();
      if (!silent) this._toast(this.pairId && pt !== "track" ? "Команда принята" : "Запущено", "success");
    } catch (err) {
      if (generation !== this._generation) return;
      if (this._lastPlayId === playKey) this._lastPlayId = null;
      if (this._pendingId === contentId) {
        this._pendingId = null;
        clearTimeout(this._pendingTimer);
      }
      this._toast(`Ошибка: ${err.message || err}`, "error");
    } finally {
      if (generation === this._generation && replaceTrack) this._replacing = false;
    }
  }

  _toast(message, type) {
    this.dispatchEvent(
      new CustomEvent("toast", {
        detail: { message, type },
        bubbles: true,
        composed: true,
      })
    );
  }

  // ── Хелперы отрисовки ──────────────────────────────────────────
  _isCurrent(id) {
    const s = String(id);
    return (
      (this.currentTrackId != null && s === String(this.currentTrackId)) ||
      (this._pendingId != null && s === String(this._pendingId))
    );
  }

  _asItem(raw, type, pt) {
    // Нормализация raw-данных из WS в контракт <sboom-tile>.
    return {
      id: raw.id,
      title: raw.title,
      subtitle: raw.subtitle,
      cover_url: raw.cover_url,
      palette: raw.palette,
      type,
      pt: raw.pt || pt,
    };
  }

  _activeTitle() {
    const v = this._active;
    if (v.kind === "queue") return "Очередь";
    if (v.kind === "search") return v.query?.includes("://") ? "Ссылка Звука" : v.query || "Поиск";
    return v.title || "";
  }

  static get styles() {
    return css`
      ${choiceStyles}
      ${queueEditorStyles}
      :host {
        display: block;
        container-type: inline-size;
        min-width: 0;
        color: var(--sb-ink);
        font-family: system-ui, "Segoe UI", Roboto, sans-serif;
      }

      .card {
        position: relative;
      }
      /* ── Строка поиска (персистентная) ───────────────────────── */
      form {
        position: relative;
        display: block;
      }
      .search-icon,
      .clear {
        position: absolute;
        top: 50%;
        transform: translateY(-50%);
        display: inline-flex;
        color: var(--sb-ink-faint);
      }
      .search-icon {
        left: 14px;
        pointer-events: none;
      }
      .search-icon svg,
      .clear svg {
        width: 18px;
        height: 18px;
        display: block;
        fill: none;
        stroke: currentColor;
        stroke-width: 2;
        stroke-linecap: round;
      }
      input[type="search"] {
        width: 100%;
        box-sizing: border-box;
        padding: 12px 44px;
        border: 1px solid var(--sb-line);
        border-radius: var(--sb-radius-sm);
        background: var(--sb-stage, var(--sb-elev));
        color: var(--sb-ink);
        font-size: 15px;
        font-family: inherit;
        transition: border-color 0.18s ease, box-shadow 0.18s ease;
      }
      input::placeholder {
        color: var(--sb-ink-dim);
      }
      input:hover {
        border-color: color-mix(in srgb, var(--sb-ink) 16%, transparent);
      }
      input[type="search"]:focus {
        outline: none;
        border-color: var(--sb-accent);
        box-shadow: 0 0 0 3px var(--sb-glow-soft);
      }
      input::-webkit-search-cancel-button {
        -webkit-appearance: none;
        appearance: none;
      }
      .clear {
        right: 8px;
        width: 30px;
        height: 30px;
        align-items: center;
        justify-content: center;
        border: none;
        border-radius: 50%;
        background: transparent;
        color: var(--sb-ink-dim);
        cursor: pointer;
        transition: background 0.16s ease, color 0.16s ease;
      }
      .clear:hover {
        background: var(--sb-elev-2);
        color: var(--sb-ink);
      }

      /* ── Слим-хедер «назад» ──────────────────────────────────── */
      .nav {
        display: flex;
        align-items: center;
        gap: 8px;
        margin-top: 12px;
      }
      .section-tabs {
        display: grid;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: 6px;
        margin-top: 12px;
      }
      .section-tabs button { padding-inline: 2px; overflow-wrap: anywhere; }
      .section-tabs .zvuk { display: inline-flex; align-items: center; justify-content: center; gap: 5px; }
      .zvuk img { flex: none; }
      @container (min-width: 575px) {
        .section-tabs { grid-auto-flow: column; grid-template-columns: none; grid-auto-columns: 1fr; }
      }
      .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-block: 10px; }
      .controls button[aria-pressed] { flex: 1; padding-inline: 5px; white-space: nowrap; }
      .controls[hidden] { display: none; }
      .spoken-row { display: flex; align-items: center; gap: 12px; min-height: 48px;
        width: 100%; padding: 8px; border-radius: var(--sb-radius-sm); text-align: start; }
      .spoken-row:hover { background: var(--sb-elev-2); }
      .spoken-row img { width: 44px; height: 44px; object-fit: cover; border-radius: 6px; }
      .spoken-row span { flex: 1; overflow-wrap: anywhere; }
      .spoken-row small { display: block; color: var(--sb-ink-dim); }
      .spoken-row ha-icon { color: var(--sb-accent); }
      .rows > * { flex: none; }
      .covers {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(min(126px, 45%), 1fr));
        gap: 6px;
        --tile-width: 100%;
      }
      .covers .tile-wrap { min-width: 0; }
      .load { margin-block: 8px; width: 100%; }
      .hint { margin: 6px 0 12px; color: var(--sb-ink-dim); font-size: 13px; line-height: 1.5; overflow-wrap: anywhere; }
      .station { display: flex; align-items: center; min-width: 0; gap: 10px; overflow-wrap: anywhere; }
      .station .hint { margin: 0; }
      .station strong { font: 650 18px/1.2 var(--sb-disp); }
      .station .broadcast { width: 28px; height: 28px; color: var(--sb-accent); }
      svg.broadcast {
        flex: none; width: 19px; height: 19px; stroke: currentColor;
        stroke-linecap: round; fill: none; stroke-width: 1.7;
      }
      .action.seed, .action.from-artist {
        display: inline-flex; align-items: center; gap: 7px; text-align: left;
        overflow-wrap: anywhere; align-self: flex-start;
      }
      .seed { margin: 8px 0 20px; }
      summary { cursor: pointer; font: var(--sb-control-font); color: var(--sb-ink); padding-block: 10px; }
      .wave { display: grid; gap: 18px; margin-top: 16px; }
      .wave .play-pill { justify-self: start; }
      .dial { display: grid; gap: 6px; font-size: 14px; font-weight: 600; }
      .dial > span { display: flex; justify-content: space-between; font: var(--sb-control-font); color: var(--sb-ink-dim); }
      .dial input { width: 100%; margin: 0; min-height: 24px; accent-color: var(--sb-accent); cursor: pointer; }
      .dial select {
        width: 100%; font: var(--sb-control-font); padding: 9px;
        border-radius: var(--sb-radius-sm); border: 1px solid var(--sb-line);
        color: var(--sb-ink); background: var(--sb-elev);
      }
      .dial input:focus-visible { outline: 2px solid var(--sb-accent); border-radius: var(--sb-radius-sm); }
      .with-menu { display: flex; align-items: center; min-height: 48px; }
      .with-menu sboom-track-row { flex: 1; min-width: 0; }
      .tile-wrap { position: relative; scroll-snap-align: start; }
      .more {
        display: inline-flex; align-items: center; justify-content: center;
        flex: none; width: 40px; height: 40px; padding: 0;
        cursor: pointer; color: var(--sb-ink-dim); background: transparent;
        border: 0; border-radius: var(--sb-radius-sm);
      }
      .more:hover { color: var(--sb-ink); background: var(--sb-elev-2); }
      .more svg:not(.broadcast) { width: 20px; fill: currentColor; }
      .tile-wrap .more {
        position: absolute; top: 6px; right: 4px; color: white;
        background: var(--sb-frost); border-radius: 50%; width: 36px; height: 36px;
      }
      .favorite {
        display: grid; gap: 3px; flex: 1; min-width: 0; color: var(--sb-ink);
        background: transparent; border: 0; cursor: pointer; padding: 9px;
        font: var(--sb-control-font); text-align: left; border-radius: var(--sb-radius-sm);
      }
      .favorite:hover { background: var(--sb-elev-2); }
      .favorite span, .favorite small { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
      .favorite small { font-size: 12px; color: var(--sb-ink-dim); }
      .back {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: var(--sb-button-height);
        height: var(--sb-button-height);
        flex: none;
        border: 1px solid var(--sb-line);
        border-radius: var(--sb-radius-sm);
        background: transparent;
        color: var(--sb-ink-dim);
        cursor: pointer;
        transition: color 0.15s ease, background 0.15s ease,
          border-color 0.15s ease;
      }
      .back:hover {
        color: var(--sb-ink);
        background: var(--sb-elev-2);
      }
      .back svg {
        width: 18px;
        height: 18px;
        fill: none;
        stroke: currentColor;
        stroke-width: 2;
        stroke-linecap: round;
        stroke-linejoin: round;
      }
      .nav-title {
        min-width: 0;
        font-size: 15px;
        font-weight: 600;
        color: var(--sb-ink);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }

      /* ── Обёртка активного view ──────────────────────────────── */
      .view {
        position: relative;
        margin-top: 14px;
      }

      /* ── Заголовок view (queue) ──────────────────────────────── */
      .view-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        margin-bottom: 8px;
      }
      .view-head h2 {
        margin: 0;
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.14em;
        color: var(--sb-ink-dim);
      }
      .view-head h2 .count {
        color: var(--sb-ink-dim);
      }
      .refresh {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: var(--sb-button-height);
        height: var(--sb-button-height);
        border: 1px solid var(--sb-line);
        border-radius: var(--sb-radius-sm);
        background: transparent;
        color: var(--sb-ink-dim);
        cursor: pointer;
        transition: color 0.15s ease, background 0.15s ease;
      }
      .refresh:hover {
        color: var(--sb-ink);
        background: var(--sb-elev-2);
      }
      .refresh svg {
        width: 16px;
        height: 16px;
        fill: none;
        stroke: currentColor;
        stroke-width: 2;
        stroke-linecap: round;
        stroke-linejoin: round;
      }
      .refresh.spinning svg {
        animation: spin 0.9s linear infinite;
      }

      /* ── Списки строк ────────────────────────────────────────── */
      .rows {
        display: flex;
        flex-direction: column;
        gap: 2px;
        max-height: 460px;
        overflow-y: auto;
        scrollbar-width: thin;
        scrollbar-color: var(--sb-line) transparent;
      }
      .rows::-webkit-scrollbar {
        width: 8px;
      }
      .rows::-webkit-scrollbar-thumb {
        background: var(--sb-line);
        border-radius: 8px;
        border: 2px solid transparent;
        background-clip: padding-box;
      }
      sboom-track-row {
        display: block;
      }

      /* ── Секции ──────────────────────────────────────────────── */
      .sections {
        display: flex;
        flex-direction: column;
        gap: 22px;
      }
      .section-title {
        margin: 0 0 10px;
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.14em;
        color: var(--sb-ink-dim);
      }

      /* ── Горизонтальный shelf тайлов ─────────────────────────── */
      .shelf {
        display: flex;
        gap: 12px;
        overflow-x: auto;
        padding-bottom: 6px;
        scrollbar-width: thin;
        scrollbar-color: var(--sb-line) transparent;
        scroll-snap-type: x proximity;
      }
      .shelf::-webkit-scrollbar {
        height: 6px;
      }
      .shelf::-webkit-scrollbar-thumb {
        background: var(--sb-line);
        border-radius: 3px;
      }
      .shelf sboom-tile {
        flex: 0 0 auto;
        scroll-snap-align: start;
      }

      /* ── Шапка сущности (artist / album) ─────────────────────── */
      .entity {
        display: flex;
        gap: 18px;
        align-items: center;
        margin-bottom: 22px;
        padding: 10px;
        border-radius: var(--sb-radius);
        background: linear-gradient(90deg, color-mix(in srgb, var(--art-color, transparent) 16%, transparent), transparent);
      }
      .entity .controls { margin: 0; }
      .entity .play-pill { margin-top: 0; }
      .entity .from-artist { padding-inline: 8px; }
      .entity .entity-name {
        overflow-wrap: anywhere;
      }
      .entity-art {
        width: 132px;
        height: 132px;
        flex: none;
        object-fit: cover;
        background: var(--sb-elev-2);
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
      }
      .entity-art.round {
        border-radius: 50%;
      }
      .entity-art.square {
        border-radius: var(--sb-radius-sm);
      }
      .entity-art.ph {
        display: flex;
        align-items: center;
        justify-content: center;
        color: var(--sb-ink-faint);
      }
      .entity-art.ph svg {
        width: 44px;
        height: 44px;
      }
      .entity-meta {
        min-width: 0;
        display: flex;
        flex-direction: column;
        gap: 6px;
        padding-bottom: 2px;
      }
      .entity-kind {
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.14em;
        color: var(--sb-ink-dim);
      }
      .entity-name {
        margin: 0;
        font-family: var(--sb-disp, "SF Pro Display", "Inter", system-ui,
            sans-serif);
        font-size: 26px;
        font-weight: 700;
        letter-spacing: -0.02em;
        line-height: 1.1;
        color: var(--sb-ink);
        overflow: hidden;
        text-overflow: ellipsis;
        display: -webkit-box;
        -webkit-line-clamp: 2;
        -webkit-box-orient: vertical;
      }
      .entity-sub {
        font-size: 13px;
        color: var(--sb-ink-dim);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .play-pill {
        align-self: flex-start;
        margin-top: 6px;
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 9px 18px 9px 14px;
        border: none;
        border-radius: 999px;
        background: var(--sb-accent);
        color: var(--sb-stage, #0b0b0f);
        font-size: 14px;
        font-weight: 700;
        font-family: inherit;
        cursor: pointer;
        box-shadow: 0 6px 18px var(--sb-glow-soft);
        transition: transform 0.15s ease, filter 0.15s ease;
      }
      .play-pill:hover {
        transform: translateY(-1px);
        filter: brightness(1.08);
      }
      .play-pill:active {
        transform: translateY(0);
      }
      .play-pill svg {
        width: 16px;
        height: 16px;
        fill: currentColor;
      }

      /* ── Нумерованный треклист (album) ───────────────────────── */
      .tracklist sboom-track-row {
        display: block;
      }

      /* ── Состояния ───────────────────────────────────────────── */
      .empty {
        padding: 26px 8px 30px;
        text-align: center;
        color: var(--sb-ink-faint);
        font-size: 13px;
      }
      .spinner {
        margin: 30px auto;
        width: 26px;
        height: 26px;
        border-radius: 50%;
        border: 2.5px solid var(--sb-line);
        border-top-color: var(--sb-accent);
        animation: spin 0.8s linear infinite;
      }
      .overlay {
        position: absolute;
        inset: 0;
        display: flex;
        align-items: center;
        justify-content: center;
        border-radius: var(--sb-radius);
        background: color-mix(in srgb, var(--sb-stage, #0b0b0f) 55%, transparent);
        z-index: 5;
      }

      @keyframes spin {
        to {
          transform: rotate(360deg);
        }
      }

      /* ── Доступность / motion ────────────────────────────────── */
      :focus-visible {
        outline: 2px solid var(--sb-accent);
        outline-offset: 2px;
      }
      input:focus-visible {
        outline: none;
      }
      @media (prefers-reduced-motion: reduce) {
        input,
        .back,
        .refresh,
        .clear,
        .play-pill {
          transition: none;
        }
        .play-pill:hover {
          transform: none;
        }
        .refresh.spinning svg,
        .spinner {
          animation: none;
        }
      }

      @container (max-width: 480px) {
        .entity {
          gap: 14px;
        }
        .entity-art {
          width: min(96px, 31cqw);
          height: min(96px, 31cqw);
        }
        .entity-name {
          font-size: 21px;
        }
        .rows {
          max-height: 60vh;
        }
      }
      @container (max-width: 310px) {
        .section-tabs button, .controls button[aria-pressed] { font-size: 12px; padding-inline: 2px; }
        .entity { gap: 10px; padding: 6px; }
        .entity .play-pill { padding-inline: 9px; gap: 4px; }
        .more { width: 36px; }
        .section-tabs { gap: 4px; }
        input[type="search"] { font-size: 14px; padding-inline: 36px; }
        .search-icon { left: 10px; }
      }
      @container (max-width: 260px) {
        .section-tabs { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        .entity { align-items: flex-start; }
      }
    `;
  }

  // ── Представления ──────────────────────────────────────────────
  _more(raw, kind) {
    if (!this.tools) return nothing;
    const item = musicItem(raw, kind);
    if (!item) return nothing;
    return html`<button class="more" aria-label=${"Действия · " + item.title} aria-haspopup="dialog"
      @click=${() => { this._item = item; }}>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="4" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="20" cy="12" r="2"/>
      </svg>
    </button>`;
  }

  _row(track, index = null) {
    const id = String(track.id ?? track.track_id ?? "");
    const inRadio = this._active.kind === "radio";
    const active = inRadio && this._radio?.current_id != null
      ? String(this._radio.current_id) === id : this._isCurrent(id);
    return html`<div class="with-menu">
      <sboom-track-row .track=${track} .index=${index}
        ?active=${active}></sboom-track-row>
      ${!inRadio && (!track.pt || track.pt === "track") && /^\d{1,64}$/.test(id)
        ? html`<button class="more" title="Включить автоподбор по треку" ?disabled=${this._radioBusy}
            aria-label=${"Включить автоподбор по треку " + (track.title || id)}
            @click=${() => this._startRadio("track", id)}>${this._radioIcon()}</button>`
        : nothing}
      ${inRadio ? nothing : renderQueueActions(this, track)}
      ${this._more(track)}
    </div>`;
  }

  _favorites() {
    const items = this.tools?.favorites || [];
    if (!items.length) return html`<div class="empty">
      Откройте меню «…» у музыки в каталоге и нажмите «В избранное».
    </div>`;
    return html`<div class="rows">${items.map(item => html`
      <div class="with-menu">
        <button class="favorite" @click=${() => this._play(item.id, item.kind, false, item)}>
          <span>${item.title}</span>
          <small>${[item.pinned && "Быстрый запуск", item.subtitle].filter(Boolean).join(" · ")}</small>
        </button>
        ${this._more(item)}
      </div>`)}</div>`;
  }

  _renderQueue() {
    const n = this._queue.length;
    return html`
      ${this._radioError ? html`<p class="hint" role="alert">${this._radioError}</p>` : nothing}
      ${renderQueueEditor(this)}
      <div class="view-head">
        <h2>
          Очередь колонки${n ? html` <span class="count">· ${n}</span>` : nothing}
        </h2>
        <button
          class="refresh ${this._queueLoading ? "spinning" : ""}"
          @click=${() => { this._fetchQueue(); this._radioCommand("status"); }}
          aria-label="Обновить очередь"
          title="Обновить очередь"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M21 12a9 9 0 1 1-2.64-6.36" />
            <path d="M21 3v6h-6" />
          </svg>
        </button>
      </div>
      ${this._radio?.active ? html`<p class="hint">Порядок треков колонки доступен только для чтения.</p>` : nothing}
      ${n === 0
        ? html`<div class="empty">
            ${this._queueLoading ? "Загрузка…" : this._queueHint || "Очередь пуста"}
          </div>`
        : html`<div class="rows">
            ${this._queue.map(t => this._row(t))}
          </div>`}
    `;
  }

  _renderTileShelf(items, shape, type, pt, grid = false) {
    return html`<div class=${grid ? "covers" : "shelf"}>
      ${items.map(
        (raw) => html`<div class="tile-wrap" style=${this._palette(raw)}><sboom-tile
          .item=${this._asItem(raw, type, pt)}
          .shape=${shape}
        ></sboom-tile>${this._more(raw, raw.pt || pt)}</div>`
      )}
    </div>`;
  }

  _renderSearch(view) {
    if (view.error) return html`<p class="hint" role="alert">${view.error}</p>`;
    if (view.loading && !view.result) {
      return html`<div class="spinner" role="status" aria-label="Поиск…"></div>`;
    }
    const r = view.result || {};
    const artists = Array.isArray(r.artists) ? r.artists : [];
    const releases = Array.isArray(r.releases) ? r.releases : [];
    const tracks = Array.isArray(r.tracks) ? r.tracks : [];
    const playlists = Array.isArray(r.playlists) ? r.playlists : [];
    const hasAny =
      artists.length || releases.length || tracks.length || playlists.length;

    if (view.searched && !hasAny) {
      return html`<div class="empty">${view.collection ? "В этом разделе пока пусто" : "Ничего не найдено"}</div>`;
    }
    if (!hasAny) return nothing;

    return html`
      <div class="sections">
        ${artists.length
          ? html`<section>
              <h3 class="section-title">Исполнители</h3>
              ${this._renderTileShelf(artists, "round", "artist", "artist", view.collection)}
            </section>`
          : nothing}
        ${releases.length
          ? html`<section>
              <h3 class="section-title">Альбомы</h3>
              ${this._renderTileShelf(releases, "square", "release", "release", view.collection)}
            </section>`
          : nothing}
        ${tracks.length
          ? html`<section>
              <h3 class="section-title">Треки</h3>
              <div class="rows">
                ${tracks.map(t => this._row(t))}
              </div>
            </section>`
          : nothing}
        ${playlists.length
          ? html`<section>
              <h3 class="section-title">Плейлисты</h3>
              ${this._renderTileShelf(
                playlists,
                "square",
                "playlist",
                "playlist",
                view.collection
              )}
            </section>`
          : nothing}
      </div>
    `;
  }

  _entityHeader(data, kind) {
    const artist = kind === "artist";
    const shape = artist ? "round" : "square";
    const label = { artist: "Исполнитель", release: "Альбом", playlist: "Плейлист" }[kind];
    const play = { artist: "исполнителя", release: "альбом", playlist: "плейлист" }[kind];
    const sub = artist ? data.genres?.join(" · ") : [data.artist, data.year].filter(Boolean).join(" · ");
    return html`
      <header class="entity" style=${this._palette(data)}>
        ${data.cover_url
          ? html`<img class="entity-art ${shape}" src=${data.cover_url} alt="" loading="lazy" />`
          : html`<div class="entity-art ${shape} ph" aria-hidden="true">${this._noteIcon()}</div>`}
        <div class="entity-meta">
          <div class="entity-kind">${label}</div>
          <h1 class="entity-name">${data.title || "—"}</h1>
          ${sub ? html`<div class="entity-sub" title=${sub}>${sub}</div>` : nothing}
          <div class="controls">
            <button class="play-pill" aria-label=${"Слушать " + play}
              @click=${() => this._play(String(data.id), kind, false, data)}>
              ${this._playIcon()} Слушать
            </button>
            ${this._more(data, kind)}
          </div>
          ${artist ? html`<button class="action from-artist" ?disabled=${this._radioBusy}
            @click=${() => this._startRadio("artist", data.id)}>
            ${this._radioIcon()} Автоподбор по артисту
          </button>` : nothing}
        </div>
      </header>`;
  }

  _palette(data) {
    const color = data.palette?.[0];
    return typeof color === "string" && /^#[\da-f]{6}$/i.test(color) ? `--art-color:${color}` : "";
  }

  _renderArtist(data) {
    const tracks = (data.tracks || []).slice(0, TOP_TRACKS_MAX);
    const releases = data.releases || [];
    const related = data.related_artists || [];
    return html`
      ${this._entityHeader(data, "artist")}
      <div class="sections">
        ${tracks.length ? html`<section>
          <h3 class="section-title">Популярное</h3>
          <div class="rows">${tracks.map(t => this._row(t))}</div>
        </section>` : nothing}
        ${releases.length || data.cursor ? html`<section>
          <h3 class="section-title">Дискография</h3>
          ${this._renderTileShelf(releases, "square", "release", "release", true)}
          ${data.cursor ? html`<button class="action load" @click=${this._page}
            ?disabled=${this._navLoading}>Ещё альбомы</button>` : nothing}
        </section>` : nothing}
        ${related.length ? html`<section>
          <h3 class="section-title">Похожие исполнители</h3>
          ${this._renderTileShelf(related, "round", "artist", "artist")}
        </section>` : nothing}
        ${!tracks.length && !releases.length && !related.length
          ? html`<div class="empty">Нет данных исполнителя</div>` : nothing}
      </div>`;
  }

  _renderAlbum(data, playlist = false) {
    const tracks = data.tracks || [];
    return html`
      ${this._entityHeader(data, playlist ? "playlist" : "release")}
      ${playlist && data.total ? html`<h3 class="section-title">Треки · ${data.total}</h3>` : nothing}
      <div class="tracklist rows">
        ${tracks.map((t, i) => this._row(t, i + 1))}
        ${playlist && data.next_offset != null
          ? html`<button class="action load" ?disabled=${this._navLoading}
              @click=${this._page}>Ещё треки</button>`
          : !tracks.length ? html`<div class="empty">Треклист пуст</div>` : nothing}
      </div>`;
  }

  _renderSpoken({ data, loading, error, kind }) {
    if (loading) return html`<div class="spinner" role="status" aria-label="Поиск"></div>`;
    if (error) return html`<p class="hint" role="alert">${error}</p>`;
    if (!data) return html`<p class="hint">Введите название книги или подкаста в строке поиска выше.</p>`;
    if (kind === "spoken") {
      if (!data.books?.length && !data.podcasts?.length) return html`<p class="hint">Ничего не найдено</p>`;
      return [["Книги", data.books], ["Подкасты", data.podcasts]].map(([label, cards]) =>
        !cards?.length ? nothing : html`<h3>${label}</h3>
          ${cards.map(card => html`<button class="spoken-row" ?disabled=${this._navLoading}
              @click=${() => this._onTileOpen(card)}>
            ${card.cover_url ? html`<img loading="lazy" referrerpolicy="no-referrer" alt="" src=${card.cover_url}>` : nothing}
            <span>${card.title}<small>${card.subtitle}</small></span>
            <ha-icon icon="mdi:chevron-right" aria-hidden="true"></ha-icon>
          </button>`)}`);
    }
    return html`
      ${kind === "podcast" && this._account?.connected ? html`<sboom-zvuk-actions
          .hass=${this.hass} .account=${this._account} .item=${{ kind: "podcast", id: data.id }}>
        </sboom-zvuk-actions>` : nothing}
      <p class="hint">${data.total ? "Запуск на колонке экспериментальный и зависит от прошивки." : "Нет доступных записей."}</p>
      ${data.items.map(item => html`<button class="spoken-row"
          ?disabled=${this._replacing || this.connected === false}
          @click=${() => this._playTrack(item)}>
        <small>${item.position}</small><span>${item.title}</span>
        <ha-icon icon="mdi:play" aria-label="Воспроизвести"></ha-icon>
      </button>`)}
      ${data.next_offset != null ? html`<button class="action load" ?disabled=${this._navLoading}
        @click=${this._page}>Показать ещё</button>` : nothing}`;
  }

  _renderCollection(view) {
    const { loading, error, data, section, confirm } = view;
    const library = view.kind === "library";
    const connected = library && data?.connected;
    const canDisconnect = !this._account?.connected && (connected || (library && !!error));
    const refresh = () => library ? this._library(section) : this._section("discover");
    const tabs = html`<div class="controls" role="group" aria-label="Каталог Zvuk">
        <button aria-pressed=${String(view.kind === "discover")} @click=${() => this._section("discover")}>Подборки</button>
        <button aria-pressed=${String(library)} @click=${() => this._section("library")}>Моя библиотека</button>
        <button aria-pressed=${String(view.kind === "spoken")} @click=${() => this._section("spoken")}>Книги и подкасты</button>
      </div>`;
    if (view.kind === "spoken") return html`${tabs}${this._renderSpoken(view)}`;
    return html`
      ${tabs}
      ${library ? html`<sboom-account .hass=${this.hass} .account=${this._account}
        .shareEntryId=${this._sharingTarget?.entry_id} .shareEntryName=${this._sharingTarget?.name}
        .refreshToken=${this._profileRevision} .canOpenActions=${!!this.tools}
        .addTrackId=${this._addTrackId}
        @sboom-account-actions=${event => { this._item = musicItem(event.detail, "track"); }}
        @sboom-account-podcast=${event => this._drill(event.detail, "podcast", "sboom/music")}
        @sboom-account-changed=${event => this._accountChanged(event.detail)}
        @sboom-account-play=${event => this._playTrack(event.detail)}
        @sboom-account-add-done=${() => { this._addTrackId = null; }}
        @sboom-account-flow=${this._personalFlow}></sboom-account>` : nothing}
      ${connected ? html`<div class="controls" role="group" aria-label="Моя библиотека">
        ${[["favorites", "Любимые"], ["history", "Недавние"], ["playlists", "Плейлисты"]]
          .filter(([key]) => key !== "playlists" || !this._account?.connected)
          .map(([key, title]) => html`<button aria-pressed=${String(section === key)}
            @click=${() => this._library(key)}>${title}</button>`)}
      </div>` : nothing}
      ${loading ? html`<div class="spinner" role="status" aria-label="Загрузка музыки"></div>`
        : error ? html`<p class="hint" role="alert">${error}</p>`
        : library && !connected ? html`<p class="hint">
            Для разового импорта с компьютера доступна утилита <code>tools/sync_zvuk.py</code>.
          </p>`
        : library ? this._renderSearch({ searched: true, result: data, collection: true })
        : data?.playlists?.length ? this._renderTileShelf(data.playlists, "square", "playlist", "playlist", true)
        : html`<p class="hint">Сейчас нет подборок. Попробуйте поиск.</p>`}
      ${connected && data.next_offset != null ? html`<button class="action load"
          ?disabled=${this._navLoading} @click=${this._page}>Показать ещё</button>` : nothing}
      ${connected ? html`<p class="hint">Воспроизведение зависит от доступа к музыке на колонке.</p>` : nothing}
      <div class="controls" ?hidden=${library && this._account?.connected && !error}>
        <button class="action" ?disabled=${loading} @click=${refresh}>Обновить</button>
        ${canDisconnect && !confirm ? html`<button class="action"
          @click=${() => this._replaceTop({ confirm: true })}>Отключить библиотеку</button>` : nothing}
      </div>
      ${canDisconnect && confirm ? html`
        <p class="hint">Удалить синхронизированную библиотеку из Home Assistant?
          В Звуке музыка сохранится. Остановите повторную синхронизацию, если она включена.</p>
        <div class="controls">
          <button class="action" @click=${() => this._library(section, true)}>Отключить</button>
          <button class="action" @click=${() => this._replaceTop({ confirm: false })}>Отмена</button>
        </div>` : nothing}`;
  }

  _radioIcon() {
    return html`<svg viewBox="0 0 24 24" class="broadcast" aria-hidden="true">
      <path d="M3 5h17M3 11h9M3 17h6"/>
      <path d="M15 11v9l7-4.5Z" fill="currentColor" stroke-linejoin="round"/>
    </svg>`;
  }

  _waveRange(key, label, low, high) {
    return html`<label class="dial">
      ${label}
      <input type="range" min="0" max="1" step="0.05" aria-label=${label}
        .value=${String(this._wave[key])}
        @input=${e => { this._wave = { ...this._wave, [key]: e.target.valueAsNumber }; }} />
      <span><span>${low}</span><span>${high}</span></span>
    </label>`;
  }

  _renderWave() {
    return html`<div class="wave">
      ${this._waveRange("mood", "Настроение", "Грустное", "Весёлое")}
      ${this._waveRange("energy", "Энергия", "Спокойная", "Бодрая")}
      <label class="dial">Популярность
        <select .value=${String(this._wave.popular ?? "")}
          @change=${e => {
            const wave = { ...this._wave };
            if (e.target.value) wave.popular = Number(e.target.value);
            else delete wave.popular;
            this._wave = wave;
          }}>
          <option value="">Любые треки</option>
          <option value="1">Хиты</option>
          <option value="0">Менее известные</option>
        </select>
      </label>
      <button class="play-pill" ?disabled=${this._radioBusy || this.connected === false}
        @click=${() => this._startRadio("wave")}>${this._playIcon()} Включить автоподбор</button>
    </div>`;
  }

  _renderRadio() {
    const state = this._radio;
    const kind = state?.active ? state.kind : null;
    const [heading, stopLabel] = kind === "queue" ? ["Очередь HA", "Отключить очередь"]
      : kind === "personal" ? ["Мой поток", "Отключить поток"]
      : ["Автоподбор", "Отключить автоподбор"];
    const source = { artist: "По артисту", track: "По треку", wave: "По настроению" }[kind];
    const target = this.targets?.find(t => this.pairId ? t.pair_id === this.pairId : t.entry_id === this.entryId);
    const targetName = target?.name || (this.pairId ? "Стереопара" : "Колонка");
    const tracks = state?.tracks || [];
    const disabled = this._radioBusy || this.connected === false;
    const current = this.currentTrackId;
    return html`
      <div class="view-head">
        <div class="station">
          ${this._radioIcon()}
          <div>
            <strong>${heading}</strong>
            <div class="hint">${source ? `${source} · ${targetName}` : targetName}</div>
          </div>
        </div>
        <button class="action" ?disabled=${this._radioBusy}
          @click=${() => this._radioCommand("status")}>Обновить</button>
      </div>
      ${this.connected === false ? html`<p class="hint">Колонка недоступна</p>` : nothing}
      ${this._radioError ? html`<p class="hint" role="alert">${this._radioError}</p>` : nothing}
      ${this._radioBusy ? html`<p class="hint" role="status">Переключаю…</p>` : nothing}
      ${state?.active ? html`
        <div class="controls">
          <button class="action" ?disabled=${disabled || tracks[0]?.id === state.current_id}
            @click=${() => this._radioCommand("previous")}>Предыдущий</button>
          <button class="action" ?disabled=${disabled || (state.autofill === false && state.current_index >= tracks.length - 1)} @click=${() => this._radioCommand("next")}>Следующий</button>
          <button class="action" ?disabled=${this._radioBusy}
            @click=${() => this._radioCommand("stop")}>${stopLabel}</button>
        </div>
        <p class="hint">После отключения текущий трек продолжит играть.</p>
        ${renderQueueEditor(this)}
      ` : nothing}
      ${/^\d{1,64}$/.test(current) ? html`<button class="action seed" ?disabled=${disabled}
        @click=${() => this._startRadio("track", current)}>
        ${this._radioIcon()} Подобрать по ${this.track?.title ? `треку «${this.track.title}»` : "текущему треку"}
      </button>` : nothing}
      ${state?.active ? html`<details>
        <summary>Подобрать по настроению</summary>${this._renderWave()}
      </details>` : html`<h3 class="section-title">По настроению</h3>${this._renderWave()}`}`;
  }

  _renderActive() {
    const v = this._active;
    if (["discover", "library", "spoken"].includes(v.kind)) return this._renderCollection(v);
    if (["book", "podcast"].includes(v.kind)) return this._renderSpoken(v);
    if (v.kind === "playlist") return this._renderAlbum(v.data, true);
    if (v.kind === "radio") return this._renderRadio();
    if (v.kind === "karaoke") {
      if (v.error) return html`<p class="hint" role="alert">${v.error}</p>
        <button class="action" @click=${() => this._section("karaoke")}>Повторить</button>`;
      if (v.loading) return html`<div class="spinner" role="status" aria-label="Загрузка караоке"></div>`;
      return html`<sboom-karaoke .hass=${this.hass} .entryId=${this.entryId} .pairId=${this.pairId}
        .track=${this.track} .stereo=${this.stereo} .connected=${this.connected}></sboom-karaoke>`;
    }
    if (v.kind === "search") return this._renderSearch(v);
    if (v.kind === "artist") return this._renderArtist(v.data || {});
    if (v.kind === "album") return this._renderAlbum(v.data || {});
    if (v.kind === "favorites") return this._favorites();
    if (v.kind === "history") return html`<sboom-history
      .hass=${this.hass} .entryId=${this.entryId} .pairId=${this.pairId}
      .startBlocked=${!!this._replacing || (!!this.stereo?.stereo_playback_blocked && !this._replaceTrackId)} .refreshToken=${this._historyRevision}
      @history-play=${this._onHistoryPlay}
    ></sboom-history>`;
    return this._renderQueue();
  }

  // ── SVG-иконки ─────────────────────────────────────────────────
  _playIcon() {
    return html`<svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M8 5v14l11-7z" />
    </svg>`;
  }

  _noteIcon() {
    return html`<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M9 18V6l10-2v12"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <circle cx="6" cy="18" r="3" stroke="currentColor" stroke-width="1.6" />
      <circle cx="16" cy="16" r="3" stroke="currentColor" stroke-width="1.6" />
    </svg>`;
  }

  async _section(kind) {
    this._cancelNavigation();
    if (kind !== "library") this._addTrackId = null;
    this._stack = [{ kind }];
    this._query = "";
    if (kind === "queue") return Promise.all([this._fetchQueue(), this._radioCommand("status")]);
    if (kind === "discover") return this._loadMusic({ action: "discover" });
    if (kind === "library") {
      this._readAccount();
      return this._library("favorites");
    }
    if (kind === "radio") return this._radioCommand("status");
    if (kind === "karaoke" && !customElements.get("sboom-karaoke")) {
      const request = this._reqId;
      this._replaceTop({ loading: true });
      try {
        const _q = _historyVersion ? `?v=${_historyVersion}` : "";
        await import(`./sboom-karaoke.js${_q}`);
        if (request === this._reqId) this._replaceTop({ loading: false });
      } catch {
        if (request === this._reqId) this._replaceTop({ loading: false, error: "Не удалось загрузить караоке" });
      }
    }
  }

  render() {
    const drilled = this._stack.length > 1;
    return html`
      <div class="card" @open=${this._onOpen} @zvuk-item-changed=${this._onZvukItemChanged}>
        <form @submit=${this._onSubmit} role="search">
          <span class="search-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.2-3.2" />
            </svg>
          </span>
          <input
            type="search"
            aria-label="Поиск в каталоге"
            placeholder=${this._active.kind === "spoken" ? "Название книги или подкаста" : "Поиск или ссылка Звука"}
            maxlength=${this._active.kind === "spoken" ? 200 : 2048}
            .value=${this._query}
            @input=${this._onInput}
            autocomplete="off"
            spellcheck="false"
          />
          ${this._query
            ? html`<button
                class="clear"
                type="button"
                aria-label="Очистить поиск"
                @click=${this._clearSearch}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M6 6l12 12M18 6 6 18" />
                </svg>
              </button>`
            : nothing}
        </form>

        <div class="section-tabs" role="group" aria-label="Раздел каталога">
          <button aria-pressed=${String(this._active.kind === "queue")}
            ?disabled=${!targetFields(this.entryId, this.pairId)}
            @click=${() => this._section("queue")}>Очередь</button>
          <button aria-pressed=${String(this._active.kind === "history")}
            ?disabled=${!targetFields(this.entryId, this.pairId)}
            @click=${() => this._section("history")}>История</button>
          ${this.tools ? html`<button aria-pressed=${String(this._active.kind === "favorites")}
            @click=${() => this._section("favorites")}>Избранное</button>` : nothing}
          <button class="zvuk" title="Каталог и библиотека Zvuk"
            aria-pressed=${String(["discover", "library", "spoken", "book", "podcast"].includes(this._active.kind))}
            @click=${() => this._section("discover")}>
            <img src="/sboom_panel/zvuk.png" width="17" height="17" alt="">Zvuk</button>
          <button title="Подбор музыки по треку, артисту или настроению"
            aria-pressed=${String(this._active.kind === "radio")}
            ?disabled=${!targetFields(this.entryId, this.pairId)}
            @click=${() => this._section("radio")}>Автоподбор</button>
          <button aria-pressed=${String(this._active.kind === "karaoke")}
            ?disabled=${!targetFields(this.entryId, this.pairId)}
            @click=${() => this._section("karaoke")}>Караоке</button>
        </div>
        ${this._item && this.tools ? html`<sboom-actions
          .hass=${this.hass} .item=${this._item} .tools=${this.tools}
          .account=${this._account}
          .targets=${this.targets} .home=${targetFields(this.entryId, this.pairId)}
          .saveTools=${this.saveTools} @dismiss=${() => { this._item = null; }}
        ></sboom-actions>` : nothing}

        ${drilled
          ? html`<div class="nav">
              <button class="back" @click=${this._pop} aria-label="Назад">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M15 18l-6-6 6-6" />
                </svg>
              </button>
              <span class="nav-title">${this._activeTitle()}</span>
            </div>`
          : nothing}

        <div class="view">
          ${this._renderActive()}
          ${this._navLoading
            ? html`<div class="overlay" role="status" aria-label="Загрузка">
                <div class="spinner"></div>
              </div>`
            : nothing}
        </div>
      </div>
    `;
  }
}

if (!customElements.get("sboom-browse"))
  customElements.define("sboom-browse", SboomBrowse);
