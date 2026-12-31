/** Saves the newest value once nothing has changed for `ms`. `now`: at once, if one waits: nobody will be there later. */
export function later<T>(save: (value: T) => void, ms: number) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let newest: T;
  const now = () => {
    if (timer === undefined) return;
    clearTimeout(timer);
    timer = undefined;
    save(newest);
  };
  return {
    now,
    set(value: T) {
      clearTimeout(timer);
      newest = value;
      timer = setTimeout(now, ms);
    },
  };
}
