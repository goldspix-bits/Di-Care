import type {
  Booking,
  BookingReadiness,
  BookingStatusRecord,
  LastImport,
  Preview,
  RosterOperations,
  RowError,
  SessionOutcome,
} from "./types.ts";

export type RejectedLineGroup = {
  line: number;
  errors: RowError[];
};

export function groupRejectedLines(
  rejected: readonly RowError[],
): RejectedLineGroup[] {
  const byLine = new Map<number, RowError[]>();
  for (const err of rejected) {
    const existing = byLine.get(err.line);
    if (existing) {
      existing.push(err);
    } else {
      byLine.set(err.line, [err]);
    }
  }
  return Array.from(byLine.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([line, errors]) => ({ line, errors }));
}

const READINESS_LABELS: Record<BookingReadiness, string> = {
  ready: "Ready to start",
  unknown: "Unknown — start disabled",
  stale: "Stale — start disabled",
  held: "Held — start disabled",
  active: "Session active",
  ended: "Session ended",
};

const OUTCOME_OPTIONS: ReadonlyArray<{ value: SessionOutcome; label: string }> =
  [
    { value: "completed", label: "Completed" },
    { value: "terminated_early", label: "Terminated early" },
    { value: "no_show", label: "No-show" },
    { value: "rescheduled", label: "Rescheduled" },
  ];

const ROSTER_STYLES = `
.dc-roster {
  --dc-bg: #f4f7f9;
  --dc-surface: #ffffff;
  --dc-border: #d5dde5;
  --dc-text: #14212e;
  --dc-muted: #526375;
  --dc-accent: #0b5cab;
  --dc-ok-bg: #e6f4ea;
  --dc-ok-fg: #137333;
  --dc-warn-bg: #fef7e0;
  --dc-warn-fg: #8c5a00;
  --dc-err-bg: #fce8e6;
  --dc-err-fg: #a50e0e;
  --dc-info-bg: #e8f0fe;
  --dc-info-fg: #174ea6;
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  color: var(--dc-text);
  background: var(--dc-bg);
  padding: 16px;
  box-sizing: border-box;
}
.dc-roster *, .dc-roster *::before, .dc-roster *::after {
  box-sizing: border-box;
}
.dc-roster-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-roster-grid {
    grid-template-columns: minmax(360px, 1.05fr) minmax(380px, 0.95fr);
    align-items: start;
  }
}
.dc-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-card h2, .dc-card h3 {
  margin: 0 0 12px 0;
  font-size: 1rem;
  font-weight: 650;
}
.dc-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.dc-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 8px;
  margin: 12px 0;
}
.dc-stat {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  background: #fafbfc;
}
.dc-stat-label {
  display: block;
  font-size: 0.75rem;
  color: var(--dc-muted);
}
.dc-stat-value {
  display: block;
  font-size: 1.15rem;
  font-weight: 700;
}
.dc-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
}
.dc-badge-ready, .dc-badge-active { background: var(--dc-ok-bg); color: var(--dc-ok-fg); }
.dc-badge-unknown { background: #eceff1; color: #37474f; }
.dc-badge-stale { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-badge-held { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-badge-ended { background: var(--dc-info-bg); color: var(--dc-info-fg); }
.dc-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
}
.dc-banner-error { background: var(--dc-err-bg); color: var(--dc-err-fg); border: 1px solid #f5c2c7; }
.dc-banner-info { background: var(--dc-info-bg); color: var(--dc-info-fg); border: 1px solid #c6dafc; }
.dc-banner-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); border: 1px solid #b7dfbf; }
.dc-btn {
  appearance: none;
  border: 1px solid var(--dc-border);
  background: var(--dc-surface);
  color: var(--dc-text);
  border-radius: 8px;
  padding: 8px 14px;
  font-size: 0.9rem;
  font-weight: 600;
  cursor: pointer;
}
.dc-btn-primary {
  background: var(--dc-accent);
  border-color: var(--dc-accent);
  color: #ffffff;
}
.dc-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.dc-btn:focus-visible, .dc-list-item:focus-visible, select:focus-visible, input:focus-visible {
  outline: 3px solid #1a73e8;
  outline-offset: 2px;
}
.dc-list {
  list-style: none;
  padding: 0;
  margin: 8px 0 0 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.dc-list-item {
  width: 100%;
  text-align: left;
  border: 1px solid var(--dc-border);
  background: var(--dc-surface);
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.dc-list-item[aria-selected="true"] {
  border-color: var(--dc-accent);
  background: #f0f6fc;
}
.dc-divider {
  border: 0;
  border-top: 1px solid var(--dc-border);
  margin: 16px 0;
}
.dc-kv {
  display: grid;
  grid-template-columns: 140px minmax(0, 1fr);
  gap: 6px 12px;
  font-size: 0.9rem;
  margin: 10px 0;
}
.dc-kv dt { color: var(--dc-muted); }
.dc-kv dd { margin: 0; font-weight: 500; overflow-wrap: anywhere; word-break: break-all; }
`;

