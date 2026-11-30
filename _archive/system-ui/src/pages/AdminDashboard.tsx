import { useKeys, useAdminConnections } from "@/api/hooks";
import { StatCard } from "@/components/StatCard";
import { formatDate } from "@/lib/utils";
import { Database, Key, Loader2, Network } from "lucide-react";

export function AdminDashboard() {
  const { data: keys, isLoading: keysLoading } = useKeys();
  const { data: connections, isLoading: connsLoading } = useAdminConnections();

  if (keysLoading || connsLoading) {
    return (
      <div className="flex items-center gap-2 py-12 text-zinc-500">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading dashboard...
      </div>
    );
  }

  const activeKeys = keys?.filter((k) => k.is_active).length ?? 0;
  const totalKeys = keys?.length ?? 0;
  const totalConnections = connections?.length ?? 0;
  const keysWithout =
    keys?.filter((k) => k.connection_count === 0 && k.is_active).length ?? 0;

  const recentKeys = keys
    ?.filter((k) => k.last_used_at)
    .sort(
      (a, b) =>
        new Date(b.last_used_at!).getTime() -
        new Date(a.last_used_at!).getTime(),
    )
    .slice(0, 5);

  return (
    <div>
      <div className="mb-8">
        <h1 className="text-2xl font-bold tracking-tight">Dashboard</h1>
        <p className="mt-1 text-sm text-zinc-500">
          System overview and recent activity
        </p>
      </div>

      <div className="mb-10 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard
          title="API Keys"
          value={activeKeys}
          subtitle={`${activeKeys} active / ${totalKeys} total`}
          icon={Key}
          accent="emerald"
        />
        <StatCard
          title="Total Connections"
          value={totalConnections}
          icon={Network}
          accent="blue"
        />
        <StatCard
          title="Keys Without Connections"
          value={keysWithout}
          icon={Database}
          accent="amber"
        />
      </div>

      <div>
        <h2 className="mb-4 text-sm font-semibold uppercase tracking-wider text-zinc-400">
          Recently Active Keys
        </h2>
        {recentKeys && recentKeys.length > 0 ? (
          <div className="overflow-hidden rounded-xl border border-zinc-800/60">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-zinc-800/60 bg-zinc-900/50">
                  <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                    Name
                  </th>
                  <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                    Prefix
                  </th>
                  <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                    Last Used
                  </th>
                  <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                    Connections
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/40">
                {recentKeys.map((k) => (
                  <tr
                    key={k.id}
                    className="transition-colors hover:bg-zinc-900/60"
                  >
                    <td className="px-5 py-3.5 font-medium">{k.name}</td>
                    <td className="px-5 py-3.5">
                      <code className="rounded-md bg-zinc-800/60 px-2 py-1 font-mono text-xs text-zinc-300">
                        {k.key_prefix}...
                      </code>
                    </td>
                    <td className="whitespace-nowrap px-5 py-3.5 text-zinc-400">
                      {formatDate(k.last_used_at)}
                    </td>
                    <td className="px-5 py-3.5">
                      <span className="font-mono text-zinc-300">
                        {k.connection_count}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="rounded-xl border border-zinc-800/60 bg-zinc-900/30 py-12 text-center">
            <p className="text-sm text-zinc-500">No recent activity</p>
          </div>
        )}
      </div>
    </div>
  );
}
