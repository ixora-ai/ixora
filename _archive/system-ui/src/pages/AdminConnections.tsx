import { useState } from "react";
import { useAdminConnections, useKeys } from "@/api/hooks";
import { formatDate } from "@/lib/utils";
import { Loader2, Network, Star } from "lucide-react";

export function AdminConnections() {
  const [filterKeyId, setFilterKeyId] = useState<string | undefined>();
  const { data: connections, isLoading } = useAdminConnections(filterKeyId);
  const { data: keys } = useKeys();

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 py-12 text-zinc-500">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading connections...
      </div>
    );
  }

  return (
    <div>
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            All Connections
          </h1>
          <p className="mt-1 text-sm text-zinc-500">
            View connections across all API keys
          </p>
        </div>
        <select
          value={filterKeyId ?? ""}
          onChange={(e) => setFilterKeyId(e.target.value || undefined)}
          className="focus-ring rounded-lg border border-zinc-700/50 bg-zinc-800/50 px-4 py-2.5 text-sm text-zinc-200 transition-colors focus:border-emerald-500/50 focus:bg-zinc-800"
        >
          <option value="">All API Keys</option>
          {keys?.map((k) => (
            <option key={k.id} value={k.id}>
              {k.name} ({k.key_prefix}...)
            </option>
          ))}
        </select>
      </div>

      {connections?.length === 0 ? (
        <div className="rounded-xl border border-zinc-800/60 bg-zinc-900/30 py-16 text-center">
          <Network className="mx-auto mb-3 h-8 w-8 text-zinc-700" />
          <p className="text-zinc-400">No connections found</p>
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-zinc-800/60">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-zinc-800/60 bg-zinc-900/50">
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Name
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Owner
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Host
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  User
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Port
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Default
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Status
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Last Connected
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/40">
              {connections?.map((conn) => (
                <tr
                  key={conn.id}
                  className="transition-colors hover:bg-zinc-900/60"
                >
                  <td className="px-5 py-3.5 font-medium">{conn.name}</td>
                  <td className="px-5 py-3.5">
                    <span className="rounded-md bg-zinc-800/60 px-2 py-1 text-xs font-medium text-zinc-300">
                      {conn.api_key_name ?? "\u2014"}
                    </span>
                  </td>
                  <td className="px-5 py-3.5">
                    <code className="font-mono text-xs text-zinc-300">
                      {conn.host}
                    </code>
                  </td>
                  <td className="px-5 py-3.5 text-zinc-300">
                    {conn.ibmi_user}
                  </td>
                  <td className="px-5 py-3.5">
                    <span className="font-mono text-zinc-300">{conn.port}</span>
                  </td>
                  <td className="px-5 py-3.5">
                    {conn.is_default && (
                      <Star className="h-4 w-4 fill-amber-400 text-amber-400" />
                    )}
                  </td>
                  <td className="px-5 py-3.5">
                    {conn.is_active ? (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-400 ring-1 ring-emerald-500/20">
                        Active
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 rounded-full bg-red-500/10 px-2 py-0.5 text-[11px] font-medium text-red-400 ring-1 ring-red-500/20">
                        Inactive
                      </span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-5 py-3.5 text-zinc-400">
                    {formatDate(conn.last_connected)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
