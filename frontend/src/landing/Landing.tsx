import { useEffect, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Compare } from "./Compare";
import { Closing, Divider, Faq, Privacy, RunIt } from "./Sections";
import { HowItWorks } from "./HowItWorks";
import { LiveRun } from "./LiveRun";
import { Wordmark } from "./Logo";
import { LAST_BEAT, WHY, beatMs } from "./run";
import { useRunPlayer } from "./useRunPlayer";

function GitHubMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden className={className}>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

const GITHUB_URL = "https://github.com/tropicalbee/wegotchu";

/** True while the element is on screen; starts true so the nav stays empty on first paint. */
function useOnScreen<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [onScreen, setOnScreen] = useState(true);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setOnScreen(entry.isIntersecting), {
      rootMargin: "-64px 0px 0px 0px",
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return { ref, onScreen };
}

export function Landing() {
  const { beat, paused, toggle, stageRef } = useRunPlayer(LAST_BEAT, beatMs);
  const [why, setWhy] = useState<keyof typeof WHY | null>(null);
  const heroActions = useOnScreen<HTMLDivElement>();
  const navOn = !heroActions.onScreen;

  return (
    <div className="min-h-svh">
      <header
        data-on={navOn}
        className="header-solid sticky top-0 z-40 border-b border-transparent"
      >
        <div className="mx-auto flex h-16 max-w-[80rem] items-center justify-between gap-4 px-5 sm:px-8">
          <a href="/" aria-label="wegotchu home" className="rounded-md text-ink">
            <Wordmark />
          </a>
          <div className="flex items-center gap-1">
            <nav aria-label="Sections" className="hidden items-center md:flex">
              {[
                ["How it works", "#how"],
                ["Under the hood", "#hood"],
                ["Privacy", "#privacy"],
                ["Run it", "#run-it"],
              ].map(([label, href]) => (
                <a
                  key={href}
                  href={href}
                  className="inline-flex h-9 items-center rounded-full px-3.5 text-[0.9375rem] text-ink-2 transition-colors hover:text-ink"
                >
                  {label}
                </a>
              ))}
            </nav>
            <a
              href={GITHUB_URL}
              aria-label="wegotchu on GitHub"
              className="ml-1 inline-flex size-9 items-center justify-center rounded-full text-ink-2 transition-colors hover:text-ink"
            >
              <GitHubMark className="size-5" />
            </a>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[80rem] px-5 sm:px-8">
        <section className="pt-16 pb-12 sm:pt-24 sm:pb-14">
          <h1 className="max-w-[16ch] text-[clamp(2.75rem,5.4vw,4.5rem)] leading-[1.02] font-semibold tracking-[-0.04em] text-ink">
            Plans break. We got you.
          </h1>
          <p className="mt-5 max-w-[34ch] text-[clamp(1.125rem,1.5vw,1.3125rem)] leading-snug text-ink-2">
            One late meeting shouldn't become someone else's bad day.
          </p>
          <div ref={heroActions.ref} className="mt-9 grid gap-3 sm:flex sm:flex-wrap sm:items-center">
            <Button asChild className="h-12 rounded-full px-6 text-base">
              <a href="/app">Open the household</a>
            </Button>
            <Button asChild variant="secondary" className="h-12 rounded-full border border-line-strong px-6 text-base">
              <a href={GITHUB_URL}>View on GitHub</a>
            </Button>
          </div>
        </section>

        <section ref={stageRef} aria-labelledby="run-title" className="relative pb-24">
          <h2 id="run-title" className="sr-only">
            A replay of one wegotchu run
          </h2>
          <p className="sr-only">
            Sarah's weekly sync now ends at 18:30, so nobody can collect Sophie at 17:30. William could go, but Ellie
            can't drive to her 17:00 clinic. Emma is free but covered 3 of the last 4 disruptions. Ellie's clinic
            offered 16:30, so William drives Ellie at 16:15, leaves the clinic at 17:15 and collects Sophie at 17:30.
            All four checks pass and the plan waits for William's and Ellie's approval.
          </p>

          <div className="mb-3 flex flex-wrap items-center gap-2 sm:justify-end">
            {(Object.keys(WHY) as (keyof typeof WHY)[]).map((who) => (
              <Button
                key={who}
                type="button"
                variant="ghost"
                aria-pressed={why === who}
                onClick={() => setWhy(why === who ? null : who)}
                className={cn(
                  "h-9 rounded-full border border-line px-3.5 text-[0.8125rem] text-ink-2 hover:text-ink",
                  why === who && "border-line-strong bg-raised text-ink",
                )}
              >
                Why not {who === "william" ? "William" : "Emma"}?
              </Button>
            ))}
            <Button
              type="button"
              variant="ghost"
              onClick={toggle}
              aria-pressed={paused}
              className="h-9 rounded-full border border-line px-3.5 text-[0.8125rem] text-ink-2 hover:text-ink"
            >
              {paused ? <Play aria-hidden /> : <Pause aria-hidden />}
              {paused ? "Play run" : "Pause run"}
            </Button>
          </div>
          <p aria-live="polite" className={cn("mb-3 text-base text-ink sm:text-right", !why && "sr-only")}>
            {why ? WHY[why] : ""}
          </p>

          <div className="window-glow pointer-events-none absolute inset-x-0 -top-24 h-64" aria-hidden />
          <div aria-hidden="true">
            <LiveRun beat={beat} />
          </div>
        </section>

        <Divider />
        <HowItWorks />
        <Divider />
        <Compare />
        <Divider />
        <Privacy />
        <Divider />
        <RunIt />
        <Divider />
        <Faq />
        <Divider />
        <Closing />
      </main>
    </div>
  );
}
