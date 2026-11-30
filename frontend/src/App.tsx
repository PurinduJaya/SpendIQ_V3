import { useEffect, useState } from "react";

type Nav = { key: string; label: string; available_from_phase: number };
type Me = { email: string; name: string; role: string };
const DEV_USER = "dev-admin@local"; // placeholder auth; replaced by Entra ID/SSO
const api = <T,>(p: string) => fetch(p, { headers: { "X-Dev-User": DEV_USER } }).then(r => { if (!r.ok) throw new Error(String(r.status)); return r.json() as Promise<T>; });

export default function App() {
  const [nav, setNav] = useState<Nav[]>([]);
  const [me, setMe] = useState<Me | null>(null);
  const [active, setActive] = useState("executive");
  const [err, setErr] = useState("");
  useEffect(() => { Promise.all([api<Nav[]>("/api/navigation"), api<Me>("/api/me")]).then(([n, m]) => { setNav(n); setMe(m); }).catch(e => setErr(e.message)); }, []);
  const cur = nav.find(n => n.key === active);
  return (
    <div style={{ display: "flex", minHeight: "100vh", fontFamily: "system-ui, sans-serif" }}>
      <aside style={{ width: 280, background: "#1f2937", color: "#e5e7eb", padding: 16 }}>
        <h3 style={{ margin: "0 0 16px" }}>Procurement Spend Intelligence</h3>
        {nav.map(n => (
          <div key={n.key} onClick={() => setActive(n.key)}
            style={{ padding: "8px 10px", cursor: "pointer", borderRadius: 6, background: n.key === active ? "#374151" : "transparent" }}>
            {n.label}
          </div>))}
      </aside>
      <main style={{ flex: 1, padding: 24 }}>
        <div style={{ float: "right", color: "#6b7280" }}>{me ? `${me.name} · ${me.role}` : ""}</div>
        {err && <p style={{ color: "#b91c1c" }}>Backend unavailable ({err}). Start the API on :8000.</p>}
        {cur && (<><h2>{cur.label}</h2>
          <p>Not yet implemented — planned for Phase {cur.available_from_phase}. No data is shown until real or clearly labelled demonstration data is loaded.</p></>)}
      </main>
    </div>
  );
}
