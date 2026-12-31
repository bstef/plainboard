import type { Agent } from "../api/types";

/** Agents of a project as buttons, the chosen ones pressed. `empty`: said when nobody is chosen. */
export function AgentPicker({ agents, chosen, onToggle, empty, label }: { agents: Agent[]; chosen: number[]; onToggle: (id: number) => void; empty: string; label?: string }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1.5">
      {agents.map((agent) => {
        const on = chosen.includes(agent.id);
        return (
          <button
            key={agent.id}
            type="button"
            aria-pressed={on}
            onClick={() => onToggle(agent.id)}
            className={`rounded-sm px-2 py-0.5 ring-1 ring-inset touch:py-2 ${on ? "bg-sunk font-medium text-fg ring-line-2" : "text-fg-3 ring-line hover:text-fg"}`}
          >
            {agent.name}
          </button>
        );
      })}
      {chosen.length === 0 && <span className="text-fg-3">{empty}</span>}
    </div>
  );
}

export const toggled = (ids: number[], id: number) => (ids.includes(id) ? ids.filter((a) => a !== id) : [...ids, id]);
