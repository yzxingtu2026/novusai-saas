export function createVersionMonitor(
  url: string,
  minutes: number,
  open: () => void,
  reload: () => void,
) {
  let active = false;
  let pending = false;
  let shown = false;
  let baseline = '';
  let remindAt = 0;
  let timer: ReturnType<typeof setInterval> | undefined;
  let probe: AbortController | undefined;

  async function check() {
    if (!active || document.hidden || pending || shown || Date.now() < remindAt)
      return;
    pending = true;
    const controller = new AbortController();
    probe = controller;
    const timeout = setTimeout(() => controller.abort(), 10_000);
    try {
      const result = await fetch(url, {
        cache: 'no-store',
        method: 'HEAD',
        redirect: 'manual',
        signal: controller.signal,
      });
      if (!active || document.hidden || !result.ok) return;
      const tag =
        result.headers.get('etag') || result.headers.get('last-modified');
      if (!tag) return;
      if (!baseline) baseline = tag;
      if (tag !== baseline) {
        shown = true;
        open();
      }
    } catch {
      // A failed version probe during deployment is not an update.
    } finally {
      clearTimeout(timeout);
      pending = false;
    }
  }

  function stop() {
    active = false;
    probe?.abort();
    clearInterval(timer);
    document.removeEventListener('visibilitychange', check);
  }

  return {
    confirm() {
      if (!active || !shown) return;
      stop();
      reload();
    },
    defer() {
      shown = false;
      remindAt = Date.now() + 5 * 60_000;
    },
    start() {
      if (active || minutes <= 0) return;
      active = true;
      void check();
      timer = setInterval(check, minutes * 60_000);
      document.addEventListener('visibilitychange', check);
    },
    stop,
  };
}
