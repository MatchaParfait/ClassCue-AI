import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getStudyProgress, saveStudyProgress, studyNavigationKey, studyProgressKey, type StudyProgress } from "../api/studyBookmarks";

type Observation = Readonly<{ seconds: number; duration: number; observedAt: number }>;
type Scope = Readonly<{ libraryId: string | undefined; videoId: number; active: boolean }>;
type SaveAttempt = Readonly<{ scope: Scope; observation: Observation }>;

export function useStudyProgress(libraryId: string | undefined, videoId: number, enabled: boolean) {
  const queryClient = useQueryClient();
  const active = enabled && Boolean(libraryId);
  const scope = useMemo(() => ({ libraryId, videoId, active }), [libraryId, videoId, active]);
  const key = studyProgressKey(libraryId, videoId);
  const progress = useQuery({
    queryKey: key,
    queryFn: () => getStudyProgress(libraryId!, videoId),
    enabled: active,
    staleTime: 0,
  });
  const [failedAttempt, setFailedAttempt] = useState<SaveAttempt | null>(null);
  const pending = useRef<SaveAttempt | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  const send = useCallback((observation: Observation, keepalive = false) => {
    if (!scope.active || !scope.libraryId) return;
    const { libraryId, videoId } = scope;
    const attempt = { scope, observation };
    pending.current = attempt;
    void saveStudyProgress(libraryId, videoId, observation.seconds, observation.duration, observation.observedAt, keepalive).then(result => {
      if (pending.current !== attempt) return;
      pending.current = null;
      if (alive.current) setFailedAttempt(null);
      queryClient.setQueryData<StudyProgress | null>(studyProgressKey(libraryId, videoId), current =>
        current && current.observed_at > result.observed_at ? current : result);
      void queryClient.invalidateQueries({ queryKey: studyNavigationKey(libraryId) });
    }).catch(() => {
      if (alive.current && pending.current === attempt) setFailedAttempt(attempt);
    });
  }, [queryClient, scope]);

  const save = useCallback((seconds: number, duration: number, keepalive = false) => {
    if (!Number.isFinite(seconds) || seconds < 0) return;
    send({ seconds, duration: Number.isFinite(duration) ? Math.max(0, duration) : 0, observedAt: Date.now() }, keepalive);
  }, [send]);
  const writeFailed = failedAttempt?.scope === scope;
  const retry = () => {
    if (!active) return;
    if (writeFailed && pending.current === failedAttempt) {
      // A resend is the same observation. The server may already have a newer one.
      send(failedAttempt.observation);
    } else if (progress.isError) void progress.refetch();
  };
  return {
    ready: !active || !progress.isPending,
    position: active ? progress.data?.position_ms : undefined,
    observedAt: active ? progress.data?.observed_at : undefined,
    error: active && (writeFailed || progress.isError),
    save, retry,
  };
}
