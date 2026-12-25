const hidden = () => document.visibilityState === "hidden";

/** Run `task` now, or as soon as the tab is in view. Returns a function that cancels the wait. */
export function whenVisible(task: () => void): () => void {
  if (!hidden()) {
    task();
    return () => undefined;
  }
  const check = () => {
    if (hidden()) return;
    document.removeEventListener("visibilitychange", check);
    task();
  };
  document.addEventListener("visibilitychange", check);
  return () => document.removeEventListener("visibilitychange", check);
}

/**
 * Run `task` now and then every `every` milliseconds, but not in a hidden tab. When the tab comes
 * back it runs at once. `every` can be a function for moments like "just after each quarter hour".
 * Returns the function that stops it.
 */
export function pollVisible(
  task: () => unknown,
  every: number | (() => number),
  { now = true }: { now?: boolean } = {},
): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const run = () => {
    schedule();
    void task();
  };
  const schedule = () => {
    clearTimeout(timer);
    timer = hidden() ? undefined : setTimeout(run, typeof every === "function" ? every() : every);
  };
  const onChange = () => {
    if (hidden()) clearTimeout(timer);
    else run();
  };
  document.addEventListener("visibilitychange", onChange);
  // The first run also happens in a tab opened in the background, so it is filled when shown.
  if (now) run();
  else schedule();
  return () => {
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", onChange);
  };
}
