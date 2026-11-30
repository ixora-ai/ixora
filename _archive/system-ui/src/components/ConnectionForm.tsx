import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { ConnectionResponse, CreateConnectionRequest } from "@/api/types";

interface ConnectionFormProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (data: CreateConnectionRequest) => void;
  initial?: ConnectionResponse;
  loading?: boolean;
}

export function ConnectionForm({
  open,
  onOpenChange,
  onSubmit,
  initial,
  loading,
}: ConnectionFormProps) {
  const [name, setName] = useState(initial?.name ?? "");
  const [host, setHost] = useState(initial?.host ?? "");
  const [port, setPort] = useState(initial?.port ?? 8076);
  const [user, setUser] = useState(initial?.ibmi_user ?? "");
  const [password, setPassword] = useState("");
  const [isDefault, setIsDefault] = useState(initial?.is_default ?? false);

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    onSubmit({ name, host, port, user, password, is_default: isDefault });
  }

  const inputCls =
    "focus-ring w-full rounded-lg border border-zinc-700/50 bg-zinc-800/50 px-4 py-2.5 text-sm text-zinc-100 placeholder-zinc-600 transition-colors focus:border-emerald-500/50 focus:bg-zinc-800";

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-black/70 backdrop-blur-sm" />
        <Dialog.Content className="fixed left-1/2 top-1/2 w-full max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-zinc-800/60 bg-zinc-900 p-6 shadow-2xl shadow-black/50">
          <div className="mb-5 flex items-center justify-between">
            <Dialog.Title className="text-lg font-bold tracking-tight">
              {initial ? "Edit Connection" : "Add Connection"}
            </Dialog.Title>
            <Dialog.Close className="focus-ring rounded-lg p-1.5 text-zinc-500 transition-colors hover:bg-zinc-800 hover:text-zinc-200">
              <X className="h-4 w-4" />
            </Dialog.Close>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                Name
              </label>
              <input
                className={inputCls}
                placeholder="Production LPAR"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div className="col-span-2">
                <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                  Host
                </label>
                <input
                  className={inputCls}
                  placeholder="ibmi.example.com"
                  value={host}
                  onChange={(e) => setHost(e.target.value)}
                  required
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                  Port
                </label>
                <input
                  type="number"
                  className={inputCls}
                  value={port}
                  onChange={(e) => setPort(Number(e.target.value))}
                  required
                />
              </div>
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                IBM i User
              </label>
              <input
                className={inputCls}
                placeholder="MYUSER"
                value={user}
                onChange={(e) => setUser(e.target.value)}
                required
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                Password
              </label>
              <input
                type="password"
                className={inputCls}
                placeholder={initial ? "(unchanged)" : ""}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required={!initial}
              />
            </div>
            <label className="flex cursor-pointer items-center gap-2.5 rounded-lg px-1 py-1 text-sm text-zinc-300 transition-colors hover:text-zinc-100">
              <input
                type="checkbox"
                checked={isDefault}
                onChange={(e) => setIsDefault(e.target.checked)}
                className="rounded border-zinc-700"
              />
              Set as default connection
            </label>

            <div className="flex justify-end gap-2 pt-2">
              <Dialog.Close className="focus-ring rounded-lg border border-zinc-700/50 px-4 py-2.5 text-sm font-medium text-zinc-300 transition-colors hover:bg-zinc-800">
                Cancel
              </Dialog.Close>
              <button
                type="submit"
                disabled={loading}
                className="focus-ring rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition-all hover:bg-emerald-500 disabled:opacity-50"
              >
                {loading ? "Saving..." : initial ? "Update" : "Create"}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
