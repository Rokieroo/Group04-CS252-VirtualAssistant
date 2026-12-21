import "./MinaExpression.css";

export type ExpressionMood = "happy" | "neutral" | "tired" | "stressed";

export function normalizeExpressionMood(mood?: string): ExpressionMood {
  if (mood === "happy" || mood === "tired" || mood === "stressed") return mood;
  return "neutral";
}

function sparklePath(cx: number, cy: number, r: number): string {
  const inner = r * 0.28;
  return [
    `M ${cx} ${cy - r}`,
    `Q ${cx + inner} ${cy - inner} ${cx + r} ${cy}`,
    `Q ${cx + inner} ${cy + inner} ${cx} ${cy + r}`,
    `Q ${cx - inner} ${cy + inner} ${cx - r} ${cy}`,
    `Q ${cx - inner} ${cy - inner} ${cx} ${cy - r} Z`,
  ].join(" ");
}

/**
 * Story portrait with distinct flat-outlined SVG facial expressions matching Mina's art style.
 * Uses the exact 469x498 portrait coordinate space so the SVG overlay scales 1:1 with the art.
 */
export function MinaExpression({ mood = "neutral" }: { mood?: string }) {
  const active = normalizeExpressionMood(mood);
  const base = import.meta.env.BASE_URL ?? "/";
  const src =
    active === "tired"
      ? `${base}companion-motion/mina-portrait-blink.png`
      : `${base}companion-motion/mina-portrait-open.png`;

  return (
    <div
      className="mina-expression"
      data-mood={active}
      aria-hidden="true"
    >
      <img
        className="mina-expression-base"
        src={src}
        alt=""
        width={469}
        height={498}
        draggable={false}
      />
      <svg
        className="mina-expression-svg"
        viewBox="0 0 469 498"
        width="100%"
        height="100%"
        aria-hidden="true"
        focusable="false"
      >
        {active === "happy" && (
          <g data-expression="happy">
            {/* Stronger warm cheek blush */}
            <ellipse
              cx="184"
              cy="349"
              rx="34"
              ry="16"
              transform="rotate(-10 184 349)"
              fill="#ff6f7d"
              opacity="0.38"
            />
            <ellipse
              cx="366"
              cy="320"
              rx="30"
              ry="14"
              transform="rotate(-10 366 320)"
              fill="#ff6f7d"
              opacity="0.38"
            />
            {/* Cleanly mask original smile */}
            <ellipse
              cx="278"
              cy="322"
              rx="25"
              ry="14"
              transform="rotate(-11 278 322)"
              fill="#fdccb3"
            />
            {/* Open cheerful smile in Mina's flat outlined style */}
            <g transform="rotate(-11 278 322)">
              <path
                d="M 253 314 Q 278 310 303 314 Q 300 347 278 347 Q 256 347 253 314 Z"
                fill="#c84b58"
                stroke="#181539"
                strokeWidth="5.5"
                strokeLinejoin="round"
              />
              <path
                d="M 263 335 Q 278 327 293 335 Q 288 344 278 344 Q 268 344 263 335 Z"
                fill="#ff9aa8"
              />
              <path
                d="M 252 314 Q 278 310 304 314"
                fill="none"
                stroke="#181539"
                strokeWidth="5.5"
                strokeLinecap="round"
              />
            </g>
            {/* Flat-outlined sparkles */}
            <path
              className="mina-expression-sparkle"
              d={sparklePath(422, 126, 26)}
              fill="#ffe066"
              stroke="#181539"
              strokeWidth="5"
              strokeLinejoin="round"
            />
            <path
              className="mina-expression-sparkle mina-expression-sparkle-delay"
              d={sparklePath(444, 182, 15)}
              fill="#fff1a6"
              stroke="#181539"
              strokeWidth="4.5"
              strokeLinejoin="round"
            />
            <path
              className="mina-expression-sparkle mina-expression-sparkle-delay"
              d={sparklePath(34, 168, 19)}
              fill="#ffe066"
              stroke="#181539"
              strokeWidth="4.5"
              strokeLinejoin="round"
            />
          </g>
        )}

        {active === "tired" && (
          <g data-expression="tired">
            {/* Cleanly mask original smile */}
            <ellipse
              cx="278"
              cy="322"
              rx="25"
              ry="14"
              transform="rotate(-11 278 322)"
              fill="#fdccb3"
            />
            {/* Flat sleepy mouth */}
            <path
              d="M 262 325 Q 278 322 294 323"
              transform="rotate(-11 278 322)"
              fill="none"
              stroke="#95332e"
              strokeWidth="6.5"
              strokeLinecap="round"
            />
            {/* Flat-outlined Zzz floating near top right */}
            <g className="mina-expression-zzz" strokeLinecap="round" strokeLinejoin="round" fill="none">
              <path d="M 380 112 L 402 112 L 380 134 L 402 134" stroke="#181539" strokeWidth="13" />
              <path d="M 380 112 L 402 112 L 380 134 L 402 134" stroke="#e9e3ff" strokeWidth="5.5" />
              <path d="M 404 72 L 432 72 L 404 100 L 432 100" stroke="#181539" strokeWidth="14" />
              <path d="M 404 72 L 432 72 L 404 100 L 432 100" stroke="#e9e3ff" strokeWidth="6" />
              <path d="M 424 26 L 458 26 L 424 60 L 458 60" stroke="#181539" strokeWidth="15" />
              <path d="M 424 26 L 458 26 L 424 60 L 458 60" stroke="#fff6d6" strokeWidth="6.5" />
            </g>
          </g>
        )}

        {active === "stressed" && (
          <g data-expression="stressed">
            {/* Mask original neutral brows cleanly */}
            <ellipse cx="195" cy="211" rx="18" ry="8" transform="rotate(-10 195 211)" fill="#fbc5ae" />
            <ellipse cx="322" cy="189" rx="22" ry="9" transform="rotate(-6 322 189)" fill="#fdc9b1" />
            {/* Worried brows angled upward toward the center */}
            <path
              d="M 164 230 Q 190 222 214 202"
              fill="none"
              stroke="#181539"
              strokeWidth="8.5"
              strokeLinecap="round"
            />
            <path
              d="M 294 188 Q 322 195 348 205"
              fill="none"
              stroke="#181539"
              strokeWidth="8.5"
              strokeLinecap="round"
            />
            {/* Mask original smile */}
            <ellipse
              cx="278"
              cy="322"
              rx="25"
              ry="14"
              transform="rotate(-11 278 322)"
              fill="#fdccb3"
            />
            {/* Wavy worried mouth */}
            <path
              d="M 252 329 Q 260 315 270 325 T 288 321 T 304 317"
              fill="none"
              stroke="#95332e"
              strokeWidth="6.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            {/* Flat-outlined sweat drop on right temple */}
            <g className="mina-expression-sweat">
              <path
                d="M 392 194 C 392 194 419 233 419 252 A 27 27 0 1 1 365 252 C 365 233 392 194 392 194 Z"
                fill="#74d6ff"
                stroke="#181539"
                strokeWidth="6"
                strokeLinejoin="round"
              />
              <path
                d="M 380 246 C 378 256 383 266 392 269"
                fill="none"
                stroke="#e8faff"
                strokeWidth="6.5"
                strokeLinecap="round"
              />
            </g>
          </g>
        )}
      </svg>
    </div>
  );
}
