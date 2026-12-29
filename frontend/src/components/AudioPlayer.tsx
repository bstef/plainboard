import clsx from "clsx";
import { Download, Loader2, Pause, Play } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { formatBytes, playTime } from "../lib/format";

/** The one that plays: starting another pauses it. */
let playing: HTMLMediaElement | null = null;

/** Plays a sound file in place; nothing is loaded before play is pressed. As a row it names the file and offers the
 * download. `tile`: only the controls, for a cell of a file grid that has the name and the download itself.
 * Made of spans, so that it can stand in a paragraph of Markdown. */
export function AudioPlayer({ src, download, name, size, tile, className }: { src: string; download: string; name: string; size?: number; tile?: boolean; className?: string }) {
  const { t } = useTranslation();
  const media = useRef<HTMLVideoElement & HTMLAudioElement>(null);
  const [state, setState] = useState<"idle" | "loading" | "playing" | "paused" | "failed">("idle");
  const [at, setAt] = useState(0);
  const [length, setLength] = useState(0); // 0: not known (yet)
  const [picture, setPicture] = useState(false);
  // An .ogg can be a video, which only its content tells.
  const Media = /\.ogg$/i.test(name) ? "video" : "audio";

  const toggle = () => {
    const el = media.current;
    if (!el) return;
    if (!el.paused) return el.pause();
    if (el.error) el.load(); // it may have been the connection
    setState("loading");
    el.play().catch(() => {
      // Told by onError, or paused before it began.
      if (!el.error && el.paused) setState("paused");
    });
  };

  const active = state === "loading" || state === "playing";
  const failed = state === "failed";
  const button = (
    <button
      type="button"
      onClick={toggle}
      aria-label={t(active ? "audio.pause" : "audio.play", { name })}
      title={t(active ? "audio.pause" : "audio.play", { name })}
      className="flex size-8 shrink-0 items-center justify-center rounded-full bg-fg text-bg hover:bg-fg-2 touch:size-11"
    >
      {state === "loading" ? <Loader2 className="size-4 animate-spin" /> : active ? <Pause className="size-4 fill-current" /> : <Play className="size-4 fill-current" />}
    </button>
  );
  const seek = (
    <span className="flex min-w-0 items-center gap-2 text-fg-3 tabular-nums">
      <span className="shrink-0">{playTime(at)}</span>
      <input
        type="range"
        min={0}
        max={length || 1}
        step="any"
        value={length ? Math.min(at, length) : 0}
        disabled={!length}
        aria-label={t("audio.position", { name })}
        aria-valuetext={playTime(at)}
        onChange={(e) => {
          const to = Number(e.target.value);
          if (media.current) media.current.currentTime = to;
          setAt(to);
        }}
        className="h-5 w-0 min-w-0 flex-1 cursor-pointer accent-fg disabled:cursor-default disabled:opacity-40 touch:h-8"
      />
      {length > 0 && <span className="shrink-0">{playTime(length)}</span>}
    </span>
  );
  const problem = (
    <span role="status" className="block text-fg-2">
      {t("audio.failed")}{" "}
      <a href={download} className="font-semibold text-fg underline">
        {t("common.download")}
      </a>
    </span>
  );

  return (
    <span data-part="audio" className={clsx("block min-w-0 text-fg", className)}>
      <Media
        ref={media}
        src={src}
        preload="none"
        playsInline
        onPlay={(e) => {
          if (playing !== e.currentTarget) playing?.pause();
          playing = e.currentTarget;
        }}
        onPlaying={() => setState("playing")}
        onWaiting={() => setState("loading")}
        onPause={() => setState((s) => (s === "failed" ? s : "paused"))}
        onError={() => setState("failed")}
        onTimeUpdate={(e) => setAt(e.currentTarget.currentTime)}
        onDurationChange={(e) => setLength(Number.isFinite(e.currentTarget.duration) ? e.currentTarget.duration : 0)}
        onLoadedMetadata={(e) => setPicture(e.currentTarget.videoWidth > 0)}
        className={picture ? "mb-2 block max-h-60 w-full rounded-sm bg-black" : "hidden"}
      />
      {tile ? (
        <span className={clsx("flex min-h-24 flex-col items-center justify-center gap-1 bg-sunk px-2 py-1.5", failed && "text-center")}>
          {button}
          {failed ? problem : <span className="block w-full">{seek}</span>}
        </span>
      ) : (
        <span className="flex items-center gap-2.5">
          {button}
          <span className="block min-w-0 flex-1">
            <span className="flex min-w-0 items-baseline gap-2">
              <span className="min-w-0 truncate" title={name}>
                {name}
              </span>
              {size !== undefined && <span className="shrink-0 text-fg-3 tabular-nums">{formatBytes(size)}</span>}
            </span>
            {failed ? problem : seek}
          </span>
          <a
            href={download}
            aria-label={t("audio.download", { name })}
            title={t("common.download")}
            className="inline-flex size-7 shrink-0 items-center justify-center rounded-sm text-fg-3 hover:bg-sunk hover:text-fg touch:size-11"
          >
            <Download className="size-4" />
          </a>
        </span>
      )}
    </span>
  );
}

/** The player for an attachment of this PlainBoard. */
export function AudioAttachment({ file, ...rest }: { file: { id: number; filename: string; size?: number }; tile?: boolean; className?: string }) {
  return <AudioPlayer src={`/api/attachments/${file.id}`} download={`/api/attachments/${file.id}?inline=false`} name={file.filename} size={file.size} {...rest} />;
}
