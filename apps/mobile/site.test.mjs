import assert from "node:assert/strict";
import test from "node:test";
import { addEvent, bricksOnSite, decodeEvent, encodeEvent } from "./site.ts";
import { createWriteQueue } from "./writeQueue.ts";

const delivery = {
  id: "bce42b34-1436-4e55-ab90-50a8e24393b3",
  kind: "delivery",
  value: 350,
  author: "Asha",
  timestamp: 1764302400000,
};

test("an offline delivery survives QR transfer and contributes once", () => {
  const decoded = decodeEvent(encodeEvent(delivery));
  assert.deepEqual(decoded, delivery);
  const log = addEvent([], decoded);
  assert.equal(bricksOnSite(log), 1000);
  assert.equal(addEvent(log, decoded), log);
});

test("UUID casing cannot make a previously recorded delivery count twice", () => {
  const uppercase = { ...delivery, id: delivery.id.toUpperCase() };
  const decoded = decodeEvent(encodeEvent(uppercase));
  assert.deepEqual(decoded, delivery);

  const previousLog = addEvent([], uppercase);
  assert.equal(addEvent(previousLog, decoded), previousLog);
  assert.equal(bricksOnSite(previousLog), 1000);
});

test("site notes and task updates don't affect the materials count", () => {
  for (const kind of ["note", "task"]) {
    const entry = { ...delivery, kind, value: "Mortar is ready 🧱" };
    assert.deepEqual(decodeEvent(encodeEvent(entry)), entry);
    assert.equal(bricksOnSite(addEvent([], entry)), 650);
  }
});

test("unrelated codes, other sites and invalid quantities are rejected", () => {
  assert.throws(() => decodeEvent("https://example.com"), /Doel update/);
  assert.throws(() => decodeEvent(encodeEvent(delivery).replace("mumbai-one-room", "another-site")), /different site/);
  assert.throws(() => decodeEvent(encodeEvent({ ...delivery, value: -1 })), /invalid details/);
});

test("concurrent updates from two peers and a replay are saved in one order", async () => {
  const enqueue = createWriteQueue();
  let events = [];
  let writes = 0;
  const save = (event) => enqueue(async () => {
    const next = addEvent(events, event);
    if (next === events) return;
    await Promise.resolve();
    writes += 1;
    events = next;
  });
  const note = {
    ...delivery,
    id: "bce42b34-1436-4e55-ab90-50a8e24393b4",
    kind: "note",
    value: "Check the mortar before the next shift.",
  };

  await Promise.all([save(delivery), save(note), save(delivery)]);
  assert.deepEqual(events, [delivery, note]);
  assert.equal(writes, 2);
  assert.equal(bricksOnSite(events), 1000);
});

test("a failed write does not stop other peers' updates", async () => {
  const enqueue = createWriteQueue();
  await assert.rejects(enqueue(async () => { throw new Error("storage failed"); }));
  assert.equal(await enqueue(async () => "saved"), "saved");
});
