import type { CompanionMode, CompanionStatus, Language, Personality, User } from "../../../api";
import { call } from "../../../api/backend";
import { minaAccess } from "../../../features/mina/access";

/** Shared Mina rules for the panel and Settings (#341). */
export type ActiveMode = Exclude<CompanionMode, "off">;
export type GirlfriendAccess = "hidden" | "locked" | "confirm" | "available";

/**
 * Girlfriend mode is shown only to adults on university accounts: K-12, under 18,
 * no birth year or a profile with `girlfriend_mode_allowed === false` always hide it; an adult
 * who still has to confirm their age sees it with that step. A status that says
 * hidden/locked wins over a stale profile.
 */
export function girlfriendAccess(
  user: User | null | undefined,
  status?: Pick<CompanionStatus, "girlfriend_access"> & { girlfriend_mode_allowed?: boolean } | null,
): GirlfriendAccess {
  if (!user) return "hidden";
  if (status && (status.girlfriend_access === "hidden" || status.girlfriend_access === "locked")) return "hidden";
  // `girlfriend_mode_allowed` is false until the adult confirms their age: "confirm" still offers it.
  if (status && status.girlfriend_mode_allowed === false && status.girlfriend_access !== "confirm") return "hidden";
  return minaAccess(user);
}
export const canSeeGirlfriend = (a: GirlfriendAccess) => a === "confirm" || a === "available";

/** The mode Mina actually runs in: girlfriend without access counts as off. */
export function activeModeOf(user: User | null | undefined, access: GirlfriendAccess): CompanionMode {
  const m = user?.companion_mode ?? "buddy";
  return m === "girlfriend" && access !== "available" ? "off" : m;
}

export function modeOptions(vi: boolean, access: GirlfriendAccess) {
  const list: { id: ActiveMode; label: string; sub: string; desc: string }[] = vi
    ? [
        { id: "buddy", label: "Bạn học", sub: "Mặc định", desc: "Người bạn cổ vũ nhịp học mỗi ngày." },
        { id: "mentor", label: "Người hướng dẫn", sub: "Anh chị khóa trên", desc: "Bình tĩnh, giúp bạn xây thói quen học." },
      ]
    : [
        { id: "buddy", label: "Study buddy", sub: "Default", desc: "Friendly peer cheering your daily study pace." },
        { id: "mentor", label: "Mentor", sub: "Senior student", desc: "Calm upperclassman guiding study habits." },
      ];
  if (canSeeGirlfriend(access))
    list.push({
      id: "girlfriend",
      label: vi ? "Bạn gái" : "Girlfriend",
      sub: vi
        ? access === "confirm"
          ? "18+ · xác nhận tuổi"
          : "Đã xác nhận 18+"
        : access === "confirm"
          ? "18+ · confirm age"
          : "18+ verified",
      desc: vi
        ? "Trò chuyện ấm áp, lành mạnh dành cho người dùng trưởng thành đã xác nhận."
        : "Affectionate, non-sexual partner chat for verified adults.",
    });
  return list;
}

export const PERSONALITIES: { id: Personality; label: string; vi: string; desc: string; descVi: string }[] = [
  { id: "warm", label: "Warm", vi: "Ấm áp", desc: "Gentle, reassuring, and attentive.", descVi: "Nhẹ nhàng, ân cần." },
  { id: "direct", label: "Direct", vi: "Thẳng thắn", desc: "Practical, clear, and straight to the point.", descVi: "Rõ ràng, đi thẳng vào việc." },
  { id: "playful", label: "Playful", vi: "Vui vẻ", desc: "Lighthearted, with gentle humor.", descVi: "Hài hước nhẹ nhàng." },
];

/** The learner's mood sent with each message (backend accepts these four). */
export type Mood = "neutral" | "happy" | "stressed" | "tired";
export const MOODS: { id: Mood; label: string; vi: string }[] = [
  { id: "neutral", label: "Neutral", vi: "Bình thường" },
  { id: "happy", label: "Happy", vi: "Vui" },
  { id: "stressed", label: "Stressed", vi: "Căng thẳng" },
  { id: "tired", label: "Tired", vi: "Mệt" },
];
const MOOD_KEY = "pathly.night.minaMood";
export const MOOD_EVENT = "pathly:mina-mood";
export function readMood(): Mood {
  try {
    const v = localStorage.getItem(MOOD_KEY);
    return MOODS.some((m) => m.id === v) ? (v as Mood) : "neutral";
  } catch {
    return "neutral";
  }
}
export function saveMood(m: Mood) {
  try {
    localStorage.setItem(MOOD_KEY, m);
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new CustomEvent(MOOD_EVENT, { detail: m }));
}

/**
 * PATCH /me answers without `girlfriend_access`; storing that answer as the user would hide
 * girlfriend mode until the next reload, so read the full profile when the field is missing.
 */
async function patchMe(body: object) {
  const saved = await call<User>("/me", { method: "PATCH", body: JSON.stringify(body) });
  return saved.girlfriend_access === undefined ? call<User>("/me") : saved;
}

/** Shared copy for the 18+ confirmation modal before enabling Girlfriend mode. */
export function adultConfirmCopy(vi: boolean) {
  return vi
    ? {
        title: "Bạn đã đủ 18 tuổi chưa?",
        body: "Chế độ Bạn gái chỉ dành cho người trưởng thành (18+), nội dung lành mạnh và không mang tính tình dục. Bạn có thể đổi lại chế độ khác bất cứ lúc nào.",
        cancel: "Hủy",
        confirm: "Tôi đã đủ 18 tuổi",
      }
    : {
        title: "Are you 18 or older?",
        body: "This mode is for adults only, is non-sexual, and you can switch back to another mode any time.",
        cancel: "Cancel",
        confirm: "I am 18 or older",
      };
}

/** Switch Mina's mode (confirming age first only after explicit adult confirmation). */
export async function saveCompanionMode(next: CompanionMode, access: GirlfriendAccess, adultConfirmed = false) {
  if (next === "girlfriend" && access === "confirm") {
    if (!adultConfirmed) throw new Error("Adult age confirmation required.");
    await call("/me/confirm-adult", { method: "POST" });
  }
  return patchMe({ companion_mode: next });
}
export const savePersonality = (p: Personality) => patchMe({ personality: p });
/** One language for the whole app and for what Mina writes (her notes and chat replies). */
export const saveLanguage = (language: Language) => patchMe({ language });
