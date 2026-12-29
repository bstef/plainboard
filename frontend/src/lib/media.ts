const VIDEO_EXT = /\.(webm|mp4|m4v|mov|ogv)$/i;
const AUDIO_EXT = /\.(mp3|wav|m4a|m4b|aac|ogg|oga|opus|flac)$/i;

interface FileLike {
  filename: string;
  content_type: string;
}

/** Sound: told by the content type or the file name. The name goes first, browsers call an .ogg or .m4a a video;
 * an .ogg that does have a picture shows it in the audio player. */
export const isAudioFile = (file: FileLike) =>
  AUDIO_EXT.test(file.filename) || file.content_type.startsWith("audio/");
/** Told by the content type, or by the file name where the uploader's browser sent only a generic type. */
export const isVideoFile = (file: FileLike) =>
  !isAudioFile(file) && (file.content_type.startsWith("video/") || VIDEO_EXT.test(file.filename));
export const isImageFile = (file: FileLike) =>
  file.content_type.startsWith("image/");
/** What the viewer shows: pictures and videos. */
export const isMediaFile = (file: FileLike) =>
  isImageFile(file) || isVideoFile(file);
/** A picture attachment at about this width (CSS pixels × screen density): a small preview made by the server,
 * the original where none can be made. The original stays at /api/attachments/<id>. */
export const thumbSrc = (id: number, width: number) =>
  `/api/attachments/${id}?w=${width}`;
/** A picture in Markdown that is an attachment of this PlainBoard: shown as a preview of this width. */
export function previewSrc(src: string, width: number) {
  const id = attachmentId(src);
  return id ? thumbSrc(id, width) : src;
}
/** The attachment of this PlainBoard an address names, if it is one. */
export function attachmentId(src: string): number | null {
  const own = src.startsWith(window.location.origin) ? src.slice(window.location.origin.length) : src;
  const id = /^\/api\/attachments\/(\d+)(\?inline=(?:true|false))?$/.exec(own)?.[1];
  return id ? Number(id) : null;
}
export const isVideoName = (name: string) =>
  VIDEO_EXT.test(name.split(/[?#]/)[0]);
export const isAudioName = (name: string) =>
  AUDIO_EXT.test(name.split(/[?#]/)[0]);
