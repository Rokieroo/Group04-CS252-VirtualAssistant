import { minaAccess } from "../features/mina/access";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ApiClient, type CompanionMode, type Personality, type User } from "../api";

const personalities = {
  warm: { label: "Warm", description: "Gentle, reassuring, and attentive." },
  direct: { label: "Direct", description: "Practical, clear, and straight to the point." },
  playful: { label: "Playful", description: "Lighthearted, with gentle humor." },
} satisfies Record<Personality, { label: string; description: string }>;

const modes = {
  buddy: { label: "Study Buddy", description: "Friendly peer cheering your daily study pace." },
  mentor: { label: "Mentor", description: "Calm upperclassman guiding study habits." },
  girlfriend: { label: "Girlfriend (18+)", description: "Affectionate, non-sexual partner chat for verified adults." },
} satisfies Record<Exclude<CompanionMode, "off">, { label: string; description: string }>;

export function MinaPreferences({
  token,
  onUnauthorized,
  onProfileChange,
}: {
  token: string;
  onUnauthorized: () => void;
  onProfileChange?: (user: User) => void;
}) {
  const api = useMemo(() => new ApiClient(token, onUnauthorized), [token, onUnauthorized]);
  const id = useId();
  const [personality, setPersonality] = useState<Personality | null>(null);
  const [mode, setMode] = useState<CompanionMode>("buddy");
  const [girlfriendAccess, setGirlfriendAccess] = useState<User["girlfriend_access"]>("hidden");
  const lastActiveMode = useRef<Exclude<CompanionMode, "off">>("buddy");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.request<User>("/api/v1/me")
      .then((user) => {
        if (!active) return;
        const resolvedMode = user.companion_mode === "girlfriend" && minaAccess(user) !== "available"
          ? "buddy" : user.companion_mode ?? "buddy";
        setPersonality(user.personality);
        setMode(resolvedMode);
        setGirlfriendAccess(minaAccess(user));
        if (resolvedMode !== "off") lastActiveMode.current = resolvedMode;
      })
      .catch(() => {
        if (active) setError("Couldn’t load Mina’s preferences.");
      });
    return () => { active = false; };
  }, [api, loadAttempt]);

  async function choosePersonality(next: Personality) {
    const previous = personality;
    setPersonality(next);
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      const user = await api.request<User>("/api/v1/me", "PATCH", { personality: next });
      setPersonality(user.personality);
      onProfileChange?.(user);
      setSaved(true);
    } catch {
      setPersonality(previous);
      setError("Couldn’t save. Select the personality again to retry.");
    } finally {
      setSaving(false);
    }
  }

  async function chooseMode(next: CompanionMode) {
    const previous = mode;
    setMode(next);
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      if (next === "girlfriend" && girlfriendAccess === "confirm") {
        await api.request("/api/v1/me/confirm-adult", "POST");
        setGirlfriendAccess("available");
      }
      const user = await api.request<User>("/api/v1/me", "PATCH", { companion_mode: next });
      const savedMode = user.companion_mode ?? next;
      setMode(savedMode);
      if (savedMode !== "off") lastActiveMode.current = savedMode;
      onProfileChange?.(user);
      setSaved(true);
    } catch {
      setMode(previous);
      setError("Couldn’t update Mina’s mode. Please try again.");
    } finally {
      setSaving(false);
    }
  }

  const enabled = mode !== "off";
  const canSeeGirlfriend = girlfriendAccess === "confirm" || girlfriendAccess === "available";

  return (
    <section className="mina-preferences" aria-labelledby={id}>
      <div className="mina-preferences-header">
        <h3 id={id}>Mina</h3>
        {personality && (
          <button
            type="button"
            className="button"
            disabled={saving}
            aria-pressed={enabled}
            onClick={() => void chooseMode(enabled ? "off" : lastActiveMode.current)}
          >
            {enabled ? "Turn off Mina" : "Turn on Mina"}
          </button>
        )}
      </div>
      {personality ? (
        <>
          <div className="mina-mode-group" role="group" aria-label="Role">
            {(Object.keys(modes) as Exclude<CompanionMode, "off">[])
              .filter((key) => key !== "girlfriend" || canSeeGirlfriend)
              .map((key) => (
                <button
                  key={key}
                  type="button"
                  className={mode === key ? "button active" : "button"}
                  aria-pressed={mode === key}
                  disabled={saving}
                  onClick={() => void chooseMode(key)}
                >
                  {modes[key].label}
                </button>
              ))}
          </div>
          <p className="mina-mode-description">
            {mode === "off"
              ? "Mina is turned off. All study features keep running normally."
              : modes[mode].description}
          </p>
          <label htmlFor={`${id}-personality`}>Personality</label>
          <select
            id={`${id}-personality`}
            aria-describedby={`${id}-description`}
            value={personality}
            disabled={saving || !enabled}
            onChange={(event) => void choosePersonality(event.target.value as Personality)}
          >
            {Object.entries(personalities).map(([value, { label }]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
          <p id={`${id}-description`}>{personalities[personality].description}</p>
          <p role="status">{saving ? "Saving…" : saved ? "Saved for your account." : ""}</p>
        </>
      ) : !error ? <p role="status">Loading Mina’s preferences…</p> : null}
      {error && <p role="alert">{error}</p>}
      {!personality && error && (
        <button className="button" type="button" onClick={() => {
          setError("");
          setLoadAttempt((attempt) => attempt + 1);
        }}>
          Retry
        </button>
      )}
    </section>
  );
}
