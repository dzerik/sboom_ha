/** Editing the HA playback queue never changes the native list returned by sboom/queue. */
import { html, css, nothing } from "../lit-base.js";

export const queueEditorStyles = css`
  .queue-picker {
    box-sizing: border-box; width: min(340px, 94vw); max-width: none; max-height: 90dvh;
    overflow: auto; overscroll-behavior: contain; padding: 18px; border: 1px solid var(--sb-line);
    border-radius: var(--sb-radius); background: var(--sb-elev); color: var(--sb-ink);
    font: var(--sb-control-font); overflow-wrap: anywhere;
  }
  .queue-picker[open] { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .queue-picker::backdrop { background: rgb(0 0 0 / 52%); }
  .queue-picker strong { font: 650 17px/1.3 var(--sb-disp); }
  .queue-picker .action { min-height: 42px; }
  .queue-picker .hint { margin: 0; }
  .queue-editor { margin-bottom: 20px; }
  .queue-editor .view-head { flex-wrap: wrap; gap: 6px; }
  .queue-editor .section-title { margin: 0; }
  .queue-editor .more.queue-step { width: 36px; }
  @container (max-width: 415px) {
    .queue-editor .more.queue-playlist { display: none; }
  }
  .queue-editor .more.queue-step:disabled { opacity: .3; }
  .queue-editor .more.queue-step:disabled:hover { background: transparent; }
  @container (max-width: 340px) {
    .queue-editor .more.queue-step { width: 32px; }
  }
`;

function queueIcon(path) {
  return html`<svg class="broadcast" viewBox="0 0 24 24" aria-hidden="true">
    <path d=${path}></path>
  </svg>`;
}

/** Keep all catalogue rows compact, including when player tools are disabled. */
export function renderQueueActions(view, track) {
  const id = String(track.id ?? track.track_id ?? "");
  if (!/^\d{1,20}$/.test(id) || (track.pt || track.kind || track.type || "track") !== "track") return nothing;
  const title = track.title || id;
  const connected = view._account?.connected;
  const disabled = view._radioBusy || view.connected === false;
  const open = e => {
    const dialog = e.currentTarget.nextElementSibling;
    dialog.showModal();
  };
  const enqueue = (e, position) => {
    e.currentTarget.closest("dialog").close();
    if (!disabled) return view._radioCommand("enqueue", { content_id: id, position });
  };
  return html`
    <button class="more" title="Добавить в очередь" aria-haspopup="dialog"
      aria-label=${"Добавить в очередь · " + title} ?disabled=${disabled && !connected} @click=${open}>
      ${queueIcon("M3 5h16M3 11h10M3 17h6M17 13v8M13 17h8")}
    </button>
    <dialog class="queue-picker" aria-label="Добавить в очередь">
      <strong>${title}</strong>
      <p class="hint">Очередь Home Assistant</p>
      <button class="action" ?disabled=${disabled} @click=${e => enqueue(e, "next")}>
        Добавить следующим
      </button>
      <button class="action" ?disabled=${disabled} @click=${e => enqueue(e, "end")}>
        В конец очереди
      </button>
      <button class="action" ?disabled=${!connected}
        title=${connected ? "В плейлист Звука" : "Подключите Звук в Моей библиотеке"}
        @click=${e => {
          e.currentTarget.closest("dialog").close();
          if (connected) return view._openAddTrack(id);
        }}>В плейлист Звука</button>
      <button class="action" @click=${e => e.currentTarget.closest("dialog").close()}>Отмена</button>
    </dialog>`;
}

export function renderQueueEditor(view) {
  const state = view._radio;
  if (!state?.active || !state.tracks?.length) return nothing;
  const { tracks, revision } = state;
  const current = state.current_index ?? Math.max(0,
    tracks.findIndex(track => String(track.id) === String(state.current_id)));
  const future = tracks.length - current - 1;
  const disabled = view._radioBusy || view.connected === false;
  const send = (action, options = {}) => {
    if (!disabled) return view._radioCommand(action, revision ? { ...options, revision } : options);
  };
  const row = (track, index) => {
    const content_id = String(track.id);
    const select = e => {
      // Prevent the parent catalogue's normal “play now” handler from detaching the queue.
      e.stopPropagation();
      if (e.detail.track === track && index !== current) return send("select", { content_id });
    };
    const step = (title, path, direction, blocked = false) => html`
      <button class="more queue-step" title=${title} ?disabled=${disabled || blocked}
        aria-label=${title + " · " + (track.title || content_id)}
        @click=${() => direction
          ? send("move", { content_id, to_index: index + direction })
          : send("remove", { content_id })}>${queueIcon(path)}</button>`;
    return html`<div class="with-menu">
      <sboom-track-row .track=${track} .index=${index + 1}
        ?active=${index === current} @open=${select}></sboom-track-row>
      ${revision && index > current ? html`
        ${step("Переместить выше", "M6 14l6-6 6 6", -1, index === current + 1)}
        ${step("Переместить ниже", "M6 10l6 6 6-6", 1, index === tracks.length - 1)}
        ${step("Удалить из очереди", "M5 6h14M9 6V3h6v3m2 3-1 12H8L7 9", 0)}
      ` : nothing}
      ${view._account?.connected ? html`
        <button class="more queue-playlist" title="В плейлист Звука"
          aria-label=${"В плейлист Звука · " + (track.title || content_id)}
          @click=${() => view._openAddTrack(content_id)}>
          ${queueIcon("M3 5h16M3 11h10M3 17h6M17 13v8M13 17h8")}
        </button>` : nothing}
      ${view._more(track)}
    </div>`;
  };
  return html`<section class="queue-editor" aria-label="Очередь Home Assistant">
    <div class="view-head">
      <h3 class="section-title">Очередь HA · ${future} впереди</h3>
      ${revision ? html`<button class="action" ?disabled=${disabled || (!future && !state.autofill)}
        @click=${() => send("clear")}>Очистить очередь</button>` : nothing}
    </div>
    ${revision ? html`<p class="hint">${state.autofill
      ? "Очистка выключит автоподбор. Текущий трек продолжит играть."
      : "Очистка оставит текущий трек и историю."}</p>` : nothing}
    <div class="rows">
      ${current > 0 ? html`<details>
        <summary>Уже звучали · ${current}</summary>
        ${tracks.slice(0, current).map(row)}
      </details>` : nothing}
      ${tracks.slice(current).map((track, i) => row(track, current + i))}
    </div>
  </section>`;
}
