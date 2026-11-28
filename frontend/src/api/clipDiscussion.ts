import { request } from "./client";

interface ClipRangeRequest { video_id: number; start_ms: number; end_ms: number }
export interface ClipPreview extends ClipRangeRequest {
  video_title: string;
  fingerprint: string;
  subtitles: { id: number; start_ms: number; end_ms: number; text: string }[];
  images: {
    slide_id: number;
    image_url: string;
    time_instances: { visible_from_ms: number; visible_until_ms: number; representative_ms: number }[];
  }[];
}

export const previewClip = (range: ClipRangeRequest) =>
  request<ClipPreview>("/api/clip-discussion/preview", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(range),
  });
export const shareClip = (value: ClipRangeRequest & {
  fingerprint: string; slide_ids: number[];
}) => request<{ clip_id: string; instruction: string }>("/api/clip-discussion/share", {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
});
