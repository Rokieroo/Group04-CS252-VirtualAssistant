/** The real workspace API. Session credentials stay in this tab's sessionStorage. */
import { apiFetch, API_ORIGIN, errorDetail } from "./api/backend";
export {
  extractUnlockedNotices,
  type AchievementItem,
  type AchievementNotice,
  type AchievementsPayload,
  type CompletedBeat,
  type StoryBeat,
  type StoryChapter,
  type StoryChoiceOption,
  type StoryChoiceResult,
  type StoryEnding,
  type StoryState,
} from "./api/companion";

export type Personality = "warm" | "direct" | "playful";
export type CompanionMode = "off" | "buddy" | "mentor" | "girlfriend";
/** The language of the app and of Mina. Unset means: Vietnamese for K-12, English otherwise. */
export type Language = "vi" | "en";

export type User = {
  id: string; name: string; email: string; timezone: string; personality: Personality;
  role: string; account_level: "university" | "k12"; birth_year: number | null;
  girlfriend_mode_allowed?: boolean;
  girlfriend_access?: "hidden" | "locked" | "confirm" | "available";
  companion_mode: CompanionMode;
  language?: Language | null;
};

/** The language the app shows for this user: their choice, else the account level's default. */
export const uiLanguage = (user: Pick<User, "account_level" | "language"> | null | undefined): Language =>
  user?.language ?? (user?.account_level === "k12" ? "vi" : "en");
export type Auth = { access_token: string; expires_at: string; user: User };
export type Goal = { id: string; title: string; description: string; due_at: string | null };
export type Task = {
  id: string; owner_id: string; assignee_id: string; goal_id: string | null; team_id: string | null;
  title: string; description: string; duration_minutes: number; completed_minutes: number;
  priority: number; due_at: string; status: string;
};
export type Window = { id: string; starts_at: string; ends_at: string };
export type BusyBlock = Window & { title: string };
export type Entry = Window & { task_id: string; status: string; actual_minutes: number };
export type ProposedEntry = Omit<Entry, "id" | "status" | "actual_minutes">;
export type Plan = {
  committed: boolean; expired_sessions: number; entries: ProposedEntry[];
  unscheduled: { task_id: string; minutes: number; reason: string }[];
};
export type PlanRequest = {
  starts_at: string; ends_at: string; max_session_minutes: number; daily_limit_minutes: number;
};
export type Notification = { id: string; message: string; read: boolean; entry_id: string | null };
export type Report = {
  review_count?:number;completed_nodes?:number;overdue_nodes?:number;reminder_due?:boolean;reminder_enabled?:boolean;next_week_deadline?:string;
  upcoming_milestones?:{id:string;title:string;roadmap_id:string}[];review_nodes?:{id:string;title:string;roadmap_id:string}[];
  total_tasks: number; completed_tasks: number; planned_minutes: number; completed_minutes: number;
  missed_sessions: number; completion_percent: number; start_date: string; end_date: string;
};
export type CompanionActionDiff = {
  label: string;
  before: string;
  after: string;
};
export type UpdatePreferencesActionPayload = {
  guide_enabled?: boolean | null;
  weekly_reminder?: boolean | null;
  weekly_hours?: number | null;
  max_daily_minutes?: number | null;
};
export type UpdateProfileActionPayload = {
  language?: Language | null;
  personality?: Personality | null;
};
export type AddBusyBlockActionPayload = {
  title: string;
  starts_at: string;
  ends_at: string;
};
export type SetAvailabilityActionPayload = {
  windows: Array<{ starts_at: string; ends_at: string }>;
  keep_sessions?: boolean;
};
export type ReplanScheduleActionPayload = {
  starts_at: string;
  ends_at: string;
  max_session_minutes?: number;
  min_session_minutes?: number;
  daily_limit_minutes?: number;
  weekly_limit_minutes?: number;
  commit?: boolean;
};
export type CompanionAction =
  | {
      kind: "update_preferences";
      title: string;
      changes: CompanionActionDiff[];
      payload: UpdatePreferencesActionPayload;
    }
  | {
      kind: "update_profile";
      title: string;
      changes: CompanionActionDiff[];
      payload: UpdateProfileActionPayload;
    }
  | {
      kind: "add_busy_block";
      title: string;
      changes: CompanionActionDiff[];
      payload: AddBusyBlockActionPayload;
    }
  | {
      kind: "set_availability";
      title: string;
      changes: CompanionActionDiff[];
      payload: SetAvailabilityActionPayload;
    }
  | {
      kind: "replan_schedule";
      title: string;
      changes: CompanionActionDiff[];
      payload: ReplanScheduleActionPayload;
    };
export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  actions?: CompanionAction[];
};
export type ChatReply = {
  reply: string;
  provider: "llm" | "offline";
  fallback_reason: string | null;
  safety_flag?: boolean;
  actions?: CompanionAction[];
};
export type CompanionScene = { id: string; title: string; description: string; unlocked: boolean };
export type CompanionUnlocks = {
  unlocked_count: number;
  total_scenes: number;
  done_nodes: number;
  done_milestones: number;
  next_unlock_nodes_remaining: number;
  scenes: CompanionScene[];
};
export type CompanionTrigger = {
  kind: "milestone" | "streak" | "node_done" | "checkin" | "daily_goal";
  title: string;
  message: string;
  cta_page: string | null;
};
export type CompanionStatus = {
  mode: CompanionMode;
  personality: Personality;
  girlfriend_access: "hidden" | "locked" | "confirm" | "available";
  daily_minutes_used: number;
  daily_limit_minutes: number;
  daily_limit_reached: boolean;
  daily_goal_met: boolean;
  streak_days: number;
  triggers: CompanionTrigger[];
  unlocks: CompanionUnlocks;
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export class ApiClient {
  constructor(
    private token = "",
    private onUnauthorized: () => void = () => {},
    private baseUrl = API_ORIGIN,
  ) {}

  async request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), path === "/api/v1/ai/chat" ? 70_000 : 30_000);
    try {
      const response = await apiFetch(this.baseUrl.replace(/\/$/, "") + path, {
        method, signal: controller.signal,
        headers: {
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
          ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
        },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
      if (!response.ok) {
        if (response.status === 401 && this.token) this.onUnauthorized();
        throw new ApiError(response.status, await errorDetail(response));
      }
      if (response.status === 204) return undefined as T;
      return await response.json() as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      throw new Error(error instanceof Error && error.name === "AbortError"
        ? "The request timed out. Please try again."
        : "Cannot reach the workspace. Start the backend and check your connection.");
    } finally {
      clearTimeout(timer);
    }
  }
}
