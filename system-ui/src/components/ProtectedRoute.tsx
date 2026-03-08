import { Navigate, Outlet } from "react-router";
import { useAuthStore } from "@/store/auth";

export function ProtectedRoute() {
  const apiKey = useAuthStore((s) => s.apiKey);
  if (!apiKey) return <Navigate to="/login" replace />;
  return <Outlet />;
}
