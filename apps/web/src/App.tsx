import { Suspense, useEffect, useSyncExternalStore, type ReactNode } from "react";
import { Home } from "./Home";
import { PROJECTS } from "./projects";
import { PacemakerButton, PacemakerNotices } from "./projects/ecg/pacemaker/Pacemaker";

// The start page lists the dashboards (src/projects/index.ts). Each one lives at
// #/<id> and its further tabs at #/<id>/<tab>, so the address works without any setup
// on whatever serves the page.
const subscribe = (onChange: () => void) => {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
};
const currentPath = () => location.hash.replace(/^#\/?/, "").replace(/\/$/, "");

export function App() {
  const [id, tabId] = useSyncExternalStore(subscribe, currentPath).split("/");
  const project = PROJECTS.find((p) => p.id === id && p.page);
  const tab = project?.tabs?.find((t) => t.id === tabId);
  const Page = tab?.page ?? project?.page;
  const title = [tab?.name, project?.name, "PiEEG Home Lab"].filter(Boolean).join(" · ");

  useEffect(() => {
    document.title = title;
  }, [title]);

  return (
    <>
      <header className="top">
        <a className="brand" href="#/">PiEEG Home Lab</a>
        {project && (
          <nav>
            <span className="muted">{project.organ} · {project.name}</span>
            <NavLink href={`#/${project.id}`} current={!tab}>Live</NavLink>
            {project.tabs?.map((t) => (
              <NavLink key={t.id} href={`#/${project.id}/${t.id}`} current={t === tab}>{t.name}</NavLink>
            ))}
            {project.id === "ecg" && <PacemakerButton />}
          </nav>
        )}
      </header>
      <main>
        {project?.id === "ecg" && <PacemakerNotices />}
        {Page ? <Suspense fallback={null}><Page /></Suspense> : <Home />}
      </main>
    </>
  );
}

function NavLink({ href, current, children }: { href: string; current: boolean; children: ReactNode }) {
  return (
    <a className={current ? "current" : undefined} href={href} aria-current={current ? "page" : undefined}>
      {children}
    </a>
  );
}
