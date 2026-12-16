import { useCallback, useEffect, useRef, useState } from 'react';
import { sessionMinutes, type SessionMinutesData } from '@/services/workspace/sessionMinutesService';

/** Per-mounted-view state: never reuse another Session or identity's Markdown. */
export function useSessionMinutes(sessionId: string, actor: string) {
  const binding = JSON.stringify([sessionId, actor]);
  const [value, setValue] = useState<{ binding: string; data: SessionMinutesData }>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const epoch = useRef(0);
  const busy = useRef(false);
  const refresh = useCallback(async (start = false) => {
    if (busy.current) return;
    const generation = epoch.current;
    busy.current = true;
    if (start) setLoading(true);
    try {
      const response = await sessionMinutes(sessionId, actor, start);
      if (generation !== epoch.current) return;
      if (!response.data) throw new Error('纪要响应为空');
      setValue({ binding, data: response.data });
      setError('');
    } catch (cause) {
      if (generation !== epoch.current) return;
      // Fail closed: never leave old private Markdown visible after a read fails.
      setValue(undefined);
      setError(cause instanceof Error ? cause.message : '无法读取当前视角的纪要');
    } finally {
      if (generation === epoch.current) {
        busy.current = false;
        setLoading(false);
      }
    }
  }, [sessionId, actor, binding]);
  useEffect(() => {
    epoch.current += 1;
    busy.current = false;
    setValue(undefined);
    setError('');
    void refresh();
    const timer = window.setInterval(() => void refresh(), 3000);
    return () => { epoch.current += 1; window.clearInterval(timer); };
  }, [refresh]);
  return { data: value?.binding === binding ? value.data : undefined, error, loading,
    invalidate: () => {
      epoch.current += 1;
      busy.current = false;
      setValue(undefined);
      setLoading(false);
      setError('纪要视角或版本已变化，正在刷新');
      void refresh();
    },
    start: () => refresh(true) };
}
