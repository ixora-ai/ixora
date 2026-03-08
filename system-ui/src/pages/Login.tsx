import { useState } from "react";
import { useNavigate } from "react-router";
import { apiFetch, ApiError } from "@/api/client";
import { useAuthStore } from "@/store/auth";
import type { MeResponse } from "@/api/types";
import { Server, ArrowRight, Loader2 } from "lucide-react";

export function Login() {
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();
  const setAuth = useAuthStore((s) => s.setAuth);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);

    try {
      useAuthStore.setState({ apiKey: key.trim() });
      const me = await apiFetch<MeResponse>("/auth/me");
      setAuth(key.trim(), me);
      navigate(me.scopes.includes("admin") ? "/admin" : "/connections", {
        replace: true,
      });
    } catch (err) {
      useAuthStore.setState({ apiKey: null });
      if (err instanceof ApiError && err.status === 401) {
        setError("Invalid API key");
      } else {
        setError("Failed to connect. Is the API server running?");
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden p-4">
      {/* Background gradient mesh */}
      <div className="pointer-events-none absolute inset-0 bg-zinc-950" />
      <div className="pointer-events-none absolute -left-1/4 -top-1/4 h-[600px] w-[600px] rounded-full bg-emerald-950/30 blur-[120px]" />
      <div className="pointer-events-none absolute -bottom-1/4 -right-1/4 h-[500px] w-[500px] rounded-full bg-emerald-950/20 blur-[100px]" />

      {/* Grid pattern overlay */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.03]"
        style={{
          backgroundImage:
            "linear-gradient(rgba(255,255,255,0.1) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.1) 1px, transparent 1px)",
          backgroundSize: "48px 48px",
        }}
      />

      <div className="animate-fade-in relative w-full max-w-sm">
        {/* Card */}
        <div className="rounded-2xl border border-zinc-800/80 bg-zinc-900/80 p-8 shadow-2xl shadow-black/50 backdrop-blur-sm">
          <div className="mb-8 flex flex-col items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-emerald-500/10 ring-1 ring-emerald-500/20">
              <Server className="h-6 w-6 text-emerald-400" />
            </div>
            <div className="text-center">
              <h1 className="text-xl font-bold tracking-tight">
                Ixora Systems
              </h1>
              <p className="mt-1 text-sm text-zinc-500">
                Sign in with your API key
              </p>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <input
                type="password"
                placeholder="ixr_..."
                value={key}
                onChange={(e) => setKey(e.target.value)}
                className="focus-ring w-full rounded-lg border border-zinc-700/50 bg-zinc-800/50 px-4 py-3 font-mono text-sm text-zinc-100 placeholder-zinc-600 transition-colors focus:border-emerald-500/50 focus:bg-zinc-800"
                autoFocus
              />
            </div>

            {error && (
              <div className="rounded-lg border border-red-900/50 bg-red-950/30 px-3 py-2">
                <p className="text-sm text-red-400">{error}</p>
              </div>
            )}

            <button
              type="submit"
              disabled={!key.trim() || loading}
              className="focus-ring flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-600 px-4 py-3 text-sm font-semibold text-white transition-all hover:bg-emerald-500 hover:shadow-lg hover:shadow-emerald-900/30 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {loading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Authenticating...
                </>
              ) : (
                <>
                  Sign In
                  <ArrowRight className="h-4 w-4" />
                </>
              )}
            </button>
          </form>
        </div>

        {/* Footer hint */}
        <p className="mt-6 text-center text-xs text-zinc-600">
          IBM i System Management
        </p>
      </div>
    </div>
  );
}
