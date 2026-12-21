import { useCallback, useEffect, useRef, useState } from 'react';
import { sessionMinutes, type SessionMinutesData } from '@/services/workspace/sessionMinutesService';

interface Snapshot {
  binding: string;
  data?: SessionMinutesData;
  error?: string;
}

export function useSessionMinutes(sessionId: string, actor: string) {
  const binding = JSON.stringify([sessionId, actor]);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [starting, setStarting] = useState(false);
  const active = useRef<{ action: 'read' | 'start'; controller: AbortController; invalidated: boolean }>();

  const refresh = useCallback(async (action: 'read' | 'start' = 'read') => {
    // A click supersedes a poll, never another POST. Check the signal even if a
    // response already arrived when the reader changed identity or closed.
    if (active.current && (action === 'read' || active.current.action === 'start')) return;
    active.current?.controller.abort();
    const controller = new AbortController();
    const request = { action, controller, invalidated: false };
    active.current = request;
    if (action === 'start') setStarting(true);
    try {
      const view = { sessionId, actor };
      let data = await sessionMinutes(view, action, controller.signal);
      if (request.invalidated && !controller.signal.aborted) {
        data = await sessionMinutes(view, 'read', controller.signal);
      }
      if (!controller.signal.aborted) setSnapshot({ binding, data });
    } catch (cause) {
      // Fail closed: a rejected read must also remove previously authorized text.
      if (!controller.signal.aborted) {
        setSnapshot({ binding, error: cause instanceof Error ? cause.message : '无法读取当前视角的纪要' });
      }
    } finally {
      if (!controller.signal.aborted) {
        active.current = undefined;
        setStarting(false);
      }
    }
  }, [sessionId, actor, binding]);

  useEffect(() => {
    setSnapshot(undefined);
    setStarting(false);
    void refresh();
    const timer = window.setInterval(() => void refresh(), 3000);
    return () => {
      window.clearInterval(timer);
      active.current?.controller.abort();
      active.current = undefined;
    };
  }, [refresh]);

  const invalidate = useCallback(() => {
    setSnapshot({ binding, error: '无法核对来源，正在刷新纪要' });
    // A renewal may already have passed its final permission check. Let it
    // finish, but display only a fresh GET issued after the citation failed.
    if (active.current?.action === 'start') {
      active.current.invalidated = true;
      return;
    }
    active.current?.controller.abort();
    active.current = undefined;
    void refresh();
  }, [binding, refresh]);

  const current = snapshot?.binding === binding ? snapshot : undefined;
  return { data: current?.data, error: current?.error, starting, start: () => refresh('start'), invalidate };
}
