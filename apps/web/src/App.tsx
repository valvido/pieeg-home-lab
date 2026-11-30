import { useEffect, useSyncExternalStore } from "react";
import { Home } from "./Home";
import { PROJECTS } from "./projects";

// The start page lists the dashboards (src/projects/index.ts). Each one lives at
// #/<id>, so the address works without any setup on whatever serves the page.
// Whatever follows (#/ecg/holter) is handed to the dashboard as `path`.
const subscribe = (onChange: () => void) => {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
};
const currentRoute = () => location.hash.replace(/^#\/?/, "");

export function App() {
  const [id, ...path] = useSyncExternalStore(subscribe, currentRoute).split("/").map(decodeURIComponent);
  const project = PROJECTS.find((p) => p.id === id && p.page);
  const Page = project?.page;

  useEffect(() => {
    document.title = project ? `${project.name} · PiEEG Home Lab` : "PiEEG Home Lab";
  }, [project]);

  return (
    <>
      <header className="top">
        <a className="brand" href="#/">PiEEG Home Lab</a>
        {project && (
          <nav>
            <a className="current" href={`#/${project.id}`} aria-current="page">{project.name}</a>
          </nav>
        )}
      </header>
      <main>{Page ? <Page path={path.filter(Boolean)} /> : <Home />}</main>
    </>
  );
}
