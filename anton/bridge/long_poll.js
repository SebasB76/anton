const QUIET_MS = 300;
const LONGEST_BURST_MS = 1000;
const HOLD_MS = 20000;

export function waitForMessages(queue) {
  const waiting = new Set();
  let firstAt = 0;
  let lastAt = 0;
  const push = queue.push;
  queue.push = (...messages) => {
    lastAt = Date.now();
    if (!queue.length) firstAt = lastAt;
    const length = push.apply(queue, messages);
    for (const check of [...waiting]) check();
    return length;
  };
  return (req, res, next) => {
    const end = Date.now() + HOLD_MS;
    let timer;
    const check = () => {
      clearTimeout(timer);
      const due = queue.length ? Math.min(lastAt + QUIET_MS, firstAt + LONGEST_BURST_MS) : end;
      const left = due - Date.now();
      if (left > 0) {
        timer = setTimeout(check, left);
        return;
      }
      waiting.delete(check);
      next();
    };
    waiting.add(check);
    res.on('close', () => {
      clearTimeout(timer);
      waiting.delete(check);
    });
    check();
  };
}
