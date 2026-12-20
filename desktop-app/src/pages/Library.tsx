import { NavLink, useSearchParams } from "react-router-dom";
import ReleaseWall from "./ReleaseWall";
import WaveVault from "./WaveVault";
import Insights from "./Insights";
import Sessions from "./Sessions";

const VIEWS = [
  { id: "releases", label: "Releases" },
  { id: "vault", label: "Wave Vault" },
  { id: "insights", label: "Insights" },
  { id: "sessions", label: "Sessions" },
] as const;

type View = (typeof VIEWS)[number]["id"];

function isView(value: string | null): value is View {
  return VIEWS.some((view) => view.id === value);
}

export default function Library() {
  const [params] = useSearchParams();
  const requested = params.get("view");
  const view: View = isView(requested) ? requested : "releases";

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <nav
        aria-label="Library sections"
        className="flex shrink-0 gap-1 border-b border-surface-3 bg-surface-1 px-4 py-2"
      >
        {VIEWS.map((item) => (
          <NavLink
            key={item.id}
            to={`/library?view=${item.id}`}
            className={`rounded-md px-3 py-2 text-sm transition-colors ${
              view === item.id
                ? "bg-surface-3 text-zinc-100"
                : "text-zinc-500 hover:bg-surface-2 hover:text-zinc-200"
            }`}
          >
            {item.label}
          </NavLink>
        ))}
      </nav>
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {view === "releases" && <ReleaseWall />}
        {view === "vault" && <WaveVault />}
        {view === "insights" && <Insights />}
        {view === "sessions" && <Sessions />}
      </div>
    </div>
  );
}
