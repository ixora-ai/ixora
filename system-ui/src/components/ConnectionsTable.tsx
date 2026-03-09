import { useState } from "react";
import {
  useConnections,
  useCreateConnection,
  useUpdateConnection,
  useDeleteConnection,
  useSetDefault,
  useTestConnection,
} from "@/api/hooks";
import type { ConnectionResponse, CreateConnectionRequest } from "@/api/types";
import { ConnectionForm } from "./ConnectionForm";
import { formatDate } from "@/lib/utils";
import {
  CheckCircle,
  Copy,
  Check,
  Edit,
  Loader2,
  Plus,
  Star,
  Trash2,
  Wifi,
  XCircle,
} from "lucide-react";

export function ConnectionsTable() {
  const { data: connections, isLoading } = useConnections();
  const createMut = useCreateConnection();
  const deleteMut = useDeleteConnection();
  const setDefaultMut = useSetDefault();
  const testMut = useTestConnection();
  const [showCreate, setShowCreate] = useState(false);
  const [editing, setEditing] = useState<ConnectionResponse | null>(null);
  const [createdConn, setCreatedConn] = useState<ConnectionResponse | null>(null);
  const [tokenCopied, setTokenCopied] = useState(false);
  const [testResult, setTestResult] = useState<
    Record<string, { success: boolean; message: string }>
  >({});

  function handleCreate(data: CreateConnectionRequest) {
    createMut.mutate(data, {
      onSuccess: (conn) => {
        setShowCreate(false);
        setCreatedConn(conn);
        setTokenCopied(false);
      },
    });
  }

  const systemToken = createdConn
    ? `${createdConn.name}=${createdConn.id}`
    : null;

  async function copyToken() {
    if (systemToken) {
      await navigator.clipboard.writeText(systemToken);
      setTokenCopied(true);
      setTimeout(() => setTokenCopied(false), 2000);
    }
  }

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
          <h1 className="text-2xl font-bold tracking-tight">My Connections</h1>
          <p className="mt-1 text-sm text-zinc-500">
            Manage your IBM i system connections
          </p>
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="focus-ring flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition-all hover:bg-emerald-500 hover:shadow-lg hover:shadow-emerald-900/30"
        >
          <Plus className="h-4 w-4" /> Add Connection
        </button>
      </div>

      {createdConn && systemToken && (
        <div className="mb-6 rounded-xl border border-amber-800/40 bg-amber-950/20 p-4">
          <p className="mb-3 text-sm font-semibold text-amber-300">
            System token for &quot;{createdConn.name}&quot; &mdash; save it now
          </p>
          <p className="mb-3 text-xs text-zinc-400">
            Use this token to authenticate agents against this connection.
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 break-all rounded-lg bg-zinc-800/80 p-3 font-mono text-xs text-zinc-200">
              {systemToken}
            </code>
            <button
              onClick={copyToken}
              className="focus-ring rounded-lg p-2.5 text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
            >
              {tokenCopied ? (
                <Check className="h-4 w-4 text-emerald-400" />
              ) : (
                <Copy className="h-4 w-4" />
              )}
            </button>
          </div>
          {tokenCopied && (
            <p className="mt-2 text-xs font-medium text-emerald-400">
              Copied to clipboard
            </p>
          )}
          <button
            onClick={() => setCreatedConn(null)}
            className="mt-3 text-xs text-zinc-500 underline decoration-zinc-700 underline-offset-2 hover:text-zinc-300"
          >
            Dismiss
          </button>
        </div>
      )}

      {connections?.length === 0 ? (
        <div className="rounded-xl border border-zinc-800/60 bg-zinc-900/30 py-16 text-center">
          <Wifi className="mx-auto mb-3 h-8 w-8 text-zinc-700" />
          <p className="text-zinc-400">No connections yet</p>
          <p className="mt-1 text-sm text-zinc-600">
            Add a connection to get started
          </p>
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
                  Last Connected
                </th>
                <th className="px-5 py-3.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/40">
              {connections?.map((conn) => (
                <ConnectionRow
                  key={conn.id}
                  conn={conn}
                  onEdit={() => setEditing(conn)}
                  onDelete={() => {
                    if (confirm(`Delete connection "${conn.name}"?`)) {
                      deleteMut.mutate(conn.id);
                    }
                  }}
                  onSetDefault={() => setDefaultMut.mutate(conn.id)}
                  onTest={() => {
                    setTestResult((prev) => ({
                      ...prev,
                      [conn.id]: { success: false, message: "Testing..." },
                    }));
                    testMut.mutate(conn.id, {
                      onSuccess: (r) =>
                        setTestResult((prev) => ({
                          ...prev,
                          [conn.id]: r,
                        })),
                      onError: () =>
                        setTestResult((prev) => ({
                          ...prev,
                          [conn.id]: {
                            success: false,
                            message: "Connection test failed",
                          },
                        })),
                    });
                  }}
                  testResult={testResult[conn.id]}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ConnectionForm
        open={showCreate}
        onOpenChange={setShowCreate}
        onSubmit={handleCreate}
        loading={createMut.isPending}
      />

      {editing && (
        <EditConnectionDialog
          conn={editing}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}

function ConnectionRow({
  conn,
  onEdit,
  onDelete,
  onSetDefault,
  onTest,
  testResult,
}: {
  conn: ConnectionResponse;
  onEdit: () => void;
  onDelete: () => void;
  onSetDefault: () => void;
  onTest: () => void;
  testResult?: { success: boolean; message: string };
}) {
  const isTesting = testResult?.message === "Testing...";

  return (
    <tr className="transition-colors hover:bg-zinc-900/60">
      <td className="px-5 py-3.5 font-medium">{conn.name}</td>
      <td className="px-5 py-3.5">
        <code className="font-mono text-xs text-zinc-300">{conn.host}</code>
      </td>
      <td className="px-5 py-3.5 text-zinc-300">{conn.ibmi_user}</td>
      <td className="px-5 py-3.5">
        <span className="font-mono text-zinc-300">{conn.port}</span>
      </td>
      <td className="px-5 py-3.5">
        {conn.is_default ? (
          <Star className="h-4 w-4 fill-amber-400 text-amber-400" />
        ) : (
          <button
            onClick={onSetDefault}
            className="text-zinc-600 transition-colors hover:text-amber-400"
            title="Set as default"
          >
            <Star className="h-4 w-4" />
          </button>
        )}
      </td>
      <td className="whitespace-nowrap px-5 py-3.5 text-zinc-400">
        {formatDate(conn.last_connected)}
      </td>
      <td className="px-5 py-3.5">
        <div className="flex items-center gap-1">
          <button
            onClick={onEdit}
            className="focus-ring inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
            title="Edit connection"
          >
            <Edit className="h-3.5 w-3.5" />
            Edit
          </button>
          <button
            onClick={onTest}
            disabled={isTesting}
            className="focus-ring inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-200 disabled:opacity-50"
            title="Test connection"
          >
            {isTesting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : testResult?.success ? (
              <CheckCircle className="h-3.5 w-3.5 text-emerald-400" />
            ) : testResult ? (
              <XCircle className="h-3.5 w-3.5 text-red-400" />
            ) : (
              <Wifi className="h-3.5 w-3.5" />
            )}
            Test
          </button>
          <button
            onClick={onDelete}
            className="focus-ring inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-red-950/50 hover:text-red-400"
            title="Delete connection"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Delete
          </button>
        </div>
      </td>
    </tr>
  );
}

function EditConnectionDialog({
  conn,
  onClose,
}: {
  conn: ConnectionResponse;
  onClose: () => void;
}) {
  const updateMut = useUpdateConnection(conn.id);

  return (
    <ConnectionForm
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      initial={conn}
      onSubmit={(data) => {
        updateMut.mutate(data, { onSuccess: onClose });
      }}
      loading={updateMut.isPending}
    />
  );
}
