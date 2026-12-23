import { useQuery } from "@tanstack/react-query";
import { getStorageDirectories } from "../api/client";

export function localImportNotice(move: boolean | undefined) {
  if (move === true) return "当前使用「移动到视频库」：新视频校验入库后会删除原文件。要保留原文件，请在「设置 → 存储与导入」改选「复制到视频库」。";
  if (move === false) return "当前使用「复制到视频库」：导入后保留原文件。";
  return "尚未确认本机导入方式。移动模式会在校验入库后删除原文件；要保留原文件，请先到「设置 → 存储与导入」确认已选「复制到视频库」。";
}

export function useLocalImportMode(active: boolean) {
  const storage = useQuery({
    queryKey: ["settings", "directories"], queryFn: getStorageDirectories, enabled: active,
  });
  return storage.isSuccess ? storage.data.delete_source_after_import : undefined;
}

export function LocalImportNotice({ active = true }: { active?: boolean }) {
  const move = useLocalImportMode(active);
  return <span>{localImportNotice(move)}</span>;
}
