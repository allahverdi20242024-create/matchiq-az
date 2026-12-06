import type { Metadata } from "next";
import { Clock3, Snowflake } from "lucide-react";
import { CrestCredits } from "@/components/club-crest";
import { Navigation } from "@/components/navigation";
import { LanguageContext } from "@/components/preferences-context";
import { getPreferences } from "@/lib/preferences";
import { PreferenceControls } from "@/components/preference-controls";
import { bakuDate } from "@/lib/demo";
import { dateKey } from "@/lib/fixture-date";
import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  const { t } = await getPreferences();
  return {
    title: { default: t.siteTitle, template: "%s | MatchIQ AZ" },
    description: t.siteDescription,
  };
}

export default async function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  const { locale, theme, t } = await getPreferences();
  const today = dateKey(bakuDate(new Date()));
  const festive = today >= "2026-12-05" && today <= "2027-01-15";
  const lights = Array.from({ length: 24 }, (_, index) => index);
  const flakes = Array.from({ length: 18 }, (_, index) => index);
  // Browser hosts can add root attributes before React hydrates.
  return <html lang={locale} data-theme={theme} data-season={festive ? "new-year" : undefined} suppressHydrationWarning><body>
    {festive && <div className="new-year-decor" aria-hidden="true">
      <div className="new-year-lights">
        {lights.map((index) => <span className="new-year-bulb" key={index}
          data-tone={index % 3 === 0 ? "red" : index % 3 === 1 ? "green" : "gold"}
          style={{ left: `${2 + index * 4.2}%`, animationDelay: `${(index % 6) * .19}s` }} />)}
      </div>
      <div className="new-year-snowfall">
        {flakes.map((index) => <span className="new-year-flake" key={index}
          style={{ left: `${(index * 37 + 7) % 100}%`, fontSize: `${7 + (index % 3) * 4}px`, animationDelay: `${-index * 1.7}s`, animationDuration: `${12 + (index % 5) * 2.4}s` }}>❄</span>)}
      </div>
    </div>}
    <LanguageContext value={locale}>
      <a className="skip" href="#main">{t.skipToMainContent}</a>
      <div className="shell">
        <Navigation />
        <div className="workspace">
          <header className="topbar" data-season={festive ? "new-year" : undefined}>
            <div className="topbar-context">
              <span className="timezone"><Clock3 size={15} aria-hidden="true" /> {t.bakuTime}</span>
              {festive && <span className="new-year-greeting">
                <Snowflake size={16} aria-hidden="true" />
                {locale === "en" ? "Happy New Year!" : "Yeni iliniz mübarək!"}
              </span>}
            </div>
            <PreferenceControls locale={locale} theme={theme} />
          </header>
          <main id="main" className="content">{children}</main>
          <footer>
            <div className="site-footer">
              <p>{t.dataSources}{" "}<a className="underline" href="https://www.football-data.org/">football-data.org</a>
                {" · "}<a className="underline" href="https://github.com/openfootball/football.json">OpenFootball</a>
              </p>
              <CrestCredits />
            </div>
          </footer>
        </div>
      </div>
    </LanguageContext>
  </body></html>;
}
