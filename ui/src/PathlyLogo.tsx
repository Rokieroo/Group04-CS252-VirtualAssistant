/** Decorative beside the visible or screen-reader-only Pathly name. */
export function PathlyLogo({ size = 40 }: { size?: number }) {
  return (
    <img
      src={`${import.meta.env.BASE_URL}pathly.png`}
      alt=""
      width={size}
      height={size}
      style={{ objectFit: "contain", verticalAlign: "middle" }}
    />
  );
}
