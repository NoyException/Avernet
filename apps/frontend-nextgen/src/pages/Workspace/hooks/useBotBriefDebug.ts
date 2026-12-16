import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listSessionMessages, prepareBotBriefAfter, readBotBrief,
  type BotBriefData, type SessionMessageData,
} from '@/services/workspace/botBriefDebugService';

/** A fixed-cutoff pull, not a membership mutation. Clears private data on errors/switches. */
export function useBotBriefDebug(sessionId: string, botId: string) {
  const binding = `${sessionId}:${botId}`;
  const [history, setHistory] = useState<{ binding: string; messages: SessionMessageData[] }>();
  const [result, setResult] = useState<{ binding: string; messageId: string; data: BotBriefData }>();
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const epoch = useRef(0);
  const controller = useRef<AbortController>();
  const listEpoch = useRef(0);
  const stop = useCallback(() => {
    epoch.current += 1;
    controller.current?.abort();
    setGenerating(false);
  }, []);
  const load = useCallback(async (before?: string) => {
    const ticket = ++listEpoch.current;
    setLoading(true);
    stop(); setResult(undefined); setError('');
    try {
      const response = await listSessionMessages(sessionId, { view_bot_id: botId, limit: 100, before });
      if (ticket !== listEpoch.current) return;
      if (!response.data) throw new Error('消息响应为空');
      setHistory({ binding, messages: response.data });
      setSelected('');
    } catch (cause) {
      if (ticket !== listEpoch.current) return;
      setHistory(undefined);
      setError(cause instanceof Error ? cause.message : '无法读取该Bot的历史');
    } finally {
      if (ticket === listEpoch.current) setLoading(false);
    }
  }, [sessionId, botId, binding, stop]);
  useEffect(() => {
    setHistory(undefined); setResult(undefined); setSelected(''); setError('');
    if (botId) void load();
    return () => { listEpoch.current += 1; stop(); };
  }, [load, botId, stop]);
  const select = useCallback((messageId: string) => {
    stop(); setResult(undefined); setError(''); setSelected(messageId);
  }, [stop]);
  const generate = useCallback(async () => {
    if (!selected || !botId) return;
    stop();
    const ticket = epoch.current;
    const abort = new AbortController(); controller.current = abort;
    setGenerating(true); setResult(undefined); setError('');
    try {
      let response = await prepareBotBriefAfter(sessionId, botId, selected, abort.signal);
      if (ticket !== epoch.current) return;
      if (!response.data) throw new Error('摘要响应为空');
      const cutoff = response.data.cutoff_seq;
      for (let attempt = 0; attempt <= 120; attempt += 1) {
        if (ticket !== epoch.current) return;
        const data = response.data;
        if (!data || data.bot_id !== botId || data.cutoff_seq !== cutoff) throw new Error('摘要绑定不匹配');
        if (data.status === 'blocked') {
          setResult({ binding, messageId: selected, data });
          setError('已达到生成容量上限。容量恢复后可重试该时点。');
          return;
        }
        if (data.status.startsWith('failed')) throw new Error('摘要生成失败，本截点任务已暂停');
        if (!['pending', 'retrying', 'ready'].includes(data.status)) throw new Error('摘要任务尚未正确启动');
        setResult({ binding, messageId: selected, data });
        if (data.status === 'ready') return;
        if (attempt === 120) throw new Error('摘要仍在生成，已停止自动轮询；可稍后重新查看');
        await new Promise<void>((resolve) => {
          let timer: number;
          const done = () => { window.clearTimeout(timer); abort.signal.removeEventListener('abort', done); resolve(); };
          timer = window.setTimeout(done, 3000);
          abort.signal.addEventListener('abort', done, { once: true });
          if (abort.signal.aborted) done();
        });
        if (ticket !== epoch.current) return;
        response = await readBotBrief(sessionId, botId, cutoff, abort.signal);
      }
    } catch (cause) {
      if (ticket !== epoch.current) return;
      setResult(undefined);
      setError(cause instanceof Error ? cause.message : '无法生成历史摘要');
    } finally {
      if (ticket === epoch.current) setGenerating(false);
    }
  }, [sessionId, botId, selected, binding, stop]);
  return {
    messages: history?.binding === binding ? history.messages : [],
    data: result?.binding === binding && result.messageId === selected ? result.data : undefined,
    selected, select, error, loading, generating, generate, refresh: load,
  };
}
