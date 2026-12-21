import { minutesSources, type MinutesCitation, type SessionMinutesData } from '@/services/workspace/sessionMinutesService';
import { CornerUpLeft, FileSearch, PencilLine } from 'lucide-react';
import { useId, useLayoutEffect, useRef, useState } from 'react';
import { cn } from '@/utils/cn';
import { MinutesMarkdown } from './MinutesMarkdown';

const eventLabels = new Map([
  ['output', '节点产出（不等于验收通过）'],
  ['input_request', '待人类确认'],
  ['input_response', '人类回复'],
  ['published', '公开发布'],
]);

interface Props {
  data: SessionMinutesData;
  actor: string;
  sessionId: string;
  names?: ReadonlyMap<string, string>;
  onLocate: (id: string) => void;
  invalidate: () => void;
}

function Citation({ row, names, onLocate }: Pick<Props, 'names' | 'onLocate'> & { row: MinutesCitation }) {
  const activity = row.activity;
  return (
    <li className="space-y-1.5 py-2.5 [overflow-wrap:anywhere]">
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-medium" title={row.speaker}>{names?.get(row.speaker) || row.speaker_name || row.speaker}</span>
        <button type="button" className="inline-flex shrink-0 items-center gap-1 text-primary hover:underline"
          onClick={() => onLocate(row.event_id)}>
          <CornerUpLeft className="size-3" aria-hidden />定位 #{row.seq}
        </button>
      </div>
      <div className="text-muted-foreground">
        {new Date(row.occurred_at).toLocaleString()}{row.context && ' · 相关前文'}
        {activity && <div>
          {eventLabels.get(activity.event) || '协作事件'} · Run {activity.run_id}
          {activity.node && <> / {activity.node[0]}（第 {activity.node[1]} 次）</>}
          {activity.loop_path?.map((frame, i) => (
            <span key={i}> · {frame.loop_id}（{frame.iteration}/{frame.max_iterations}）</span>
          ))}
        </div>}
      </div>
      <p className="whitespace-pre-wrap text-sm leading-relaxed">{row.text}</p>
    </li>
  );
}

export function MinutesBlocks({ data, actor, sessionId, names, onLocate, invalidate }: Props) {
  const [expanded, setExpanded] = useState<{ index: number; rows?: MinutesCitation[] }>();
  const active = useRef<AbortController>();
  const sourceId = useId();
  const { document_id, revision } = data;

  // Block numbers can be reused by a rewritten tail. Clear just the citation
  // before paint; remounting the entire document would reset table scroll/focus.
  useLayoutEffect(() => {
    setExpanded(undefined);
    return () => active.current?.abort();
  }, [sessionId, actor, document_id, revision]);

  const show = async (index: number) => {
    active.current?.abort();
    if (expanded?.index === index) {
      setExpanded(undefined);
      return;
    }
    setExpanded({ index });
    const request = new AbortController();
    active.current = request;
    try {
      const rows = await minutesSources({ sessionId, actor, document_id, revision, block: index }, request.signal);
      if (!request.signal.aborted) setExpanded({ index, rows });
    } catch {
      if (!request.signal.aborted) invalidate();
    }
  };

  return (
    <article aria-label="纪要正文" className="space-y-3">
      {data.blocks.map((block, index) => {
        const open = expanded?.index === index;
        const label = `${open ? '收起' : '查看'}来源 ${index + 1}`;
        return (
          <section key={index} aria-label={block.recovery ? '待核对记录' : block.fixed ? '固定纪要' : '编辑中纪要'}
            className={cn(block.recovery && 'rounded-md border-l-2 border-warning bg-muted/50 px-2.5 py-2')}>
            {!block.fixed && (!index || data.blocks[index - 1].fixed) && (
              <div className="mb-3 flex items-center gap-1.5 text-xs text-muted-foreground">
                <PencilLine className="size-3.5" aria-hidden />以下内容可能随讨论更新
                <span className="ml-1 flex-1 border-t border-dashed border-border" />
              </div>
            )}
            <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-1">
              {block.recovery === 'source' ? (
                <button type="button" className="flex items-center gap-1.5 text-left text-sm text-primary hover:underline"
                  aria-expanded={open} aria-controls={open ? sourceId : undefined} onClick={() => void show(index)}>
                  <FileSearch className="size-4 shrink-0" aria-hidden />
                  未整理的发言 · {open ? '收起原文' : '查看原文'}
                </button>
              ) : <MinutesMarkdown text={block.markdown} />}
              <button type="button" title={label} aria-label={label} aria-expanded={open} aria-controls={open ? sourceId : undefined}
                className="min-h-6 min-w-6 rounded text-xs text-muted-foreground tabular-nums hover:bg-muted hover:text-primary aria-expanded:bg-primary/10 aria-expanded:text-primary"
                onClick={() => void show(index)}>
                [{index + 1}]
              </button>
            </div>
            {open && (
              <div id={sourceId} aria-live="polite" className="mt-2 rounded-lg bg-muted/60 px-3 text-xs">
                {expanded.rows ? (
                  <ol className="max-h-72 divide-y divide-border overflow-y-auto">
                    {expanded.rows.map(row => <Citation key={row.event_id} row={row} names={names} onLocate={onLocate} />)}
                  </ol>
                ) : <p className="py-3">正在读取来源…</p>}
              </div>
            )}
          </section>
        );
      })}
    </article>
  );
}
