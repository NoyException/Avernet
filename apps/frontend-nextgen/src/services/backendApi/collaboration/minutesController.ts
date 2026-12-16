import { backendRequest } from '../httpClient';
import type { BackendApiEnvelope } from '../types';

export interface SessionMinutesData {
  document_id: string;
  blocks: { markdown: string; fixed: boolean }[];
  limited_coverage: boolean;
  revision: number;
  observed_through_seq: number;
  extracted_through_seq: number;
  rendered_through_seq: number;
  fixed_markdown: string;
  editable_markdown: string;
  evidence_count: number;
  status: string;
}

export function sessionMinutes(sessionId: string, viewActor: string, start = false) {
  return backendRequest<BackendApiEnvelope<SessionMinutesData>>(
    `/openapi/v1/collaboration/sessions/${encodeURIComponent(sessionId)}/minutes`,
    { method: start ? 'POST' : 'GET', params: { view_bot_id: viewActor } },
  );
}

export interface MinutesCitation {
  text: string;
  event_id: string;
  seq: number;
  speaker: string;
  speaker_name?: string;
  occurred_at: number;
  context: boolean;
  activity?: { run_id: string; node?: [string, number] | null; event: string } | null;
}

export function minutesSources(sessionId: string, actor: string, documentId: string, revision: number, block: number, signal: AbortSignal) {
  return backendRequest<BackendApiEnvelope<MinutesCitation[]>>(
    `/openapi/v1/collaboration/sessions/${encodeURIComponent(sessionId)}/minutes/sources`,
    { method: 'GET', params: { view_bot_id: actor, document_id: documentId, revision, block }, signal },
  );
}

export function joinBriefPolicy(sessionId: string, enabled?: boolean) {
  return backendRequest<BackendApiEnvelope<{ enabled: boolean }>>(
    `/openapi/v1/collaboration/sessions/${encodeURIComponent(sessionId)}/minutes/join-brief`,
    enabled === undefined ? { method: 'GET' } : { method: 'POST', data: { enabled }, injectUserId: false },
  );
}
