/** TaleForge の殻。見出しの行・ナビ・下の「続き」の置き場（ミニプレーヤーと作業の帯）。
 *  Forge UI Kit の Shell と同じ骨組み（.fk-shell / .fk-header / .fk-nav / .fk-main）を使い、
 *  AONEXIS が上の行を渡してくれたとき（hostshell.ts）だけ、メニューへの戻り道を左端に置く。 */
import type { ReactNode } from "react";
import { ExpertSwitch, Icon, IconButton, Overlays, t, useLocale, type NavItem } from "@forge/kit";
import { hostShell, openHostMenu } from "../hostshell";

/** AONEXIS のメニューへ戻るボタン。全画面の間だけ出る（古い AONEXIS では殻が自分の上の行を出している）。 */
export function HostMenuButton({ night }: { night?: boolean }) {
  const own = hostShell.use((state) => state.own);
  if (!own) return null;
  return (
    <button type="button" className="tf-hostmenu" data-night={night ? "true" : undefined} data-tf-host-menu aria-label={t("shell.hostMenu")} title={t("shell.hostMenu")} onClick={openHostMenu}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
    </button>
  );
}

export function TaleShell<T extends string>({ nav, current, onNavigate, settingsActive, onSettings, dock, docked, stage, children }: {
  nav: NavItem<T>[]; current: T | null; onNavigate: (id: T) => void; settingsActive: boolean; onSettings: () => void;
  /** 下に出し続ける物（ミニプレーヤー・作業の帯）と、その段数（本文の下の余白を空ける）。 */
  dock?: ReactNode; docked?: number;
  /** 再生画面が開いている（本文の代わりに舞台を出す）。 */
  stage?: boolean;
  children: ReactNode;
}) {
  useLocale();
  const own = hostShell.use((state) => state.own);
  return (
    <div className="fk-shell tf-shell" data-tf-own-top={own ? "true" : undefined} data-tf-stage={stage ? "true" : undefined} data-tf-docked={docked || undefined}>
      <header className="fk-header tf-header">
        <HostMenuButton />
        <h1 className="fk-title tf-brand">TaleForge</h1>
        <nav className="fk-nav" aria-label="TaleForge">
          {nav.map((item) => (
            <button key={item.id} type="button" data-nav={item.id} aria-current={item.id === current ? "page" : undefined} onClick={() => onNavigate(item.id)}>
              <Icon name={item.icon} /><span>{item.label}</span>
              {item.count ? <span className="fk-count" aria-label={t("fk.job.activeCount", { n: item.count })}>{item.count}</span> : null}
            </button>
          ))}
        </nav>
        <span className="fk-grow" />
        <ExpertSwitch />
        <IconButton label={t("fk.settings")} icon="settings" data-nav="settings" aria-current={settingsActive ? "page" : undefined} onClick={onSettings} />
      </header>
      <main className="fk-main">{children}</main>
      <div className="tf-dock" data-tf-dock>{dock}</div>
      <Overlays />
    </div>
  );
}
