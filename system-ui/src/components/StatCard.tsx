import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

interface StatCardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  icon: LucideIcon;
  accent?: "emerald" | "amber" | "blue";
}

const accentStyles = {
  emerald: {
    iconBg: "bg-emerald-500/10",
    iconRing: "ring-emerald-500/20",
    iconColor: "text-emerald-400",
    glow: "shadow-emerald-900/10",
  },
  amber: {
    iconBg: "bg-amber-500/10",
    iconRing: "ring-amber-500/20",
    iconColor: "text-amber-400",
    glow: "shadow-amber-900/10",
  },
  blue: {
    iconBg: "bg-blue-500/10",
    iconRing: "ring-blue-500/20",
    iconColor: "text-blue-400",
    glow: "shadow-blue-900/10",
  },
};

export function StatCard({
  title,
  value,
  subtitle,
  icon: Icon,
  accent = "emerald",
}: StatCardProps) {
  const a = accentStyles[accent];

  return (
    <div
      className={cn(
        "group rounded-xl border border-zinc-800/60 bg-zinc-900/50 p-5 transition-all hover:border-zinc-700/60 hover:bg-zinc-900/80",
        `shadow-lg ${a.glow}`,
      )}
    >
      <div className="flex items-start justify-between">
        <div>
          <p className="text-[13px] font-medium text-zinc-400">{title}</p>
          <p className="mt-2 font-mono text-3xl font-bold tracking-tight">
            {value}
          </p>
          {subtitle && (
            <p className="mt-1.5 text-xs text-zinc-500">{subtitle}</p>
          )}
        </div>
        <div
          className={cn(
            "flex h-10 w-10 items-center justify-center rounded-lg ring-1",
            a.iconBg,
            a.iconRing,
          )}
        >
          <Icon className={cn("h-5 w-5", a.iconColor)} />
        </div>
      </div>
    </div>
  );
}
