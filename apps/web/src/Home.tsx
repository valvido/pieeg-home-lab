import type { CSSProperties } from "react";
import { ArrowRight } from "lucide-react";
import { Waveform } from "./components/Waveform";
import { PROJECTS, type Project } from "./projects";

/** The start page: one card per dashboard. */
export function Home() {
  return (
    <>
      <h1 className="home-title">Choose a dashboard</h1>
      <p className="muted home-lead">Each one shows a different signal from the PiEEG, live.</p>
      <ul className="cards">
        {PROJECTS.map((project) => (
          <li key={project.id}>
            <Card project={project} />
          </li>
        ))}
      </ul>
    </>
  );
}

function Card({ project }: { project: Project }) {
  const Icon = project.icon;
  const style = { "--accent": `var(${project.color})` } as CSSProperties;
  const body = (
    <>
      <span className="card-icon">
        <Icon size={30} strokeWidth={1.75} aria-hidden="true" />
      </span>
      <span className="card-name">
        {project.organ} <span className="muted">· {project.name}</span>
      </span>
      <span className="card-text muted">{project.description}</span>
      <Waveform kind={project.waveform} />
      {project.page ? (
        <span className="card-action">
          Open <ArrowRight size={16} aria-hidden="true" />
        </span>
      ) : (
        <span className="card-soon">Coming soon</span>
      )}
    </>
  );
  return project.page ? (
    <a className="card" style={style} href={`#/${project.id}`}>
      {body}
    </a>
  ) : (
    <div className="card soon" style={style} aria-disabled="true">
      {body}
    </div>
  );
}
