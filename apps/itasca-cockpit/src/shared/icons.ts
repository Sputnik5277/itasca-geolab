/** Minimal 14px Apple SF-style inline SVG icons (zero external assets, 100% CSP safe). */
function icon(pathD: string, cls = "sec-ic"): string {
  return `<svg class="${cls}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${pathD}</svg>`;
}

export const IC = {
  pulse: icon('<polyline points="1.5 8.5 4.5 8.5 6.5 3.5 9.5 12.5 11.5 8.5 14.5 8.5"/>'),
  threads: icon('<rect x="2.5" y="2.5" width="4.2" height="4.2" rx="1"/><rect x="9.3" y="2.5" width="4.2" height="4.2" rx="1"/><rect x="2.5" y="9.3" width="4.2" height="4.2" rx="1"/><rect x="9.3" y="9.3" width="4.2" height="4.2" rx="1"/>'),
  mem: icon('<rect x="2" y="4" width="12" height="8" rx="1.6"/><line x1="5" y1="6.5" x2="5" y2="9.5"/><line x1="8" y1="6.5" x2="8" y2="9.5"/><line x1="11" y1="6.5" x2="11" y2="9.5"/>'),
  disk: icon('<ellipse cx="8" cy="4.2" rx="5.5" ry="2.2"/><path d="M2.5 4.2v7.6c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2V4.2"/>'),
  lock: icon('<rect x="3.2" y="7.2" width="9.6" height="6.8" rx="1.8"/><path d="M5.4 7.2V5.1a2.6 2.6 0 0 1 5.2 0v2.1"/>'),
  server: icon('<rect x="2" y="2.5" width="12" height="4.5" rx="1.3"/><rect x="2" y="9" width="12" height="4.5" rx="1.3"/><circle cx="4.6" cy="4.75" r="0.7" fill="currentColor"/><circle cx="4.6" cy="11.25" r="0.7" fill="currentColor"/>'),
  crack: icon('<polyline points="9.5 1.8 6.2 6.8 9.2 8.2 5.8 14.2"/>'),
  energy: icon('<polygon points="9 1.8 3.5 9.2 8 9.2 7 14.2 12.5 6.8 8 6.8 9 1.8"/>'),
  calib: icon('<line x1="2.2" y1="12.5" x2="13.8" y2="12.5"/><polyline points="3 9.5 6.2 6.2 9.4 7.8 13 3.5"/>'),
  plot: icon('<rect x="2" y="2.5" width="12" height="11" rx="1.8"/><circle cx="5.5" cy="5.8" r="1.1"/><path d="M2.5 11.5l3.2-3.2 2.4 2.2 2.3-2.5 3.1 3.5"/>'),
  compare: icon('<rect x="1.8" y="3" width="5.2" height="10" rx="1.2"/><rect x="9" y="3" width="5.2" height="10" rx="1.2"/>'),
  matrix: icon('<rect x="2" y="2.5" width="12" height="11" rx="1.6"/><line x1="2" y1="6.3" x2="14" y2="6.3"/><line x1="6.5" y1="6.3" x2="6.5" y2="13.5"/>'),
  radar: icon('<circle cx="8" cy="8" r="5.8"/><circle cx="8" cy="8" r="2.6"/><line x1="8" y1="8" x2="12.2" y2="4.2"/>'),
  cfc: icon('<path d="M12.8 6.2A5.2 5.2 0 1 0 13 9.6"/><polyline points="10.2 6.2 13 6.2 13 3.4"/>'),
  zoom: icon('<circle cx="7" cy="7" r="4.6"/><line x1="10.6" y1="10.6" x2="14" y2="14"/>'),
  search: icon('<circle cx="7.2" cy="7.2" r="4.8"/><line x1="10.9" y1="10.9" x2="14.2" y2="14.2"/>', "search-ic"),
  link: icon('<circle cx="3.2" cy="8" r="1.9"/><circle cx="12.8" cy="3.8" r="1.9"/><circle cx="12.8" cy="12.2" r="1.9"/><line x1="5" y1="7.2" x2="11" y2="4.6"/><line x1="5" y1="8.8" x2="11" y2="11.4"/>'),
};
