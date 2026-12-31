// Uploading a file: it always ends, with a reason (#333). Run: npm test (Node strips the types).
import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import { ANSWER_MS, answerDetail, splitBySize, STALL_MS, transfer, TransferError } from "../src/lib/transfer.ts";

class FakeXhr {
  static last: FakeXhr;
  upload: { onprogress?: (e: { loaded: number }) => void; onload?: () => void } = {};
  onload?: () => void;
  onerror?: () => void;
  status = 0;
  responseText = "";
  aborted = false;
  constructor() {
    FakeXhr.last = this;
  }
  open() {}
  send() {}
  abort() {
    this.aborted = true;
  }
  answer(status: number, text: string) {
    this.status = status;
    this.responseText = text;
    this.onload?.();
  }
}

beforeEach(() => {
  (globalThis as { XMLHttpRequest?: unknown }).XMLHttpRequest = FakeXhr;
  mock.timers.enable({ apis: ["setTimeout"] });
});
afterEach(() => mock.timers.reset());

const failure = (p: Promise<unknown>) => p.then(() => assert.fail("must fail"), (err: TransferError) => err);

test("a slow upload that still moves goes on for as long as it takes, and tells its progress", async () => {
  const seen: number[] = [];
  const done = transfer("/x", new FormData(), { onProgress: (n) => seen.push(n) });
  for (let i = 1; i <= 20; i++) {
    mock.timers.tick(STALL_MS - 1);
    FakeXhr.last.upload.onprogress?.({ loaded: i });
  }
  FakeXhr.last.upload.onload?.();
  mock.timers.tick(ANSWER_MS - 1);
  FakeXhr.last.answer(201, '[{"id":7}]');
  assert.deepEqual(await done, [{ id: 7 }]);
  assert.equal(seen.length, 20);
});

test("one that stands still ends, also when events come without a new byte", async () => {
  const err = failure(transfer("/x", new FormData()));
  FakeXhr.last.upload.onprogress?.({ loaded: 5 });
  mock.timers.tick(STALL_MS / 2);
  FakeXhr.last.upload.onprogress?.({ loaded: 5 });
  mock.timers.tick(STALL_MS / 2);
  assert.equal((await err).problem, "stalled");
  assert.ok(FakeXhr.last.aborted);
});

test("sent but never answered, cut off, and cancelled each have their own reason", async () => {
  const unanswered = failure(transfer("/x", new FormData()));
  FakeXhr.last.upload.onload?.();
  mock.timers.tick(ANSWER_MS);
  assert.equal((await unanswered).problem, "unanswered");
  const broken = failure(transfer("/x", new FormData()));
  FakeXhr.last.onerror?.();
  assert.equal((await broken).problem, "broken");
  const control = new AbortController();
  const cancelled = failure(transfer("/x", new FormData(), { signal: control.signal }));
  control.abort();
  assert.equal((await cancelled).problem, "cancelled");
  assert.ok(FakeXhr.last.aborted);
});

test("a refusal carries PlainBoard's words, or only the status when a proxy answered", async () => {
  const own = failure(transfer("/x", new FormData()));
  FakeXhr.last.answer(413, '{"detail":"File too large (max 50 MB)"}');
  assert.equal((await own).detail, "File too large (max 50 MB)");
  const proxy = failure(transfer("/x", new FormData()));
  FakeXhr.last.answer(413, "<html>413</html>");
  const err = await proxy;
  assert.deepEqual([err.problem, err.status, err.detail], ["refused", 413, ""]);
  assert.equal(answerDetail("{}"), "");
  assert.equal(answerDetail('{"detail":[{"msg":"x"}]}'), '[{"msg":"x"}]');
});

test("files over the limit are told apart; exactly the limit fits; an unknown limit refuses none", () => {
  const files = [{ size: 50 * 1024 * 1024 }, { size: 50 * 1024 * 1024 + 1 }];
  assert.deepEqual(splitBySize(files, 50), { fitting: [files[0]], tooLarge: [files[1]] });
  assert.equal(splitBySize(files, null).tooLarge.length, 0);
});
