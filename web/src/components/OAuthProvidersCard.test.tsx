// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { I18nProvider } from "@/i18n";
import { en } from "@/i18n/en";
import { api } from "@/lib/api";
import { OAuthProvidersCard } from "./OAuthProvidersCard";

it.each([true, false])("distinguishes external CLI availability (%s) from sign-in", async (configured) => {
  const subtitle = "Use the CLI to manage this account.";
  const list = vi.spyOn(api, "getOAuthProviders").mockResolvedValue({
    providers: [{
      id: "claude-code", name: "Claude Code", flow: "external", subtitle,
      cli_command: "claude auth login", docs_url: "",
      status: { logged_in: false, configured, source: "external_process" },
    }],
  });
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<I18nProvider><OAuthProvidersCard /></I18nProvider>));
    expect(container.textContent).toContain(subtitle);
    expect(container.querySelector("code")?.textContent).toBe("claude auth login");
    expect(container.textContent?.includes(en.oauth.managedExternally)).toBe(configured);
    const buttons = Array.from(container.querySelectorAll("button"), button => button.textContent);
    expect(buttons).not.toContain(en.oauth.login);
    expect(buttons).not.toContain(en.oauth.disconnect);
    expect(container.textContent).not.toContain(en.oauth.notConnected.split("{command}")[0]);
  } finally {
    await act(async () => root.unmount());
    list.mockRestore();
  }
});
