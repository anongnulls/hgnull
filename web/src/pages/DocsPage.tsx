import { useLayoutEffect } from "react";
import { usePageHeader } from "@/contexts/usePageHeader";
import { cn } from "@/lib/utils";
import { PluginSlot } from "@/plugins";

export const HERMES_DOCS_URL = "";

const CLI_REFERENCE = [
  { cmd: "hgnull --help", desc: "Command and flag overview" },
  { cmd: "hgnull status", desc: "Active profile, providers, and gateway state" },
  { cmd: "hgnull doctor", desc: "Local environment and configuration diagnostics" },
  { cmd: "hgnull -p <name>", desc: "Run under an isolated profile in $HGNULL_HOME/profiles/<name>" },
  { cmd: "hgnull dashboard", desc: "Launch the local loopback web dashboard" },
];

export default function DocsPage() {
  const { setEnd } = usePageHeader();

  useLayoutEffect(() => {
    setEnd(null);
    return () => {
      setEnd(null);
    };
  }, [setEnd]);

  return (
    <div
      className={cn(
        "flex min-h-0 w-full min-w-0 flex-1 flex-col gap-8",
        "max-w-2xl px-1 pt-4 pb-8 text-foreground",
      )}
    >
      <PluginSlot name="docs:top" />
      <section className="flex flex-col gap-3">
        <h2 className="font-mono text-sm font-bold tracking-wide text-primary">
          Local reference
        </h2>
        <p className="text-sm leading-relaxed text-muted-foreground">
          For installation and security guidance, see{" "}
          <code className="font-mono text-foreground">README.md</code> and{" "}
          <code className="font-mono text-foreground">SECURITY.md</code> in the source checkout.
        </p>
      </section>

      <section className="flex flex-col gap-3 border-t border-border pt-6">
        <h3 className="font-mono text-xs font-semibold uppercase tracking-widest text-muted-foreground">
          CLI commands
        </h3>
        <dl className="flex flex-col gap-2.5 text-sm">
          {CLI_REFERENCE.map(({ cmd, desc }) => (
            <div
              key={cmd}
              className="flex flex-col gap-0.5 sm:flex-row sm:items-baseline sm:gap-4"
            >
              <dt className="font-mono text-xs font-semibold text-primary sm:w-44 sm:shrink-0">
                {cmd}
              </dt>
              <dd className="text-xs text-muted-foreground">{desc}</dd>
            </div>
          ))}
        </dl>
      </section>
      <PluginSlot name="docs:bottom" />
    </div>
  );
}
