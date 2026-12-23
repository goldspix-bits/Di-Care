export const CENTRE_STYLES = `
.dc-cen {
  --dc-text: #14212e;
  --dc-line: #d5dde5;
  display: grid;
  gap: 16px;
  padding: 16px;
  background: #f4f7f9;
  color: var(--dc-text);
}
.dc-cen *, .dc-cen *::before, .dc-cen *::after { box-sizing: border-box; }
.dc-cen h2, .dc-cen h3 { margin: 0 0 12px; font-size: 1rem; font-weight: 650; }
.dc-cen h3 { margin-top: 16px; }
.dc-cen p { margin: 4px 0; overflow-wrap: anywhere; }
.dc-cen-card { background: #fff; border: 1px solid var(--dc-line); border-radius: 10px; padding: 16px; }
.dc-cen-banner { border-radius: 10px; padding: 12px 16px; margin-bottom: 8px; overflow-wrap: anywhere; }
.dc-cen-note { border-radius: 8px; padding: 10px 12px; background: #e8f0fe; color: #174ea6; }
.dc-cen .dc-cen-bad { background: #fce8e6; color: #8c1d18; }
.dc-cen .dc-cen-good { background: #e6f4ea; color: #0d652d; }
.dc-cen-bad-text { color: #8c1d18; font-weight: 600; }
.dc-cen-badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.85rem; font-weight: 600; }
.dc-cen-small { color: #526375; font-size: 0.85rem; }
.dc-cen-list { list-style: none; margin: 0 0 12px; padding: 0; display: grid; gap: 8px; }
.dc-cen-item { border: 1px solid var(--dc-line); border-radius: 8px; padding: 10px 12px; margin: 0 0 8px; overflow-wrap: anywhere; }
.dc-cen-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; margin: 8px 0; }
.dc-cen-field { display: grid; gap: 4px; font-size: 0.85rem; flex: 1 1 180px; }
.dc-cen input, .dc-cen select {
  width: 100%; min-height: 44px; padding: 6px 10px; font-size: 1rem;
  border: 1px solid #7b8a99; border-radius: 8px; background: #fff; color: var(--dc-text);
}
.dc-cen-btn {
  min-height: 44px; padding: 8px 16px; border: 1px solid #0b5cab; border-radius: 8px;
  background: #0b5cab; color: #fff; font-size: 0.95rem; font-weight: 600; cursor: pointer;
}
.dc-cen-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-cen :focus-visible { outline: 3px solid #1a73e8; outline-offset: 2px; }
`;