type RosterState = {
  lastGoodImport: LastImport | null;
  preview: Preview | null;
  previewFileName: string | null;
  previewError: string | null;
  actionError: string | null;
  actionNotice: string | null;
  committedBookings: Booking[];
  statuses: Map<string, BookingStatusRecord>;
  selectedBookingId: string | null;
  confirmedPatient: boolean;
  selectedOutcome: SessionOutcome;
  busyPreview: boolean;
  busyCommit: boolean;
  busyStart: boolean;
  busyOutcome: boolean;
};

export function mountRoster(
  root: HTMLElement,
  operations: RosterOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;

  let disposed = false;
  let previewSeq = 0;
  let commitSeq = 0;
  let actionSeq = 0;

  const state: RosterState = {
    lastGoodImport: operations.initialLastImport ?? null,
    preview: null,
    previewFileName: null,
    previewError: null,
    actionError: null,
    actionNotice: null,
    committedBookings: [],
    statuses: new Map(
      Object.entries(operations.initialStatuses ?? {}).map(([k, v]) => [
        k,
        { ...v },
      ]),
    ),
    selectedBookingId: null,
    confirmedPatient: false,
    selectedOutcome: "completed",
    busyPreview: false,
    busyCommit: false,
    busyStart: false,
    busyOutcome: false,
  };

  function el<K extends keyof HTMLElementTagNameMap>(
    tag: K,
    className?: string,
    text?: string,
  ): HTMLElementTagNameMap[K] {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function getStatus(bookingId: string): BookingStatusRecord {
    return (
      state.statuses.get(bookingId) ?? {
        readiness: "ready",
        abhaStatus: "missing",
      }
    );
  }

  function activeBookings(): Booking[] {
    if (state.committedBookings.length > 0) {
      return state.committedBookings;
    }
    return state.preview ? state.preview.accepted : [];
  }

  function selectedBooking(): Booking | null {
    if (!state.selectedBookingId) return null;
    return (
      activeBookings().find(
        (b) => b.key.source_booking_id === state.selectedBookingId,
      ) ?? null
    );
  }

  function selectBooking(bookingId: string, restoreFocus = false): void {
    if (disposed) return;
    actionSeq += 1;
    state.selectedBookingId = bookingId;
    state.confirmedPatient = false;
    state.actionError = null;
    state.actionNotice = null;
    state.busyStart = false;
    state.busyOutcome = false;
    render();
    if (restoreFocus) {
      const candidates = (
        root as unknown as {
          querySelectorAll?: (selector: string) => Iterable<HTMLElement>;
        }
      ).querySelectorAll?.("[data-booking-id]");
      if (candidates) {
        for (const node of candidates) {
          if (node.getAttribute("data-booking-id") === bookingId) {
            if (typeof node.focus === "function") node.focus();
            break;
          }
        }
      }
    }
  }

  async function runPreview(fileName: string, content: string): Promise<void> {
    if (disposed) return;
    const seq = ++previewSeq;
    commitSeq += 1;
    actionSeq += 1;
    state.busyPreview = true;
    state.previewFileName = fileName;
    state.previewError = null;
    state.actionError = null;
    state.actionNotice = null;
    render();

    try {
      const result = await operations.preview({ fileName, content });
      if (disposed || seq !== previewSeq) return;
      state.busyPreview = false;
      state.preview = result.preview;
      state.lastGoodImport = result.last_good_import;
      state.previewError = null;
      if (
        state.committedBookings.length === 0 &&
        result.preview.accepted.length > 0
      ) {
        state.selectedBookingId =
          result.preview.accepted[0].key.source_booking_id;
        state.confirmedPatient = false;
      }
      render();
    } catch (err) {
      if (disposed || seq !== previewSeq) return;
      state.busyPreview = false;
      state.preview = null;
      state.previewError =
        err instanceof Error ? err.message : "Roster preview failed";
      render();
    }
  }

  async function runCommit(): Promise<void> {
    if (disposed || !state.preview || state.preview.accepted.length === 0) {
      return;
    }
    const seq = ++commitSeq;
    const previewSnapshot = state.preview;
    state.busyCommit = true;
    state.actionError = null;
    state.actionNotice = null;
    render();

    try {
      const result = await operations.commit({ preview: previewSnapshot });
      if (disposed || seq !== commitSeq) return;
      state.busyCommit = false;
      state.lastGoodImport = result.importBatch;
      state.committedBookings = result.bookings;
      if (result.statuses) {
        for (const [id, rec] of Object.entries(result.statuses)) {
          state.statuses.set(id, { ...rec });
        }
      }
      if (result.bookings.length > 0) {
        const stillExists = result.bookings.some(
          (b) => b.key.source_booking_id === state.selectedBookingId,
        );
        if (!stillExists) {
          state.selectedBookingId = result.bookings[0].key.source_booking_id;
          state.confirmedPatient = false;
        }
      }
      state.actionNotice = `Committed ${result.bookings.length} accepted booking(s).`;
      render();
    } catch (err) {
      if (disposed || seq !== commitSeq) return;
      state.busyCommit = false;
      state.actionError =
        err instanceof Error ? err.message : "Roster commit failed";
      render();
    }
  }

  async function runStart(): Promise<void> {
    const booking = selectedBooking();
    if (disposed || !booking || !state.confirmedPatient) return;
    const status = getStatus(booking.key.source_booking_id);
    if (status.readiness !== "ready") return;

    const seq = ++actionSeq;
    const bookingId = booking.key.source_booking_id;
    state.busyStart = true;
    state.actionError = null;
    state.actionNotice = null;
    render();

    try {
      const result = await operations.start({ booking, confirmed: true });
      if (disposed || seq !== actionSeq) return;
      state.busyStart = false;
      const current = getStatus(bookingId);
      state.statuses.set(bookingId, {
        ...current,
        readiness: result.status,
        sessionId: result.sessionId,
      });
      state.actionNotice = `Started session ${result.sessionId} for ${bookingId}.`;
      render();
    } catch (err) {
      if (disposed || seq !== actionSeq) return;
      state.busyStart = false;
      state.actionError =
        err instanceof Error ? err.message : "Unable to start session";
      render();
    }
  }

  async function runOutcome(): Promise<void> {
    const booking = selectedBooking();
    if (disposed || !booking) return;
    const bookingId = booking.key.source_booking_id;
    const status = getStatus(bookingId);
    if (status.readiness !== "active") return;

    const seq = ++actionSeq;
    state.busyOutcome = true;
    state.actionError = null;
    state.actionNotice = null;
    render();

    try {
      const result = await operations.outcome({
        booking,
        sessionId: status.sessionId,
        outcome: state.selectedOutcome,
      });
      if (disposed || seq !== actionSeq) return;
      state.busyOutcome = false;
      const current = getStatus(bookingId);
      state.statuses.set(bookingId, {
        ...current,
        readiness: result.status,
        outcome: result.outcome,
      });
      state.actionNotice = `Recorded outcome "${result.outcome}" for ${bookingId}.`;
      render();
    } catch (err) {
      if (disposed || seq !== actionSeq) return;
      state.busyOutcome = false;
      state.actionError =
        err instanceof Error ? err.message : "Unable to record outcome";
      render();
    }
  }

  function buildLastImportSection(): HTMLElement {
    const box = el("section", "dc-card");
    box.setAttribute("data-roster-last-import", "true");
    box.appendChild(el("h2", undefined, "Last Successful Import"));
    if (!state.lastGoodImport) {
      box.appendChild(
        el("p", undefined, "No prior successful import on record."),
      );
      return box;
    }
    const dl = el("dl", "dc-kv");
    const pairs: Array<[string, string]> = [
      ["Import ID", state.lastGoodImport.id],
      ["Source Date", state.lastGoodImport.source_date],
      ["Received At", state.lastGoodImport.received_at],
      ["Checksum", state.lastGoodImport.checksum],
    ];
    for (const [k, v] of pairs) {
      dl.appendChild(el("dt", undefined, k));
      dl.appendChild(el("dd", undefined, v));
    }
    box.appendChild(dl);
    return box;
  }

  function buildImportSection(): HTMLElement {
    const card = el("section", "dc-card");
    card.setAttribute("data-roster-import", "true");
    card.appendChild(el("h2", undefined, "Roster CSV Import & Preview"));

    const controls = el("div", "dc-row");
    const fileLabel = el("label", undefined, "CSV file: ");
    const fileInput = el("input");
    fileInput.type = "file";
    fileInput.accept = ".csv,text/csv";
    fileInput.setAttribute("data-roster-file", "true");
    fileInput.addEventListener(
      "change",
      async () => {
        const files = fileInput.files;
        const file = files && files.length > 0 ? files[0] : null;
        if (!file) return;
        const content = await file.text();
        await runPreview(file.name, content);
      },
      { signal },
    );
    fileLabel.appendChild(fileInput);
    controls.appendChild(fileLabel);

    const replaceBtn = el("button", "dc-btn", "Replace CSV file");
    replaceBtn.type = "button";
    replaceBtn.setAttribute("data-roster-replace", "true");
    replaceBtn.addEventListener(
      "click",
      () => {
        fileInput.value = "";
        fileInput.click();
      },
      { signal },
    );
    controls.appendChild(replaceBtn);
    card.appendChild(controls);

    if (state.previewFileName) {
      const fileInfo = el(
        "p",
        undefined,
        `Selected file: ${state.previewFileName}`,
      );
      fileInfo.setAttribute("data-roster-filename", "true");
      card.appendChild(fileInfo);
    }

    if (state.busyPreview) {
      card.appendChild(
        el("div", "dc-banner dc-banner-info", "Previewing CSV..."),
      );
    }

    if (state.previewError) {
      const errBox = el("div", "dc-banner dc-banner-error");
      errBox.setAttribute("role", "alert");
      errBox.setAttribute("data-roster-preview-error", "true");
      errBox.textContent = `Preview failed (prior import unchanged): ${state.previewError}`;
      card.appendChild(errBox);
    }

    if (state.preview) {
      const p = state.preview;
      const stats = el("div", "dc-stats");
      const addStat = (label: string, value: number, attr: string) => {
        const s = el("div", "dc-stat");
        s.setAttribute(attr, String(value));
        s.appendChild(el("span", "dc-stat-label", label));
        s.appendChild(el("span", "dc-stat-value", String(value)));
        stats.appendChild(s);
      };
      addStat("Expected rows", p.expected, "data-stat-expected");
      addStat("Accepted bookings", p.accepted.length, "data-stat-accepted");
      addStat("Duplicate lines", p.duplicates.length, "data-stat-duplicates");
      const groupedRejected = groupRejectedLines(p.rejected);
      addStat("Rejected lines", groupedRejected.length, "data-stat-rejected");
      card.appendChild(stats);

      if (p.duplicates.length > 0) {
        const dupInfo = el(
          "p",
          "dc-banner dc-banner-info",
          `Duplicate lines (ignored): ${p.duplicates.join(", ")}`,
        );
        dupInfo.setAttribute("data-roster-duplicates", "true");
        card.appendChild(dupInfo);
      }

      if (groupedRejected.length > 0) {
        const rejWrap = el("div", "dc-banner dc-banner-error");
        rejWrap.setAttribute("data-roster-rejected", "true");
        rejWrap.appendChild(el("strong", undefined, "Rejected lines:"));
        const ul = el("ul");
        for (const group of groupedRejected) {
          const details = group.errors
            .map((e) => (e.field ? `${e.code} (${e.field})` : e.code))
            .join(", ");
          const li = el("li", undefined, `Line ${group.line}: ${details}`);
          li.setAttribute("data-rejected-line", String(group.line));
          ul.appendChild(li);
        }
        rejWrap.appendChild(ul);
        card.appendChild(rejWrap);
      }

      const commitRow = el("div", "dc-row");
      const commitBtn = el(
        "button",
        "dc-btn dc-btn-primary",
        state.busyCommit ? "Committing..." : "Commit accepted bookings",
      );
      commitBtn.type = "button";
      commitBtn.setAttribute("data-roster-commit", "true");
      commitBtn.disabled =
        state.busyCommit || state.busyPreview || p.accepted.length === 0;
      commitBtn.addEventListener("click", () => void runCommit(), { signal });
      commitRow.appendChild(commitBtn);
      card.appendChild(commitRow);
    }

    return card;
  }

  function buildBookingsListSection(): HTMLElement {
    const card = el("section", "dc-card");
    card.setAttribute("data-roster-bookings", "true");
    card.appendChild(el("h2", undefined, "Chairside Roster"));

    const bookings = activeBookings();
    if (bookings.length === 0) {
      card.appendChild(
        el("p", undefined, "No accepted or committed bookings loaded."),
      );
      return card;
    }

    const list = el("ul", "dc-list");
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Bookings");

    const buttons: HTMLButtonElement[] = [];

    for (let idx = 0; idx < bookings.length; idx++) {
      const booking = bookings[idx];
      const bookingId = booking.key.source_booking_id;
      const status = getStatus(bookingId);
      const isSelected = bookingId === state.selectedBookingId;

      const li = el("li");
      const btn = el("button", "dc-list-item");
      btn.type = "button";
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", isSelected ? "true" : "false");
      btn.setAttribute("data-booking-id", bookingId);

      const left = el("span");
      left.textContent = `${bookingId} · ${booking.patient_ref} · Shift ${booking.shift_code} · ${booking.booked_service}`;
      btn.appendChild(left);

      const badge = el(
        "span",
        `dc-badge dc-badge-${status.readiness}`,
        READINESS_LABELS[status.readiness],
      );
      badge.setAttribute("data-booking-readiness", status.readiness);
      btn.appendChild(badge);

      btn.addEventListener("click", () => selectBooking(bookingId), { signal });
      btn.addEventListener(
        "keydown",
        (event) => {
          const keyEvent = event as KeyboardEvent;
          if (keyEvent.key === "ArrowDown" && idx + 1 < buttons.length) {
            keyEvent.preventDefault();
            selectBooking(bookings[idx + 1].key.source_booking_id, true);
          } else if (keyEvent.key === "ArrowUp" && idx - 1 >= 0) {
            keyEvent.preventDefault();
            selectBooking(bookings[idx - 1].key.source_booking_id, true);
          }
        },
        { signal },
      );

      buttons.push(btn);
      li.appendChild(btn);
      list.appendChild(li);
    }

    card.appendChild(list);
    return card;
  }

  function buildChairsideActionSection(): HTMLElement {
    const card = el("section", "dc-card");
    card.setAttribute("data-roster-chairside", "true");
    card.appendChild(el("h2", undefined, "Patient Confirmation & Session"));

    if (state.actionError) {
      const err = el("div", "dc-banner dc-banner-error", state.actionError);
      err.setAttribute("role", "alert");
      err.setAttribute("data-roster-action-error", "true");
      card.appendChild(err);
    }
    if (state.actionNotice) {
      const ok = el("div", "dc-banner dc-banner-ok", state.actionNotice);
      ok.setAttribute("data-roster-action-notice", "true");
      card.appendChild(ok);
    }

    const booking = selectedBooking();
    if (!booking) {
      card.appendChild(
        el("p", undefined, "Select a booking to confirm patient and start."),
      );
      return card;
    }

    const bookingId = booking.key.source_booking_id;
    const status = getStatus(bookingId);

    const dl = el("dl", "dc-kv");
    const details: Array<[string, string]> = [
      ["Booking ID", bookingId],
      ["Patient Ref", booking.patient_ref],
      ["Service Date", booking.service_date],
      ["Shift", booking.shift_code],
      ["Service", booking.booked_service],
      ["Payer", booking.payer_code],
      ["State", READINESS_LABELS[status.readiness]],
    ];
    for (const [k, v] of details) {
      dl.appendChild(el("dt", undefined, k));
      dl.appendChild(el("dd", undefined, v));
    }
    card.appendChild(dl);

    const abhaStatus = status.abhaStatus ?? "missing";
    const abhaBanner = el(
      "div",
      "dc-banner dc-banner-info",
      abhaStatus === "verified"
        ? "ABHA: Verified"
        : "ABHA: Missing (non-blocking — care proceeds)",
    );
    abhaBanner.setAttribute("data-roster-abha", abhaStatus);
    card.appendChild(abhaBanner);

    const stateNote = el(
      "div",
      `dc-badge dc-badge-${status.readiness}`,
      READINESS_LABELS[status.readiness],
    );
    stateNote.setAttribute("data-roster-selected-state", status.readiness);
    card.appendChild(stateNote);

    const confirmWrap = el("div", "dc-row");
    confirmWrap.style.marginTop = "12px";
    const confirmLabel = el("label");
    const confirmBox = el("input");
    confirmBox.type = "checkbox";
    confirmBox.checked = state.confirmedPatient;
    confirmBox.disabled =
      status.readiness === "active" || status.readiness === "ended";
    confirmBox.setAttribute("data-roster-confirm", "true");
    confirmBox.addEventListener(
      "change",
      () => {
        state.confirmedPatient = confirmBox.checked;
        render();
      },
      { signal },
    );
    confirmLabel.appendChild(confirmBox);
    confirmLabel.appendChild(
      doc.createTextNode(" Confirm patient identity matches chairside"),
    );
    confirmWrap.appendChild(confirmLabel);
    card.appendChild(confirmWrap);

    const startRow = el("div", "dc-row");
    startRow.style.marginTop = "12px";
    const startBtn = el(
      "button",
      "dc-btn dc-btn-primary",
      state.busyStart ? "Starting..." : "Start dialysis session",
    );
    startBtn.type = "button";
    startBtn.setAttribute("data-roster-start", "true");
    const startBlockedByState =
      status.readiness === "unknown" ||
      status.readiness === "stale" ||
      status.readiness === "held" ||
      status.readiness === "active" ||
      status.readiness === "ended";
    startBtn.disabled =
      startBlockedByState || !state.confirmedPatient || state.busyStart;
    startBtn.addEventListener("click", () => void runStart(), { signal });
    startRow.appendChild(startBtn);
    card.appendChild(startRow);

    // Separate section for ending an existing session and recording outcome
    card.appendChild(el("hr", "dc-divider"));
    const outcomeSection = el("section");
    outcomeSection.setAttribute("data-roster-outcome-section", "true");
    outcomeSection.appendChild(
      el("h3", undefined, "End Existing Session & Outcome"),
    );

    const outcomeRow = el("div", "dc-row");
    const outcomeLabel = el("label", undefined, "Outcome: ");
    const outcomeSelect = el("select");
    outcomeSelect.setAttribute("data-roster-outcome-select", "true");
    for (const opt of OUTCOME_OPTIONS) {
      const optionEl = el("option", undefined, opt.label);
      optionEl.value = opt.value;
      if (opt.value === state.selectedOutcome) {
        optionEl.selected = true;
      }
      outcomeSelect.appendChild(optionEl);
    }
    outcomeSelect.value = state.selectedOutcome;
    outcomeSelect.addEventListener(
      "change",
      () => {
        state.selectedOutcome = outcomeSelect.value as SessionOutcome;
      },
      { signal },
    );
    outcomeLabel.appendChild(outcomeSelect);
    outcomeRow.appendChild(outcomeLabel);

    const endBtn = el(
      "button",
      "dc-btn",
      state.busyOutcome ? "Ending..." : "End existing session",
    );
    endBtn.type = "button";
    endBtn.setAttribute("data-roster-end-session", "true");
    endBtn.disabled = status.readiness !== "active" || state.busyOutcome;
    endBtn.addEventListener("click", () => void runOutcome(), { signal });
    outcomeRow.appendChild(endBtn);
    outcomeSection.appendChild(outcomeRow);

    if (status.outcome) {
      const recorded = el(
        "p",
        undefined,
        `Recorded outcome: ${status.outcome}`,
      );
      recorded.setAttribute("data-roster-recorded-outcome", status.outcome);
      outcomeSection.appendChild(recorded);
    }

    card.appendChild(outcomeSection);
    return card;
  }

  function render(): void {
    if (disposed) return;

    const style = el("style", undefined, ROSTER_STYLES);
    const shell = el("div", "dc-roster");
    const grid = el("div", "dc-roster-grid");

    const leftCol = el("div");
    leftCol.style.display = "flex";
    leftCol.style.flexDirection = "column";
    leftCol.style.gap = "16px";
    leftCol.appendChild(buildLastImportSection());
    leftCol.appendChild(buildImportSection());
    leftCol.appendChild(buildBookingsListSection());

    const rightCol = el("div");
    rightCol.appendChild(buildChairsideActionSection());

    grid.appendChild(leftCol);
    grid.appendChild(rightCol);
    shell.appendChild(grid);

    root.replaceChildren(style, shell);
  }

  render();

  return () => {
    if (disposed) return;
    disposed = true;
    previewSeq += 1;
    commitSeq += 1;
    actionSeq += 1;
    controller.abort();
    root.replaceChildren();
  };
}
