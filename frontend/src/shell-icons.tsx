/**
 * shell-icons.tsx — the line icons of the navigation rail (App.tsx). One 24-px stroke icon per screen a rail item
 * can open (My Workspace and the quick-access screens of every role, role-scope.ts QUICK_ACCESS), plus the rail's
 * own controls. A screen with no icon here shows its initial in a tile instead, so a new quick-access screen never
 * renders blank. Icons are decoration: every rail item carries its label as text.
 */
import type { ReactNode } from "react";

const P = (d: ReactNode) => (
  <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">{d}</svg>
);

const ICONS: Record<string, ReactNode> = {
  home: P(<><path d="M3 10.5 12 3l9 7.5" /><path d="M5 9.5V21h14V9.5" /></>),
  deals: P(<><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 9h18M8 13h8M8 16.5h5" /></>),
  counterparties: P(<><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5" /><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.8c1.9.7 3.1 2.4 3.5 5.2" /></>),
  notings: P(<><path d="M6 3h9l4 4v14H6z" /><path d="M14 3v5h5M9 13h7M9 17h5" /></>),
  cad: P(<><rect x="5" y="3.5" width="14" height="17.5" rx="2" /><path d="M9 3.5h6v3H9z" /><path d="m8.5 13 2.2 2.2 4.8-4.8" /></>),
  limits: P(<><path d="M12 3v6M12 9H6v4M12 9h6v4" /><rect x="3.5" y="13" width="5" height="4" rx="1" /><rect x="15.5" y="13" width="5" height="4" rx="1" /><path d="M12 9v8" /><rect x="9.5" y="17" width="5" height="4" rx="1" /></>),
  dashboard: P(<><rect x="3.5" y="3.5" width="7" height="9" rx="1.5" /><rect x="13.5" y="3.5" width="7" height="5" rx="1.5" /><rect x="13.5" y="11.5" width="7" height="9" rx="1.5" /><rect x="3.5" y="15.5" width="7" height="5" rx="1.5" /></>),
  exposures: P(<><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></>),
  exceptions: P(<><path d="M12 3 2.5 20h19z" /><path d="M12 10v4.5M12 17.5v.01" /></>),
  mis: P(<><path d="M3 3v18h18" /><path d="m7 14 3.5-4 3 3L19 7" /></>),
  masters: P(<><ellipse cx="12" cy="5.5" rx="7.5" ry="2.5" /><path d="M4.5 5.5v13c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5v-13M4.5 12c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5" /></>),
  rulepacks: P(<><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h5" /></>),
  calibrationpreview: P(<><path d="M4 18a8 8 0 1 1 16 0" /><path d="m12 18 4-6" /><path d="M4 18h16" /></>),
  audit: P(<><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4.2-4.2M8.5 11h5M11 8.5v5" /></>),
  governance: P(<><path d="M12 3 4.5 6v5.5c0 4.5 3.2 8.1 7.5 9.5 4.3-1.4 7.5-5 7.5-9.5V6z" /><path d="m8.8 12 2.2 2.2 4.4-4.4" /></>),
  monitoringartifacts: P(<><path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12z" /><circle cx="12" cy="12" r="2.8" /></>),
  escrow: P(<><rect x="3.5" y="6" width="17" height="13" rx="2" /><path d="M3.5 10h17M8 15h3" /><path d="M8 6V4.5h8V6" /></>),
  disbursement: P(<><path d="M12 3v12M7.5 10.5 12 15l4.5-4.5" /><path d="M4 17.5V20h16v-2.5" /></>),
  drawingpower: P(<><path d="M13 2.5 5 13.5h6L10 21.5l9-11.5h-6z" /></>),
  icrcountry: P(<><circle cx="12" cy="12" r="8.5" /><path d="M3.5 12h17M12 3.5c2.4 2.4 3.6 5.2 3.6 8.5s-1.2 6.1-3.6 8.5c-2.4-2.4-3.6-5.2-3.6-8.5S9.6 5.9 12 3.5z" /></>),
  dataprotection: P(<><rect x="5" y="10.5" width="14" height="10" rx="2" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3M12 14.5v2.5" /></>),
  memotemplates: P(<><path d="M6 3h9l4 4v14H6z" /><path d="M14 3v5h5" /><path d="M9 12.5h6M9 16h6" /><path d="M9 9h2" /></>),
  opportunities: P(<><path d="M3 17 9 11l4 4 8-8" /><path d="M15 7h6v6" /></>),
  policylibrary: P(<><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z" /><path d="M4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5" /><path d="M8.5 8h7M8.5 11.5h5" /></>),
  // rail controls
  info: P(<><circle cx="12" cy="12" r="9" /><path d="M12 16v-4.5M12 8h.01" /></>),
  "new-deal": P(<><path d="M12 5v14M5 12h14" /></>),
  "all-screens": P(<><rect x="3.5" y="3.5" width="7" height="7" rx="1.5" /><rect x="13.5" y="3.5" width="7" height="7" rx="1.5" /><rect x="3.5" y="13.5" width="7" height="7" rx="1.5" /><rect x="13.5" y="13.5" width="7" height="7" rx="1.5" /></>),
  search: P(<><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></>),
  pin: P(<><path d="M9 3h6l-1 6 3.5 3.5h-11L10 9z" /><path d="M12 12.5V21" /></>),
  close: P(<><path d="M6 6l12 12M18 6 6 18" /></>),
  chevron: P(<><path d="m6 9 6 6 6-6" /></>),
  spark: <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true" focusable="false"><path d="M12 2.5 14 9l6.5 2-6.5 2-2 6.5-2-6.5-6.5-2L10 9z" /></svg>,
};

/** The rail icon for a screen key (or a rail control), else the label's initial in a tile. */
export function ShellIcon({ name, label }: { name: string; label?: string }) {
  const icon = ICONS[name];
  if (icon) return <span className="shell-icon">{icon}</span>;
  return <span className="shell-icon shell-icon-glyph" aria-hidden="true">{(label ?? name).trim().charAt(0).toUpperCase()}</span>;
}
