import { Link, Outlet, useLocation } from "react-router";
import { useAuthStore } from "@/store/auth";
import { cn } from "@/lib/utils";
import {
  Database,
  Key,
  LayoutDashboard,
  LogOut,
  Network,
  Server,
} from "lucide-react";

const adminNav = [
  { to: "/admin", label: "Dashboard", icon: LayoutDashboard },
  { to: "/admin/keys", label: "API Keys", icon: Key },
  { to: "/admin/connections", label: "All Connections", icon: Network },
];

const userNav = [
  { to: "/connections", label: "My Connections", icon: Database },
];

export function Layout() {
  const { isAdmin, keyMeta, logout } = useAuthStore();
  const location = useLocation();
  const nav = isAdmin ? [...adminNav, ...userNav] : userNav;

  return (
    <div className="flex h-screen bg-zinc-950">
      {/* Sidebar */}
      <aside className="flex w-64 flex-col border-r border-zinc-800/50 bg-gradient-to-b from-zinc-900 to-zinc-900/95">
        {/* Logo */}
        <div className="flex items-center gap-3 px-5 py-5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/10 ring-1 ring-emerald-500/20">
            <Server className="h-4 w-4 text-emerald-400" />
          </div>
          <span className="text-sm font-bold tracking-tight">
            Ixora Systems
          </span>
        </div>

        {/* Divider */}
        <div className="mx-4 border-t border-zinc-800/50" />

        {/* Navigation */}
        <nav className="flex-1 space-y-0.5 px-3 py-4">
          {nav.map(({ to, label, icon: Icon }) => {
            const isActive = location.pathname === to;
            return (
              <Link
                key={to}
                to={to}
                className={cn(
                  "group flex items-center gap-3 rounded-lg px-3 py-2.5 text-[13px] font-medium transition-all",
                  isActive
                    ? "bg-emerald-500/10 text-emerald-400"
                    : "text-zinc-400 hover:bg-zinc-800/60 hover:text-zinc-200",
                )}
              >
                <Icon
                  className={cn(
                    "h-[18px] w-[18px] transition-colors",
                    isActive
                      ? "text-emerald-400"
                      : "text-zinc-500 group-hover:text-zinc-300",
                  )}
                />
                {label}
              </Link>
            );
          })}
        </nav>

        {/* User section */}
        <div className="border-t border-zinc-800/50 px-3 py-3">
          <div className="mb-1 flex items-center gap-2 px-3">
            <div className="h-2 w-2 rounded-full bg-emerald-400" />
            <span className="truncate text-xs font-medium text-zinc-400">
              {keyMeta?.name ?? "Unknown"}
            </span>
          </div>
          <button
            onClick={logout}
            className="mt-1 flex w-full items-center gap-3 rounded-lg px-3 py-2 text-[13px] text-zinc-500 transition-colors hover:bg-zinc-800/60 hover:text-zinc-300"
          >
            <LogOut className="h-[18px] w-[18px]" />
            Sign out
          </button>
        </div>
      </aside>

      {/* Main content */}
      <main className="flex-1 overflow-y-auto bg-zinc-950 px-8 py-6">
        <div className="animate-fade-in mx-auto max-w-6xl">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
