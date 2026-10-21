import { backendRequest } from '../httpClient';
import type { BackendApiEnvelope } from '../types';

export interface SessionMinutesData {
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
