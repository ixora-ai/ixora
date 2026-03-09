import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Copy, X, Check } from "lucide-react";
import { useCreateKey } from "@/api/hooks";
import type { CreateKeyResponse } from "@/api/types";
import { cn } from "@/lib/utils";

const AVAILABLE_SCOPES = [
  "admin",
  "agents:run",
  "teams:run",
  "workflows:run",
];

interface CreateKeyDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function CreateKeyDialog({ open, onOpenChange }: CreateKeyDialogProps) {
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>([
    "agents:run",
    "teams:run",
    "workflows:run",
  ]);
  const [created, setCreated] = useState<CreateKeyResponse | null>(null);
  const [copied, setCopied] = useState(false);
  const createMut = useCreateKey();

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    createMut.mutate(
      { name, scopes },
      {
        onSuccess: (data) => setCreated(data),
      },
    );
  }

  function toggleScope(scope: string) {
    setScopes((prev) =>
      prev.includes(scope)
        ? prev.filter((s) => s !== scope)
        : [...prev, scope],
    );
  }

  function handleClose(nextOpen: boolean) {
    if (!nextOpen) {
      setName("");
      setScopes(["agents:run", "teams:run", "workflows:run"]);
      setCreated(null);
      setCopied(false);
    }
    onOpenChange(nextOpen);
  }

  async function copyKey() {
    if (created?.key) {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }

  const inputCls =
    "focus-ring w-full rounded-lg border border-zinc-700/50 bg-zinc-800/50 px-4 py-2.5 text-sm text-zinc-100 placeholder-zinc-600 transition-colors focus:border-emerald-500/50 focus:bg-zinc-800";

  return (
    <Dialog.Root open={open} onOpenChange={handleClose}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-black/70 backdrop-blur-sm" />
        <Dialog.Content className="fixed left-1/2 top-1/2 w-full max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-zinc-800/60 bg-zinc-900 p-6 shadow-2xl shadow-black/50">
          <div className="mb-5 flex items-center justify-between">
            <Dialog.Title className="text-lg font-bold tracking-tight">
              {created ? "API Key Created" : "Create API Key"}
            </Dialog.Title>
            <Dialog.Close className="focus-ring rounded-lg p-1.5 text-zinc-500 transition-colors hover:bg-zinc-800 hover:text-zinc-200">
              <X className="h-4 w-4" />
            </Dialog.Close>
          </div>

          {created ? (
            <div className="space-y-4">
              <div className="rounded-xl border border-amber-800/40 bg-amber-950/20 p-4">
                <p className="mb-3 text-sm font-semibold text-amber-300">
                  Save this key now &mdash; it won&apos;t be shown again
                </p>
                <div className="flex items-center gap-2">
                  <code className="flex-1 break-all rounded-lg bg-zinc-800/80 p-3 font-mono text-xs text-zinc-200">
                    {created.key}
                  </code>
                  <button
                    onClick={copyKey}
                    className="focus-ring rounded-lg p-2.5 text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
                  >
                    {copied ? (
                      <Check className="h-4 w-4 text-emerald-400" />
                    ) : (
                      <Copy className="h-4 w-4" />
                    )}
                  </button>
                </div>
                {copied && (
                  <p className="mt-2 text-xs font-medium text-emerald-400">
                    Copied to clipboard
                  </p>
                )}
              </div>
              <div className="flex justify-end">
                <Dialog.Close className="focus-ring rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition-all hover:bg-emerald-500">
                  Done
                </Dialog.Close>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                  Name
                </label>
                <input
                  className={inputCls}
                  placeholder="e.g. Dev team key"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                  autoFocus
                />
              </div>

              <div>
                <label className="mb-2 block text-xs font-medium text-zinc-400">
                  Scopes
                </label>
                <div className="flex flex-wrap gap-2">
                  {AVAILABLE_SCOPES.map((scope) => (
                    <button
                      key={scope}
                      type="button"
                      onClick={() => toggleScope(scope)}
                      className={cn(
                        "rounded-lg px-3 py-1.5 text-xs font-medium transition-all",
                        scopes.includes(scope)
                          ? scope === "admin"
                            ? "bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/30"
                            : "bg-emerald-500/15 text-emerald-400 ring-1 ring-emerald-500/30"
                          : "bg-zinc-800/60 text-zinc-500 hover:bg-zinc-800 hover:text-zinc-300",
                      )}
                    >
                      {scope}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <Dialog.Close className="focus-ring rounded-lg border border-zinc-700/50 px-4 py-2.5 text-sm font-medium text-zinc-300 transition-colors hover:bg-zinc-800">
                  Cancel
                </Dialog.Close>
                <button
                  type="submit"
                  disabled={createMut.isPending || !name.trim()}
                  className="focus-ring rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition-all hover:bg-emerald-500 disabled:opacity-50"
                >
                  {createMut.isPending ? "Creating..." : "Create Key"}
                </button>
              </div>
            </form>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
