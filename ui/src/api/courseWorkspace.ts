import { call } from "./backend";

export interface CourseWorkspace {
  roadmap_id: string;
  course_info: {
    id: string;
    title: string;
    code: string;
    description?: string;
    credits?: number | null;
    term_start?: string;
    term_end?: string;
  };
  outcomes: { code: string; text: string }[];
  textbooks: { id: string; title: string; authors?: string }[];
  assessments: {
    id: string;
    title: string;
    resolved_week: number | null;
    weight?: number;
  }[];
  stages: {
    node_id: string;
    title: string;
    week: number | null;
    status: string;
    gate_locked: boolean;
    origin: string;
    hidden?: boolean;
    known?: string | null;
  }[];
}

export interface Proposal {
  proposal_id: string;
  summary: string;
  changes: {
    node_id: string;
    action: string;
    reason: string;
    to_value: unknown;
  }[];
}

const base = (id: string) => `/courses/${encodeURIComponent(id)}`;
export const fetchCourseWorkspace = (id: string) =>
  call<CourseWorkspace>(base(id) + "/workspace");
export const proposeChanges = (
  id: string,
  weekly_hours: number,
  target_goal: string,
  current_level: string,
) =>
  call<Proposal>(base(id) + "/roadmap:propose", {
    method: "POST",
    body: JSON.stringify({ weekly_hours, target_goal, current_level }),
  });
export const acceptChanges = (
  id: string,
  proposal_id: string,
  accepted_change_indices: number[],
) =>
  call(base(id) + "/roadmap:accept", {
    method: "POST",
    body: JSON.stringify({ proposal_id, accepted_change_indices }),
  });
