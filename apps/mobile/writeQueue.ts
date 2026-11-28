/** Serialize writes, including updates arriving simultaneously from different peers. */
export function createWriteQueue() {
  let tail = Promise.resolve();
  return function enqueue<T>(write: () => Promise<T>) {
    const pending = tail.then(write);
    tail = pending.then(() => undefined, () => undefined);
    return pending;
  };
}
