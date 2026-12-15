import { Typography } from "@nous-research/ui/ui/components/typography/index";
import type { StatusResponse } from "@/lib/api";
import { cn, versionLabel } from "@/lib/utils";
import { useI18n } from "@/i18n";
import { PluginSlot } from "@/plugins";

export function SidebarFooter({ status }: SidebarFooterProps) {
  const { t } = useI18n();

  return (
    <div
      className={cn(
        "flex shrink-0 items-center justify-between gap-2",
        "px-5 py-2.5",
      )}
    >
      <PluginSlot
        name="footer-left"
        fallback={
          <Typography
            className="font-mono-ui text-xs tabular-nums tracking-[0.08em] text-text-tertiary lowercase"
          >
            {versionLabel(status?.display_version ?? status?.version)}
          </Typography>
        }
      />

      <PluginSlot
        name="footer-right"
        fallback={
          <Typography
            className={cn(
              "font-mono-ui text-xs tracking-[0.08em] text-muted-foreground lowercase",
              "inline-flex items-center min-h-[24px]",
            )}
          >
            {t.app.footer.org}
          </Typography>
        }
      />
    </div>
  );
}

interface SidebarFooterProps {
  status: StatusResponse | null;
}
