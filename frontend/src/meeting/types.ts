/** Meeting recorder types (separate from the Activity form). Mirrors backend/app/meetings. */
export type MeetingStatus = "recording" | "transcribing" | "summarizing" | "done" | "failed" | "interrupted";

export interface Segment {
  idx: number;
  start_s: number;
  end_s: number;
  text: string;
}

/** A summary statement and the transcript lines (segment idx) that support it. */
export interface Statement {
  text: string;
  lines: number[];
}

export type TaskStatus = "Agreed" | "Requested" | "Open" | string;

export interface ActionItem {
  task: string;
  owner: string | null;
  deadline: string | null;
  status: TaskStatus;
  lines: number[];
}

export interface Topic {
  title: string;
  points: Statement[];
}

export interface SummaryCheck {
  kept: number;
  removed: { section: string; text: string; reason: string }[];
  changed: { section: string; text: string; change: string }[];
}

export interface MeetingSummary {
  version: number;
  title: string;
  overview: string;
  outcome: string | null;
  topics: Topic[];
  decisions: Statement[];
  proposals: Statement[];
  action_items: ActionItem[];
  questions: Statement[];
  notes: Statement[];
  check: SummaryCheck;
  model: string;
  parts: number;
  seconds: number;
  edited: boolean;
  warnings: string[];
}

export interface MeetingListItem {
  id: string;
  title: string;
  created_at: string;
  ended_at: string | null;
  recorded_s: number;
  status: MeetingStatus;
  end_reason: string | null;
  error: string | null;
  has_audio: boolean;
  has_summary: boolean;
  segment_count: number;
  warnings: string[];
}

export interface Meeting extends Omit<MeetingListItem, "has_summary" | "segment_count"> {
  summary: MeetingSummary | null;
  segments: Segment[];
  pending: number;
  live: boolean;
}
