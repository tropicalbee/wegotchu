/** The pixel personas (public/assets), one per kind of agent in the backend. */
const FILE: Record<string, string> = {
  coordinator: "coordinator",
  agent: "your-agent",
  match: "coordinator",
  cascade: "coordinator",
  plan: "coordinator",
  william: "your-agent",
  ellie: "your-agent",
  emma: "your-agent",
  sarah: "your-agent",
  advocate: "sophies-advocate",
  sandbox: "tester",
  fairness: "fairness",
};

export function Persona({ who, className }: { who: string; className?: string }) {
  // Any family member gets an agent persona; the named kinds keep their own.
  const file = FILE[who] ?? "your-agent";
  return (
    <span aria-hidden className={`relative inline-block shrink-0 ${className ?? "size-5"}`}>
      <img
        src={`/assets/${file}.svg`}
        alt=""
        width={20}
        height={18}
        className="size-full [image-rendering:pixelated]"
      />
    </span>
  );
}
