import { Navigate, useLocation } from "react-router-dom";

export function BuilderPage() {
  const { search, hash } = useLocation();
  return <Navigate to={{ pathname: "/v2/builder", search, hash }} replace />;
}
