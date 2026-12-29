// Which attachments play as sound and which as video (#330). Run: npm test (Node strips the types).
import assert from "node:assert/strict";
import { test } from "node:test";
import { isAudioFile, isMediaFile, isVideoFile } from "../src/lib/media.ts";

test("sound goes to the audio player, videos and pictures to the viewer", () => {
  const f = (filename: string, content_type = "application/octet-stream") => ({ filename, content_type });
  for (const file of [f("a.mp3"), f("a.M4A", "video/mp4"), f("a.ogg", "video/ogg"), f("a.opus"), f("a.flac"), f("voice.webm", "audio/webm"), f("old.wma", "audio/x-ms-wma")]) {
    assert.ok(isAudioFile(file) && !isMediaFile(file), file.filename);
  }
  for (const file of [f("v.mp4"), f("v.webm"), f("v.ogv"), f("noext", "video/mp4")]) assert.ok(isVideoFile(file) && !isAudioFile(file), file.filename);
  assert.ok(!isAudioFile(f("x.zip")) && !isMediaFile(f("x.zip")));
});
