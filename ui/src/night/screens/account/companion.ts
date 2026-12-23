import type { Dispatch, SetStateAction } from "react";
import type { CompanionMode, CompanionStatus, Language, Personality, User } from "../../../api";
import { call, session } from "../../../api/backend";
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

type Choices = Pick<User, "companion_mode" | "personality">;
type Account = { user: User | null; setUser: Dispatch<SetStateAction<User | null>> };

/** The newest choice of each setting still on its way, what the server has instead, and whose it is. */
const unsaved = new Map<keyof Choices, { shown: Partial<User>; saved: Partial<User>; user?: string; token: string }>();
let queue: Promise<unknown> = Promise.resolve();
const CHOICES_KEY = "pathly.night.minaChoices";

/** Kept in this tab until saved, so a reload that beats the save sends the choice again. */
function keepUnsaved() {
  try {
    if (unsaved.size) sessionStorage.setItem(CHOICES_KEY, JSON.stringify(Object.fromEntries([...unsaved].map(([k, c]) => [k, { user: c.user, value: c.shown[k] }]))));
    else sessionStorage.removeItem(CHOICES_KEY);
  } catch {
    /* storage blocked: the save itself still runs */
  }
}

/**
 * Save Mina's mode or personality, for Settings and the panel alike (#682). The choice shows at
 * once; saves run one after another, and a choice replaced before its turn is not sent, so the
 * last one wins. True once saved; false when a newer choice or another account took over; when
 * saving fails the setting goes back and this rejects. `confirmAdult`: the learner just confirmed 18+.
 */
export function saveMinaChoice<K extends keyof Choices>(account: Account, key: K, value: Choices[K], confirmAdult = false): Promise<boolean> {
  const { user, setUser } = account;
  const token = session.get();
  const before = unsaved.get(key);
  const saved: Partial<User> =
    before?.token === token
      ? before.saved
      : key === "companion_mode"
        ? { companion_mode: user?.companion_mode, girlfriend_access: user?.girlfriend_access }
        : { personality: user?.personality };
  const shown: Partial<User> = { [key]: value, ...(value === "girlfriend" ? { girlfriend_access: "available" } : {}) };
  const mine = { shown, saved, user: user?.id, token };
  const newest = () => unsaved.get(key) === mine;
  // The token is read again right before each request: a waiting choice must never reach the next account.
  const sameAccount = () => session.get() === token;

  unsaved.set(key, mine);
  keepUnsaved();
  setUser((u) => u && { ...u, ...shown });
  const save = queue.then(async () => {
    let failed = false;
    try {
      if (confirmAdult && sameAccount()) {
        await call("/me/confirm-adult", { method: "POST", keepalive: true });
        saved.girlfriend_access = "available";
      }
      if (!newest() || !sameAccount()) return false;
      await call("/me", { method: "PATCH", keepalive: true, body: JSON.stringify({ [key]: value }) });
      Object.assign(saved, shown);
      return newest() && sameAccount();
    } catch (e) {
      failed = true;
      if (newest() && sameAccount()) throw e;
      return false;
    } finally {
      if (newest()) {
        unsaved.delete(key);
        // A reload fails the request too, just before the page goes: forget the choice only if the page stays.
        if (failed) setTimeout(keepUnsaved, 1000);
        else keepUnsaved();
        if (sameAccount()) setUser((u) => u && { ...u, ...saved });
      }
    }
  });
  queue = save.catch(() => {});
  return save;
}

/** Resolves when no choice is waiting any more: what the server says about Mina is then current. */
export const minaChoicesSaved = () => queue;

/** Put the choices still on their way over a profile the server sent before it knew them. */
export const withUnsavedChoices = (user: User): User =>
  Object.assign({}, user, ...[...unsaved.values()].filter((c) => c.user === user.id).map((c) => c.shown));

/** After a reload: send the choices it cut off again. */
export function resumeMinaChoices(account: Account, onError: (e: unknown) => void) {
  const { user } = account;
  let kept: Partial<Record<keyof Choices, { user?: string; value: never }>> = {};
  try {
    kept = JSON.parse(sessionStorage.getItem(CHOICES_KEY) ?? "{}");
    sessionStorage.removeItem(CHOICES_KEY);
  } catch {
    /* storage blocked: nothing was kept */
  }
  for (const key of ["companion_mode", "personality"] as const) {
    const choice = kept[key];
    if (!user || !choice || choice.user !== user.id || choice.value === user[key]) continue;
    // Girlfriend mode needs the server's own record of the 18+ confirmation.
    if (choice.value === "girlfriend" && girlfriendAccess(user) !== "available") continue;
    saveMinaChoice(account, key, choice.value).catch(onError);
  }
}

/** One language for the whole app and for what Mina writes (her notes and chat replies). */
export const saveLanguage = (language: Language) => call("/me", { method: "PATCH", body: JSON.stringify({ language }) });
