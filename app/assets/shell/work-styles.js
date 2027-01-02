export const WORK_STYLES = `
.dc-work {
  --dc-text: #14212e;
  --dc-line: #d5dde5;
  display: grid;
  gap: 16px;
  padding: 16px;
  background: #f4f7f9;
  color: var(--dc-text);
}
.dc-work *, .dc-work *::before, .dc-work *::after { box-sizing: border-box; }
.dc-work h2, .dc-work h3 { margin: 0 0 12px; font-size: 1rem; font-weight: 650; }
.dc-work h3 { margin-top: 16px; }
.dc-work p { margin: 4px 0; overflow-wrap: anywhere; }
.dc-work-card { background: #fff; border: 1px solid var(--dc-line); border-radius: 10px; padding: 16px; }
.dc-work-card:empty { display: none; }
.dc-work-banner { border-radius: 10px; padding: 12px 16px; margin-bottom: 8px; overflow-wrap: anywhere; }
.dc-work-note { border-radius: 8px; padding: 10px 12px; background: #e8f0fe; color: #174ea6; }
.dc-work .dc-work-bad { background: #fce8e6; color: #8c1d18; }
.dc-work .dc-work-good { background: #e6f4ea; color: #0d652d; }
.dc-work-bad-text { color: #8c1d18; font-weight: 600; }
.dc-work-badge { display: inline-block; white-space: nowrap; padding: 2px 10px; border-radius: 999px; font-size: 0.85rem; font-weight: 600; }
.dc-work-small { color: #526375; font-size: 0.85rem; }
.dc-work-list { list-style: none; margin: 0 0 12px; padding: 0; display: grid; gap: 8px; }
.dc-work-item { border: 1px solid var(--dc-line); border-radius: 8px; padding: 10px 12px; margin: 0 0 8px; overflow-wrap: anywhere; }
.dc-work-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; margin: 8px 0; }
.dc-work-field { display: grid; gap: 4px; font-size: 0.85rem; flex: 1 1 180px; }
.dc-work-when { display: grid; gap: 4px; flex: 1 1 180px; }
.dc-work input, .dc-work select {
  width: 100%; min-height: 44px; padding: 6px 10px; font-size: 1rem;
  border: 1px solid #7b8a99; border-radius: 8px; background: #fff; color: var(--dc-text);
}
.dc-work-check { display: flex; gap: 10px; align-items: center; min-height: 44px; }
.dc-work .dc-work-check input { width: 22px; min-height: 22px; flex: none; }
.dc-work-btn {
  min-height: 44px; padding: 8px 16px; border: 1px solid #0b5cab; border-radius: 8px;
  background: #0b5cab; color: #fff; font-size: 0.95rem; font-weight: 600; cursor: pointer;
}
.dc-work-choice {
  width: 100%; min-height: 44px; padding: 10px 12px; text-align: left; font-size: 0.95rem;
  border: 1px solid var(--dc-line); border-radius: 8px; background: #fff;
  color: var(--dc-text); cursor: pointer; overflow-wrap: anywhere;
}
.dc-work-choice[aria-pressed="true"] { border-color: #0b5cab; background: #f0f6fc; }
.dc-work-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-work :focus-visible { outline: 3px solid #1a73e8; outline-offset: 2px; }
`;
