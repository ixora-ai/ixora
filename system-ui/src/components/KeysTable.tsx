import { useState } from "react";
import { useKeys, useRevokeKey, useRotateKey } from "@/api/hooks";
import type { CreateKeyResponse, KeyResponse } from "@/api/types";
import { CreateKeyDialog } from "./CreateKeyDialog";
import { formatDate } from "@/lib/utils";
import { cn } from "@/lib/utils";
import {
  CheckCircle,
  Copy,
  Loader2,
  Plus,
  RefreshCw,
  XCircle,
} from "lucide-react";

export function KeysTable() {
  const { data: keys, isLoading } = useKeys();
  const revokeMut = useRevokeKey();
  const rotateMut = useRotateKey();
  const [showCreate, setShowCreate] = useState(false);
  const [rotatedKey, setRotatedKey] = useState<CreateKeyResponse | null>(null);
  const [copied, setCopied] = useState(false);

  async function copyKey(key: string) {
    await navigator.clipboard.writeText(key);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 py-12 text-zinc-500">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading keys...
      </div>
    );
  }

  return (
    <div>
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">API Keys</h1>
          <p className="mt-1 text-sm text-zinc-500">
            Manage authentication keys and their permissions
          </p>
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="focus-ring flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition-all hover:bg-emerald-500 hover:shadow-lg hover:shadow-emerald-900/30"
        >
          <Plus className="h-4 w-4" /> Create Key
        </button>
      </div>

      {rotatedKey && (
        <div className="mb-6 rounded-xl border border-amber-800/40 bg-amber-950/20 p-4">
          <p className="mb-3 text-sm font-semibold text-amber-300">
            New key for &quot;{rotatedKey.name}&quot; &mdash; save it now
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 break-all rounded-lg bg-zinc-800/80 p-3 font-mono text-xs text-zinc-200">
              {rotatedKey.key}
            </code>
            <button
              onClick={() => copyKey(rotatedKey.key)}
              className="focus-ring rounded-lg p-2.5 text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
            >
              <Copy className="h-4 w-4" />
            </button>
          </div>
          {copied && (
            <p className="mt-2 text-xs font-medium text-emerald-400">
              Copied to clipboard
            </p>
          )}
          <button
            onClick={() => setRotatedKey(null)}
            className="mt-3 text-xs text-zinc-500 underline decoration-zinc-700 underline-offset-2 hover:text-zinc-300"
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="overflow-x-auto rounded-xl border border-zinc-800/60">
        <table className="min-w-full text-left text-sm">
          <thead>
            <tr className="border-b border-zinc-800/60 bg-zinc-900/50">
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Name
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Prefix
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Scopes
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Conn.
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Status
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Created
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Last Used
              </th>
              <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                Actions
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-800/40">
            {keys?.map((k) => (
              <KeyRow
                key={k.id}
                apiKey={k}
                onRevoke={() => {
                  if (
                    confirm(
                      `Revoke key "${k.name}"? This cannot be undone.`,
                    )
                  ) {
                    revokeMut.mutate(k.id);
                  }
                }}
                onRotate={() => {
                  if (
                    confirm(
                      `Rotate key "${k.name}"? The old key will stop working immediately.`,
                    )
                  ) {
                    rotateMut.mutate(k.id, {
                      onSuccess: (data) => setRotatedKey(data),
                    });
                  }
                }}
              />
            ))}
          </tbody>
        </table>
      </div>

      <CreateKeyDialog open={showCreate} onOpenChange={setShowCreate} />
    </div>
  );
}

function KeyRow({
  apiKey,
  onRevoke,
  onRotate,
}: {
  apiKey: KeyResponse;
  onRevoke: () => void;
  onRotate: () => void;
}) {
  return (
    <tr className="transition-colors hover:bg-zinc-900/60">
      <td className="px-4 py-3 font-medium">{apiKey.name}</td>
      <td className="px-4 py-3">
        <code className="rounded-md bg-zinc-800/60 px-2 py-1 font-mono text-xs text-zinc-300">
          {apiKey.key_prefix}...
        </code>
      </td>
      <td className="px-4 py-3">
        <div className="flex flex-wrap gap-1">
          {apiKey.scopes.map((s) => (
            <span
              key={s}
              className={cn(
                "rounded-full px-2 py-0.5 text-[11px] font-medium",
                s === "admin"
                  ? "bg-amber-500/10 text-amber-400 ring-1 ring-amber-500/20"
                  : "bg-zinc-800/80 text-zinc-400",
              )}
            >
              {s}
            </span>
          ))}
        </div>
      </td>
      <td className="px-4 py-3">
        <span className="font-mono text-zinc-300">{apiKey.connection_count}</span>
      </td>
      <td className="px-4 py-3">
        {apiKey.is_active ? (
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-400">
            <CheckCircle className="h-3.5 w-3.5" /> Active
          </span>
        ) : (
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-red-400">
            <XCircle className="h-3.5 w-3.5" /> Revoked
          </span>
        )}
      </td>
      <td className="whitespace-nowrap px-4 py-3 text-zinc-400">
        {formatDate(apiKey.created_at)}
      </td>
      <td className="whitespace-nowrap px-4 py-3 text-zinc-400">
        {formatDate(apiKey.last_used_at)}
      </td>
      <td className="px-4 py-3">
        {apiKey.is_active && (
          <div className="flex items-center gap-1">
            <button
              onClick={onRotate}
              className="focus-ring inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
              title="Rotate key"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Rotate
            </button>
            <button
              onClick={onRevoke}
              className="focus-ring inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-red-950/50 hover:text-red-400"
              title="Revoke key"
            >
              <XCircle className="h-3.5 w-3.5" />
              Revoke
            </button>
          </div>
        )}
      </td>
    </tr>
  );
}
