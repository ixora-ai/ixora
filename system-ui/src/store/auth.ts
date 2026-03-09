import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { MeResponse } from "@/api/types";

interface AuthState {
  apiKey: string | null;
  keyMeta: MeResponse | null;
  isAdmin: boolean;
  setAuth: (apiKey: string, meta: MeResponse) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      apiKey: null,
      keyMeta: null,
      isAdmin: false,
      setAuth: (apiKey, meta) =>
        set({
          apiKey,
          keyMeta: meta,
          isAdmin: meta.scopes.includes("admin"),
        }),
      logout: () => set({ apiKey: null, keyMeta: null, isAdmin: false }),
    }),
    {
      name: "ixora-auth",
      partialize: (state) => ({
        apiKey: state.apiKey,
        keyMeta: state.keyMeta,
        isAdmin: state.isAdmin,
      }),
    },
  ),
);
