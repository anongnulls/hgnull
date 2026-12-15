// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";

import { I18nProvider, LOCALE_META, useI18n } from "./context";
import type { Locale } from "./types";

type Selection = ReturnType<typeof useI18n>;

function ReadLocale({ onChange }: { onChange: (selection: Selection) => void }) {
  const selection = useI18n();
  useEffect(() => onChange(selection), [onChange, selection]);
  return null;
}

it.each(Object.keys(LOCALE_META) as Locale[])(
  "restores %s with working commands, templates and dashboard labels",
  async (locale) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const preferences = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => preferences.get(key) ?? null,
      setItem: (key: string, value: string) => preferences.set(key, value),
    });
    const root = createRoot(document.createElement("div"));
    let selected!: Selection;
    const read = (next: Selection) => { selected = next; };
    const mount = (key: number) => act(async () => {
      root.render(<I18nProvider key={key}><ReadLocale onChange={read} /></I18nProvider>);
    });
    try {
      await mount(1);
      await act(async () => selected.setLocale(locale));
      await mount(2);
      expect(selected.locale).toBe(locale);
      const { app, achievements, config, pluginsPage, status } = selected.t;
      expect(app.dashboardDeprecatedBanner).toContain("`hgnull webapp`");
      expect(app.dashboardDeprecatedBanner).toContain("`hgnull gateway migrate --backends --apply --dry-run`");
      expect(app.dashboardMovingNotice).toContain("{date}");
      expect(config.configPath).toBe("~/.hgnull/config.yaml");
      expect(status.actionFinishedOwed).toContain("`hgnull update`");
      expect(pluginsPage.headline).toContain("`hgnull plugins`");
      expect(pluginsPage.autoUpdateDesc(42)).toContain("42");
      expect(achievements.share.tweet_text).toContain("{tier_part}");
      expect(achievements.share.tweet_text).toContain("{name}");

      for (const label of [
        app.brand, app.brandShort, app.footer.org, status.updateHermes, status.updatingHermes,
        achievements.hero.title, achievements.hero.kicker, achievements.share.tweet_text,
      ]) {
        expect(label.trim()).not.toBe("");
        expect(label).not.toMatch(/hgnull|hermes|☤/i);
      }
    } finally {
      await act(async () => root.unmount());
      vi.unstubAllGlobals();
    }
  },
);
