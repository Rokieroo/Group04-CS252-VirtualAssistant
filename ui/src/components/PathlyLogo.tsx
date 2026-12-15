/** Decorative brand mark rendered beside the visible or screen-reader-only Pathly name. */
export function PathlyLogo({
  size = 40,
  className,
}: {
  size?: number;
  className?: string;
}) {
  return (
    <img
      src={`${import.meta.env.BASE_URL}pathly.png`}
      alt=""
      aria-hidden="true"
      width={size}
      height={size}
      decoding="async"
      draggable={false}
      className={className}
      style={{ objectFit: "contain", verticalAlign: "middle", flexShrink: 0 }}
    />
  );
}
