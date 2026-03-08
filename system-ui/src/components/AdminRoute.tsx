import { Navigate, Outlet } from "react-router";
import { useAuthStore } from "@/store/auth";

export function AdminRoute() {
  const isAdmin = useAuthStore((s) => s.isAdmin);
  if (!isAdmin) return <Navigate to="/connections" replace />;
  return <Outlet />;
}
