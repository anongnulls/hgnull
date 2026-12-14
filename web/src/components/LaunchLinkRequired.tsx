import { Typography } from "@nous-research/ui/ui/components/typography/index";
import { ThemeProvider } from "@/themes";

/** The launch page can apply local preferences without a dashboard session. */
export function LaunchLinkRequired() {
  return (
    <ThemeProvider localOnly>
      <main className="mx-auto flex h-full max-w-xl flex-col gap-4 overflow-auto px-6 pt-[15dvh]">
        <Typography<"h1"> as="h1" className="text-2xl font-bold text-text-display">
          Open the dashboard
        </Typography>
        <Typography<"p"> as="p" className="leading-relaxed text-text-secondary">
          {import.meta.env.DEV ? (
            <>Restart the dev server and open the one-use link it prints in the terminal.</>
          ) : (
            <>
              Run <code>hgnull dashboard</code> on this computer or open <code>hgnull.app</code>.
              Use the one-time link to sign in to this tab.
            </>
          )}
        </Typography>
      </main>
    </ThemeProvider>
  );
}
