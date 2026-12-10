import type { ReactNode } from "react";
import { Check } from "lucide-react";
import type { Project } from "../api";
import { formatTokens } from "../lib/money";
import { cx } from "./ui";

/** Where a project stands with GitHub: connected, or the reason it isn't. */
function RepoStatus({
  project,
  connecting,
}: {
  project: Project;
  connecting: boolean;
}) {
  if (project.connected)
    return <Check className="size-4 shrink-0 text-ok" aria-label="Connected" />;
  const label = !project.remote
    ? "No repo"
    : !project.onGitHub
      ? "Not on GitHub"
      : connecting
        ? null
        : "Not connected";
  return (
    label && <span className="shrink-0 text-[13px] text-dim">{label}</span>
  );
}

/** One row per project, with its repo's status at the end, or `action` in its place. */
export function ProjectList({
  projects,
  connecting,
  action,
}: {
  projects: Project[];
  /**
   * Set while repos are being chosen, when the projects that aren't in the estimate are
   * dimmed. True before GitHub is connected: every project that could be is available.
   */
  connecting?: boolean;
  action?: (project: Project) => ReactNode;
}) {
  return (
    <ul className="divide-y divide-line rounded-xl border border-line bg-panel">
      {projects.map((project) => {
        const counted =
          connecting === undefined ||
          (connecting ? project.onGitHub : project.connected);
        return (
          <li
            key={project.id}
            className="flex items-center gap-3.5 px-4 py-3.5"
          >
            <div className={cx("min-w-0 flex-1", !counted && "opacity-55")}>
              <div className="truncate font-mono text-[13.5px] text-paper">
                {project.name}
              </div>
              <div className="mt-0.5 text-[13px] text-mute">
                {project.sessionCount}{" "}
                {project.sessionCount === 1 ? "session" : "sessions"}
                {project.tokenCount > 0 &&
                  ` · ${formatTokens(project.tokenCount)} tokens`}
              </div>
            </div>
            {action ? (
              action(project)
            ) : (
              <RepoStatus project={project} connecting={!!connecting} />
            )}
          </li>
        );
      })}
    </ul>
  );
}
