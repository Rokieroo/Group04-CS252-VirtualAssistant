import { useState } from "react";
import { useApp, useT } from "../data/AppData";
import { Button, Modal } from "../ui/kit";

/** Sign out, after a confirmation: one stray click must not end the session. Used by the top bar and Settings. */
export function SignOutButton({ variant, disabled }: { variant: "ghost" | "danger"; disabled?: boolean }) {
  const { signOut } = useApp();
  const t = useT();
  const [asking, setAsking] = useState(false);
  const label = t("Sign out", "Đăng xuất");
  const title = t("Sign out of Pathly?", "Đăng xuất khỏi Pathly?");
  return (
    <>
      <Button sm variant={variant} disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </Button>
      {asking && (
        <Modal title={title} onClose={() => setAsking(false)}>
          <div className="stack">
            <div>
              <h3>{title}</h3>
              <p className="muted" style={{ fontSize: 13, margin: "4px 0 0" }}>
                {t("You can sign back in any time.", "Bạn có thể đăng nhập lại bất cứ lúc nào.")}
              </p>
            </div>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              {/* Cancel comes first, so the dialog opens with focus on the safe choice. */}
              <Button variant="ghost" onClick={() => setAsking(false)}>
                {t("Cancel", "Huỷ")}
              </Button>
              <Button
                variant="danger"
                onClick={() => {
                  setAsking(false);
                  signOut();
                }}
              >
                {label}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
